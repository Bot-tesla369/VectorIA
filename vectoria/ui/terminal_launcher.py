"""Lanza sesiones CLI nativas e interactivas en la terminal disponible del sistema.

Decisión de Daniel (P-019, 2026-11-28): sesión interactiva en terminal nativa con las
herramientas propias del CLI, al margen de AgentRuntime. En Linux prioriza ``kitty``
(con fallbacks a ``konsole``, ``alacritty``, ``wezterm``, ``gnome-terminal``, etc.);
en macOS usa ``kitty`` o ``Terminal.app``; en Windows 11 usa Windows Terminal (``wt``)
o PowerShell/cmd en una nueva consola.
"""
from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
from dataclasses import dataclass, field

from ..platform_utils import find_executable, is_macos, is_windows, popen_group_kwargs
from ..providers.cli import native_flags as _native_flags
from ..providers.cli import resolve_command
from ..tools.sandbox import _kill_group

# (id, etiqueta, ejecutable resuelto por ``resolve_command``)
PROFILES: list[tuple[str, str, str]] = [
    ("claude", "Claude Code", "claude"),
    ("codex", "Codex", "codex"),
    ("antigravity", "Gemini · Antigravity", "agy"),
]
# Perfil de terminal → id de proveedor CLI en providers/registry.py, para encontrar el
# agente de Agentes del que tomar modelo y esfuerzo.
PROVIDER_BY_PROFILE = {"claude": "claude-cli", "codex": "codex-cli", "antigravity": "gemini-cli"}
# Aquí el perfil es el id de fila de Consola («antigravity»); ``native_flags`` de
# providers/cli.py habla en el vocabulario de ``CliProvider.profile`` («agy»).
_CLI_PROFILE = {"claude": "claude", "codex": "codex", "antigravity": "agy"}

_LINUX_FALLBACKS = (
    ("konsole", "konsole"),
    ("alacritty", "alacritty"),
    ("wezterm", "wezterm"),
    ("gnome-terminal", "gnome-terminal"),
    ("xfce4-terminal", "xfce4-terminal"),
    ("foot", "foot"),
    ("x-terminal-emulator", "x-terminal-emulator"),
)

_TERMINAL_LABELS = {
    "kitty": "kitty",
    "konsole": "Konsole",
    "alacritty": "Alacritty",
    "wezterm": "WezTerm",
    "gnome-terminal": "GNOME Terminal",
    "xfce4-terminal": "Xfce Terminal",
    "foot": "foot",
    "x-terminal-emulator": "terminal del sistema",
    "osascript": "Terminal.app",
    "wt": "Windows Terminal",
    "pwsh": "PowerShell",
    "powershell": "Windows PowerShell",
    "cmd": "Símbolo del sistema",
}


def native_flags(profile: str, model: str = "", effort: str = "") -> list[str]:
    return _native_flags(_CLI_PROFILE.get(profile, profile), model, effort)


def detect_terminal() -> tuple[str, str] | None:
    """Devuelve ``(tipo, ejecutable)`` de la terminal preferida disponible en este SO."""
    if is_windows() or sys.platform == "win32":
        for wt_name in ("wt", "wt.exe"):
            wt = shutil.which(wt_name)
            if wt:
                return ("wt", wt)
        for sh_name, kind in (("pwsh.exe", "pwsh"), ("pwsh", "pwsh"),
                              ("powershell.exe", "powershell"), ("powershell", "powershell"),
                              ("cmd.exe", "cmd"), ("cmd", "cmd")):
            found = shutil.which(sh_name)
            if found:
                return (kind, found)
        return None

    if is_macos() or sys.platform == "darwin":
        if shutil.which("kitty"):
            return ("kitty", "kitty")
        mac_kitty = find_executable(
            "kitty",
            (
                "/Applications/kitty.app/Contents/MacOS/kitty",
                "/opt/homebrew/bin/kitty",
                "/usr/local/bin/kitty",
            ),
        )
        if mac_kitty:
            return ("kitty", mac_kitty)
        osa = shutil.which("osascript")
        if osa:
            return ("osascript", osa)
        return None

    if shutil.which("kitty"):
        return ("kitty", "kitty")
    for kind, cmd in _LINUX_FALLBACKS:
        found = shutil.which(cmd)
        if found:
            return (kind, found)
    return None


