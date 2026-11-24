"""Políticas: región del proveedor, lista blanca de comandos y ``project.yaml`` del proyecto."""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .. import paths

log = logging.getLogger("vectoria.policy")

# Metacaracteres de shell: un comando que los contenga nunca cuenta como «de la lista».
SHELL_META = re.compile(r"[;&|`$<>(){}\n\\]")


@dataclass
class ProjectConfig:
    sensitivity: str = "normal"
    allowed_commands: list[str] = field(default_factory=list)
    test_command: str = ""


def load_project_config(project_path: str | None) -> ProjectConfig:
    """Lee ``<proyecto>/.vectoria/project.yaml`` (valores inválidos se ignoran)."""
    cfg = ProjectConfig()
    if not project_path:
        return cfg
    f = paths.project_meta_dir(project_path) / "project.yaml"
    if not f.is_file():
        return cfg
    try:
        data = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as e:
        log.warning("project.yaml ilegible: %s", e)
        return cfg
    if not isinstance(data, dict):
        return cfg
    if data.get("sensitivity") in ("normal", "privado"):
        cfg.sensitivity = data["sensitivity"]
    cmds = data.get("allowed_commands") or []
    if isinstance(cmds, list):
        cfg.allowed_commands = [str(c).strip() for c in cmds if str(c).strip()]
    if isinstance(data.get("test_command"), str):
        cfg.test_command = data["test_command"].strip()
    return cfg


def command_kind(command: str) -> str:
    """«Tipo» de comando para la aprobación del primer uso (p. ej. ``pytest``)."""
    words = command.strip().split()
    return words[0] if words else ""


def command_allowed(command: str, allowed: list[str]) -> bool:
    """True si el comando empieza por una entrada de la lista y no usa metacaracteres."""
    cmd = " ".join(command.split())
    if not cmd or SHELL_META.search(command):
        return False
    for entry in allowed:
        e = " ".join(entry.split())
        if e and (cmd == e or cmd.startswith(e + " ")):
            return True
    return False


def ensure_project_yaml(project_path: str) -> Path:
    """Crea un ``project.yaml`` de ejemplo si no existe (no sobrescribe)."""
    f = paths.project_meta_dir(project_path) / "project.yaml"
    if not f.exists():
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(
            "# Configuración de VectorIA para este proyecto.\n"
            "sensitivity: normal          # normal | privado (privado: nunca a proveedores CN)\n"
            "allowed_commands: []         # p. ej. [python3 -m pytest, npm test]\n"
            "test_command: \"\"             # se ejecuta en el sandbox antes de cada revisión\n",
            encoding="utf-8")
    return f
