"""Ver los cambios del código sin buscar la app: aviso y reinicio."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CHECK = ("import sys; sys.path.insert(0, sys.argv[1]); "
         "import vectoria.app, vectoria.ui.main_window")


def source_stamp(root: Path = ROOT) -> tuple[float, int]:
    """(fecha más reciente, número de archivos) del código de la app."""
    newest, count = 0.0, 0
    for f in [root / "main.py", *(root / "vectoria").rglob("*.py")]:
        try:
            newest = max(newest, f.stat().st_mtime)
            count += 1
        except OSError:
            pass
    return newest, count


def import_error(root: Path = ROOT) -> str | None:
    """``None`` si el código actual arranca; si está a medias, la causa."""
    try:
        r = subprocess.run([sys.executable, "-c", CHECK, str(root)], capture_output=True,
                           text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as e:
        return type(e).__name__
    if r.returncode == 0:
        return None
    return (r.stderr.strip().splitlines() or ["error desconocido"])[-1]
