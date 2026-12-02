"""Ejecución de comandos SOLO dentro de un contenedor Podman rootless sin red.

Si Podman o la imagen no están disponibles, los comandos quedan deshabilitados:
nunca se ejecutan en el host como alternativa.

La salida (stdout y stderr juntos) se lee en trozos y solo se retiene el principio y el
final hasta la cuota; el resto se descarta mientras se sigue drenando. Al agotarse el tiempo
o cancelar, se elimina el contenedor por su nombre además de terminar el cliente.
"""
from __future__ import annotations

import logging
import os
import selectors
import shutil
import signal
import subprocess
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from ..config import Settings
from ..platform_utils import (
    base_env,
    find_executable,
    is_linux,
    popen_group_kwargs,
    selinux_enforcing,
    terminate_process_tree,
)

log = logging.getLogger("vectoria.sandbox")

CONTAINERFILE_DIR = Path(__file__).resolve().parents[2] / "sandbox"
CHUNK = 64 * 1024
BUILD_OUTPUT_BYTES = 16 * 1024
EXIT_GRACE_S = 2.0       # tiempo para vaciar la tubería cuando el cliente ya terminó
KILL_MARGIN_S = 10       # ``podman run --timeout``: red de seguridad si la app se cierra mal


@dataclass
class CommandResult:
    exit_code: int
    output: str
    timed_out: bool = False
    cancelled: bool = False

    def summary(self) -> str:
        if self.cancelled:
            head = "⏹ detenido"
        elif self.timed_out:
            head = "⏱ tiempo agotado"
        else:
            head = f"código de salida {self.exit_code}"
        return f"[{head}]\n{self.output}"


class BoundedOutput:
    """Retiene como mucho ``limit`` bytes: la primera mitad y la última."""

    def __init__(self, limit: int):
        self.limit = max(1024, limit)
        self.tail_max = self.limit // 2
        self.head_max = self.limit - self.tail_max
        self.head = bytearray()
        self.tail = bytearray()
        self.total = 0

    def add(self, chunk: bytes) -> None:
        self.total += len(chunk)
        room = self.head_max - len(self.head)
        if room > 0:
            self.head += chunk[:room]
            chunk = chunk[room:]
        if chunk:
            self.tail += chunk[-self.tail_max:]
            del self.tail[:-self.tail_max]

    def text(self) -> str:
        omitted = self.total - len(self.head) - len(self.tail)
        if omitted <= 0:
            return bytes(self.head + self.tail).decode("utf-8", "replace")
        return (self.head.decode("utf-8", "replace")
                + f"\n… (salida truncada a {self.limit // 1024} KB: se omiten {omitted} bytes)"
                  " …\n" + self.tail.decode("utf-8", "replace"))


def _host_env() -> dict[str, str]:
    """Entorno mínimo para el proceso podman. El contenedor no recibe ninguna variable."""
    return base_env("CONTAINER_HOST", "CONTAINER_SSHKEY")


