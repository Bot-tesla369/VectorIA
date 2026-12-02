"""Modelos y niveles de esfuerzo que ofrece cada CLI, para elegirlos sin escribir.

Solo catálogos públicos: la caché de modelos de Claude Code y de Codex, y ``agy models``
(consulta la lista, sin inferencia). Nunca se abren credenciales.
"""
from __future__ import annotations

import glob
import json
import os
import re
import subprocess
from dataclasses import dataclass

from .. import paths
from ..config import atomic_write_text
from .cli import CLAUDE_MODELS, EFFORTS, MODEL_RE, cli_env, codex_catalog, resolve_command

# Antigravity incluye el esfuerzo en el nombre: ``gemini-4-neon-high``.
AGY_VARIANT = re.compile(r"^(.+)-(minimal|low|medium|high|xhigh|max)$")
AGY_PREFIXES = ("gemini-", "claude-", "gpt-")
ORDER = ("minimal", "low", "medium", "high", "xhigh", "max", "ultra")


@dataclass(frozen=True)
class CliModel:
    id: str
    label: str
    efforts: tuple[str, ...] = ()
    effort_required: bool = False       # sin esfuerzo no hay nombre de modelo válido


def _claude() -> list[CliModel]:
    home = os.path.expanduser(os.environ.get("CLAUDE_CONFIG_DIR") or "~/.claude")
    files = glob.glob(os.path.join(glob.escape(home), "cache", "model-catalog", "*-cc.json"))
    try:
        with open(max(files, key=os.path.getmtime), encoding="utf-8") as f:
            models = json.load(f)["catalog"]["config"]["models"]
        found = [CliModel(m["id"], str(m.get("name") or m["id"]), tuple(
                     o["id"] for o in (m.get("thinking") or {}).get("effort_options", [])
                     if o.get("id") in EFFORTS))
                 for m in models if MODEL_RE.match(str(m.get("id", "")))]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        found = []
    return found or [CliModel(m, m, EFFORTS) for m in CLAUDE_MODELS if m != "default"]


def _codex() -> list[CliModel]:
    return [CliModel(slug, name, efforts) for slug, name, efforts in codex_catalog()]


def _agy_cache():
    return paths.config_dir() / "agy_models.json"


def parse_agy(output: str) -> list[CliModel]:
    names: dict[str, str] = {}
    efforts: dict[str, list[str]] = {}
    for line in output.splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) != 2 or not parts[0].startswith(AGY_PREFIXES) or not MODEL_RE.match(parts[0]):
            continue
        slug, name = parts[0], parts[1].strip()
        variant = AGY_VARIANT.match(slug)
        if variant and name.endswith(")"):
            slug, name = variant[1], name.rsplit(" (", 1)[0]
            efforts.setdefault(slug, []).append(variant[2])
        names.setdefault(slug, name)
    return [CliModel(slug, name, tuple(sorted(efforts.get(slug, []), key=ORDER.index)),
                     slug in efforts) for slug, name in names.items()]


def _agy() -> list[CliModel]:
    try:
        rows = json.loads(_agy_cache().read_text(encoding="utf-8"))
        return [CliModel(r["id"], r["label"], tuple(r["efforts"]), bool(r["efforts"]))
                for r in rows]
    except (OSError, ValueError, KeyError, TypeError):
        return []


def refresh_gemini() -> bool:
    """Pide la lista a ``agy`` y la guarda; bloquea, así que va fuera del hilo gráfico."""
    exe = resolve_command("agy")
    if not exe:
        return False
    try:
        out = subprocess.run([exe, "models"], capture_output=True, text=True,
                             encoding="utf-8", errors="replace", timeout=60,
                             env=cli_env(), stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return False
    models = parse_agy(out.stdout) if out.returncode == 0 else []
    if not models:
        return False
    atomic_write_text(_agy_cache(), json.dumps(
        [{"id": m.id, "label": m.label, "efforts": list(m.efforts)} for m in models], indent=1))
    return True


def catalog(provider: str) -> list[CliModel]:
    """Predeterminado del CLI seguido de sus modelos."""
    found = {"claude-cli": _claude, "codex-cli": _codex, "gemini-cli": _agy}.get(provider)
    if found is None:
        return []
    return [CliModel("default", "Predeterminado del CLI", EFFORTS), *found()]


def agy_flags(model: str, effort: str) -> list[str]:
    if not model:
        return ["--effort", effort] if effort else []
    if not model.startswith(AGY_PREFIXES) or not MODEL_RE.match(model):
        return []                       # p. ej. un modelo de prueba heredado
    entry = next((m for m in _agy() if m.id == model), None)
    if entry and entry.efforts:
        if effort not in entry.efforts:
            effort = "medium" if "medium" in entry.efforts else entry.efforts[0]
        model = f"{model}-{effort}"
    elif entry is None and effort and not AGY_VARIANT.match(model):
        model = f"{model}-{effort}"     # aún sin lista guardada
    return ["--model", model]
