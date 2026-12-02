"""Catálogo de herramientas: esquema JSON, rol requerido, permiso requerido y disponibilidad.

Lo que no está permitido explícitamente en el ``AGENT.md`` está prohibido.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..providers.base import ToolSpec


@dataclass(frozen=True)
class ToolInfo:
    name: str
    description: str
    parameters: dict[str, Any]
    roles: tuple[str, ...] = ()          # vacío = cualquier rol
    needs: tuple[str, ...] = ()          # write | commands | network
    phase: int = 2                       # fase en la que se implementa
    required: tuple[str, ...] = field(default=())

    def spec(self) -> ToolSpec:
        params = dict(self.parameters)
        params.setdefault("type", "object")
        if self.required:
            params["required"] = list(self.required)
        return ToolSpec(self.name, self.description, params)


def _obj(**props: dict[str, Any]) -> dict[str, Any]:
    return {"type": "object", "properties": props}


S = {"type": "string"}
TOOLS: dict[str, ToolInfo] = {t.name: t for t in [
    # --- memoria y skills (Fase 2)
    ToolInfo("remember", "Guarda un hecho duradero en tu memoria (persiste entre sesiones). "
             "Úsalo para preferencias del usuario, decisiones y datos del proyecto.",
             _obj(title={**S, "description": "Título corto del hecho"},
                  fact={**S, "description": "El hecho, en una o pocas frases"}),
             required=("title", "fact")),
    ToolInfo("recall", "Lee el contenido completo de un recuerdo de tu índice de memoria.",
             _obj(name={**S, "description": "Nombre del recuerdo (tal como aparece en el índice)"}),
             required=("name",)),
    ToolInfo("use_skill", "Carga las instrucciones completas de una skill de tu catálogo.",
             _obj(name={**S, "description": "Nombre de la skill"},
                  path={**S, "description": "Archivo de apoyo relativo a la skill, o plugin/ruta (opcional)"},
                  query={**S, "description": "Buscar texto en el recurso completo (opcional)"}),
             required=("name",)),
    # --- archivos (Fase 4)
    ToolInfo("read_file", "Lee un archivo del proyecto.", _obj(path=S), required=("path",), phase=4),
    ToolInfo("list_dir", "Lista una carpeta del proyecto.", _obj(path=S), phase=4),
    ToolInfo("search_text", "Busca texto en el proyecto.", _obj(query=S, path=S),
             required=("query",), phase=4),
    ToolInfo("write_file", "Crea o sobrescribe un archivo de tu worktree (ruta relativa).",
             _obj(path=S, content=S),
             required=("path", "content"), needs=("write",), phase=4),
    ToolInfo("apply_patch", "Aplica un parche en formato diff unificado (git) en tu worktree.",
             _obj(patch=S),
             required=("patch",), needs=("write",), phase=4),
    ToolInfo("run_command", "Ejecuta un comando en el sandbox (contenedor sin red) dentro de "
             "tu worktree. Fuera de la lista blanca pide aprobación al usuario.",
             _obj(command=S, network={"type": "boolean",
                                      "description": "Pedir acceso a red (requiere aprobación)"}),
             required=("command",), needs=("commands",), phase=4),
    ToolInfo("git_status", "Estado git de tu worktree.", _obj(), phase=4),
    ToolInfo("git_diff", "Diff de tu worktree.", _obj(), phase=4),
    ToolInfo("git_commit", "Commit en tu worktree.", _obj(message=S), required=("message",),
             needs=("write",), phase=4),
    # --- comunicación y orquestación (Fase 3)
    ToolInfo("send_message", "Consulta a otro agente (API o Terminal en chat) y recibe su respuesta real.",
             _obj(to=S, text=S), required=("to", "text"), phase=3),
    ToolInfo("delegate_task", "Encarga la tarea a otro agente y muestra su entrega directamente.",
             _obj(to=S, text=S), required=("to", "text"), phase=3),
    ToolInfo("ask_user", "Pregunta algo al usuario.", _obj(question=S), required=("question",),
             phase=3),
    ToolInfo("create_tasks", "Crea tareas del plan.", _obj(tasks={"type": "array"}),
             required=("tasks",), roles=("orchestrator",), phase=3),
    ToolInfo("update_task", "Actualiza una tarea.", _obj(id={"type": "integer"}, status=S),
             required=("id",), roles=("orchestrator",), phase=3),
    ToolInfo("submit_result", "Entrega el resultado de tu tarea.", _obj(summary=S),
             required=("summary",), phase=3),
    ToolInfo("approve", "Aprueba la tarea revisada.", _obj(notes=S), roles=("reviewer",), phase=3),
    ToolInfo("request_changes", "Pide cambios en la tarea revisada.", _obj(notes=S),
             required=("notes",), roles=("reviewer",), phase=3),
    # --- red (Fase 6)
    ToolInfo("web_fetch", "Descarga una página web (requiere aprobación).", _obj(url=S),
             required=("url",), needs=("network",), phase=6),
]}

KNOWN_TOOLS = frozenset(TOOLS)
IMPLEMENTED_PHASE = 2


# Únicas herramientas de archivos disponibles en el chat 1:1 (con un proyecto abierto).
CHAT_READ_TOOLS = ("read_file", "list_dir", "search_text")
LAST_BUILT_PHASE = 5


def availability_note(name: str) -> str:
    """Cuándo puede usar un agente la herramienta (texto para el editor de agentes)."""
    info = TOOLS[name]
    if name == "send_message":
        return "En el chat (API y Terminal) y en tareas (API): consulta real a otro agente."
    if name == "delegate_task":
        return "En el chat (API y Terminal): termina con la entrega del destinatario."
    if info.phase > LAST_BUILT_PHASE:
        return f"Disponible en la Fase {info.phase}."
    if name in CHAT_READ_TOOLS:
        return "En tareas y en el chat con un proyecto abierto."
    if info.phase > IMPLEMENTED_PHASE:
        return "Solo dentro del flujo del orquestador."
    return ""


def available_specs(names: list[str]) -> list[ToolSpec]:
    """Esquemas de las herramientas del agente que ya están implementadas."""
    return [TOOLS[n].spec() for n in names if n in TOOLS and TOOLS[n].phase <= IMPLEMENTED_PHASE]


def validate_args(name: str, args: dict[str, Any]) -> str | None:
    """Valida argumentos básicos. Devuelve un mensaje de error o ``None``."""
    info = TOOLS.get(name)
    if info is None:
        return f"herramienta desconocida «{name}»"
    if not isinstance(args, dict):
        return "los argumentos deben ser un objeto JSON"
    if "_error" in args:
        return str(args["_error"])
    props = info.parameters.get("properties", {})
    for req in info.required:
        if req not in args or args[req] in (None, ""):
            return f"falta el argumento «{req}»"
    for key, value in args.items():
        expected = props.get(key, {}).get("type")
        if expected == "string" and not isinstance(value, str):
            return f"«{key}» debe ser texto"
        if expected == "integer" and not isinstance(value, int):
            return f"«{key}» debe ser un número entero"
        if expected == "boolean" and not isinstance(value, bool):
            return f"«{key}» debe ser true o false"
    return None
