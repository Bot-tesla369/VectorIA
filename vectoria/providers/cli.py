"""Clientes oficiales por stdin/JSONL; las herramientas las ejecuta AgentRuntime.

No se leen credenciales ni se heredan claves API. Cada llamada usa un directorio
vacío para impedir la carga de configuración ejecutable del proyecto.
"""
from __future__ import annotations

import json
import os
import queue
import re
import selectors
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from typing import Callable, Iterator

from ..platform_utils import base_env, find_executable, popen_group_kwargs
from ..security.redact import redact
from ..tools.sandbox import BoundedOutput, _capture, _kill_group
from .base import (ChatRequest, ChatResponse, ModelInfo, Provider, ProviderError,
                   TokenCallback, ToolCall, Usage)

TOOL_PREFIX = "VECTORIA_TOOL "
MAX_INPUT = 2 * 1024 * 1024
MAX_LINE = 1024 * 1024
EFFORTS = ("low", "medium", "high", "xhigh", "max")
CODEX_EFFORTS = (*EFFORTS, "ultra")


def efforts_for(provider: str) -> tuple[str, ...]:
    return CODEX_EFFORTS if provider == "codex-cli" else EFFORTS
MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:\[\]-]{0,79}$")
CLAUDE_MODELS = ["default", "fable", "opus", "sonnet", "haiku"]
GEMINI_MODELS = ["default"]
# Ubicaciones habituales fuera del PATH de una sesión gráfica (la app ChatGPT trae Codex).
EXTRA_PATHS = {
    "claude": [
        "~/.local/bin/claude",
        "~/.claude/local/claude",
        "~/.npm-global/bin/claude",
        "/opt/homebrew/bin/claude",
        "/usr/local/bin/claude",
        r"%APPDATA%\npm\claude.cmd",
        r"%USERPROFILE%\.local\bin\claude.exe",
        r"%LOCALAPPDATA%\Programs\claude\claude.exe",
    ],
    "codex": [
        "/usr/lib/chatgpt/resources/codex",
        "/opt/ChatGPT/resources/codex",
        "/Applications/ChatGPT.app/Contents/Resources/codex",
        "/opt/homebrew/bin/codex",
        "/usr/local/bin/codex",
        "~/.local/bin/codex",
        "~/.npm-global/bin/codex",
        r"%APPDATA%\npm\codex.cmd",
        r"%USERPROFILE%\.local\bin\codex.exe",
    ],
    "agy": [
        "~/.local/bin/agy",
        "~/.npm-global/bin/agy",
        "/opt/homebrew/bin/agy",
        "/usr/local/bin/agy",
        r"%APPDATA%\npm\agy.cmd",
        r"%USERPROFILE%\.local\bin\agy.exe",
    ],
}
# Id de proveedor → ejecutable (ver EXTRA_PATHS) y nombre para mensajes.
PROFILE_BY_PID = {"claude-cli": "claude", "codex-cli": "codex", "gemini-cli": "agy"}
PROFILE_NAMES = {"claude": "Claude Code", "codex": "Codex", "agy": "Gemini (Antigravity)"}


def resolve_command(profile: str) -> str | None:
    return find_executable(profile, EXTRA_PATHS.get(profile, []))


def codex_catalog() -> list[tuple[str, str, tuple[str, ...]]]:
    """(id, nombre, esfuerzos) según la caché pública de Codex; nunca se abre auth.json."""
    home = os.environ.get("CODEX_HOME") or os.path.expanduser("~/.codex")
    try:
        with open(os.path.join(home, "models_cache.json"), encoding="utf-8") as f:
            data = json.load(f)
        items = sorted(data.get("models", []), key=lambda m: m.get("priority", 99))
        found = []
        for m in items:
            if not (isinstance(m, dict) and m.get("visibility") == "list"
                    and isinstance(m.get("slug"), str) and MODEL_RE.match(m["slug"])):
                continue
            levels = tuple(r.get("effort") for r in m.get("supported_reasoning_levels") or []
                           if isinstance(r, dict) and r.get("effort") in CODEX_EFFORTS)
            found.append((m["slug"], str(m.get("display_name") or m["slug"]), levels or EFFORTS))
    except (OSError, ValueError, AttributeError, KeyError, TypeError):
        found = []
    return found[:20]


