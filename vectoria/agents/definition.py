"""Definición de agentes: parseo y validación de ``AGENT.md`` (frontmatter YAML + Markdown)."""
from __future__ import annotations

import logging
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

import yaml

from .. import paths
from ..config import atomic_write_text
from ..tools.registry import KNOWN_TOOLS, TOOLS

log = logging.getLogger("vectoria.agents")

ROLES = ("orchestrator", "worker", "reviewer", "researcher")
WRITE_MODES = ("none", "worktree", "project")
COMMAND_MODES = ("none", "sandbox")
ID_RE = re.compile(r"^[a-z0-9][a-z0-9_\-]{1,31}$")
COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
TEMPLATES_DIR = Path(__file__).resolve().parents[2] / "templates" / "agents"
DEFAULT_AGENT = "asistente"


class AgentError(ValueError):
    """Errores de validación (lista de mensajes en español)."""

    def __init__(self, errors: list[str]):
        self.errors = errors
        super().__init__("\n".join(errors))


@dataclass
class Permissions:
    network: bool = False
    write: str = "none"
    commands: str = "none"
    allowed_commands: list[str] = field(default_factory=list)


@dataclass
class AgentDef:
    id: str
    name: str
    role: str = "worker"
    provider: str = ""
    model: str = ""
    temperature: float | None = None
    max_tokens: int = 8192
    tools: list[str] = field(default_factory=list)
    permissions: Permissions = field(default_factory=Permissions)
    budget_daily_usd: float | None = None
    skills: list[str] = field(default_factory=list)
    plugins: list[str] | None = None      # ``None``: sin elegir, recibe los compartidos
    color: str = "#ff1744"
    icon: str = ""
    fallback: list[str] = field(default_factory=list)
    mcp: list[str] = field(default_factory=list)          # servidores MCP que puede usar
    instructions: str = ""
    path: Path | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    def frontmatter(self) -> dict[str, Any]:
        fm: dict[str, Any] = {
            "id": self.id, "name": self.name, "role": self.role, "provider": self.provider,
            "model": self.model,
        }
        if self.temperature is not None:
            fm["temperature"] = self.temperature
        fm["max_tokens"] = self.max_tokens
        fm["tools"] = list(self.tools)
        fm["permissions"] = {"network": self.permissions.network, "write": self.permissions.write,
                             "commands": self.permissions.commands,
                             "allowed_commands": list(self.permissions.allowed_commands)}
        fm["budget_daily_usd"] = self.budget_daily_usd
        fm["skills"] = list(self.skills)
        if self.plugins is not None:
            fm["plugins"] = list(self.plugins)
        fm["color"] = self.color
        if self.icon:
            fm["icon"] = self.icon
        if self.fallback:
            fm["fallback"] = list(self.fallback)
        if self.mcp:
            fm["mcp"] = list(self.mcp)
        fm.update(self.extra)
        return fm

    def to_markdown(self) -> str:
        return render(self.frontmatter(), self.instructions)


def split_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    """Separa el frontmatter YAML del cuerpo. Lanza ``AgentError`` si está mal formado."""
    text = text.lstrip("﻿")
    if not text.startswith("---"):
        raise AgentError(["Falta el frontmatter: el archivo debe empezar por «---»."])
    parts = text.split("\n")
    end = next((i for i in range(1, len(parts)) if parts[i].strip() == "---"), None)
    if end is None:
        raise AgentError(["El frontmatter no está cerrado con «---»."])
    try:
        data = yaml.safe_load("\n".join(parts[1:end])) or {}
    except yaml.YAMLError as e:
        raise AgentError([f"YAML inválido en el frontmatter: {e}"]) from None
    if not isinstance(data, dict):
        raise AgentError(["El frontmatter debe ser un mapa de claves."])
    return data, "\n".join(parts[end + 1:]).strip() + "\n"


