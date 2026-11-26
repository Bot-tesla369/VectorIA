"""Interfaz común de proveedores y tipos normalizados (formato interno neutro)."""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Any, Callable, Literal

Region = Literal["CN", "US", "EU", "LOCAL"]
REGIONS: tuple[str, ...] = ("CN", "US", "EU", "LOCAL")

TokenCallback = Callable[[str], None]


@dataclass
class ModelInfo:
    id: str
    name: str = ""
    context_window: int | None = None
    input_price: float | None = None    # USD por millón de tokens
    output_price: float | None = None


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]          # JSON Schema del objeto de argumentos


@dataclass
class ChatMessage:
    """Mensaje en formato neutro.

    ``role``: ``user`` | ``assistant`` | ``tool``. Un mensaje ``tool`` lleva el
    resultado de ``tool_call_id``. ``raw`` guarda bloques específicos del
    proveedor (p. ej. los bloques de razonamiento de Claude, que hay que
    devolver sin cambios).
    """
    role: str
    content: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    tool_call_id: str | None = None
    is_error: bool = False
    raw: Any = None
    raw_provider: str | None = None
    # Campos que el mismo proveedor y modelo exigen recibir de vuelta mientras dura el ciclo
    # de herramientas. Solo viven en memoria: no se guardan en la base ni en eventos.
    replay: dict[str, Any] | None = field(default=None, repr=False)


@dataclass
class ChatRequest:
    model: str
    messages: list[ChatMessage]
    system: str = ""
    tools: list[ToolSpec] = field(default_factory=list)
    temperature: float | None = None
    max_tokens: int = 4096
    effort: str | None = None            # solo proveedores que lo admiten


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0


@dataclass
class ChatResponse:
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    stop_reason: str = ""
    model: str = ""
    raw_content: Any = None              # bloques originales para reenviar al mismo proveedor
    reasoning: str = ""                  # razonamiento visible (ver ``replay``)
    replay: dict[str, Any] | None = field(default=None, repr=False)   # ver ChatMessage

    def to_message(self, provider_id: str) -> ChatMessage:
        return ChatMessage(role="assistant", content=self.text, tool_calls=list(self.tool_calls),
                           raw=self.raw_content, raw_provider=provider_id, replay=self.replay)


ErrorKind = Literal["auth", "rate_limit", "quota", "bad_request", "not_found", "server",
                    "network", "timeout", "cancelled", "config", "refusal", "policy", "budget"]

_MESSAGES: dict[str, str] = {
    "auth": "Clave inválida o sin permisos",
    "rate_limit": "Límite de peticiones",
    "quota": "Sin saldo o cuota agotada",
    "bad_request": "Petición rechazada",
    "not_found": "Modelo o endpoint no encontrado",
    "server": "Error del servidor del proveedor",
    "network": "Sin conexión con el proveedor",
    "timeout": "Tiempo de espera agotado",
    "cancelled": "Cancelado",
    "config": "Configuración incompleta",
    "refusal": "El modelo ha rechazado la petición",
    "policy": "Bloqueado por la política de datos",
    "budget": "Presupuesto agotado",
}


class ProviderError(Exception):
    """Error comprensible en español. ``detail`` nunca contiene la clave."""

    def __init__(self, kind: ErrorKind, detail: str = "", status: int | None = None,
                 retry_after: float | None = None):
        self.kind = kind
        self.detail = detail
        self.status = status
        self.retry_after = retry_after
        super().__init__(self.user_message())

    @property
    def retryable(self) -> bool:
        return self.kind in ("rate_limit", "server", "network", "timeout")

    def user_message(self) -> str:
        base = _MESSAGES.get(self.kind, "Error")
        if self.status:
            base += f" (HTTP {self.status})"
        return f"{base}: {self.detail}" if self.detail else base


class Provider:
    """Clase base. Las subclases implementan ``chat``, ``list_models`` y ``test_connection``."""

    id: str
    region: Region

    def list_models(self) -> list[ModelInfo]:
        raise NotImplementedError

    def chat(self, req: ChatRequest, on_token: TokenCallback | None,
             cancel: threading.Event, on_reasoning: TokenCallback | None = None) -> ChatResponse:
        """``on_token`` recibe el texto de la respuesta; ``on_reasoning``, el razonamiento."""
        raise NotImplementedError

    def test_connection(self) -> tuple[bool, str]:
        raise NotImplementedError
