"""Respuesta final de un CLI interactivo, leída de su registro de sesión local.

La pantalla de la terminal mezcla razonamiento, herramientas y adornos; el JSONL que cada
CLI escribe los separa. Solo se lee lo añadido después de crear el lector, y solo se sigue
el archivo donde aparezca exactamente el mensaje enviado. No se tocan credenciales.
"""
from __future__ import annotations

import glob
import json
import os
import re
from dataclasses import dataclass

from .base import Usage
from .terminal_usage import TurnUsage

PASTE_TAG = re.compile(r"</?pasted_content[^>]*>")
AGY_REQUEST = re.compile(r"<USER_REQUEST>(.*)</USER_REQUEST>", re.S)
CLAUDE_END = ("end_turn", "stop_sequence", "max_tokens")


@dataclass
class Reply:
    text: str = ""
    error: str = ""
    usage: Usage | None = None


def log_pattern(profile: str) -> str:
    if profile == "claude":
        home = os.environ.get("CLAUDE_CONFIG_DIR") or "~/.claude"
        parts = ("projects", "*", "*.jsonl")
    elif profile == "codex":
        home = os.environ.get("CODEX_HOME") or "~/.codex"
        parts = ("sessions", "*", "*", "*", "rollout-*.jsonl")
    else:
        home = "~/.gemini/antigravity-cli"
        parts = ("brain", "*", ".system_generated", "logs", "transcript_full.jsonl")
    return os.path.join(glob.escape(os.path.expanduser(home)), *parts)


def _plain(text: str) -> str:
    return "".join(PASTE_TAG.sub("", text).split())


def _texts(content) -> list[str]:
    if isinstance(content, str):
        return [content]
    return [str(b.get("text", "")) for b in content or []
            if isinstance(b, dict) and b.get("type") in ("text", "input_text")]


def _user_texts(profile: str, row: dict) -> list[str]:
    if profile == "claude":
        if row.get("type") != "user" or row.get("isSidechain") or row.get("isMeta"):
            return []
        texts = _texts(row.get("message", {}).get("content"))
        return [*texts, "".join(texts)]
    if profile == "codex":
        data = row.get("payload") or {}
        if data.get("type") == "user_message":
            return [str(data.get("message", ""))]
        if data.get("type") == "message" and data.get("role") == "user":
            return _texts(data.get("content"))
        return []
    if row.get("type") != "USER_INPUT":
        return []
    content = str(row.get("content", ""))
    found = AGY_REQUEST.search(content)
    return [found.group(1) if found else content]


def _final(profile: str, row: dict) -> Reply | None:
    """La respuesta que cierra el turno; ``None`` para razonamiento, avances y herramientas."""
    if profile == "claude":
        if row.get("isSidechain"):
            return None
        message = row.get("message", {})
        if row.get("type") == "user":
            if any(t.startswith("[Request interrupted") for t in _texts(message.get("content"))):
                return Reply(error="El turno se interrumpió en la terminal.")
            return None
        if row.get("type") != "assistant":
            return None
        text = "".join(_texts(message.get("content")))
        if row.get("isApiErrorMessage"):
            return Reply(error=text or "Claude Code devolvió un error.")
        return Reply(text) if text and message.get("stop_reason") in CLAUDE_END else None
    if profile == "codex":
        data = row.get("payload") or {}
        if row.get("type") != "event_msg":
            return None
        if data.get("type") == "turn_aborted":
            return Reply(error="El turno se interrumpió en la terminal.")
        if data.get("type") != "task_complete":
            return None
        text = data.get("last_agent_message")
        return Reply(text) if text else Reply(error="Codex terminó sin respuesta; revisa su terminal.")
    text = row.get("content")
    if row.get("type") == "PLANNER_RESPONSE" and not row.get("tool_calls") and text:
        return Reply(str(text))
    return None


class ReplyReader:
    """Crear antes de enviar el mensaje y consultar ``poll`` hasta que devuelva algo."""

    def __init__(self, profile: str, sent: str):
        self.profile = profile
        self.pattern = log_pattern(profile)
        self.sent = _plain(sent)
        self.offsets = {path: self._size(path) for path in glob.glob(self.pattern)}
        self.path = ""          # registro donde apareció el mensaje
        self._parts: list[str] = []
        self._usage = TurnUsage(profile)

    @property
    def matched(self) -> bool:
        return bool(self.path)

    @staticmethod
    def _size(path: str) -> int:
        try:
            return os.path.getsize(path)
        except OSError:
            return 0

    def _new_rows(self, path: str) -> list[dict]:
        start = self.offsets.get(path, 0)
        if self._size(path) <= start:
            return []
        try:
            with open(path, "rb") as f:
                f.seek(start)
                chunk = f.read()
        except OSError:
            return []
        end = chunk.rfind(b"\n") + 1       # una línea a medio escribir queda para después
        self.offsets[path] = start + end
        rows = []
        for line in chunk[:end].splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict):
                rows.append(row)
        return rows

    def poll(self) -> Reply | None:
        added = False
        for path in [self.path] if self.path else glob.glob(self.pattern):
            for row in self._new_rows(path):
                if not self.path:
                    if any(_plain(t) == self.sent for t in _user_texts(self.profile, row)):
                        self.path = path
                    continue
                if path != self.path:
                    break
                # No atribuir al turno actual las métricas de un mensaje posterior.
                payload = row.get("payload") or {}
                new_turn = (
                    (self.profile == "codex" and payload.get("type") == "task_started")
                    or (self.profile == "agy" and row.get("type") == "USER_INPUT")
                    or (self.profile == "claude" and any(_user_texts(self.profile, row))))
                if new_turn:
                    if self._parts:
                        return Reply("\n".join(self._parts), usage=self._usage.total())
                    return Reply(error="El CLI inició otro turno antes de completar la respuesta.")
                self._usage.observe(row)
                reply = _final(self.profile, row)
                if reply is None:
                    continue
                if reply.error:
                    return reply
                if self.profile == "codex":
                    reply.usage = self._usage.total()
                    return reply
                self._parts.append(reply.text)
                added = True
        # Se espera una consulta sin novedades: la respuesta puede ocupar varias líneas.
        if self._parts and not added:
            return Reply("\n".join(self._parts), usage=self._usage.total())
        return None