def render(frontmatter: dict[str, Any], body: str) -> str:
    fm = yaml.safe_dump(frontmatter, allow_unicode=True, sort_keys=False, default_flow_style=None)
    return f"---\n{fm}---\n{body.strip()}\n"


def _as_list(value: Any, name: str, errors: list[str]) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
        errors.append(f"«{name}» debe ser una lista de textos.")
        return []
    return [x.strip() for x in value if x.strip()]


def validate(data: dict[str, Any], body: str, providers: Iterable[str] | None = None,
             skills: Iterable[str] | None = None, expected_id: str | None = None
             ) -> tuple[AgentDef, list[str]]:
    """Valida un agente. Devuelve ``(agente, avisos)`` o lanza ``AgentError``.

    Los errores bloquean el guardado; los avisos (p. ej. skill inexistente) no.
    """
    errors: list[str] = []
    warnings: list[str] = []
    known = {"id", "name", "role", "provider", "model", "temperature", "max_tokens", "tools",
             "permissions", "budget_daily_usd", "skills", "plugins", "color", "icon", "fallback",
             "mcp"}
    aid = str(data.get("id") or "").strip()
    if not ID_RE.match(aid):
        errors.append("«id» inválido: minúsculas, números, «-» o «_» (2–32 caracteres).")
    if expected_id and aid != expected_id:
        errors.append(f"El «id» ({aid}) debe coincidir con la carpeta ({expected_id}).")
    name = str(data.get("name") or aid).strip()
    role = str(data.get("role") or "worker")
    if role not in ROLES:
        errors.append(f"«role» debe ser uno de: {', '.join(ROLES)}.")
    provider = str(data.get("provider") or "").strip()
    if not provider:
        errors.append("Falta «provider».")
    elif providers is not None and provider not in set(providers):
        errors.append(f"El proveedor «{provider}» no existe (configúralo en APIs).")
    model = str(data.get("model") or "").strip()
    if not model:
        warnings.append("Sin modelo: elígelo antes de hablar con este agente.")

    temperature = data.get("temperature")
    if temperature is not None:
        if not isinstance(temperature, (int, float)) or isinstance(temperature, bool) \
                or not 0 <= float(temperature) <= 2:
            errors.append("«temperature» debe ser un número entre 0 y 2.")
            temperature = None
        else:
            temperature = float(temperature)
    max_tokens = data.get("max_tokens", 8192)
    if not isinstance(max_tokens, int) or isinstance(max_tokens, bool) or not 1 <= max_tokens <= 200_000:
        errors.append("«max_tokens» debe ser un entero entre 1 y 200000.")
        max_tokens = 8192

    perms_raw = data.get("permissions") or {}
    if not isinstance(perms_raw, dict):
        errors.append("«permissions» debe ser un mapa.")
        perms_raw = {}
    perms = Permissions(
        network=perms_raw.get("network", False) is True,
        write=str(perms_raw.get("write", "none")),
        commands=str(perms_raw.get("commands", "none")),
        allowed_commands=_as_list(perms_raw.get("allowed_commands"), "allowed_commands", errors))
    if not isinstance(perms_raw.get("network", False), bool):
        errors.append("«permissions.network» debe ser true o false.")
    if perms.write not in WRITE_MODES:
        errors.append(f"«permissions.write» debe ser: {', '.join(WRITE_MODES)}.")
    if perms.commands not in COMMAND_MODES:
        errors.append(f"«permissions.commands» debe ser: {', '.join(COMMAND_MODES)}.")
    if perms.allowed_commands and perms.commands != "sandbox":
        errors.append("«allowed_commands» solo tiene sentido con «commands: sandbox».")

    tools = _as_list(data.get("tools"), "tools", errors)
    for t in tools:
        info = TOOLS.get(t)
        if t not in KNOWN_TOOLS or info is None:
            errors.append(f"Herramienta desconocida: «{t}».")
            continue
        if info.roles and role not in info.roles:
            errors.append(f"«{t}» solo está permitida para el rol {' o '.join(info.roles)}.")
        if "write" in info.needs and perms.write == "none":
            errors.append(f"«{t}» necesita «permissions.write» distinto de «none».")
        if "commands" in info.needs and perms.commands != "sandbox":
            errors.append(f"«{t}» necesita «permissions.commands: sandbox».")
        if "network" in info.needs and not perms.network:
            errors.append(f"«{t}» necesita «permissions.network: true».")
    if len(set(tools)) != len(tools):
        warnings.append("Hay herramientas repetidas.")

    budget = data.get("budget_daily_usd")
    if budget is not None:
        if not isinstance(budget, (int, float)) or isinstance(budget, bool) or budget < 0:
            errors.append("«budget_daily_usd» debe ser un número ≥ 0.")
            budget = None
        else:
            budget = float(budget)
    agent_skills = _as_list(data.get("skills"), "skills", errors)
    if skills is not None:
        known_skills = set(skills)
        for s in agent_skills:
            if s not in known_skills:
                warnings.append(f"La skill «{s}» no está instalada.")
    color = str(data.get("color") or "#ff1744")
    if not COLOR_RE.match(color):
        errors.append("«color» debe ser un color hexadecimal como #ff1744.")
        color = "#ff1744"
    mcp = _as_list(data.get("mcp"), "mcp", errors)
    plugins = _as_list(data.get("plugins"), "plugins", errors) if "plugins" in data else None
    fallback = _as_list(data.get("fallback"), "fallback", errors)
    for fb in fallback:
        if "/" not in fb:
            errors.append(f"«fallback» usa el formato proveedor/modelo («{fb}»).")
    if not body.strip():
        warnings.append("Las instrucciones están vacías.")
    if errors:
        raise AgentError(errors)
    extra = {k: v for k, v in data.items() if k not in known}
    return AgentDef(id=aid, name=name, role=role, provider=provider, model=model,
                    temperature=temperature, max_tokens=max_tokens, tools=tools,
                    permissions=perms, budget_daily_usd=budget, skills=agent_skills, plugins=plugins,
                    color=color,
                    icon=str(data.get("icon") or ""), fallback=fallback, mcp=mcp,
                    instructions=body.strip() + "\n", extra=extra), warnings


