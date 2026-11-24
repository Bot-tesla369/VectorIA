"""Filtro de secretos.

Detecta y redacta claves de API, tokens y bloques de claves privadas antes de
que salgan hacia un proveedor o lleguen a un log.
"""
from __future__ import annotations

import re
import threading
from dataclasses import dataclass

# Valores literales de claves conocidas (cargadas del llavero en este proceso). Se
# redactan aunque no encajen con ningún patrón (p. ej. claves «id.secreto» de GLM).
_known: set[str] = set()
_known_lock = threading.Lock()
MIN_KNOWN_LEN = 8


def register_secret(value: str | None) -> None:
    """Recuerda un secreto para redactarlo literalmente en logs, errores y auditoría."""
    if value and len(value.strip()) >= MIN_KNOWN_LEN:
        with _known_lock:
            _known.add(value.strip())


def forget_secret(value: str | None) -> None:
    if value:
        with _known_lock:
            _known.discard(value.strip())


def _redact_known(text: str, kinds: list[str]) -> str:
    with _known_lock:
        known = sorted(_known, key=len, reverse=True)
    for secret in known:
        if secret in text:
            kinds.append("clave")
            text = text.replace(secret, "[REDACTADO:clave]")
    return text

# (nombre, patrón). El orden importa: los más específicos primero.
_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("clave_privada", re.compile(
        r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?-----END [A-Z0-9 ]*PRIVATE KEY-----", re.S)),
    ("clave_privada", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[^\n]*")),
    ("anthropic", re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{20,}")),
    ("openrouter", re.compile(r"\bsk-or-v1-[A-Za-z0-9]{20,}")),
    ("openai", re.compile(r"\bsk-(?:proj-|svcacct-|admin-)?[A-Za-z0-9_\-]{16,}")),
    ("aws", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("github", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b")),
    ("github", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{40,}\b")),
    ("google", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b")),
    ("slack", re.compile(r"\bxox[abposr]-[A-Za-z0-9\-]{10,}")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}")),
    ("bearer", re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-~+/]{16,}=*")),
    # Asignaciones del tipo PASSWORD=xxx, api_key: "xxx", secret_token = xxx
    ("asignacion", re.compile(
        r"(?im)\b([A-Z0-9_\-]*(?:PASSWORD|PASSWD|PWD|SECRET|TOKEN|API[_\-]?KEY|ACCESS[_\-]?KEY)"
        r"[A-Z0-9_\-]*)(\s*[:=]\s*)(['\"]?)([^\s'\"]{4,})\3")),
]


@dataclass(frozen=True)
class Finding:
    """Un secreto detectado (sin guardar su valor)."""
    kind: str
    start: int
    end: int


def find_secrets(text: str) -> list[Finding]:
    """Devuelve los secretos encontrados en ``text`` (posiciones, no valores)."""
    found: list[Finding] = []
    for kind, pat in _PATTERNS:
        for m in pat.finditer(text):
            if kind == "asignacion":
                found.append(Finding(kind, m.start(4), m.end(4)))
            else:
                found.append(Finding(kind, m.start(), m.end()))
    return found


def redact(text: str) -> str:
    """Sustituye cada secreto por ``[REDACTADO:tipo]``."""
    if not text:
        return text
    return redact_with_findings(text)[0]


def redact_with_findings(text: str) -> tuple[str, list[str]]:
    """Redacta y devuelve también la lista de tipos encontrados (para auditoría)."""
    kinds: list[str] = []
    out = _redact_known(text, kinds)
    for kind, pat in _PATTERNS:
        if kind == "asignacion":
            def _sub(m: re.Match[str]) -> str:
                if m.group(4).startswith("[REDACTADO"):
                    return m.group(0)
                kinds.append(kind)
                return f"{m.group(1)}{m.group(2)}{m.group(3)}[REDACTADO:{kind}]{m.group(3)}"
            out = pat.sub(_sub, out)
        else:
            def _sub2(m: re.Match[str], k: str = kind) -> str:
                kinds.append(k)
                return f"[REDACTADO:{k}]"
            out = pat.sub(_sub2, out)
    return out, kinds


def mask_key(key: str | None) -> str:
    """Enmascara una clave para mostrarla en la UI: ``sk-…a1b2``."""
    if not key:
        return ""
    key = key.strip()
    if len(key) <= 8:
        return "…" + key[-2:] if len(key) > 2 else "…"
    prefix = key[:3] if key[:3].endswith("-") else key[:2]
    return f"{prefix}…{key[-4:]}"