class Sandbox:
    def __init__(self, settings: Settings, podman: str | None = None):
        self.settings = settings
        if podman is not None:
            self.podman = podman
        else:
            self.podman = find_executable(
                "podman",
                (
                    r"%PROGRAMFILES%\RedHat\Podman\podman.exe",
                    "/opt/homebrew/bin/podman",
                    "/usr/local/bin/podman",
                ),
            ) or ""

    @property
    def image(self) -> str:
        return str(self.settings.get("sandbox.image", "vectoria-sandbox:latest"))

    def status(self) -> tuple[bool, str]:
        if not self.podman:
            return False, "Podman no está instalado: la ejecución de comandos está desactivada."
        try:
            r = subprocess.run([self.podman, "image", "exists", self.image], env=_host_env(),
                               capture_output=True, text=True, encoding="utf-8", errors="replace",
                               timeout=20)
        except (OSError, subprocess.TimeoutExpired) as e:
            return False, f"Podman no responde ({type(e).__name__})."
        if r.returncode != 0:
            err = (r.stderr or r.stdout or "").lower()
            if not is_linux() and any(
                w in err for w in ("machine", "socket", "connect", "pipe", "dial", "daemon")
            ):
                return False, (
                    "La máquina de Podman no está iniciada. Ejecuta «podman machine start» "
                    "y vuelve a comprobar."
                )
            return False, (f"Falta la imagen {self.image}. Constrúyela en Ajustes "
                           "(necesita red una sola vez).")
        return True, f"Sandbox listo ({self.image})."

    def command_line(self, command: str, workdir: Path, network: bool = False,
                     name: str | None = None, timeout: float | None = None) -> list[str]:
        s = self.settings
        limit_s = int(timeout or float(s.get("sandbox.timeout_s", 120))) + KILL_MARGIN_S
        vol_suffix = ":Z" if (is_linux() and selinux_enforcing()) else ""
        cmd = [
            self.podman, "run", "--rm",
            "--name", name or self.container_name(), f"--timeout={limit_s}",
        ]
        if not network:
            cmd.append("--network=none")
        elif is_linux():
            net_mode = "slirp4netns" if (not shutil.which("pasta") and shutil.which("slirp4netns")) else "pasta"
            cmd.append(f"--network={net_mode}")
        if is_linux():
            cmd.append("--userns=keep-id")
        cmd.extend([
            "--cap-drop=ALL", "--security-opt", "no-new-privileges",
            "--pids-limit", str(int(s.get("sandbox.pids_limit", 256))),
            "--memory", str(s.get("sandbox.memory", "2g")),
            "--cpus", str(s.get("sandbox.cpus", 2)),
            "-v", f"{Path(workdir).resolve()}:/work{vol_suffix}", "-w", "/work",
            self.image, "sh", "-c", command,
        ])
        return cmd

    @staticmethod
    def container_name() -> str:
        return f"vectoria-{uuid.uuid4().hex[:16]}"

    def remove_container(self, name: str) -> bool:
        """Mata y elimina el contenedor. ``True`` si Podman lo confirma."""
        try:
            r = subprocess.run([self.podman, "rm", "--force", "--time", "0", "--ignore", name],
                               env=_host_env(), stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
        except (OSError, subprocess.TimeoutExpired) as e:
            log.error("No se pudo eliminar el contenedor %s: %s", name, type(e).__name__)
            return False
        if r.returncode != 0:
            log.error("No se pudo eliminar el contenedor %s (código %s)", name, r.returncode)
        return r.returncode == 0

    def run(self, command: str, workdir: Path, network: bool = False,
            timeout: float | None = None,
            cancel: threading.Event | None = None) -> CommandResult:
        ok, msg = self.status()
        if not ok:
            raise RuntimeError(msg)
        timeout = timeout or float(self.settings.get("sandbox.timeout_s", 120))
        limit = int(self.settings.get("sandbox.max_output_kb", 64)) * 1024
        name = self.container_name()
        cmd = self.command_line(command, workdir, network, name, timeout)
        log.info("sandbox %s: %s (red=%s)", name, command[:200], network)
        return _capture(cmd, limit, timeout, cancel, lambda: self.remove_container(name))

    def build_command(self) -> list[str]:
        return [self.podman, "build", "-t", self.image, "-f",
                str(CONTAINERFILE_DIR / "Containerfile"), str(CONTAINERFILE_DIR)]

    def build(self, timeout: float = 1800,
              cancel: threading.Event | None = None) -> CommandResult:
        """Construye la imagen (necesita red). Solo se llama tras la aprobación del usuario."""
        if not self.podman:
            raise RuntimeError("Podman no está instalado.")
        res = _capture(self.build_command(), BUILD_OUTPUT_BYTES, timeout, cancel)
        res.output = res.output[-8000:]
        return res


def _kill_group(proc: "subprocess.Popen[bytes]") -> None:
    """Termina el cliente y los procesos que haya dejado en su grupo."""
    terminate_process_tree(proc)


def _capture_posix(proc: "subprocess.Popen[bytes]", out: BoundedOutput,
                   timeout: float, cancel: threading.Event | None) -> tuple[bool, bool, bool, bool]:
    assert proc.stdout is not None
    fd = proc.stdout.fileno()
    deadline = time.monotonic() + timeout
    exited_at: float | None = None
    eof = timed_out = cancelled = finished = False
    sel = selectors.DefaultSelector()
    try:
        sel.register(fd, selectors.EVENT_READ)
        while True:
            running = proc.poll() is None
            if eof and not running:
                break
            now = time.monotonic()
            if cancel is not None and cancel.is_set() and running:
                cancelled = True
                break
            if running:
                if now >= deadline:
                    timed_out = True
                    break
            else:
                exited_at = exited_at or now
                if now - exited_at > EXIT_GRACE_S:
                    break                      # alguien retiene la tubería: no esperamos más
            if eof:
                time.sleep(0.05)
            elif sel.select(0.05):
                chunk = os.read(fd, CHUNK)
                if chunk:
                    out.add(chunk)
                else:
                    eof = True
                    sel.unregister(fd)
            elif not running:
                break                          # terminó y no queda nada pendiente
        finished = True
    finally:
        sel.close()
    return eof, timed_out, cancelled, finished


def _capture_threaded(proc: "subprocess.Popen[bytes]", out: BoundedOutput,
                      timeout: float, cancel: threading.Event | None) -> tuple[bool, bool, bool, bool]:
    """Lector por hilo demonio para Windows (donde ``selectors`` no soporta pipes)."""
    assert proc.stdout is not None
    stream = proc.stdout
    out_lock = threading.Lock()
    eof_event = threading.Event()

    def reader() -> None:
        try:
            while True:
                chunk = stream.read(CHUNK)
                if not chunk:
                    break
                with out_lock:
                    out.add(chunk)
        except OSError:
            pass
        finally:
            eof_event.set()

    thread = threading.Thread(target=reader, daemon=True, name="vectoria-capture")
    thread.start()
    deadline = time.monotonic() + timeout
    exited_at: float | None = None
    timed_out = cancelled = finished = False
    while True:
        running = proc.poll() is None
        if eof_event.is_set() and not running:
            break
        now = time.monotonic()
        if cancel is not None and cancel.is_set() and running:
            cancelled = True
            break
        if running:
            if now >= deadline:
                timed_out = True
                break
        else:
            exited_at = exited_at or now
            if now - exited_at > EXIT_GRACE_S:
                break
        eof_event.wait(0.05)
    finished = True
    if not timed_out and not cancelled:
        thread.join(timeout=0.5)
    return eof_event.is_set(), timed_out, cancelled, finished


def _capture(argv: list[str], limit: int, timeout: float,
             cancel: threading.Event | None = None,
             on_stop: Callable[[], bool] | None = None,
             env: dict[str, str] | None = None, cwd: str | None = None) -> CommandResult:
    """Ejecuta ``argv`` leyendo su salida de forma incremental y acotada.

    ``on_stop`` se llama si hay que interrumpirlo (tiempo, cancelación o error).
    """
    out = BoundedOutput(limit)
    try:
        proc = subprocess.Popen(argv, env=_host_env() if env is None else env, cwd=cwd,
                                stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                **popen_group_kwargs())
    except OSError as e:
        raise RuntimeError(f"No se pudo ejecutar el proceso: {e.strerror or e}") from e
    assert proc.stdout is not None
    eof = timed_out = cancelled = finished = False
    try:
        if os.name == "nt":
            eof, timed_out, cancelled, finished = _capture_threaded(proc, out, timeout, cancel)
        else:
            eof, timed_out, cancelled, finished = _capture_posix(proc, out, timeout, cancel)
    finally:
        interrupted = timed_out or cancelled or not finished
        stopped = True
        if interrupted and on_stop is not None:
            stopped = on_stop()                # primero el contenedor, con el cliente vivo
        if interrupted or not eof:
            _kill_group(proc)
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            log.error("El proceso %s no terminó", proc.pid)
        if interrupted and on_stop is not None:
            stopped = on_stop() and stopped    # por si se creó mientras lo deteníamos
        proc.stdout.close()
    text = out.text()
    if not stopped:
        text += "\n⚠ No se pudo confirmar que el contenedor se haya detenido."
    code = -1 if timed_out or cancelled else proc.returncode
    return CommandResult(code, text, timed_out, cancelled)
