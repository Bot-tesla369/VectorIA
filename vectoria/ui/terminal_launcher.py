"""Lanza sesiones CLI nativas e interactivas en ventanas de kitty.

Decisión de Daniel (P-019, 2026-11-28): sesión interactiva en kitty con las
herramientas nativas del CLI, al margen de AgentRuntime. No pasa por
``CliProvider`` ni por sus restricciones (D-028 sigue aplicando solo a la
integración de chat); aquí el usuario opera el CLI directamente, como si
abriera su propia terminal.
"""
from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass, field

from ..providers.cli import resolve_command
from ..providers.cli import native_flags as _native_flags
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


def native_flags(profile: str, model: str = "", effort: str = "") -> list[str]:
    return _native_flags(_CLI_PROFILE.get(profile, profile), model, effort)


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
    """Abre y controla ventanas de kitty, una por sesión, varias por modelo."""

    handles: list[TerminalHandle] = field(default_factory=list)
    _counters: dict[str, int] = field(default_factory=dict)

    @staticmethod
    def kitty_available() -> bool:
        return shutil.which("kitty") is not None

    @staticmethod
    def command_available(command: str) -> bool:
        return resolve_command(command) is not None

    def open(self, profile: str, command: str, label: str, cwd: str | None = None,
             model: str = "", effort: str = "") -> TerminalHandle:
        exe = resolve_command(command)
        if not exe:
            raise RuntimeError(f"No se encontró el ejecutable de {label} en el PATH.")
        if not self.kitty_available():
            raise RuntimeError("kitty no está instalado.")
        index = self._counters.get(profile, 0) + 1
        self._counters[profile] = index
        title = f"VectorIA · {label} #{index}"
        directory = cwd if cwd and os.path.isdir(cwd) else os.path.expanduser("~")
        # Minimizada por defecto: no debe robarle espacio de pantalla a Daniel al abrirse.
        process = subprocess.Popen(["kitty", "--start-as=minimized", "--title", title, "--", exe,
                                    *native_flags(profile, model, effort)],
                                   cwd=directory, start_new_session=True)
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
