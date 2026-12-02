"""Ajustes globales (``settings.yaml``).

Se combinan los valores por defecto con lo que haya en disco. Los valores con
tipo incorrecto se descartan (con aviso en el log) y se usa el valor por defecto.
"""
from __future__ import annotations

import copy
import logging
import os
import tempfile
import threading
from pathlib import Path
from typing import Any

import yaml

from . import paths

log = logging.getLogger("vectoria.config")

DEFAULTS: dict[str, Any] = {
    "ui": {
        "sidebar_collapsed": False,
        "right_panel_collapsed": False,
        "last_view": "chat",
        "window_geometry": "",
        "hidden_projects": [],
    },
    "orchestration": {
        "max_parallel_agents": 3,
        "require_plan_approval": True,
    },
    "communication": {
        "max_exchanges": 4,
    },
    "limits": {
        "max_tool_calls_per_task": 25,
        "max_review_cycles": 2,
        "task_timeout_s": 1800,
    },
    "sandbox": {
        "image": "vectoria-sandbox:latest",
        "timeout_s": 120,
        "max_output_kb": 64,
        "memory": "2g",
        "cpus": 2,
        "pids_limit": 256,
    },
    "memory": {
        "index_max_lines": 200,
    },
    "budget": {
        "warn_ratio": 0.8,
    },
    "context": {
        "compact_ratio": 0.7,
        "chars_per_token": 4,
    },
    "chat": {
        "agent": "orquestador",
        "provider": "mock",
        "model": "mock-rapido",
        "max_tokens": 8192,
    },
    "last_project_id": None,
}


def _merge(defaults: Any, loaded: Any, where: str) -> Any:
    """Mezcla ``loaded`` sobre ``defaults`` validando el tipo de cada hoja."""
    if isinstance(defaults, dict):
        out = copy.deepcopy(defaults)
        if not isinstance(loaded, dict):
            if loaded is not None:
                log.warning("Ajuste %s inválido: se esperaba un mapa", where or "raíz")
            return out
        for k, v in loaded.items():
            key = f"{where}.{k}" if where else str(k)
            if k in defaults:
                out[k] = _merge(defaults[k], v, key)
            else:
                # Claves desconocidas se conservan (compatibilidad hacia delante).
                out[k] = v
        return out
    if defaults is None:
        return loaded
    # bool es subclase de int: se compara el tipo exacto.
    if type(defaults) is bool:
        ok = type(loaded) is bool
    elif type(defaults) in (int, float):
        ok = type(loaded) in (int, float) and type(loaded) is not bool
    else:
        ok = isinstance(loaded, type(defaults))
    if not ok:
        log.warning("Ajuste %s con tipo inválido (%r): se usa el valor por defecto", where, loaded)
        return defaults
    if type(defaults) is int and isinstance(loaded, float):
        return int(loaded)
    return loaded


def atomic_write_text(path: Path, text: str) -> None:
    """Escribe ``text`` de forma atómica y con permisos 0600."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        if os.name != "nt":
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


class Settings:
    """Acceso con rutas punteadas: ``settings.get("ui.last_view")``."""

    def __init__(self, path: Path | None = None):
        self.path = path or paths.settings_path()
        self._lock = threading.Lock()
        self.data: dict[str, Any] = copy.deepcopy(DEFAULTS)
        self.load()

    def load(self) -> None:
        loaded: Any = None
        if self.path.exists():
            try:
                loaded = yaml.safe_load(self.path.read_text(encoding="utf-8"))
            except (OSError, yaml.YAMLError) as e:
                log.error("No se pudo leer %s: %s. Se usan los valores por defecto.", self.path, e)
        with self._lock:
            self.data = _merge(DEFAULTS, loaded, "")

    def save(self) -> None:
        with self._lock:
            text = yaml.safe_dump(self.data, allow_unicode=True, sort_keys=False)
        atomic_write_text(self.path, text)

    def get(self, dotted: str, default: Any = None) -> Any:
        node: Any = self.data
        for part in dotted.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    def set(self, dotted: str, value: Any) -> None:
        parts = dotted.split(".")
        with self._lock:
            node = self.data
            for part in parts[:-1]:
                node = node.setdefault(part, {})
            node[parts[-1]] = value
