"""Normaliza contadores que los CLI guardan en el registro del turno."""
from __future__ import annotations

from .base import Usage


def _count(data: dict, field: str) -> int:
    value = data.get(field)
    return value if type(value) is int and value >= 0 else 0


def _usage(data, *, read: str, write: str = "", separate_cache: bool = False) -> Usage | None:
    if not isinstance(data, dict) or any(
        type(data.get(k)) is not int or data[k] < 0 for k in ("input_tokens", "output_tokens")
    ):
        return None
    cached, created = _count(data, read), _count(data, write)
    return Usage(data["input_tokens"] + (cached + created if separate_cache else 0),
                 data["output_tokens"], cached, created)


class TurnUsage:
    def __init__(self, profile: str):
        self.profile = profile
        self.calls: dict[str | int, Usage] = {}
        self.codex: Usage | None = None

    def observe(self, row: dict) -> None:
        if self.profile == "codex":
            if row.get("type") == "token_usage_record":
                # Es el acumulado de este turno, no el total de toda la sesión.
                data = (row.get("payload") or {}).get("turn_token_usage")
                usage = _usage(data, read="cached_input_tokens", write="cache_write_input_tokens")
                if usage is not None:
                    self.codex = usage
            return
        if self.profile == "claude":
            if row.get("type") != "assistant" or row.get("isSidechain") or row.get("isApiErrorMessage"):
                return
            message = row.get("message") or {}
            usage = _usage(message.get("usage"), read="cache_read_input_tokens",
                           write="cache_creation_input_tokens", separate_cache=True)
            # Claude escribe varios bloques por llamada con el mismo contador.
            key = message.get("id") or row.get("requestId") or len(self.calls)
        else:
            if row.get("type") != "PLANNER_RESPONSE":
                return
            usage = _usage(row, read="cache_read_tokens", separate_cache=True)
            key = len(self.calls)
        if usage is not None:
            self.calls[key] = usage

    def total(self) -> Usage | None:
        if self.profile == "codex":
            return self.codex
        if not self.calls:
            return None
        return Usage(*(sum(getattr(call, k) for call in self.calls.values())
                       for k in ("input_tokens", "output_tokens",
                                 "cache_read_tokens", "cache_write_tokens")))
