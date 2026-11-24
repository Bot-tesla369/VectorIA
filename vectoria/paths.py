"""Rutas de datos según XDG.

Si la variable de entorno ``VECTORIA_HOME`` está definida, todas las rutas
cuelgan de ella (``config/``, ``data/`` y ``state/``). Se usa en los tests para
no tocar nunca los datos reales del usuario.
"""
from __future__ import annotations

import os
from pathlib import Path

from . import APP_ID

ENV_HOME = "VECTORIA_HOME"


def _xdg(var: str, default: str) -> Path:
    """Devuelve la carpeta base XDG indicada, o su valor por defecto."""
    value = os.environ.get(var, "").strip()
    # La especificación XDG exige rutas absolutas; si no lo es, se ignora.
    if value and os.path.isabs(value):
        return Path(value)
    return Path.home() / default


def _override() -> Path | None:
    value = os.environ.get(ENV_HOME, "").strip()
    return Path(value).expanduser().resolve() if value else None


def config_dir() -> Path:
    """``~/.config/vectoria``: settings.yaml, providers.yaml, agentes, skills…"""
    home = _override()
    return home / "config" if home else _xdg("XDG_CONFIG_HOME", ".config") / APP_ID


def data_dir() -> Path:
    """``~/.local/share/vectoria``: base de datos."""
    home = _override()
    return home / "data" if home else _xdg("XDG_DATA_HOME", ".local/share") / APP_ID


def state_dir() -> Path:
    """``~/.local/state/vectoria``: logs y estado efímero."""
    home = _override()
    return home / "state" if home else _xdg("XDG_STATE_HOME", ".local/state") / APP_ID


def log_dir() -> Path:
    return state_dir() / "logs"


def db_path() -> Path:
    return data_dir() / "vectoria.db"


def settings_path() -> Path:
    return config_dir() / "settings.yaml"


def providers_path() -> Path:
    return config_dir() / "providers.yaml"


def mcp_path() -> Path:
    return config_dir() / "mcp.json"


def agents_dir() -> Path:
    return config_dir() / "agents"


def skills_dir() -> Path:
    return config_dir() / "skills"


def plugins_dir() -> Path:
    return config_dir() / "plugins"


def project_meta_dir(project_path: str | os.PathLike) -> Path:
    """Carpeta ``.vectoria/`` dentro de un proyecto del usuario."""
    return Path(project_path) / ".vectoria"


def ensure_dirs() -> None:
    """Crea las carpetas de la app con permisos 0700 (solo el usuario)."""
    for d in (config_dir(), data_dir(), log_dir(), agents_dir(), skills_dir(), plugins_dir()):
        d.mkdir(parents=True, exist_ok=True, mode=0o700)
    for d in (config_dir(), data_dir(), state_dir()):
        try:
            d.chmod(0o700)
        except OSError:
            pass