def parse(text: str, **kw: Any) -> tuple[AgentDef, list[str]]:
    data, body = split_frontmatter(text)
    return validate(data, body, **kw)


class AgentRepository:
    """Agentes globales (``~/.config/vectoria/agents``) con sobrescritura por proyecto."""

    def __init__(self, root: Path | None = None):
        self.root = root or paths.agents_dir()
        self.project_root: Path | None = None
        self.errors: dict[str, list[str]] = {}

    def set_project(self, project_path: str | None) -> None:
        self.project_root = (paths.project_meta_dir(project_path) / "agents") if project_path else None

    def for_project(self, project_path: str | None) -> "AgentRepository":
        """Vista propia de un proyecto, ajena al que tenga abierto la interfaz."""
        repo = AgentRepository(self.root)
        repo.set_project(project_path)
        return repo

    def memory_dir_of(self, agent: AgentDef) -> Path:
        """La memoria acompaña a la definición que se está usando."""
        return (agent.path.parent if agent.path else self.root / agent.id) / "memory"

    def _dirs(self) -> list[Path]:
        roots = [self.root]
        if self.project_root and self.project_root.is_dir():
            roots.append(self.project_root)   # el proyecto sobrescribe
        return roots

    def ensure_defaults(self) -> int:
        """Equipo inicial, una sola vez: un agente eliminado no vuelve al reiniciar."""
        self.root.mkdir(parents=True, exist_ok=True)
        marker = self.root / ".iniciado"
        if marker.exists():
            return 0
        trash = self.root.parent / ".papelera"
        existing = any(self.root.glob("*/AGENT.md")) or any(trash.glob("*/AGENT.md"))
        n = 0
        for tpl in sorted(TEMPLATES_DIR.glob("*.md")):
            if existing and tpl.stem not in ("claude", "chatgpt"):
                continue
            dest = self.root / tpl.stem / "AGENT.md"
            if dest.exists() or (trash / tpl.stem).exists():
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(tpl, dest)
            n += 1
        marker.touch()
        return n

    def list(self, providers: Iterable[str] | None = None) -> list[AgentDef]:
        found: dict[str, AgentDef] = {}
        self.errors = {}
        for root in self._dirs():
            for f in sorted(root.glob("*/AGENT.md")):
                try:
                    agent, _ = parse(f.read_text(encoding="utf-8"), expected_id=f.parent.name)
                except (AgentError, OSError) as e:
                    msgs = e.errors if isinstance(e, AgentError) else [str(e)]
                    self.errors[f.parent.name] = msgs
                    log.warning("Agente %s inválido: %s", f.parent.name, "; ".join(msgs))
                    continue
                agent.path = f
                found[agent.id] = agent
        order = {r: i for i, r in enumerate(ROLES)}
        return sorted(found.values(), key=lambda a: (a.id != DEFAULT_AGENT,
                                                     order.get(a.role, 9), a.name.lower()))

    def get(self, agent_id: str) -> AgentDef | None:
        return next((a for a in self.list() if a.id == agent_id), None)

    def read_text(self, agent_id: str) -> str:
        agent = self.get(agent_id)
        path = agent.path if agent and agent.path else self.root / agent_id / "AGENT.md"
        return path.read_text(encoding="utf-8")

    def save_text(self, text: str, providers: Iterable[str] | None = None,
                  skills: Iterable[str] | None = None,
                  expected_id: str | None = None) -> tuple[AgentDef, list[str]]:
        """Valida y guarda. El destino es el archivo existente (global o de proyecto)."""
        agent, warnings = parse(text, providers=providers, skills=skills, expected_id=expected_id)
        existing = self.get(agent.id)
        path = existing.path if existing and existing.path else self.root / agent.id / "AGENT.md"
        atomic_write_text(path, text if text.endswith("\n") else text + "\n")
        agent.path = path
        return agent, warnings

    def save(self, agent: AgentDef, **kw: Any) -> tuple[AgentDef, list[str]]:
        return self.save_text(agent.to_markdown(), **kw)

    def use_model(self, provider: str, model: str) -> int:
        """Pone a todos los agentes visibles a usar un mismo modelo (para experimentar).

        Quita las reservas: ningún agente acaba en otro proveedor sin que lo elijas.
        """
        agents = self.list()
        for agent in agents:
            agent.provider, agent.model, agent.fallback = provider, model, []
            self.save(agent)
        return len(agents)

    def memory_dir(self, agent_id: str) -> Path:
        agent = self.get(agent_id)
        return self.memory_dir_of(agent) if agent else self.root / agent_id / "memory"

    def delete(self, agent_id: str) -> None:
        d = (self.root / agent_id).resolve()
        if d.parent != self.root.resolve() or not (d / "AGENT.md").exists():
            raise AgentError([f"No existe el agente «{agent_id}»."])
        trash = self.root.parent / ".papelera" / agent_id
        trash.parent.mkdir(parents=True, exist_ok=True)
        if trash.exists():
            shutil.rmtree(trash)
        shutil.move(str(d), str(trash))   # se mueve a la papelera, no se borra


def new_agent_template(agent_id: str, provider: str, model: str) -> str:
    return render({
        "id": agent_id, "name": agent_id.replace("-", " ").capitalize(), "role": "worker",
        "provider": provider, "model": model, "max_tokens": 8192,
        "tools": ["remember", "recall", "use_skill", "send_message"],
        "permissions": {"network": False, "write": "none", "commands": "none",
                        "allowed_commands": []},
        "budget_daily_usd": None, "skills": [], "color": "#ff5252",
    }, "Describe aquí el rol del agente y cómo debe trabajar.")
