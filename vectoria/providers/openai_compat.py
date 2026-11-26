"""Adaptador para APIs compatibles con OpenAI (``/chat/completions`` y ``/models``).

Cubre OpenAI, Gemini (modo compatible), DeepSeek, Kimi, GLM, Qwen, OpenRouter y
Ollama. Las rarezas de cada uno se configuran en ``providers.yaml``:

- ``models_api: dashscope``: el listado de modelos es ``/api/v1/models`` en el mismo host
  (Qwen/Model Studio), con su propio formato y paginado.
- ``replay_reasoning: true``: al continuar tras una herramienta se devuelve el
  ``reasoning_content`` recibido (Kimi). Solo al mismo proveedor y modelo, y sin guardarlo.
- Campos añadidos a una llamada a herramienta (la firma ``thought_signature`` de Gemini,
  obligatoria desde Gemini 3) se devuelven igual, con las mismas condiciones.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from typing import Any, Callable, Iterator
from urllib.parse import urlencode, urlsplit, urlunsplit

import httpx

from ..security.redact import redact
from .base import (ChatMessage, ChatRequest, ChatResponse, ModelInfo, Provider, ProviderError,
                   TokenCallback, ToolCall, Usage)
from .http import get_json, make_client, stream_post, with_retries

log = logging.getLogger("vectoria.providers.openai")

KeyGetter = Callable[[], "str | None"]

TOOL_EXTRAS = ("extra_content", "thought_signature")
DASHSCOPE_MODELS_PATH = "/api/v1/models"
DASHSCOPE_PAGE_SIZE = 100
DASHSCOPE_MAX_PAGES = 50
NO_LISTING = ("este proveedor no ofrece un listado de modelos en esta ruta; escribe el modelo "
              "a mano (no indica un problema con la clave)")


def _messages_to_openai(system: str, messages: list[ChatMessage],
                        replay_to: tuple[str, str] | None = None) -> list[dict[str, Any]]:
    """``replay_to`` = (proveedor, modelo) que puede recibir de vuelta su razonamiento."""
    out: list[dict[str, Any]] = []
    if system:
        out.append({"role": "system", "content": system})
    for m in messages:
        if m.role == "tool":
            out.append({"role": "tool", "tool_call_id": m.tool_call_id or "", "content": m.content})
        elif m.role == "assistant":
            msg: dict[str, Any] = {"role": "assistant", "content": m.content or None}
            if m.tool_calls:
                msg["tool_calls"] = [
                    {"id": tc.id, "type": "function",
                     "function": {"name": tc.name,
                                  "arguments": json.dumps(tc.arguments, ensure_ascii=False)}}
                    for tc in m.tool_calls]
            if msg["content"] is None and not m.tool_calls:
                msg["content"] = ""
            if replay_to and m.replay and (m.raw_provider, m.replay.get("model")) == replay_to:
                if "reasoning_content" in m.replay:
                    msg["content"] = m.content      # tal como llegó (cadena, no ``null``)
                    msg["reasoning_content"] = m.replay["reasoning_content"]
                extras = m.replay.get("tool_extras", {})
                for call in msg.get("tool_calls", []):
                    call.update(extras.get(call["id"], {}))
            out.append(msg)
        else:
            out.append({"role": "user", "content": m.content})
    return out


def _parse_args(raw: str) -> dict[str, Any]:
    if not raw.strip():
        return {}
    try:
        value = json.loads(raw)
    except ValueError:
        return {"_raw": raw, "_error": "argumentos JSON inválidos"}
    return value if isinstance(value, dict) else {"_value": value}


class OpenAICompatProvider(Provider):
    def __init__(self, provider_id: str, base_url: str, region: str, key_getter: KeyGetter,
                 needs_key: bool = True, headers: dict[str, str] | None = None,
                 extra_body: dict[str, Any] | None = None, max_tokens_field: str = "max_tokens",
                 stream_usage: bool = True, supports_temperature: bool = True,
                 timeout: float | None = None, test_model: str = "",
                 models_api: str = "openai", replay_reasoning: bool = False,
                 transport: httpx.BaseTransport | None = None,
                 sleep: Callable[[float], None] | None = None):
        self.id = provider_id
        self.base_url = base_url.rstrip("/")
        self.region = region  # type: ignore[assignment]
        self._key = key_getter
        self.needs_key = needs_key
        self.extra_headers = dict(headers or {})
        self.extra_body = dict(extra_body or {})
        self.max_tokens_field = max_tokens_field
        self.stream_usage = stream_usage
        self.supports_temperature = supports_temperature
        self.test_model = test_model
        self.models_api = models_api
        self.replay_reasoning = replay_reasoning
        self._client = make_client(timeout, transport)
        self._sleep = sleep

    # ------------------------------------------------------------------ util
    def _headers(self) -> dict[str, str]:
        h = {"Content-Type": "application/json", "Accept": "text/event-stream"}
        h.update(self.extra_headers)
        if self.needs_key:
            key = self._key()
            if not key:
                raise ProviderError("config", f"falta la clave de API de «{self.id}»")
            h["Authorization"] = f"Bearer {key}"
        return h

    def build_body(self, req: ChatRequest) -> dict[str, Any]:
        body: dict[str, Any] = dict(self.extra_body)
        body.update({
            "model": req.model,
            "messages": _messages_to_openai(
                req.system, req.messages,
                (self.id, req.model)),
            "stream": True,
            self.max_tokens_field: req.max_tokens,
        })
        if self.stream_usage:
            body["stream_options"] = {"include_usage": True}
        if req.temperature is not None and self.supports_temperature:
            body["temperature"] = req.temperature
        if req.tools:
            body["tools"] = [{"type": "function",
                              "function": {"name": t.name, "description": t.description,
                                           "parameters": t.parameters}} for t in req.tools]
        return body

    # ------------------------------------------------------------------ chat
    def chat(self, req: ChatRequest, on_token: TokenCallback | None,
             cancel: threading.Event, on_reasoning: TokenCallback | None = None) -> ChatResponse:
        headers = self._headers()
        body = self.build_body(req)
        started = {"tokens": False}

        def handle(events: Iterator[tuple[str, str]]) -> ChatResponse:
            return self._consume(events, on_token, started, req.model, on_reasoning)

        def attempt() -> ChatResponse:
            try:
                return stream_post(self._client, f"{self.base_url}/chat/completions", headers,
                                   body, cancel, handle)
            except ProviderError as e:
                if started["tokens"] and e.retryable:
                    # Ya se mostró texto: no reintentamos para no duplicarlo.
                    raise ProviderError(e.kind, e.detail + " (a mitad de respuesta)",
                                        e.status) from None
                raise

        return with_retries(attempt, cancel, sleep=self._sleep)

    def _consume(self, events: Iterator[tuple[str, str]], on_token: TokenCallback | None,
                 started: dict[str, bool], model: str,
                 on_reasoning: TokenCallback | None = None) -> ChatResponse:
        text: list[str] = []
        reasoning: list[str] = []
        replayable: list[str] = []      # solo ``reasoning_content``, el campo que se devuelve
        calls: dict[int, dict[str, str]] = {}
        usage = Usage()
        stop = ""
        resp_model = model
        for _event, data in events:
            if data.strip() == "[DONE]":
                break
            try:
                chunk = json.loads(data)
            except ValueError:
                log.debug("Fragmento SSE no JSON ignorado")
                continue
            if isinstance(chunk, dict) and chunk.get("error"):
                err = chunk["error"]
                msg = err.get("message", "") if isinstance(err, dict) else str(err)
                raise ProviderError("server", str(msg)[:300])
            resp_model = chunk.get("model") or resp_model
            if chunk.get("usage"):
                u = chunk["usage"]
                usage.input_tokens = int(u.get("prompt_tokens") or 0)
                usage.output_tokens = int(u.get("completion_tokens") or 0)
                details = u.get("prompt_tokens_details") or {}
                usage.cache_read_tokens = int(details.get("cached_tokens") or
                                              u.get("prompt_cache_hit_tokens") or 0)
            for choice in chunk.get("choices") or []:
                delta = choice.get("delta") or {}
                # Razonamiento: «reasoning» (Ollama, OpenRouter) o «reasoning_content»
                # (DeepSeek, Kimi). Se muestra aparte; solo se reenvía con ``replay_reasoning``.
                if isinstance(delta.get("reasoning_content"), str):
                    replayable.append(delta["reasoning_content"])
                thought = delta.get("reasoning_content") or delta.get("reasoning")
                if isinstance(thought, str) and thought:
                    reasoning.append(thought)
                    started["tokens"] = True
                    if on_reasoning:
                        on_reasoning(thought)
                piece = delta.get("content")
                if piece:
                    text.append(piece)
                    started["tokens"] = True
                    if on_token:
                        on_token(piece)
                for tc in delta.get("tool_calls") or []:
                    idx = int(tc.get("index", len(calls)))
                    held = calls.get(idx)
                    if held and tc.get("id") and held["id"] and tc["id"] != held["id"]:
                        idx = max(calls) + 1        # otra llamada con el mismo índice
                    slot = calls.setdefault(idx, {"id": "", "name": "", "args": "", "extra": {}})
                    slot["extra"].update({k: tc[k] for k in TOOL_EXTRAS if k in tc})
                    if tc.get("id"):
                        slot["id"] = tc["id"]
                    fn = tc.get("function") or {}
                    if fn.get("name"):
                        slot["name"] += fn["name"]
                    if fn.get("arguments"):
                        slot["args"] += fn["arguments"]
                if choice.get("finish_reason"):
                    stop = choice["finish_reason"]
        tool_calls = [ToolCall(id=c["id"] or f"call_{i}", name=c["name"],
                               arguments=_parse_args(c["args"]))
                      for i, c in sorted(calls.items())]
        stop_map = {"stop": "end_turn", "tool_calls": "tool_use", "length": "max_tokens",
                    "content_filter": "refusal"}
        replay: dict[str, Any] = {}
        if self.replay_reasoning and (thought := "".join(replayable)):
            replay["reasoning_content"] = thought
        extras = {call.id: slot["extra"] for call, (_, slot)
                  in zip(tool_calls, sorted(calls.items())) if slot["extra"]}
        if extras:
            replay["tool_extras"] = extras
        return ChatResponse(text="".join(text), tool_calls=tool_calls, usage=usage,
                            stop_reason=stop_map.get(stop, stop or "end_turn"), model=resp_model,
                            reasoning="".join(reasoning),
                            replay={"model": model, **replay} if replay else None)  # modelo pedido

    # ---------------------------------------------------------------- modelos
    def list_models(self) -> list[ModelInfo]:
        headers = self._headers()
        headers["Accept"] = "application/json"
        try:
            if self.models_api == "dashscope":
                return self._list_dashscope(headers)
            data = get_json(self._client, f"{self.base_url}/models", headers)
        except ProviderError as e:
            if e.kind != "not_found":
                raise
            raise ProviderError("not_found", NO_LISTING, e.status) from None
        items = data.get("data", data.get("models", [])) if isinstance(data, dict) else data
        out: list[ModelInfo] = []
        for it in items or []:
            if not isinstance(it, dict):
                continue
            mid = str(it.get("id") or it.get("name") or "")
            if mid.startswith("models/"):  # Gemini
                mid = mid[len("models/"):]
            if not mid:
                continue
            info = ModelInfo(id=mid, name=str(it.get("name") or it.get("display_name") or mid))
            ctx = it.get("context_length") or it.get("context_window")
            if isinstance(ctx, int):
                info.context_window = ctx
            pricing = it.get("pricing")  # OpenRouter: USD por token (texto)
            if isinstance(pricing, dict):
                try:
                    info.input_price = float(pricing.get("prompt")) * 1_000_000
                    info.output_price = float(pricing.get("completion")) * 1_000_000
                except (TypeError, ValueError):
                    pass
            out.append(info)
        out.sort(key=lambda m: m.id)
        return out

    def _list_dashscope(self, headers: dict[str, str]) -> list[ModelInfo]:
        """Listado de Model Studio. La ruta se deriva de la URL base: la clave no sale a otro
        host. Los precios no se leen porque la respuesta documentada no declara la moneda."""
        base = urlsplit(self.base_url)
        url = urlunsplit((base.scheme, base.netloc, DASHSCOPE_MODELS_PATH, "", ""))
        found: dict[str, ModelInfo] = {}
        for page in range(1, DASHSCOPE_MAX_PAGES + 1):
            query = urlencode({"page_no": page, "page_size": DASHSCOPE_PAGE_SIZE})
            data = get_json(self._client, f"{url}?{query}", headers)
            if isinstance(data, dict) and data.get("success") is False:
                raise ProviderError("bad_request", redact(str(data.get("message") or
                                                             "el listado ha fallado"))[:300])
            output = data.get("output") if isinstance(data, dict) else None
            items = output.get("models") if isinstance(output, dict) else None
            if not isinstance(items, list):
                raise ProviderError("bad_request", "respuesta de listado no reconocida; "
                                                   "escribe el modelo a mano")
            before = len(found)
            for it in items:
                mid = str(it.get("model") or "") if isinstance(it, dict) else ""
                if not mid or mid in found:
                    continue
                info = ModelInfo(id=mid, name=str(it.get("name") or mid))
                extra = it.get("model_info")
                if isinstance(extra, dict) and isinstance(extra.get("context_window"), int):
                    info.context_window = extra["context_window"]
                found[mid] = info
            total = output.get("total")
            if len(found) == before or (isinstance(total, int) and len(found) >= total):
                break
        else:
            log.warning("Listado de %s cortado en %d páginas", self.id, DASHSCOPE_MAX_PAGES)
        return sorted(found.values(), key=lambda m: m.id)

    def test_connection(self) -> tuple[bool, str]:
        t0 = time.monotonic()
        try:
            models = self.list_models()
            ms = (time.monotonic() - t0) * 1000
            return True, f"Conectado en {ms:.0f} ms · {len(models)} modelos disponibles"
        except ProviderError as e:
            if e.kind != "not_found" or not self.test_model:
                return False, e.user_message()
        # Sin /models: llamada mínima con el modelo de prueba.
        try:
            req = ChatRequest(model=self.test_model, messages=[ChatMessage("user", "ok")],
                              max_tokens=1)
            self.chat(req, None, threading.Event())
            ms = (time.monotonic() - t0) * 1000
            return True, f"Conectado en {ms:.0f} ms (sin listado de modelos)"
        except ProviderError as e:
            return False, e.user_message()
