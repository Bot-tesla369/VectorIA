"""Enrutado de mensajes del usuario: ``@agente`` va directo a ese agente."""
from __future__ import annotations

import re
from dataclasses import dataclass

MENTION_RE = re.compile(r"^\s*@([a-z0-9][a-z0-9_\-]{1,31})\b[\s,:]*", re.IGNORECASE)


def chain_request(text: str) -> str | None:
    explicit = re.fullmatch(r"\s*/cadena\s+@claude\s+@chatgpt\s+(.+)", text, re.S | re.I)
    if explicit:
        return explicit.group(1).strip() or None
    if (re.match(r"\s*@claude\b", text, re.I) and
            re.search(r"@chatgpt\b", text, re.I) and
            re.search(r"\bplan\w*", text, re.I) and re.search(r"\bvalid\w*", text, re.I)):
        return text.strip()
    return None


@dataclass
class Route:
    agent_id: str | None      # None = destino por defecto (orquestador o agente activo)
    text: str
    unknown: str | None = None


def route(text: str, agent_ids: list[str]) -> Route:
    m = MENTION_RE.match(text)
    if not m:
        return Route(None, text.strip())
    name = m.group(1).lower()
    rest = text[m.end():].strip()
    if name not in agent_ids:
        return Route(None, text.strip(), unknown=name)
    return Route(name, rest)
