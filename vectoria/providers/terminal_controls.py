"""Comandos de configuración dirigidos al TUI, sin esperar una respuesta de modelo."""
from __future__ import annotations

import re
import threading
from .terminal_bridge import TerminalBridge, BridgeSession, _kitty_remote, _require_chat_screen


def send_control(bridge: TerminalBridge, session: BridgeSession, command: str) -> None:
    if not re.fullmatch(r'/[a-zA-Z][a-zA-Z0-9_-]*(?: [^\r\n\x1b]*)?', command):
        raise ValueError('Escribe un único comando / de la terminal, sin saltos de línea.')
    if not session.lock.acquire(blocking=False):
        raise RuntimeError('Este agente está respondiendo. Espera antes de configurar su terminal.')
    try:
        remote_options = bridge._remote_kw(session)
        _kitty_remote(session.socket_path, 'focus-window', **remote_options)
        if not session.ready:
            bridge._wait_ready(session, threading.Event())
        screen = _kitty_remote(session.socket_path, 'get-text', **remote_options)
        if screen is None:
            raise RuntimeError('No se pudo conectar con la terminal del agente.')
        # No enviar Enter a un diálogo de inicio de sesión o confianza en una carpeta.
        _require_chat_screen(screen)
        bridge.send(session, command)
        if command.split()[0].lower() in ('/clear', '/new', '/reset', '/resume', '/compact'):
            session.context.clear()      # el siguiente mensaje vuelve a presentar el contexto
        _kitty_remote(session.socket_path, 'focus-window', **remote_options)
    finally:
        session.lock.release()
