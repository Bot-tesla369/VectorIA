"""Qué agentes pueden trabajar en cada proyecto (casilla en la vista «Agentes»).

Por defecto todos los agentes están activos: solo se guarda la lista de los que el
usuario desactivó para un proyecto, en ``.vectoria/agents_scope.json``. Así un agente
nuevo aparece activo en todos los proyectos sin tocar nada.
"""
from __future__ import annotations

import json
import logging

from .. import paths
from ..config import atomic_write_text

log = logging.getLogger("vectoria.agents.scope")


def _path(project_path: str):
    return paths.project_meta_dir(project_path) / "agents_scope.json"


def disabled(project_path: str | None) -> set[str]:
    """Ids desactivados en ``project_path`` (vacío si no hay proyecto o archivo)."""
    if not project_path:
        return set()
    try:
        data = json.loads(_path(project_path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return set()
    except (OSError, ValueError) as e:
        log.warning("No se pudo leer agents_scope.json de %s: %s", project_path, e)
        return set()
    ids = data.get("disabled") if isinstance(data, dict) else None
    return {str(i) for i in ids} if isinstance(ids, list) else set()


def set_enabled(project_path: str | None, agent_id: str, enabled: bool) -> None:
    """Activa o desactiva ``agent_id`` en ``project_path``. Sin proyecto, no hace nada."""
    if not project_path:
        return
    off = disabled(project_path)
    off.discard(agent_id) if enabled else off.add(agent_id)
    p = _path(project_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(p, json.dumps({"disabled": sorted(off)}, ensure_ascii=False, indent=2) + "\n")
