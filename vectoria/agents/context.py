"""ContextBuilder: arma el system prompt y los mensajes de cada llamada a un agente.

Orden: system base → AGENT.md → PROJECT.md → índice de memoria → catálogo de
skills → (tablero y tarea, Fase 3) → mensajes dirigidos al agente.
El agente no recibe el historial completo de la conversación general.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .. import paths
from ..providers.base import ChatMessage
from ..security.redact import redact
from .base_prompt import BASE_SYSTEM, wrap_untrusted
from .definition import AgentDef
from .memory import AgentMemory
from .skills import SkillRepository

MAX_PROJECT_MD = 20_000


def estimate_tokens(text: str, chars_per_token: int = 4) -> int:
    return len(text) // max(1, chars_per_token) + 1


@dataclass
class BuiltContext:
    system: str
    messages: list[ChatMessage]
    dropped: int
    tokens: int


def terminal_context(agent: AgentDef, memory: AgentMemory, catalog: str = "",
                     communication: str = "") -> dict[str, str]:
    """Lo que un CLI de terminal no conoce por sí mismo, por partes para no repetirlo.

    Un CLI nativo no tiene ``remember``/``recall``: lee y escribe la carpeta de memoria.
    """
    parts = {"agent": f"Contexto de VectorIA. Eres {agent.name} (@{agent.id}).\n"
                      f"{agent.instructions.strip()}"}
    index = memory.index_text()
    parts["memory"] = (
        f"Tu memoria está en {memory.dir}. Lee un recuerdo solo si hace falta. Para guardar un "
        "hecho duradero (sin secretos), crea <nombre>.md ahí y añade «- [Título](<nombre>.md)» "
        "a MEMORY.md." + (f"\n{wrap_untrusted(redact(index), 'memoria')}" if index else ""))
    if catalog:
        parts["skills"] = catalog
    if communication:
        parts["communication"] = communication
    return parts


class ContextBuilder:
    def __init__(self, skills: SkillRepository, window_tokens: int = 128_000,
                 compact_ratio: float = 0.7, chars_per_token: int = 4):
        self.skills = skills
        self.window_tokens = window_tokens
        self.compact_ratio = compact_ratio
        self.cpt = chars_per_token

    def system_prompt(self, agent: AgentDef, memory: AgentMemory,
                      project_path: str | None = None, extra: list[str] | None = None,
                      skills: SkillRepository | None = None) -> str:
        parts = [BASE_SYSTEM.strip()]
        parts.append(f"## Tu identidad\nEres **{agent.name}** (`@{agent.id}`), rol `{agent.role}`.\n\n"
                     f"{agent.instructions.strip()}")
        if project_path:
            pmd = paths.project_meta_dir(project_path) / "PROJECT.md"
            if pmd.is_file():
                text = pmd.read_text(encoding="utf-8", errors="replace")[:MAX_PROJECT_MD]
                parts.append(f"## Proyecto ({Path(project_path).name})\n{text.strip()}")
        if any(t in agent.tools for t in ("remember", "recall")):
            idx = memory.index_text()
            parts.append("## Tu memoria\n" + (
                f"{wrap_untrusted(idx, 'memoria')}\n\nUsa `recall(name)` para leer un recuerdo completo (name = nombre del "
                "archivo sin .md) y `remember(title, fact)` para guardar hechos duraderos."
                if idx else "Aún no tienes recuerdos. Usa `remember(title, fact)` para guardar "
                            "hechos duraderos (preferencias, decisiones, datos del proyecto)."))
        if "use_skill" in agent.tools:
            cat = (skills or self.skills).catalog(agent.skills, agent.plugins)
            if cat:
                parts.append("## Skills disponibles\nCarga una con `use_skill(name)` cuando la "
                             f"necesites:\n{cat}")
        parts.extend(x.strip() for x in (extra or []) if x and x.strip())
        return "\n\n".join(parts) + "\n"

    def build(self, agent: AgentDef, memory: AgentMemory, history: list[ChatMessage],
              project_path: str | None = None, extra: list[str] | None = None,
              skills: SkillRepository | None = None) -> BuiltContext:
        system = self.system_prompt(agent, memory, project_path, extra, skills)
        msgs = list(history)
        budget = int(self.window_tokens * self.compact_ratio)

        def total() -> int:
            return estimate_tokens(system, self.cpt) + sum(
                estimate_tokens(m.content, self.cpt) for m in msgs)

        dropped = 0
        # Beta: compactación simple descartando los turnos más antiguos (se conserva el último).
        while total() > budget and len(msgs) > 1:
            msgs.pop(0)
            dropped += 1
        while msgs and msgs[0].role != "user":
            msgs.pop(0)
            dropped += 1
        if dropped:
            system += f"\n(Se han omitido {dropped} mensajes antiguos para no exceder el contexto.)\n"
        return BuiltContext(system, msgs, dropped, total())
