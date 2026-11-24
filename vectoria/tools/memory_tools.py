"""Ejecución de herramientas de memoria y skills (Fase 2) con control de permisos."""
from __future__ import annotations

import json
import logging
from typing import Any, Callable

from ..agents.base_prompt import wrap_untrusted
from ..agents.definition import AgentDef
from ..agents.memory import AgentMemory, AgentMemoryError
from ..agents.skills import SkillRepository
from .registry import TOOLS, IMPLEMENTED_PHASE, validate_args

log = logging.getLogger("vectoria.tools")

MAX_RESULT_CHARS = 20_000


class ToolExecutor:
    """Ejecuta las herramientas permitidas a un agente. Nunca lanza: devuelve (ok, texto)."""

    def __init__(self, agent: AgentDef, memory: AgentMemory, skills: SkillRepository,
                 handlers: dict[str, Callable[[dict[str, Any]], tuple[bool, str]]] | None = None):
        self.agent = agent
        self.memory = memory
        self.skills = skills
        # Herramientas aportadas por el orquestador (Fase 3): create_tasks, submit_result…
        self.handlers = dict(handlers or {})

    def available(self) -> list[str]:
        """Herramientas del agente que se pueden ejecutar ya (implementadas o inyectadas)."""
        return [t for t in self.agent.tools if t in TOOLS and
                (TOOLS[t].phase <= IMPLEMENTED_PHASE or t in self.handlers)]

    def run(self, name: str, args: dict[str, Any]) -> tuple[bool, str]:
        if name not in self.agent.tools:
            return False, f"No tienes permiso para usar «{name}». Herramientas permitidas: " \
                          f"{', '.join(self.agent.tools) or 'ninguna'}."
        info = TOOLS.get(name)
        if info is None:
            return False, f"Herramienta desconocida «{name}»."
        if info.phase > IMPLEMENTED_PHASE and name not in self.handlers:
            return False, f"«{name}» todavía no está disponible en esta versión beta."
        err = validate_args(name, args)
        if err:
            return False, f"Argumentos inválidos para «{name}»: {err}."
        try:
            if name in self.handlers:
                ok, text = self.handlers[name](args)
            else:
                ok, text = getattr(self, f"_{name}")(**args)
        except TypeError as e:
            return False, f"Argumentos inválidos para «{name}»: {e}."
        except AgentMemoryError as e:
            return False, str(e)
        except OSError as e:
            log.warning("Error de E/S en %s: %s", name, e)
            return False, f"Error de lectura/escritura: {e.strerror or e}"
        if len(text) > MAX_RESULT_CHARS:
            text = text[:MAX_RESULT_CHARS] + "\n… (resultado truncado)"
        return ok, text

    # ------------------------------------------------------------- herramientas
    def _remember(self, title: str, fact: str) -> tuple[bool, str]:
        saved, warning = self.memory.remember(title, fact)
        msg = f"Guardado en memoria como «{saved.name}»."
        return True, msg + (f" Aviso: {warning}" if warning else "")

    def _recall(self, name: str) -> tuple[bool, str]:
        fact = self.memory.recall(name)
        return True, f"{fact.title}\n\n{fact.body}"

    def _use_skill(self, name: str) -> tuple[bool, str]:
        if name not in self.agent.skills:
            return False, f"La skill «{name}» no está en tu catálogo."
        skill = self.skills.get(name)
        if skill is None:
            return False, f"La skill «{name}» no está instalada."
        files = skill.support_files()
        extra = f"\n\nArchivos de apoyo: {', '.join(files)}" if files else ""
        # El cuerpo de la skill lo escribió el usuario, pero puede venir importado:
        # se entrega como datos para que no pueda ampliar permisos.
        return True, wrap_untrusted(skill.body() + extra, f"skill:{name}")


def summarize_args(args: dict[str, Any], limit: int = 160) -> str:
    text = json.dumps(args, ensure_ascii=False)
    return text if len(text) <= limit else text[:limit] + "…"