def codex_models() -> list[str]:
    return ["default", *(slug for slug, _name, _efforts in codex_catalog())]


def native_flags(profile: str, model: str = "", effort: str = "") -> list[str]:
    """Banderas para que una sesión interactiva adopte el modelo/esfuerzo de un agente.

    Mismas banderas que ``CliProvider.argv`` para Claude Code y Codex, sin las
    restricciones del modo sin cabecera (aquí el CLI es el real, con sus herramientas
    nativas intactas). Las usan Consola (terminales K0, ``ui/terminal_launcher.py``) y el
    puente de chat (K2, ``terminal_bridge.py``). En ``agy`` (Gemini/Antigravity) el esfuerzo
    forma parte del nombre del modelo (``cli_models.agy_flags``).
    """
    model = model if model and model != "default" else ""
    args: list[str] = []
    if profile == "claude":
        if model:
            args += ["--model", model]
        if effort:
            args += ["--effort", effort]
    elif profile == "codex":
        if model:
            args += ["--model", model]
        if effort:
            args += ["-c", f'model_reasoning_effort="{effort}"']
    elif profile == "agy":
        from .cli_models import agy_flags
        args += agy_flags(model, effort)
    return args


def known_models(pid: str) -> list[str]:
    if pid == "claude-cli":
        return CLAUDE_MODELS
    if pid == "gemini-cli":
        return GEMINI_MODELS
    return codex_models()


def cli_env() -> dict[str, str]:
    # Lista positiva: tampoco pasan helpers, proxies, endpoints ni tokens heredados.
    return base_env("CODEX_HOME", "CLAUDE_CONFIG_DIR")


def _iter_pipe_chunks_threaded(proc: "subprocess.Popen[bytes]", cancel: threading.Event,
                               deadline: float, profile: str,
                               timeout: float) -> Iterator[tuple[int, bytes]]:
    """Lee stdout/stderr en hilos demonio para plataformas sin ``select`` en pipes (Windows)."""
    assert proc.stdout is not None and proc.stderr is not None
    q: "queue.Queue[tuple[int, bytes]]" = queue.Queue(maxsize=32)

    def pump(idx: int, stream) -> None:
        try:
            while True:
                chunk = stream.read(65536)
                if not chunk:
                    break
                q.put((idx, chunk))
        except (OSError, ValueError):
            pass
        finally:
            q.put((idx, b""))

    for idx, stream in ((0, proc.stdout), (1, proc.stderr)):
        threading.Thread(target=pump, args=(idx, stream), daemon=True,
                         name=f"vectoria-cli-{idx}").start()

    open_streams = 2
    while open_streams > 0 or proc.poll() is None:
        if cancel.is_set():
            raise ProviderError("cancelled")
        if time.monotonic() > deadline:
            raise ProviderError("timeout", f"{profile} superó {timeout:g} s.")
        try:
            idx, chunk = q.get(timeout=0.05)
        except queue.Empty:
            if open_streams == 0 and proc.poll() is not None:
                break
            continue
        if not chunk:
            open_streams -= 1
        yield idx, chunk


