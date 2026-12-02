"""Rutas de datos nativas por sistema operativo (XDG en Linux, Application Support en macOS, AppData en Windows).

Si la variable de entorno ``VECTORIA_HOME`` está definida, todas las rutas
cuelgan de ella (``config/``, ``data/`` y ``state/``). Se usa en los tests para
no tocar nunca los datos reales del usuario.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from . import APP_ID, APP_NAME

ENV_HOME = "VECTORIA_HOME"


def _xdg(var: str, default: str) -> Path:
    """Devuelve la carpeta base XDG indicada, o su valor por defecto."""
    value = os.environ.get(var, "").strip()
    # La especificación XDG exige rutas absolutas; si no lo es, se ignora.
    if value and os.path.isabs(value):
        return Path(value)
    return Path.home() / default


def _win_base(var: str, *fallback_parts: str) -> Path:
    value = os.environ.get(var, "").strip()
    if value:
        return Path(value)
    return Path.home().joinpath(*fallback_parts)


def _override() -> Path | None:
    value = os.environ.get(ENV_HOME, "").strip()
    return Path(value).expanduser().resolve() if value else None


def config_dir() -> Path:
    """Carpeta de configuración (settings.yaml, providers.yaml, agentes, skills…)."""
    home = _override()
    if home:
        return home / "config"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / APP_NAME / "config"
    if sys.platform == "win32":
        return _win_base("APPDATA", "AppData", "Roaming") / APP_NAME
    return _xdg("XDG_CONFIG_HOME", ".config") / APP_ID


def data_dir() -> Path:
    """Carpeta de datos persistentes (base de datos SQLite)."""
    home = _override()
    if home:
        return home / "data"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / APP_NAME / "data"
    if sys.platform == "win32":
        return _win_base("LOCALAPPDATA", "AppData", "Local") / APP_NAME / "data"
    return _xdg("XDG_DATA_HOME", ".local/share") / APP_ID


def state_dir() -> Path:
    """Carpeta de estado efímero y registros."""
    home = _override()
    if home:
        return home / "state"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / APP_NAME / "state"
    if sys.platform == "win32":
        return _win_base("LOCALAPPDATA", "AppData", "Local") / APP_NAME / "state"
    return _xdg("XDG_STATE_HOME", ".local/state") / APP_ID


def log_dir() -> Path:
    home = _override()
    if home:
        return home / "state" / "logs"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Logs" / APP_NAME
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
    """Crea las carpetas de la app con permisos 0700 (en POSIX)."""
    for d in (config_dir(), data_dir(), state_dir(), log_dir(), agents_dir(), skills_dir(), plugins_dir()):
        d.mkdir(parents=True, exist_ok=True, mode=0o700)
    if os.name != "nt":
        for d in (config_dir(), data_dir(), state_dir(), log_dir()):
            try:
                d.chmod(0o700)
            except OSError:
                pass
