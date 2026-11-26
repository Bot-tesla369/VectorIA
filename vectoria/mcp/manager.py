"""Servidores MCP configurados: aprobación, arranque y herramientas para los agentes.

Los servidores se ejecutan en el equipo del usuario (decisión D-025), así que nada arranca
sin que el usuario active ese servidor concreto, y cada herramienta pide permiso la primera
vez. Un cambio en su configuración invalida la activación. En proyectos privados solo se
usan los marcados con ``"allowInPrivate": true``.

Configuración (``~/.config/vectoria/mcp.json``), el formato habitual ``mcpServers``:
``${projectDir}`` es la carpeta del proyecto y ``${secret:nombre}`` un secreto del llavero.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .. import paths
from ..agents.base_prompt import wrap_untrusted
from ..providers.base import ToolSpec
from ..security.redact import redact_with_findings
from ..security.policy import strictest, load_project_config, PRIVATE
from ..security.secrets import SecretStore
from ..store import Store
from ..tools.memory_tools import DynamicTool, summarize_args
from ..config import atomic_write_text
from .client import McpClient, McpError

log = logging.getLogger("vectoria.mcp")

NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
SECRET_RE = re.compile(r"\$\{secret:([A-Za-z0-9_.-]{1,64})\}")
PROJECT_VAR = "${projectDir}"
ENV_KEEP = ("PATH", "HOME", "USER", "LANG", "LC_ALL", "XDG_RUNTIME_DIR", "XDG_CACHE_HOME",
            "XDG_CONFIG_HOME", "XDG_DATA_HOME")
EXAMPLE = {"mcpServers": {"archivos": {
    "command": "npx",
    "args": ["-y", "@modelcontextprotocol/server-filesystem", PROJECT_VAR]}}}

AskFn = Callable[[str, dict[str, Any], "threading.Event | None", str], bool]


@dataclass
class ServerConfig:
    name: str
    command: str
    args: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    allow_private: bool = False

    def fingerprint(self) -> str:
        data = [self.command, self.args, sorted(self.env.items()), self.allow_private]
        return hashlib.sha256(json.dumps(data).encode()).hexdigest()

    def command_line(self) -> str:
        return " ".join([self.command, *self.args])


def parse_config(text: str) -> tuple[dict[str, ServerConfig], list[str]]:
    """Valida el JSON. Devuelve los servidores válidos y los errores en español."""
    if not text.strip():
        return {}, []
    try:
        data = json.loads(text)
    except ValueError as e:
        return {}, [f"JSON inválido: {e}"]
    servers = data.get("mcpServers") if isinstance(data, dict) else None
    if not isinstance(servers, dict):
        return {}, ["Falta el mapa «mcpServers»."]
    out: dict[str, ServerConfig] = {}
    errors: list[str] = []
    for name, raw in servers.items():
        if not NAME_RE.match(name):
            errors.append(f"«{name}»: usa letras, números, «-» o «_» (máx. 32).")
            continue
        if not isinstance(raw, dict) or raw.get("type", "stdio") != "stdio":
            errors.append(f"«{name}»: solo se admiten servidores locales (stdio).")
            continue
        command, args, env = raw.get("command"), raw.get("args", []), raw.get("env", {})
        if not isinstance(command, str) or not command.strip():
            errors.append(f"«{name}»: falta «command».")
            continue
        if not isinstance(args, list) or not all(isinstance(a, str) for a in args):
            errors.append(f"«{name}»: «args» debe ser una lista de textos.")
            continue
        if not isinstance(env, dict) or not all(isinstance(v, str) for v in env.values()):
            errors.append(f"«{name}»: «env» debe ser un mapa de textos.")
            continue
        if ("\x00" in command or any("\x00" in a for a in args)
                or any(not k or "=" in k or "\x00" in k or "\x00" in v for k, v in env.items())):
            errors.append(f"«{name}»: caracteres inválidos en comando o entorno.")
            continue
        if any(re.search(r"(?i)(token|password|secret|api.?key|credential)", k)
               and not SECRET_RE.fullmatch(v) for k, v in env.items()):
            errors.append(f"«{name}»: los secretos del entorno deben usar ${{secret:nombre}}.")
            continue
        literal = SECRET_RE.sub("", "\n".join([command, *args, *(f"{k}={v}" for k, v in env.items())]))
        if redact_with_findings(literal)[1]:
            errors.append(f"«{name}»: parece haber una clave escrita. Guárdala como secreto y "
                          "usa ${secret:nombre}.")
            continue
        out[name] = ServerConfig(name, command.strip(), list(args), dict(env),
                                 raw.get("allowInPrivate") is True)
    return out, errors


def tool_name(server: str, tool: str) -> str:
    full = f"mcp__{server}__" + re.sub(r"[^A-Za-z0-9_-]", "_", tool)
    if len(full) > 64:
        full = full[:55] + "_" + hashlib.sha256(full.encode()).hexdigest()[:8]
    return full


class McpManager:
    def __init__(self, secrets: SecretStore, store: Store, ask: AskFn | None = None,
                 start_timeout: float = 120.0, call_timeout: float = 120.0):
        self.secrets = secrets
        self.store = store
        self.ask = ask
        self.start_timeout = start_timeout
        self.call_timeout = call_timeout
        self._lock = threading.RLock()
        self._sessions: dict[tuple[str, str], McpClient] = {}
        self._starting: dict[tuple[str, str], threading.Lock] = {}
        self._allowed_tools: set[tuple[str, ...]] = set()
        self._generation = 0

    # ------------------------------------------------------------ configuración
    def config_text(self) -> str:
        p = paths.mcp_path()
        return p.read_text(encoding="utf-8") if p.exists() else ""

    def servers(self) -> dict[str, ServerConfig]:
        try:
            return parse_config(self.config_text())[0]
        except OSError as e:
            log.warning("No se pudo leer mcp.json: %s", e)
            return {}

    def save_config(self, text: str) -> list[str]:
        """Guarda solo si no hay errores. Detiene lo que haya cambiado."""
        _, errors = parse_config(text)
        if not errors:
            atomic_write_text(paths.mcp_path(), text.strip() + "\n")
            self.stop()
            self.store.audit("usuario", "mcp.config", "mcp.json", "ok")
        return errors

    def _approved_file(self) -> Path:
        return paths.config_dir() / "mcp-approved.json"

    def _approved(self) -> dict[str, str]:
        try:
            data = json.loads(self._approved_file().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def is_active(self, name: str) -> bool:
        cfg = self.servers().get(name)
        return cfg is not None and self._approved().get(name) == cfg.fingerprint()

    def activate(self, name: str) -> None:
        """Aprobación del usuario para ejecutar **esta** configuración."""
        cfg = self.servers()[name]
        self.stop(name)
        data = self._approved() | {name: cfg.fingerprint()}
        atomic_write_text(self._approved_file(), json.dumps(data, indent=2))
        self.store.audit("usuario", "mcp.activate", name, "ok", {"orden": cfg.command_line()})

    def deactivate(self, name: str) -> None:
        data = self._approved()
        data.pop(name, None)
        atomic_write_text(self._approved_file(), json.dumps(data, indent=2))
        self.stop(name)
        self.store.audit("usuario", "mcp.deactivate", name, "ok")

    def set_secret(self, name: str, value: str) -> None:
        self.secrets.set(f"mcp:{name}", value)
        self.stop()

    def secret_names(self) -> list[str]:
        return sorted({m for cfg in self.servers().values()
                       for v in [*cfg.args, *cfg.env.values()] for m in SECRET_RE.findall(v)})

    # ---------------------------------------------------------------- sesiones
    def _expand(self, value: str, project_path: str | None) -> str:
        if PROJECT_VAR in value:
            if not project_path:
                raise McpError("necesita un proyecto abierto (usa ${projectDir})")
            value = value.replace(PROJECT_VAR, str(project_path))

        def secret(m: re.Match[str]) -> str:
            found = self.secrets.get(f"mcp:{m.group(1)}")
            if not found:
                raise McpError(f"falta el secreto «{m.group(1)}» (vista MCP → Guardar secreto)")
            return found
        return SECRET_RE.sub(secret, value)

    def session(self, name: str, project_path: str | None = None,
                cancel: threading.Event | None = None) -> McpClient:
        cfg = self.servers().get(name)
        if cfg is None:
            raise McpError("no está configurado")
        if project_path and strictest(self.store.project_sensitivity(project_path),
                                      load_project_config(project_path).sensitivity) == PRIVATE \
                and not cfg.allow_private:
            raise McpError("proyecto privado y servidor no permitido")
        if not self.is_active(name):
            raise McpError("no está activado (vista MCP → Activar)")
        key = (name, str(project_path or ""))
        with self._lock:
            starting = self._starting.setdefault(key, threading.Lock())
        while not starting.acquire(timeout=.1):
            if cancel is not None and cancel.is_set():
                raise McpError("cancelado")
        try:                                         # un solo arranque por servidor y proyecto
            if cancel is not None and cancel.is_set():
                raise McpError("cancelado")
            if not self.is_active(name) or self.servers()[name].fingerprint() != cfg.fingerprint():
                raise McpError("la configuración o activación cambió")
            generation = self._generation
            with self._lock:
                client = self._sessions.get(key)
            if client is not None and client.alive:
                return client
            argv = [cfg.command, *(self._expand(a, project_path) for a in cfg.args)]
            env = {k: os.environ[k] for k in ENV_KEEP if k in os.environ}
            env.update({k: self._expand(v, project_path) for k, v in cfg.env.items()})
            client = McpClient(argv, env, str(project_path) if project_path else None)
            client.start(self.start_timeout, cancel)
            with self._lock:
                valid = (generation == self._generation and self.is_active(name)
                         and self.servers()[name].fingerprint() == cfg.fingerprint())
                if valid:
                    self._sessions[key] = client
            if not valid:
                client.close()
                raise McpError("la configuración o activación cambió durante el arranque")
            self.store.audit("mcp", "mcp.start", name, "ok")
            return client
        finally:
            starting.release()

    def stop(self, name: str | None = None) -> None:
        with self._lock:
            self._generation += 1
            keys = [k for k in self._sessions if name is None or k[0] == name]
            clients = [self._sessions.pop(k) for k in keys]
            self._allowed_tools = {a for a in self._allowed_tools
                                   if name is not None and a[0] != name}
        for c in clients:
            c.close()

    def shutdown(self) -> None:
        self.stop()

    # ------------------------------------------------------------ para agentes
    def tools_for(self, servers: list[str], agent_id: str, project_path: str | None,
                  is_private: Callable[[], bool], cancel: threading.Event | None
                  ) -> tuple[list[DynamicTool], list[str]]:
        """Herramientas de los servidores pedidos y avisos de los que no se pueden usar."""
        tools: dict[str, DynamicTool] = {}
        problems: list[str] = []
        configured = self.servers()
        for name in servers:
            try:
                cfg = configured.get(name)
                if cfg and is_private() and not cfg.allow_private:
                    raise McpError("proyecto privado y el servidor no tiene "
                                   "\"allowInPrivate\": true")
                client = self.session(name, project_path, cancel)
                listed = client.list_tools(cancel=cancel)
            except McpError as e:
                problems.append(self.safe_text(f"MCP «{name}» no disponible: {e}"))
                continue
            for t in listed:
                full = tool_name(name, str(t["name"]))
                if full in tools:
                    continue
                schema = t.get("inputSchema")
                if not isinstance(schema, dict) or schema.get("type") != "object":
                    schema = {"type": "object", "properties": {}}
                spec = ToolSpec(full, str(t.get("description") or t["name"])[:1000], schema)
                tools[full] = DynamicTool(spec, self._handler(
                    name, str(t["name"]), agent_id, project_path, is_private, cancel))
        return list(tools.values()), problems

    def safe_text(self, text: str) -> str:
        for name in self.secret_names():
            value = self.secrets.get(f"mcp:{name}")
            if value:
                text = text.replace(value, "[REDACTADO]")
        return redact_with_findings(text)[0]

    def _handler(self, server: str, tool: str, agent_id: str, project_path: str | None,
                 is_private: Callable[[], bool], cancel: threading.Event | None):
        def run(args: dict[str, Any]) -> tuple[bool, str]:
            cfg = self.servers().get(server)
            if cfg is None or (is_private() and not cfg.allow_private):
                return False, "Este servidor MCP no está permitido en este proyecto."
            if not self.is_active(server) or (cancel is not None and cancel.is_set()):
                return False, "Servidor desactivado o ejecución cancelada."
            key = (server, tool, cfg.fingerprint(), agent_id, str(project_path or ""),
                   str(self._generation))
            if key not in self._allowed_tools:
                detail = {"server": server, "tool": tool, "orden": cfg.command_line(),
                          "arguments": self.safe_text(summarize_args(args, 1500)),
                          "proyecto": project_path or "(sin proyecto)"}
                if self.ask is None or not self.ask(
                        f"@{agent_id}: usar {server} → {tool}", detail, cancel, agent_id):
                    self.store.audit(agent_id, "mcp.denied", f"{server}/{tool}", "denegado")
                    return False, "El usuario no aprobó usar esta herramienta."
                # La decisión corresponde a este agente/proyecto y configuración, no a otra
                # que se haya guardado mientras el usuario revisaba el diálogo.
                current = self.servers().get(server)
                if (str(self._generation) != key[-1] or current is None or current.fingerprint() != cfg.fingerprint()
                        or not self.is_active(server) or (is_private() and not current.allow_private)
                        or (cancel is not None and cancel.is_set())):
                    return False, "La configuración, privacidad o activación cambió."
                self._allowed_tools.add(key)
            try:
                ok, text = self.session(server, project_path, cancel).call_tool(
                    tool, args, self.call_timeout, cancel)
            except McpError as e:
                return False, wrap_untrusted(self.safe_text(f"El servidor MCP falló: {e}"), f"mcp:{server}")
            return ok, wrap_untrusted(self.safe_text(text), f"mcp:{server}/{tool}")
        return run