class CliProvider(Provider):
    def __init__(self, pid: str, timeout: float | None = None,
                 command: list[str] | None = None, limit: int = 1024 * 1024):
        self.id, self.region = pid, "US"
        self.profile = PROFILE_BY_PID.get(pid, "codex")
        self.command = command or [resolve_command(self.profile) or self.profile]
        self.timeout = min(max(timeout or 300, 1), 1800)
        self.limit = max(1024, min(limit, MAX_LINE))

    def list_models(self) -> list[ModelInfo]:
        return [ModelInfo(m, "Predeterminado del CLI" if m == "default" else m)
                for m in known_models(self.id)]

    def test_connection(self) -> tuple[bool, str]:
        # No hace inferencia ni consume cuota. Autenticación: solo en el primer envío.
        name = PROFILE_NAMES.get(self.profile, self.profile)
        cmd0 = self.command[0]
        ok = shutil.which(cmd0) is not None or (
            os.path.isfile(cmd0) and (os.name == "nt" or os.access(cmd0, os.X_OK))
        )
        return ok, ("Ejecutable disponible; sesión y cuota sin verificar." if ok else
                    f"No está instalado {name} o no está en PATH.")

    def check_subscription(self, cwd: str, cancel: threading.Event) -> None:
        args = (["auth", "status", "--json"] if self.profile == "claude" else
                ["login", "status"])
        try:
            check = _capture([*self.command, *args], 8192, min(10, self.timeout),
                             cwd=cwd, env=cli_env(), cancel=cancel)
        except RuntimeError:
            raise ProviderError("config", f"No se pudo iniciar {self.profile}; comprueba su instalación y PATH.") from None
        if check.cancelled:
            raise ProviderError("cancelled")
        if check.timed_out:
            raise ProviderError("timeout", f"No se pudo comprobar la sesión de {self.profile}.")
        if self.profile == "claude":
            try:
                status = json.loads(check.output)
                valid = (check.exit_code == 0 and status.get("loggedIn") is True and
                         status.get("authMethod") == "claude.ai" and
                         status.get("subscriptionType") in ("pro", "max", "team", "enterprise"))
            except (ValueError, AttributeError):
                valid = False
        else:
            valid = check.exit_code == 0 and "ChatGPT" in check.output
        if not valid:
            raise ProviderError("auth", f"Inicia sesión manualmente con tu plan en {self.profile}; "
                                "VectorIA no acepta autenticación por API en esta integración.")

    def argv(self, model: str, effort: str | None = None) -> list[str]:
        if model and model != "default" and not MODEL_RE.match(model):
            raise ProviderError("bad_request", f"Nombre de modelo CLI no válido: {model[:40]}")
        if effort and effort not in efforts_for(self.id):
            raise ProviderError("bad_request", f"Esfuerzo no válido: {effort[:20]}")
        if self.profile == "claude":
            args = [*self.command, "-p", "--output-format", "stream-json", "--verbose",
                    "--include-partial-messages", "--tools", "", "--restricted", "--safe-mode",
                    "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',
                    "--permission-mode", "dontAsk", "--permission-prompts", "none",
                    "--no-session-persistence"]
        else:
            args = [*self.command, "--no-daemon", "exec", "--json", "--sandbox", "read-only",
                    "--ephemeral", "--ignore-user-config", "--ignore-rules",
                    "--skip-git-repo-check", "--color", "never",
                    "-c", 'forced_login_method="chatgpt"',
                    "-c", 'model_provider="openai"', "-c", 'web_search="disabled"',
                    "-c", "agents.enabled=false",
                    "-c", "plugins._default.enabled=false"]
            for feature in ("shell_tool", "unified_exec", "apps", "hooks", "multi_agent",
                            "multi_agent_v2", "skill_mcp_dependency_install", "skill_search"):
                args += ["--disable", feature]
        if model and model != "default":
            args += ["--model", model]
        if effort:
            args += (["--effort", effort] if self.profile == "claude" else
                     ["-c", f'model_reasoning_effort="{effort}"'])
        if self.profile == "codex":
            args.append("-")
        return args

    def prompt(self, req: ChatRequest) -> str:
        tools = [{"name": t.name, "description": t.description, "parameters": t.parameters}
                 for t in req.tools]
        transcript = [{"role": m.role, "content": m.content,
                       "tool_calls": [{"name": t.name, "arguments": t.arguments}
                                      for t in m.tool_calls], "tool_call_id": m.tool_call_id}
                      for m in req.messages]
        return ("Eres un backend de VectorIA. No uses herramientas nativas del CLI. "
                "Para solicitar una herramienta de VectorIA, escribe UNA línea que empiece "
                "exactamente por VECTORIA_TOOL seguida de un objeto JSON con name y arguments. "
                "No uses fences para esas líneas. Puedes solicitar varias herramientas. "
                "El host comprobará los permisos, ejecutará la acción y te devolverá el resultado "
                "en el siguiente turno. Nunca afirmes haber ejecutado una acción sin su resultado. "
                "Para responder al usuario usa texto normal. No solicites herramientas fuera del "
                "catálogo. Instrucciones y conversación están en este objeto JSON:\n" +
                json.dumps({"system": req.system, "tools": tools, "messages": transcript},
                           ensure_ascii=False))

    def chat(self, req: ChatRequest, on_token: TokenCallback | None,
             cancel: threading.Event, on_reasoning: TokenCallback | None = None,
             on_event: Callable[[str], None] | None = None) -> ChatResponse:
        if cancel.is_set():
            raise ProviderError("cancelled")
        if self.profile == "agy":
            # G1 (llm-wiki/PLAN-AGENTES.md) sigue sin verificar: no hay confirmación de que
            # Antigravity permita desactivar sus herramientas nativas en modo no interactivo.
            # Hasta entonces, Gemini solo se usa desde Consola → terminal kitty (nativa, al
            # margen de este protocolo).
            raise ProviderError("config", "Gemini (Antigravity) por chat aún no está habilitado: "
                                "falta verificar que pueda desactivar sus herramientas nativas. "
                                "Úsalo por ahora desde Consola → «Abrir terminal».")
        payload = redact(self.prompt(req)).encode("utf-8")
        if len(payload) > MAX_INPUT:
            raise ProviderError("bad_request", "El contexto CLI supera 2 MiB.")
        out = BoundedOutput(self.limit)
        response = ChatResponse(model=req.model, stop_reason="end_turn")
        text_parts: list[str] = []
        pending_text = ""
        error = ""
        completed = False
        streamed = False
        total = 0

        def notice(text: str) -> None:
            if on_event:
                on_event(redact(text)[:4000])

        def consume_text(piece: str, final: bool = False) -> None:
            nonlocal pending_text
            pending_text += piece
            while "\n" in pending_text or (final and pending_text):
                line, sep, rest = pending_text.partition("\n")
                pending_text = rest
                if line.startswith(TOOL_PREFIX):
                    try:
                        action = json.loads(line[len(TOOL_PREFIX):])
                        name, args = action["name"], action["arguments"]
                        if not isinstance(name, str) or not isinstance(args, dict):
                            raise ValueError
                        if name not in {t.name for t in req.tools}:
                            raise ValueError
                    except (ValueError, TypeError, KeyError):
                        raise ProviderError("bad_request", "Solicitud de herramienta CLI inválida.") from None
                    response.tool_calls.append(ToolCall(uuid.uuid4().hex[:12], name, args))
                    notice(f"Herramienta propuesta: {name}")
                else:
                    clean = redact(line + sep)
                    text_parts.append(clean)
                    if on_token:
                        on_token(clean)
                    notice(clean)

        def event(data: dict) -> None:
            nonlocal error, completed, streamed
            kind = data.get("type", "")
            if self.profile == "claude":
                if kind == "stream_event":
                    delta = data.get("event", {}).get("delta", {})
                    if delta.get("type") == "text_delta":
                        streamed = True
                        consume_text(str(delta.get("text", "")))
                elif kind == "assistant" and not streamed:
                    for block in data.get("message", {}).get("content", []):
                        if block.get("type") == "text":
                            consume_text(str(block.get("text", "")))
                elif kind == "result":
                    completed = True
                    if data.get("is_error"):
                        error = str(data.get("result") or data.get("errors") or "Error de Claude Code")
                    elif not text_parts and not pending_text and not response.tool_calls:
                        consume_text(str(data.get("result", "")))
                    usage = data.get("usage", {})
                    response.usage = Usage(int(usage.get("input_tokens", 0)),
                                           int(usage.get("output_tokens", 0)))
            else:
                if kind == "item.completed":
                    item = data.get("item", {})
                    if item.get("type") == "agent_message":
                        consume_text(str(item.get("text", "")) + "\n")
                    else:
                        notice(f"Evento: {item.get('type', 'actividad')}")
                elif kind == "turn.completed":
                    completed = True
                    usage = data.get("usage", {})
                    response.usage = Usage(int(usage.get("input_tokens", 0)),
                                           int(usage.get("output_tokens", 0)))
                elif kind in ("error", "turn.failed"):
                    error = str(data.get("message") or data.get("error", {}).get("message") or
                                "Error de Codex")

        notice(f"Iniciando {self.profile} · herramientas controladas por VectorIA")
        # stdin en archivo temporal evita un bloqueo al enviar un contexto grande a pipes.
        with tempfile.TemporaryDirectory(prefix="vectoria-cli-") as cwd, tempfile.TemporaryFile() as stdin:
            self.check_subscription(cwd, cancel)
            stdin.write(payload)
            stdin.seek(0)
            try:
                proc = subprocess.Popen(self.argv(req.model, req.effort), cwd=cwd, env=cli_env(), stdin=stdin,
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                        **popen_group_kwargs())
            except OSError:
                raise ProviderError("config", f"No se pudo iniciar {self.profile}; comprueba su instalación y PATH.") from None
            assert proc.stdout is not None and proc.stderr is not None
            sel = None if os.name == "nt" else selectors.DefaultSelector()
            buffers = {0: bytearray(), 1: bytearray()}
            if sel is not None:
                sel.register(proc.stdout, selectors.EVENT_READ, data=0)
                sel.register(proc.stderr, selectors.EVENT_READ, data=1)
            deadline = time.monotonic() + self.timeout

            def process_chunk(idx: int, chunk: bytes) -> None:
                nonlocal total
                if chunk:
                    total += len(chunk)
                    if total > self.limit:
                        raise ProviderError("bad_request", "La salida CLI superó el límite; proceso detenido.")
                    buffers[idx].extend(chunk)
                buf = buffers[idx]
                while b"\n" in buf or (not chunk and buf):
                    line, sep, rest = buf.partition(b"\n")
                    buf[:] = rest
                    if idx == 1:
                        out.add(line + sep)
                        continue
                    try:
                        obj = json.loads(line)
                        if not isinstance(obj, dict):
                            raise ValueError
                        event(obj)
                    except (ValueError, TypeError, AttributeError):
                        raise ProviderError("bad_request", "Salida JSON del CLI no reconocida.") from None

            try:
                if sel is None:
                    for idx, chunk in _iter_pipe_chunks_threaded(
                            proc, cancel, deadline, self.profile, self.timeout):
                        process_chunk(idx, chunk)
                else:
                    while sel.get_map() or proc.poll() is None:
                        if cancel.is_set():
                            raise ProviderError("cancelled")
                        if time.monotonic() > deadline:
                            raise ProviderError("timeout", f"{self.profile} superó {self.timeout:g} s.")
                        for key, _ in sel.select(0.05):
                            idx = key.data
                            chunk = os.read(key.fd, 65536)
                            if not chunk:
                                sel.unregister(key.fileobj)
                            process_chunk(idx, chunk)
                proc.wait(timeout=1)
                if error or proc.returncode or not completed:
                    detail = redact(error or out.text() or "El CLI terminó sin respuesta completa.")[:2000]
                    lower = detail.lower()
                    kind = ("auth" if any(s in lower for s in ("login", "log in", "auth", "sign in")) else
                            "quota" if any(s in lower for s in ("limit", "quota", "usage")) else "config")
                    raise ProviderError(kind, f"{self.profile}: {detail}")
                consume_text("", final=True)
            finally:
                # También elimina descendientes que retengan las tuberías después de salir.
                _kill_group(proc)
                proc.wait(timeout=5)
                if sel is not None:
                    sel.close()
                proc.stdout.close()
                proc.stderr.close()
        response.text = "".join(text_parts)
        notice(f"{self.profile} finalizó")
        return response
