"""Ayuda declarativa para los comandos de las terminales; no modifica sus ajustes."""
from __future__ import annotations

COMMANDS = {
    'claude-cli': {'/model': 'Modelo', '/effort': 'Razonamiento', '/config': 'Configuración',
                   '/status': 'Estado', '/help': 'Ayuda'},
    'codex-cli': {'/model': 'Modelo y razonamiento', '/permissions': 'Permisos',
                  '/status': 'Estado', '/help': 'Ayuda'},
    'gemini-cli': {'/model': 'Modelo', '/settings': 'Configuración',
                   '/usage': 'Uso', '/help': 'Ayuda'},
}


def commands_for(provider: str) -> dict[str, str]:
    return COMMANDS.get(provider, {})
