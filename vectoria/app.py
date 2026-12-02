"""Arranque de la aplicación: logging, datos, tema e instancia única."""
from __future__ import annotations

import argparse
import ctypes
import hashlib
import logging
import os
import subprocess
import sys
from pathlib import Path

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QFont
from PyQt6.QtNetwork import QLocalServer, QLocalSocket
from PyQt6.QtWidgets import QApplication, QMessageBox, QStyleFactory

from . import APP_ID, APP_NAME, __version__, paths
from .config import Settings
from .events import EventBus
from .log import setup_logging
from .store import Store, StoreError

log = logging.getLogger("vectoria")

def socket_name() -> str:
    """Una instancia por carpeta de datos: las pruebas no tocan tu app abierta."""
    home = os.environ.get("VECTORIA_HOME")
    suffix = "-" + hashlib.sha256(home.encode()).hexdigest()[:10] if home else ""
    return "vectoria-single-instance" + suffix


def _already_running() -> bool:
    """True si otra instancia responde; en ese caso se le pide que se muestre."""
    sock = QLocalSocket()
    sock.connectToServer(socket_name())
    if sock.waitForConnected(300):
        sock.write(b"show")
        sock.flush()
        sock.waitForBytesWritten(300)
        sock.disconnectFromServer()
        return True
    return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog=APP_ID, description=f"{APP_NAME} {__version__}")
    parser.add_argument("--debug", action="store_true", help="logging detallado en consola")
    parser.add_argument("--check-secrets", action="store_true",
                        help="comprueba que ninguna clave del llavero aparece en archivos")
    parser.add_argument("--quit-after", type=int, default=0, metavar="MS",
                        help="cierra la app tras MS milisegundos (pruebas de arranque)")
    args = parser.parse_args(argv)
    if args.check_secrets:
        from .selfcheck import run_cli
        return run_cli()

    paths.ensure_dirs()
    setup_logging(logging.DEBUG if args.debug else logging.INFO,
                  logging.DEBUG if args.debug else logging.WARNING)
    log.info("Iniciando %s %s", APP_NAME, __version__)

    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("VectorIA.Desktop")
        except Exception:
            pass

    QApplication.setApplicationName(APP_ID)
    QApplication.setApplicationDisplayName(APP_NAME)
    QApplication.setApplicationVersion(__version__)
    if sys.platform.startswith("linux"):
        QApplication.setDesktopFileName(APP_ID)
    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv[:1])

    if _already_running():
        log.info("Ya hay una instancia abierta; se ha traído al frente.")
        return 0

    from .ui import theme as T
    from .ui.main_window import MainWindow

    if "Fusion" in QStyleFactory.keys():
        app.setStyle("Fusion")
    app.setPalette(T.palette())
    app.setFont(QFont(T.FONT_UI, 10))
    app.setStyleSheet(T.QSS)

    try:
        store = Store()
    except (StoreError, OSError) as e:
        log.exception("No se pudo abrir la base de datos")
        QMessageBox.critical(None, APP_NAME, f"No se pudo abrir la base de datos:\n{e}")
        return 1
    settings = Settings()
    bus = EventBus()
    bus.persist_to(store)
    store.audit("app", "app.start", None, "ok", {"version": __version__})

    from .chat import ChatService
    from .providers.registry import ProviderRegistry
    from .security.secrets import KeyringSecretStore

    secrets = KeyringSecretStore()
    ok, msg = secrets.available()
    if not ok:
        log.warning("Llavero no disponible: %s. No se guardarán claves.", msg)
    registry = ProviderRegistry(secrets)
    from .agents.definition import AgentRepository
    from .agents.skills import SkillRepository
    agents, skills = AgentRepository(), SkillRepository()
    created = agents.ensure_defaults() + skills.ensure_defaults()
    if created:
        log.info("Plantillas iniciales instaladas (%d)", created)
    chat = ChatService(store, registry, bus, settings, agents=agents, skills=skills,
                       max_workers=int(settings.get("orchestration.max_parallel_agents", 3)))

    from .orchestration.approvals import Approvals
    from .orchestration.orchestrator import Orchestrator
    from .orchestration.taskboard import TaskBoard
    from .tools.sandbox import Sandbox
    sandbox = Sandbox(settings)
    approvals = Approvals(store, bus)
    orchestrator = Orchestrator(chat, TaskBoard(store, bus), approvals, sandbox)
    from .mcp.manager import McpManager
    chat.mcp = McpManager(secrets, store, ask=lambda title, detail, cancel, agent:
                          approvals.request_and_wait("mcp", title, detail, cancel,
                                                     agent_id=agent))
    # Tareas que quedaron «en curso» si la app se cerró a mitad: vuelven a pendientes.
    store.execute("UPDATE tasks SET status='pending' WHERE status='in_progress'")

    win = MainWindow(store, settings, bus, registry, chat, orchestrator, sandbox)

    server = QLocalServer()
    QLocalServer.removeServer(socket_name())
    if server.listen(socket_name()):
        def _on_conn() -> None:
            conn = server.nextPendingConnection()
            if conn is not None:
                conn.readyRead.connect(lambda: (conn.readAll(), win._show_from_tray()))
        server.newConnection.connect(_on_conn)

    win.show()
    if args.quit_after:
        from PyQt6.QtCore import QTimer
        QTimer.singleShot(args.quit_after, win.close)
    code = app.exec()
    chat.cancel_all()
    orchestrator.shutdown()
    chat.pool.shutdown(wait=True, cancel_futures=True)
    chat.mcp.shutdown()
    store.audit("app", "app.stop", None, "ok")
    store.close()
    server.close()
    log.info("Cerrado con código %s", code)
    if win.restart_requested:
        main_py = str(Path(__file__).resolve().parents[1] / "main.py")
        log.info("Reiniciando para cargar los cambios")
        restart_argv = [sys.executable, main_py, *(["--debug"] if args.debug else [])]
        if sys.platform == "win32":
            flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(
                subprocess, "DETACHED_PROCESS", 0
            )
            subprocess.Popen(restart_argv, creationflags=flags)
            return code
        os.execv(sys.executable, restart_argv)
    return code
