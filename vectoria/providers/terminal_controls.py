"""Comandos de configuración dirigidos al TUI, sin esperar una respuesta de modelo."""
from __future__ import annotations

import re
import threading
from .terminal_bridge import TerminalBridge, BridgeSession, _kitty_remote


def send_control(bridge: TerminalBridge, session: BridgeSession, command: str) -> None:
    if not re.fullmatch(r'/[a-zA-Z][a-zA-Z0-9_-]*(?: [^\r\n\x1b]*)?', command):
        raise ValueError('Escribe un único comando / de la terminal, sin saltos de línea.')
    if not session.lock.acquire(blocking=False):
        raise RuntimeError('Este agente está respondiendo. Espera antes de configurar su terminal.')
    try:
        _kitty_remote(session.socket_path, 'focus-window')
        if not session.ready:
            bridge._wait_ready(session, threading.Event())
        screen = _kitty_remote(session.socket_path, 'get-text')
        if screen is None:
            raise RuntimeError('No se pudo conectar con la terminal del agente.')
        # No enviar Enter a un diálogo de inicio de sesión o confianza en una carpeta.
        startup = screen[-5000:].casefold()
        if any(term in startup for term in ('do you trust', 'trust this', 'workspace trust',
                                            'sign in', 'log in', 'login method',
                                            'confías en', 'confiar en esta', 'iniciar sesión')):
            raise RuntimeError('Completa manualmente el inicio de sesión o la confianza en kitty; '
                               'después vuelve a enviar el comando.')
        bridge.send(session, command)
        if command.split()[0].lower() in ('/clear', '/new', '/reset', '/resume', '/compact'):
            session.context.clear()      # el siguiente mensaje vuelve a presentar el contexto
        _kitty_remote(session.socket_path, 'focus-window')
    finally:
        session.lock.release()
