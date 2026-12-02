"""Puente entre el chat 1:1 y una sesión kitty real, por ``kitty @`` (control remoto).

Decisión explícita de Daniel (2026-11-29, ver K2 en ``llm-wiki/PLAN-AGENTES.md``): para
agentes de Tipo Terminal (``claude-cli``, ``codex-cli``, ``gemini-cli``) en el chat 1:1
directo, el mensaje se teclea en una sesión real —como si Daniel lo escribiera él mismo—,
con las herramientas nativas del CLI intactas. **Sin el sandbox ni las aprobaciones de
VectorIA**: lo que el agente haga ahí es real en el equipo (D-028 sigue aplicando solo al
protocolo sin cabecera de ``CliProvider``, que el orquestador y la cadena siguen usando,
porque necesitan sus llamadas a herramienta estructuradas). Una sesión por agente,
reutilizada entre envíos: el propio CLI conserva su memoria de conversación.

Los mensajes dirigidos entre agentes llegan a través de la mensajería de VectorIA. Las
instrucciones del ``AGENT.md``, la memoria y el catálogo de skills se anteponen una sola vez
por conversación y cuando cambian. El modelo y el esfuerzo se fijan al abrir la sesión
(``native_flags``); si cambian en Agentes, se abre otra.

A VectorIA vuelven la respuesta final y los contadores disponibles del turno, leídos
del registro de sesión del CLI (``terminal_replies.py``).

"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from ..platform_utils import find_executable, is_macos, is_windows, popen_group_kwargs
from ..tools.sandbox import _kill_group
from .cli import PROFILE_BY_PID, native_flags, resolve_command
from .terminal_replies import Reply, ReplyReader

POLL_INTERVAL = 0.4
READY_IDLE = 1.5         # pantalla quieta durante esto: el CLI recién abierto ya admite texto
READY_TIMEOUT = 20.0     # máximo para esa primera espera
MATCH_TIMEOUT = 90.0     # sin rastro del mensaje en el registro: algo bloquea la terminal
MAX_WAIT = 1800.0        # tareas largas o permisos pendientes en la terminal
SUBMIT_DELAY = 0.3       # separa el Enter del texto pegado para que no se tome como salto


def _find_kitty() -> str | None:
    if is_windows():
        return None
    if shutil.which("kitty"):
        return "kitty"
    if is_macos():
        return find_executable(
            "kitty",
            (
                "/Applications/kitty.app/Contents/MacOS/kitty",
                "/opt/homebrew/bin/kitty",
                "/usr/local/bin/kitty",
            ),
        )
    return None


def _runtime_dir() -> Path:
    base = Path(os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir()) / "vectoria" / "bridge"
    # macOS limita las rutas de sockets AF_UNIX a 104 bytes.
    if len(str(base / "v-12345678.sock")) > 95:
        uid = os.getuid() if hasattr(os, "getuid") else "user"
        base = Path(tempfile.gettempdir()) / f"v-{uid}"
    base.mkdir(parents=True, exist_ok=True, mode=0o700)
    return base


def _kitty_remote(socket_path: str, *args: str, data: str | None = None,
                  timeout: float = 5.0, kitty_exe: str = "kitty") -> str | None:
    try:
        out = subprocess.run([kitty_exe, "@", "--to", f"unix:{socket_path}", *args], input=data,
                             capture_output=True, text=True, encoding="utf-8", errors="replace",
                             timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return out.stdout if out.returncode == 0 else None


def _require_chat_screen(screen: str) -> None:
    """Detecta diálogos de arranque que capturan el Enter destinado al chat."""
    text = " ".join(screen.casefold().split())
    if any(prompt in text for prompt in (
        "trust this folder", "do you trust", "trust this workspace",
        "workspace trust", "trust and continue", "trust folder", "confías en",
        "confiar en esta",
    )):
        raise RuntimeError(
            "El CLI pide confirmar la confianza en la carpeta. Abre la terminal kitty "
            "de este agente, confirma allí si confías en el proyecto y vuelve a enviar."
        )
    if any(prompt in text for prompt in (
        "not signed in", "select login method", "choose a login method",
        "sign in with chatgpt", "sign in with google", "log in", "iniciar sesión",
    )):
        raise RuntimeError(
            "El CLI requiere iniciar sesión. Abre la terminal kitty de este agente, "
            "completa el inicio de sesión y vuelve a enviar."
        )


@dataclass
class BridgeSession:
    agent_id: str
    profile: str
    socket_path: str
    process: "subprocess.Popen[bytes]"
    directory: str = ""
    config: tuple[str, str] = ("", "")      # (modelo, esfuerzo) con que se abrió
    ready: bool = False
    context: dict[str, str] = field(default_factory=dict)   # ya enviado a esta conversación
    log: str = ""                           # registro de la conversación actual del CLI
    lock: threading.Lock = field(default_factory=threading.Lock)
    kitty_exe: str = "kitty"

    def is_running(self) -> bool:
        return self.process.poll() is None


class TerminalBridge:
    """Una sesión kitty persistente por agente y carpeta, controlada por ``kitty @``."""

    def __init__(self, poll_interval: float = POLL_INTERVAL, ready_idle: float = READY_IDLE,
                 max_wait: float = MAX_WAIT, ready_timeout: float = READY_TIMEOUT,
                 match_timeout: float = MATCH_TIMEOUT):
        self.sessions: dict[tuple[str, str], BridgeSession] = {}
        self.poll_interval = poll_interval
        self.ready_idle = ready_idle
        self.max_wait = max_wait
        self.ready_timeout = ready_timeout
        self.match_timeout = match_timeout
        self._lock = threading.Lock()

    @staticmethod
    def available() -> bool:
        return _find_kitty() is not None

    def is_open(self, agent_id: str) -> bool:
        return any(s.is_running() for (aid, _), s in list(self.sessions.items()) if aid == agent_id)

    def ensure_open(self, agent_id: str, provider_id: str, label: str, cwd: str | None = None,
                    model: str = "", effort: str = "") -> BridgeSession:
        if is_windows():
            raise RuntimeError(
                "El puente interactivo de terminal (kitty) solo está disponible en Linux y macOS. "
                "En Windows 11 usa agentes API, Consola (Windows Terminal) o el Orquestador."
            )
        directory = cwd if cwd and os.path.isdir(cwd) else os.path.expanduser("~")
        with self._lock:
            session = self.sessions.get((agent_id, directory))
            if session and session.is_running():
                # Otro modelo o esfuerzo en Agentes: terminal nueva, salvo que esté ocupada.
                if session.config == (model, effort) or session.lock.locked():
                    return session
                _kill_group(session.process)
            profile = PROFILE_BY_PID.get(provider_id, "")
            exe = resolve_command(profile)
            if not exe:
                raise RuntimeError(f"No se encontró el ejecutable de {label} en el PATH.")
            kitty_exe = _find_kitty()
            if not kitty_exe:
                raise RuntimeError("kitty no está instalado.")
            sock = _runtime_dir() / f"v-{uuid.uuid4().hex[:8]}.sock"
            # Minimizada por defecto: no debe robarle espacio de pantalla a Daniel.
            args = [kitty_exe, "--start-as=minimized", "--class=vectoria-cli",
                    "-o", "allow_remote_control=yes",
                    "--listen-on", f"unix:{sock}", "--title", f"VectorIA · {label} (chat)",
                    "--", exe, *native_flags(profile, model, effort)]
            process = subprocess.Popen(args, cwd=directory, **popen_group_kwargs())
            session = BridgeSession(agent_id, profile, str(sock), process, directory,
                                    (model, effort), kitty_exe=kitty_exe)
            self.sessions[(agent_id, directory)] = session
            return session

    def _remote_kw(self, session: BridgeSession) -> dict[str, str]:
        exe = getattr(session, "kitty_exe", "kitty")
        return {"kitty_exe": exe} if isinstance(exe, str) and exe and exe != "kitty" else {}

    def _wait_ready(self, session: BridgeSession, cancel: threading.Event) -> None:
        deadline = time.monotonic() + self.ready_timeout
        screen, since = "", time.monotonic()
        rkw = self._remote_kw(session)
        while time.monotonic() < deadline and not cancel.is_set():
            if not session.is_running():
                raise RuntimeError("La terminal se cerró antes de estar lista.")
            current = _kitty_remote(session.socket_path, "get-text", **rkw) or ""
            _require_chat_screen(current)
            if current != screen:
                screen, since = current, time.monotonic()
            elif screen.strip() and time.monotonic() - since >= self.ready_idle:
                session.ready = True
                return
            time.sleep(self.poll_interval)
        if not cancel.is_set():
            raise RuntimeError("La terminal kitty no quedó lista. Revisa el inicio de sesión "
                               "o cualquier diálogo abierto y vuelve a enviar.")

    def send(self, session: BridgeSession, text: str) -> None:
        # Pegado entre corchetes a mano: «--bracketed-paste» de kitty añade además un pegado
        # vacío. ``--stdin`` envía el mensaje literal, sin interpretar «\\n» y similares.
        rkw = self._remote_kw(session)
        paste = _kitty_remote(session.socket_path, "send-text", "--stdin",
                              data=f"\x1b[200~{text.replace(chr(27), '')}\x1b[201~", **rkw)
        if paste is not None:
            time.sleep(SUBMIT_DELAY)
        if paste is None or _kitty_remote(session.socket_path, "send-text", "\\r", **rkw) is None:
            raise RuntimeError("No se pudo escribir en la terminal kitty.")

    def ask(self, session: BridgeSession, text: str, cancel: threading.Event,
            context: dict[str, str] | None = None,
            heading: str = "Petición de Daniel:") -> tuple[Reply, bool]:
        """Envía ``text`` y espera la respuesta final y sus contadores, si existen.

        De ``context`` solo se antepone lo que esta conversación aún no recibió.
        """
        text = text.strip().replace("\x1b", "")
        while not session.lock.acquire(timeout=self.poll_interval):    # un turno cada vez
            if cancel.is_set():
                return Reply(), True
        try:
            if not session.ready:
                self._wait_ready(session, cancel)
            if cancel.is_set():
                return Reply(), True
            new = {k: v for k, v in (context or {}).items() if session.context.get(k) != v}
            if new:
                tail = f"{heading}\n{text}" if heading else text
                text = "\n\n".join([*new.values(), tail])
            reader = ReplyReader(session.profile, text)
            self.send(session, text)
            try:
                return self.wait_for_reply(session, reader, cancel)
            finally:
                if reader.matched:
                    if session.log and session.log != reader.path:
                        session.context.clear()     # /clear o /new escrito en la terminal
                    session.context.update(new)
                    session.log = reader.path
        finally:
            session.lock.release()

    def wait_for_reply(self, session: BridgeSession, reader: ReplyReader,
                       cancel: threading.Event) -> tuple[Reply, bool]:
        start = time.monotonic()
        while time.monotonic() - start < self.max_wait:
            if cancel.is_set():
                return Reply(), True
            time.sleep(self.poll_interval)
            reply = reader.poll()
            if reply:
                if reply.error:
                    raise RuntimeError(reply.error)
                return reply, False
            if not session.is_running():
                raise RuntimeError("La terminal se cerró antes de responder.")
            if not reader.matched and time.monotonic() - start >= self.match_timeout:
                raise RuntimeError("El CLI no registró el mensaje: revisa su terminal kitty "
                                   "(inicio de sesión, confianza en la carpeta u otro diálogo).")
        raise RuntimeError("Se agotó la espera; la respuesta sigue en la terminal kitty.")

    def close(self, agent_id: str) -> None:
        for key in [k for k in self.sessions if k[0] == agent_id]:
            _kill_group(self.sessions.pop(key).process)

    def close_all(self) -> None:
        for aid, _ in list(self.sessions):
            self.close(aid)
