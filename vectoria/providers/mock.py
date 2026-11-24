"""Proveedor falso con guiones: para tests y para el modo demostración, sin gastar tokens."""
from __future__ import annotations

import re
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
    def _default(req: ChatRequest) -> "Script | str":
        """Respuestas de demostración: simulan orquestador, trabajador y revisor sin red."""
        tools = {t.name for t in req.tools}
        last = next((m.content for m in reversed(req.messages) if m.role == "user"), "")
        answered = any(m.role == "tool" for m in req.messages)
        if "create_tasks" in tools and not answered:
            team = re.findall(r"^- @([a-z0-9_\-]+) — .*?\((worker|researcher)\)", req.system, re.M)
            ids = [t[0] for t in team] or ["asistente"]
            a1, a2 = ids[0], ids[1 % len(ids)]
            goal = " ".join(last.split())[:80] or "la petición"
            return Script(
                text=f"Divido «{goal}» en tres tareas: dos en paralelo y una final que las une.",
                tool_calls=[("create_tasks", {"tasks": [
                    {"title": "Analizar requisitos", "assignee": a1, "depends_on": [],
                     "description": f"Identifica qué hace falta para: {goal}.",
                     "acceptance": "Lista de requisitos clara y priorizada."},
                    {"title": "Preparar propuesta técnica", "assignee": a2, "depends_on": [],
                     "description": "Propón una solución técnica concreta.",
                     "acceptance": "Propuesta con pasos y riesgos."},
                    {"title": "Unir y documentar", "assignee": a1, "depends_on": [1, 2],
                     "description": "Combina requisitos y propuesta en un documento final.",
                     "acceptance": "Documento final coherente."}]})])
        if "submit_result" in tools:
            title = last.splitlines()[0].lstrip("# ") if last else "tarea"
            fixed = " (corregido según la revisión)" if "pidió cambios" in last else ""
            return Script(text="Trabajando en la tarea…", tool_calls=[(
                "submit_result", {"summary": f"Entrega simulada de «{title}»{fixed}."})])
        if "approve" in tools:
            # Demuestra el ciclo de revisión: pide cambios una vez en la propuesta técnica.
            if "Preparar propuesta técnica" in last and "Ciclo de revisión: 1 " in last:
                return Script(text="Falta detalle.", tool_calls=[(
                    "request_changes", {"notes": "Añade los riesgos principales y una estimación."})])
            return Script(text="Cumple los criterios.", tool_calls=[("approve", {"notes": "OK"})])
        if last.startswith("# Resumen del plan"):
            return "Plan completado en modo demostración: el equipo ha terminado sus tareas."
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
