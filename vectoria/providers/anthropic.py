"""Adaptador para la Messages API de Anthropic (Claude) sobre httpx.

Verificado con la skill ``claude-api`` (2026-11-23):
- cabeceras ``x-api-key`` y ``anthropic-version: 2026-10-21``;
- con esa versión ``temperature``/``top_p``/``top_k`` devuelven 400: no se envían;
- el razonamiento (``thinking``) está activo por defecto en los modelos actuales
  y sus bloques deben reenviarse sin cambios en el siguiente turno;
- ``GET /v1/models`` devuelve ``id``, ``display_name`` y ``max_input_tokens``.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from typing import Any, Callable, Iterator

import httpx

from .base import (ChatMessage, ChatRequest, ChatResponse, ModelInfo, Provider, ProviderError,
                   TokenCallback, ToolCall, Usage)
from .http import get_json, make_client, stream_post, with_retries

log = logging.getLogger("vectoria.providers.anthropic")

API_VERSION = "2026-10-21"


def _messages_to_anthropic(messages: list[ChatMessage], provider_id: str) -> list[dict[str, Any]]:
    """Convierte al formato de Anthropic agrupando resultados de herramientas."""
    out: list[dict[str, Any]] = []

    def append(role: str, blocks: list[dict[str, Any]]) -> None:
        if out and out[-1]["role"] == role:
            out[-1]["content"].extend(blocks)
        else:
            out.append({"role": role, "content": blocks})

    for m in messages:
        if m.role == "tool":
            block: dict[str, Any] = {"type": "tool_result", "tool_use_id": m.tool_call_id or "",
                                     "content": m.content}
            if m.is_error:
                block["is_error"] = True
            append("user", [block])
        elif m.role == "assistant":
            if m.raw_provider == provider_id and isinstance(m.raw, list) and m.raw:
                # Bloques originales (incluido el razonamiento) sin modificar.
                append("assistant", [dict(b) for b in m.raw])
                continue
            blocks: list[dict[str, Any]] = []
            if m.content:
                blocks.append({"type": "text", "text": m.content})
            for tc in m.tool_calls:
                blocks.append({"type": "tool_use", "id": tc.id, "name": tc.name,
                               "input": tc.arguments})
            if blocks:
                append("assistant", blocks)
        else:
            append("user", [{"type": "text", "text": m.content}])
    return out


class AnthropicProvider(Provider):
    def __init__(self, provider_id: str, base_url: str, region: str,
                 key_getter: Callable[[], "str | None"], headers: dict[str, str] | None = None,
                 timeout: float | None = None, transport: httpx.BaseTransport | None = None,
                 sleep: Callable[[float], None] | None = None, **_: Any):
        self.id = provider_id
        self.base_url = base_url.rstrip("/")
        self.region = region  # type: ignore[assignment]
        self._key = key_getter
        self.extra_headers = dict(headers or {})
        self._client = make_client(timeout, transport)
        self._sleep = sleep

    def _headers(self, accept: str = "text/event-stream") -> dict[str, str]:
        key = self._key()
        if not key:
            raise ProviderError("config", f"falta la clave de API de «{self.id}»")
        h = {"content-type": "application/json", "accept": accept,
             "anthropic-version": API_VERSION}
        h.update(self.extra_headers)
        h["x-api-key"] = key
        return h

    def build_body(self, req: ChatRequest) -> dict[str, Any]:
        body: dict[str, Any] = {
            "model": req.model,
            "max_tokens": req.max_tokens,
            "messages": _messages_to_anthropic(req.messages, self.id),
            "stream": True,
        }
        if req.system:
            body["system"] = req.system
        if req.tools:
            body["tools"] = [{"name": t.name, "description": t.description,
                              "input_schema": t.parameters} for t in req.tools]
        if req.effort:
            body["output_config"] = {"effort": req.effort}
        return body

    def chat(self, req: ChatRequest, on_token: TokenCallback | None,
             cancel: threading.Event, on_reasoning: TokenCallback | None = None) -> ChatResponse:
        headers = self._headers()
        body = self.build_body(req)
        started = {"tokens": False}

        def attempt() -> ChatResponse:
            try:
                return stream_post(self._client, f"{self.base_url}/messages", headers, body,
                                   cancel, lambda ev: self._consume(ev, on_token, started,
                                                                    req.model, on_reasoning))
            except ProviderError as e:
                if started["tokens"] and e.retryable:
                    raise ProviderError(e.kind, e.detail + " (a mitad de respuesta)",
                                        e.status) from None
                raise

        return with_retries(attempt, cancel, sleep=self._sleep)

    def _consume(self, events: Iterator[tuple[str, str]], on_token: TokenCallback | None,
                 started: dict[str, bool], model: str,
                 on_reasoning: TokenCallback | None = None) -> ChatResponse:
        blocks: dict[int, dict[str, Any]] = {}
        partial_json: dict[int, list[str]] = {}
        usage = Usage()
        stop = ""
        resp_model = model
        for event, data in events:
            try:
                ev = json.loads(data)
            except ValueError:
                continue
            etype = ev.get("type", event)
            if etype == "message_start":
                msg = ev.get("message") or {}
                resp_model = msg.get("model") or resp_model
                u = msg.get("usage") or {}
                usage.input_tokens = int(u.get("input_tokens") or 0)
                usage.cache_read_tokens = int(u.get("cache_read_input_tokens") or 0)
                usage.cache_write_tokens = int(u.get("cache_creation_input_tokens") or 0)
                usage.output_tokens = int(u.get("output_tokens") or 0)
            elif etype == "content_block_start":
                idx = int(ev.get("index", len(blocks)))
                blocks[idx] = dict(ev.get("content_block") or {})
                if blocks[idx].get("type") == "tool_use":
                    partial_json[idx] = []
            elif etype == "content_block_delta":
                idx = int(ev.get("index", 0))
                block = blocks.setdefault(idx, {"type": "text", "text": ""})
                delta = ev.get("delta") or {}
                dtype = delta.get("type")
                if dtype == "text_delta":
                    piece = delta.get("text", "")
                    block["text"] = block.get("text", "") + piece
                    if piece:
                        started["tokens"] = True
                        if on_token:
                            on_token(piece)
                elif dtype == "input_json_delta":
                    partial_json.setdefault(idx, []).append(delta.get("partial_json", ""))
                elif dtype == "thinking_delta":
                    thought = delta.get("thinking", "")
                    block["thinking"] = block.get("thinking", "") + thought
                    if thought and on_reasoning:
                        on_reasoning(thought)
                elif dtype == "signature_delta":
                    block["signature"] = block.get("signature", "") + delta.get("signature", "")
            elif etype == "content_block_stop":
                idx = int(ev.get("index", 0))
                if idx in partial_json:
                    raw = "".join(partial_json.pop(idx))
                    try:
                        blocks[idx]["input"] = json.loads(raw) if raw.strip() else {}
                    except ValueError:
                        blocks[idx]["input"] = {"_raw": raw, "_error": "argumentos JSON inválidos"}
            elif etype == "message_delta":
                delta = ev.get("delta") or {}
                stop = delta.get("stop_reason") or stop
                u = ev.get("usage") or {}
                if "output_tokens" in u:
                    usage.output_tokens = int(u["output_tokens"] or 0)
                if u.get("input_tokens"):
                    usage.input_tokens = int(u["input_tokens"])
            elif etype == "error":
                err = ev.get("error") or {}
                kind = {"overloaded_error": "server", "api_error": "server",
                        "rate_limit_error": "rate_limit", "authentication_error": "auth",
                        "permission_error": "auth", "not_found_error": "not_found",
                        }.get(err.get("type", ""), "bad_request")
                raise ProviderError(kind, str(err.get("message", ""))[:300])  # type: ignore[arg-type]

        ordered = [blocks[i] for i in sorted(blocks)]
        for b in ordered:
            if b.get("type") == "tool_use" and "input" not in b:
                b["input"] = {}
        text = "".join(b.get("text", "") for b in ordered if b.get("type") == "text")
        calls = [ToolCall(id=b.get("id", ""), name=b.get("name", ""), arguments=b.get("input") or {})
                 for b in ordered if b.get("type") == "tool_use"]
        if stop == "refusal" and not text:
            raise ProviderError("refusal")
        reasoning = "".join(b.get("thinking", "") for b in ordered if b.get("type") == "thinking")
        return ChatResponse(text=text, tool_calls=calls, usage=usage,
                            stop_reason=stop or "end_turn", model=resp_model, raw_content=ordered,
                            reasoning=reasoning)

    def list_models(self) -> list[ModelInfo]:
        data = get_json(self._client, f"{self.base_url}/models?limit=1000",
                        self._headers("application/json"))
        out = []
        for it in data.get("data", []) if isinstance(data, dict) else []:
            mid = it.get("id")
            if mid:
                out.append(ModelInfo(id=mid, name=it.get("display_name") or mid,
                                     context_window=it.get("max_input_tokens")))
        return out

    def test_connection(self) -> tuple[bool, str]:
        t0 = time.monotonic()
        try:
            models = self.list_models()
        except ProviderError as e:
            return False, e.user_message()
        ms = (time.monotonic() - t0) * 1000
        return True, f"Conectado en {ms:.0f} ms · {len(models)} modelos disponibles"
