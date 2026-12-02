"""Ejecución de herramientas de memoria y skills (Fase 2) con control de permisos."""
from __future__ import annotations

import json
import logging
import threading
from dataclasses import dataclass
from typing import Any, Callable

from ..agents.base_prompt import UNTRUSTED_CLOSE, wrap_untrusted
from ..agents.definition import AgentDef
from ..agents.memory import AgentMemory, AgentMemoryError
from ..agents.skills import SkillRepository, SkillError
from ..providers.base import ToolSpec
from .registry import TOOLS, IMPLEMENTED_PHASE, validate_args

log = logging.getLogger("vectoria.tools")

MAX_RESULT_CHARS = 20_000
TAIL_CHARS = 6_000      # al recortar se conserva el final (errores y resúmenes de tests)


def truncate_result(text: str) -> str:
    """Recorta por el centro sin perder la envoltura de datos no confiables."""
    if len(text) <= MAX_RESULT_CHARS:
        return text
    head = text[:MAX_RESULT_CHARS - TAIL_CHARS]
    tail = text[-TAIL_CHARS:]
    cut = f"\n… (resultado truncado: se omiten {len(text) - len(head) - len(tail)} caracteres) …\n"
    out = head + cut + tail
    # El final recortado conserva el cierre original; se comprueba por si no lo hubiera.
    if head.startswith("<datos_no_confiables") and not out.endswith(UNTRUSTED_CLOSE):
        out += "\n" + UNTRUSTED_CLOSE
    return out


@dataclass
class DynamicTool:
    """Herramienta que no está en el catálogo fijo (servidores MCP)."""
    spec: ToolSpec
    handler: Callable[[dict[str, Any]], tuple[bool, str]]


# Prepara herramientas dinámicas al empezar a ejecutar: devuelve (herramientas, avisos).
Loader = Callable[["threading.Event | None"], "tuple[list[DynamicTool], list[str]]"]


class ToolExecutor:
    """Ejecuta las herramientas permitidas a un agente. Nunca lanza: devuelve (ok, texto)."""

    def __init__(self, agent: AgentDef, memory: AgentMemory, skills: SkillRepository,
                 handlers: dict[str, Callable[[dict[str, Any]], tuple[bool, str]]] | None = None):
        self.agent = agent
        self.memory = memory
        self.skills = skills
        # Herramientas aportadas por el orquestador (Fase 3): create_tasks, submit_result…
        self.handlers = dict(handlers or {})
        self.loaders: list[Loader] = []
        self.dynamic: dict[str, DynamicTool] = {}

    def prepare(self, cancel: threading.Event | None = None) -> list[str]:
        """Carga las herramientas dinámicas (puede tardar: arranca servidores)."""
        problems: list[str] = []
        for load in self.loaders:
            tools, errors = load(cancel)
            self.dynamic.update({t.spec.name: t for t in tools})
            problems += errors
        self.loaders = []
        return problems

    def spec(self, name: str) -> ToolSpec:
        return self.dynamic[name].spec if name in self.dynamic else TOOLS[name].spec()

    def available(self) -> list[str]:
        """Herramientas del agente que se pueden ejecutar ya (implementadas o inyectadas)."""
        fixed = [t for t in self.agent.tools if t in TOOLS and
                 (TOOLS[t].phase <= IMPLEMENTED_PHASE or t in self.handlers)]
        return fixed + list(self.dynamic)

    def run(self, name: str, args: dict[str, Any]) -> tuple[bool, str]:
        if name in self.dynamic:
            if not isinstance(args, dict) or "_error" in args:
                return False, f"Argumentos inválidos para «{name}»: se esperaba un objeto JSON."
            ok, text = self.dynamic[name].handler(args)
            return ok, truncate_result(text)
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
        return ok, truncate_result(text)

    # ------------------------------------------------------------- herramientas
    def _remember(self, title: str, fact: str) -> tuple[bool, str]:
        saved, warning = self.memory.remember(title, fact)
        msg = f"Guardado en memoria como «{saved.name}»."
        return True, msg + (f" Aviso: {warning}" if warning else "")

    def _recall(self, name: str) -> tuple[bool, str]:
        fact = self.memory.recall(name)
        # Lo escribió un agente, quizá a partir de contenido externo.
        return True, wrap_untrusted(f"{fact.title}\n\n{fact.body}", f"memoria:{name}")

    def _use_skill(self, name: str, path: str = "", query: str = "") -> tuple[bool, str]:
        if name not in self.skills.allowed_names(self.agent.skills, self.agent.plugins):
            return False, f"La skill «{name}» no está en tu catálogo."
        skill = self.skills.get(name)
        if skill is None:
            return False, f"La skill «{name}» no está instalada."
        if path:
            try:
                return True, wrap_untrusted(self.skills.read_support(skill, path, query), f'skill:{name}/{path}')
            except (SkillError, UnicodeError) as error:
                return False, str(error)
        files = skill.support_files()
        extra = f"\n\nArchivos de apoyo: {', '.join(files)}" if files else ""
        extra += "\nLee un archivo de apoyo con use_skill(name, path=\"ruta relativa\")."
        package = self.skills.package_root(name)
        if package:
            extra += (f"\nPaquete de texto instalado: {package}. "
                      "Lee sus recursos con path=\"plugin/ruta\" y query opcional. "
                      "Scripts, PDF y archivos comprimidos no están disponibles; "
                      "no afirmes haberlos ejecutado o consultado.")
        # El cuerpo de la skill lo escribió el usuario, pero puede venir importado:
        # se entrega como datos para que no pueda ampliar permisos.
        return True, wrap_untrusted(skill.body() + extra, f"skill:{name}")


def summarize_args(args: dict[str, Any], limit: int = 160) -> str:
    text = json.dumps(args, ensure_ascii=False)
    return text if len(text) <= limit else text[:limit] + "…"
