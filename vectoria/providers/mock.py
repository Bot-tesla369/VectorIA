"""Proveedor falso con guiones: para tests y para el modo demostración, sin gastar tokens."""
from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable

from .base import (ChatRequest, ChatResponse, ModelInfo, Provider, ProviderError, TokenCallback,
                   ToolCall, Usage)


@dataclass
class Script:
    """Una respuesta guionizada: texto, llamadas a herramientas o un error."""
    text: str = ""
    tool_calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    error: str | None = None      # tipo de ProviderError a lanzar


Responder = Callable[[ChatRequest], "Script | str"]


class MockProvider(Provider):
    MODELS = ["mock-rapido", "mock-pensador"]

    def __init__(self, provider_id: str = "mock", region: str = "LOCAL",
                 scripts: list[Script | str] | None = None, responder: Responder | None = None,
                 delay: float = 0.015, **_: Any):
        self.id = provider_id
        self.region = region  # type: ignore[assignment]
        self.scripts: deque[Script | str] = deque(scripts or [])
        self.responder = responder
        self.delay = delay
        self.requests: list[ChatRequest] = []
        self._lock = threading.Lock()
        self._n = 0

    def _next(self, req: ChatRequest) -> Script:
        with self._lock:
            item: Script | str | None = self.scripts.popleft() if self.scripts else None
        if item is None:
            item = self.responder(req) if self.responder else self._default(req)
        return Script(text=item) if isinstance(item, str) else item

    @staticmethod
    def _default(req: ChatRequest) -> str:
        last = next((m.content for m in reversed(req.messages) if m.role == "user"), "")
        return (f"*(Respuesta simulada del proveedor de prueba)*\n\nHe recibido: «{last[:200]}». "
                "Configura un proveedor real en **APIs** para hablar con un modelo de verdad.")

    def chat(self, req: ChatRequest, on_token: TokenCallback | None,
             cancel: threading.Event, on_reasoning: TokenCallback | None = None) -> ChatResponse:
        with self._lock:
            self.requests.append(req)
        script = self._next(req)
        if script.error:
            raise ProviderError(script.error, "simulado")  # type: ignore[arg-type]
        out: list[str] = []
        words = script.text.split(" ")
        for i, w in enumerate(words):
            if cancel.is_set():
                raise ProviderError("cancelled")
            piece = w if i == 0 else " " + w
            out.append(piece)
            if on_token:
                on_token(piece)
            if self.delay:
                time.sleep(self.delay)
        calls = []
        for name, args in script.tool_calls:
            with self._lock:
                self._n += 1
                n = self._n
            calls.append(ToolCall(id=f"mock_{n}", name=name, arguments=dict(args)))
        prompt_chars = len(req.system) + sum(len(m.content) for m in req.messages)
        usage = Usage(input_tokens=max(1, prompt_chars // 4), output_tokens=max(1, len(script.text) // 4))
        return ChatResponse(text="".join(out), tool_calls=calls, usage=usage,
                            stop_reason="tool_use" if calls else "end_turn", model=req.model)

    def list_models(self) -> list[ModelInfo]:
        return [ModelInfo(id=m, name=m, context_window=32_000) for m in self.MODELS]

    def test_connection(self) -> tuple[bool, str]:
        return True, "Proveedor de prueba local (no usa red ni gasta tokens)"
