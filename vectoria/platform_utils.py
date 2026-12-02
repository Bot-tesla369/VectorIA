"""Utilidades multiplataforma (Linux, macOS y Windows 11) sin dependencias de Qt."""
from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
from pathlib import Path
from typing import Any, Iterable

_POSIX_BASE_ENV = (
    "PATH",
    "HOME",
    "USER",
    "LANG",
    "LC_ALL",
    "TMPDIR",
    "XDG_RUNTIME_DIR",
    "XDG_CONFIG_HOME",
    "XDG_DATA_HOME",
    "XDG_CACHE_HOME",
    "DBUS_SESSION_BUS_ADDRESS",
)

_WINDOWS_BASE_ENV = (
    "SYSTEMROOT",
    "WINDIR",
    "COMSPEC",
    "USERPROFILE",
    "APPDATA",
    "LOCALAPPDATA",
    "TEMP",
    "TMP",
    "PATHEXT",
    "HOMEDRIVE",
    "HOMEPATH",
    "PROGRAMDATA",
    "PROGRAMFILES",
    "PROGRAMFILES(X86)",
)


def is_windows() -> bool:
    """True en Windows (win32)."""
    return sys.platform == "win32"


def is_macos() -> bool:
    """True en macOS (darwin)."""
    return sys.platform == "darwin"


def is_linux() -> bool:
    """True en sistemas Linux."""
    return sys.platform.startswith("linux")


def popen_group_kwargs(*, new_console: bool = False) -> dict[str, Any]:
    """Argumentos para aislar un subproceso en su propio grupo según el SO."""
    if is_windows() or os.name == "nt":
        flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
        if new_console:
            flags |= getattr(subprocess, "CREATE_NEW_CONSOLE", 0x00000010)
        return {"creationflags": flags}
    return {"start_new_session": True}


def terminate_process_tree(proc: subprocess.Popen[Any], graceful: bool = False) -> None:
    """Termina el subproceso y sus descendientes en POSIX y Windows."""
    if proc is None:
        return
    if is_windows() or os.name == "nt":
        if graceful:
            try:
                proc.terminate()
            except OSError:
                pass
            return
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10,
                creationflags=creationflags,
            )
        except (OSError, subprocess.SubprocessError):
            try:
                proc.kill()
            except OSError:
                pass
        return

    sig = signal.SIGTERM if graceful else signal.SIGKILL
    try:
        os.killpg(proc.pid, sig)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            proc.terminate() if graceful else proc.kill()
        except OSError:
            pass


def base_env(*extra_keys: str) -> dict[str, str]:
    """Entorno mínimo con lista positiva estricta (nunca filtra claves API ni secretos)."""
    keys: list[str] = list(_POSIX_BASE_ENV)
    if is_windows() or os.name == "nt":
        keys.extend(_WINDOWS_BASE_ENV)
    for key in extra_keys:
        if key and key not in keys:
            keys.append(key)
    return {k: os.environ[k] for k in keys if k in os.environ}


def _is_executable_file(path: str) -> bool:
    if not os.path.isfile(path):
        return False
    if is_windows() or os.name == "nt":
        return True
    return os.access(path, os.X_OK)


def find_executable(name: str, extra_candidates: Iterable[str] = ()) -> str | None:
    """Busca un ejecutable en PATH y en rutas habituales por plataforma."""
    found = shutil.which(name)
    if found:
        return found
    candidates = list(extra_candidates)
    if is_macos():
        candidates.extend(
            (
                f"/opt/homebrew/bin/{name}",
                f"/usr/local/bin/{name}",
                f"~/.local/bin/{name}",
            )
        )
    for raw in candidates:
        expanded = os.path.expanduser(os.path.expandvars(raw))
        if _is_executable_file(expanded):
            return expanded
    return None


def selinux_enforcing() -> bool:
    """True solo en Linux cuando SELinux está presente/enforcing."""
    if not is_linux():
        return False
    enforce = Path("/sys/fs/selinux/enforce")
    try:
        if enforce.exists():
            return enforce.read_text(encoding="utf-8", errors="ignore").strip() == "1"
    except OSError:
        return False
    return Path("/sys/fs/selinux").exists()


def keyring_hint() -> str:
    """Nombre legible del llavero nativo según el sistema operativo."""
    if is_windows():
        return "el Administrador de credenciales de Windows"
    if is_macos():
        return "Acceso a Llaveros de macOS (Keychain)"
    return "el llavero del sistema (KWallet o GNOME Keyring / Secret Service)"