def _build_terminal_argv(kind: str, term_exe: str, title: str, directory: str,
                         cmd_argv: list[str]) -> tuple[list[str], bool]:
    """Construye ``(argv, new_console)`` para lanzar ``cmd_argv`` en la terminal ``kind``."""
    if kind == "kitty":
        return ([term_exe, "--start-as=minimized", "--title", title, "--", *cmd_argv], False)
    if kind == "konsole":
        return ([term_exe, "--workdir", directory, "-p", f"tabtitle={title}", "-e", *cmd_argv], False)
    if kind == "alacritty":
        return ([term_exe, "--title", title, "--working-directory", directory, "-e", *cmd_argv], False)
    if kind == "wezterm":
        return ([term_exe, "start", "--cwd", directory, "--", *cmd_argv], False)
    if kind == "gnome-terminal":
        return ([term_exe, "--title", title, f"--working-directory={directory}", "--", *cmd_argv], False)
    if kind == "xfce4-terminal":
        cmd_str = " ".join(shlex.quote(a) for a in cmd_argv)
        return ([term_exe, "--title", title, "--working-directory", directory, "-x", "sh", "-lc", cmd_str], False)
    if kind == "foot":
        return ([term_exe, "--title", title, "--working-directory", directory, *cmd_argv], False)
    if kind == "x-terminal-emulator":
        return ([term_exe, "-e", *cmd_argv], False)
    if kind == "osascript":
        shell_cmd = f"cd {shlex.quote(directory)} && " + " ".join(shlex.quote(a) for a in cmd_argv)
        escaped = shell_cmd.replace("\\", "\\\\").replace('"', '\\"')
        script = f'tell application "Terminal"\nactivate\ndo script "{escaped}"\nend tell'
        return ([term_exe, "-e", script], False)
    if kind == "wt":
        return ([term_exe, "-w", "0", "new-tab", "--title", title, "-d", directory, *cmd_argv], False)
    if kind in ("pwsh", "powershell"):
        ps_args = ", ".join("'" + a.replace("'", "''") + "'" for a in cmd_argv[1:])
        ps_exe = "'" + cmd_argv[0].replace("'", "''") + "'"
        ps_cmd = f"& {ps_exe}" + (f" {ps_args}" if ps_args else "")
        return ([term_exe, "-NoExit", "-Command", ps_cmd], True)
    # cmd.exe fallback
    quoted = subprocess.list2cmdline(cmd_argv)
    return ([term_exe, "/K", quoted], True)


@dataclass
class TerminalHandle:
    profile: str
    title: str
    process: subprocess.Popen

    def is_running(self) -> bool:
        return self.process.poll() is None

    def close(self) -> None:
        _kill_group(self.process)


@dataclass
class KittyTerminalManager:
    """Abre y controla ventanas de terminal nativa, una por sesión."""

    handles: list[TerminalHandle] = field(default_factory=list)
    _counters: dict[str, int] = field(default_factory=dict)

    @staticmethod
    def kitty_available() -> bool:
        return shutil.which("kitty") is not None

    @staticmethod
    def terminal_available() -> bool:
        return detect_terminal() is not None

    @staticmethod
    def terminal_name() -> str:
        found = detect_terminal()
        if not found:
            return ""
        return _TERMINAL_LABELS.get(found[0], found[0])

    @staticmethod
    def command_available(command: str) -> bool:
        return resolve_command(command) is not None

    def open(self, profile: str, command: str, label: str, cwd: str | None = None,
             model: str = "", effort: str = "") -> TerminalHandle:
        exe = resolve_command(command)
        if not exe:
            raise RuntimeError(f"No se encontró el ejecutable de {label} en el PATH.")
        term = detect_terminal()
        if not term:
            raise RuntimeError("No hay una terminal compatible instalada.")
        kind, term_exe = term
        index = self._counters.get(profile, 0) + 1
        self._counters[profile] = index
        title = f"VectorIA · {label} #{index}"
        directory = cwd if cwd and os.path.isdir(cwd) else os.path.expanduser("~")
        cmd_argv = [exe, *native_flags(profile, model, effort)]
        argv, new_console = _build_terminal_argv(kind, term_exe, title, directory, cmd_argv)
        process = subprocess.Popen(argv, cwd=directory, **popen_group_kwargs(new_console=new_console))
        handle = TerminalHandle(profile, title, process)
        self.handles.append(handle)
        return handle

    def running(self, profile: str | None = None) -> list[TerminalHandle]:
        self.handles = [h for h in self.handles if h.is_running()]
        return [h for h in self.handles if profile is None or h.profile == profile]

    def close_all(self) -> None:
        for handle in self.handles:
            handle.close()
        self.handles = []


TerminalManager = KittyTerminalManager
