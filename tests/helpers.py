"""Utilidades comunes de los tests."""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def pid_alive(pid: int) -> bool:
    """True si el proceso ``pid`` sigue vivo (multiplataforma: Linux, macOS y Windows)."""
    if sys.platform == "win32":
        import ctypes
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        handle = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            if not ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return code.value == STILL_ACTIVE
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    proc_stat = Path(f"/proc/{pid}/stat")
    if proc_stat.exists():
        try:
            return proc_stat.read_text(encoding="utf-8", errors="ignore").rsplit(")", 1)[1].split()[0] != "Z"
        except (OSError, IndexError):
            return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def try_symlink(target: Path, link_path: Path) -> bool:
    """Crea un enlace simbólico si el sistema/permisos lo permiten; devuelve True si se creó."""
    try:
        os.symlink(target, link_path)
        return True
    except OSError:
        return False


class TempHomeTestCase(unittest.TestCase):
    """Redirige todas las rutas de VectorIA a una carpeta temporal."""

    def setUp(self) -> None:
        super().setUp()
        self.home = Path(tempfile.mkdtemp(prefix="vectoria-test-"))
        self._old_home = os.environ.get("VECTORIA_HOME")
        os.environ["VECTORIA_HOME"] = str(self.home)

    def tearDown(self) -> None:
        if self._old_home is None:
            os.environ.pop("VECTORIA_HOME", None)
        else:
            os.environ["VECTORIA_HOME"] = self._old_home
        shutil.rmtree(self.home, ignore_errors=True)
        super().tearDown()
