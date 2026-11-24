"""Ejecución de comandos SOLO dentro de un contenedor Podman rootless sin red.

Si Podman o la imagen no están disponibles, los comandos quedan deshabilitados:
nunca se ejecutan en el host como alternativa.
"""
from __future__ import annotations

import logging
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from ..config import Settings

log = logging.getLogger("vectoria.sandbox")

CONTAINERFILE_DIR = Path(__file__).resolve().parents[2] / "sandbox"


@dataclass
class CommandResult:
    exit_code: int
    output: str
    timed_out: bool = False

    def summary(self) -> str:
        head = "⏱ tiempo agotado" if self.timed_out else f"código de salida {self.exit_code}"
        return f"[{head}]\n{self.output}"


def _host_env() -> dict[str, str]:
    """Entorno mínimo para el proceso podman. El contenedor no recibe ninguna variable."""
    keep = ("PATH", "HOME", "USER", "LANG", "XDG_RUNTIME_DIR", "XDG_DATA_HOME",
            "XDG_CONFIG_HOME", "DBUS_SESSION_BUS_ADDRESS")
    return {k: os.environ[k] for k in keep if k in os.environ}


class Sandbox:
    def __init__(self, settings: Settings, podman: str | None = None):
        self.settings = settings
        self.podman = podman or shutil.which("podman") or ""

    @property
    def image(self) -> str:
        return str(self.settings.get("sandbox.image", "vectoria-sandbox:latest"))

    def status(self) -> tuple[bool, str]:
        if not self.podman:
            return False, "Podman no está instalado: la ejecución de comandos está desactivada."
        try:
            r = subprocess.run([self.podman, "image", "exists", self.image], env=_host_env(),
                               capture_output=True, timeout=20)
        except (OSError, subprocess.TimeoutExpired) as e:
            return False, f"Podman no responde ({type(e).__name__})."
        if r.returncode != 0:
            return False, (f"Falta la imagen {self.image}. Constrúyela en Ajustes "
                           "(necesita red una sola vez).")
        return True, f"Sandbox listo ({self.image})."

    def command_line(self, command: str, workdir: Path, network: bool = False) -> list[str]:
        s = self.settings
        return [
            self.podman, "run", "--rm",
            "--network=pasta" if network else "--network=none",
            "--userns=keep-id", "--cap-drop=ALL", "--security-opt", "no-new-privileges",
            "--pids-limit", str(int(s.get("sandbox.pids_limit", 256))),
            "--memory", str(s.get("sandbox.memory", "2g")),
            "--cpus", str(s.get("sandbox.cpus", 2)),
            "-v", f"{Path(workdir).resolve()}:/work:Z", "-w", "/work",
            self.image, "sh", "-c", command,
        ]

    def run(self, command: str, workdir: Path, network: bool = False,
            timeout: float | None = None) -> CommandResult:
        ok, msg = self.status()
        if not ok:
            raise RuntimeError(msg)
        timeout = timeout or float(self.settings.get("sandbox.timeout_s", 120))
        limit = int(self.settings.get("sandbox.max_output_kb", 64)) * 1024
        cmd = self.command_line(command, workdir, network)
        log.info("sandbox: %s (red=%s)", command[:200], network)
        try:
            r = subprocess.run(cmd, env=_host_env(), capture_output=True, timeout=timeout)
            out = (r.stdout + r.stderr).decode("utf-8", "replace")
            code, timed_out = r.returncode, False
        except subprocess.TimeoutExpired as e:
            out = ((e.stdout or b"") + (e.stderr or b"")).decode("utf-8", "replace")
            code, timed_out = -1, True
        if len(out) > limit:
            out = out[:limit] + f"\n… (salida truncada a {limit // 1024} KB)"
        return CommandResult(code, out, timed_out)

    def build_command(self) -> list[str]:
        return [self.podman, "build", "-t", self.image, "-f",
                str(CONTAINERFILE_DIR / "Containerfile"), str(CONTAINERFILE_DIR)]

    def build(self, timeout: float = 1800) -> CommandResult:
        """Construye la imagen (necesita red). Solo se llama tras la aprobación del usuario."""
        if not self.podman:
            raise RuntimeError("Podman no está instalado.")
        r = subprocess.run(self.build_command(), env=_host_env(), capture_output=True,
                           timeout=timeout)
        out = (r.stdout + r.stderr).decode("utf-8", "replace")
        return CommandResult(r.returncode, out[-8000:])
