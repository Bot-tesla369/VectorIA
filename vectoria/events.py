"""Bus de eventos del core (pub/sub, thread-safe y sin Qt).

Los callbacks se ejecutan en el hilo que publica. La UI se suscribe a través de
``ui/bridge.py``, que reenvía cada evento al hilo principal con una señal Qt.
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

log = logging.getLogger("vectoria.events")

# Tipos de evento conocidos.
AGENT_STATUS = "agent.status"
AGENT_TOKEN = "agent.token"
AGENT_MESSAGE = "agent.message"
TOOL_CALL = "tool.call"
TOOL_RESULT = "tool.result"
TASK_CREATED = "task.created"
TASK_UPDATED = "task.updated"
APPROVAL_REQUESTED = "approval.requested"
APPROVAL_RESOLVED = "approval.resolved"
COST_UPDATED = "cost.updated"
BUDGET_WARNING = "budget.warning"
USER_MESSAGE = "user.message"
STOP_ALL = "control.stop_all"
CLI_OUTPUT = "cli.output"

AGENT_STATES = ("idle", "thinking", "tool", "waiting_approval", "error", "done")

# Eventos de alta frecuencia que no se guardan en la tabla ``events``.
EPHEMERAL = frozenset({AGENT_TOKEN, CLI_OUTPUT})

WILDCARD = "*"


@dataclass(frozen=True)
class Event:
    type: str
    payload: dict[str, Any] = field(default_factory=dict)
    agent_id: str | None = None
    task_id: int | None = None
    ts: float = field(default_factory=time.time)


Callback = Callable[[Event], None]


class EventBus:
    def __init__(self) -> None:
        self._subs: dict[str, list[Callback]] = {}
        self._lock = threading.Lock()

    def subscribe(self, event_type: str, callback: Callback) -> Callable[[], None]:
        """Suscribe ``callback`` a ``event_type`` (o ``"*"``). Devuelve la función para desuscribir."""
        with self._lock:
            self._subs.setdefault(event_type, []).append(callback)

        def unsubscribe() -> None:
            with self._lock:
                lst = self._subs.get(event_type, [])
                if callback in lst:
                    lst.remove(callback)
        return unsubscribe

    def publish(self, event: Event) -> None:
        with self._lock:
            targets = list(self._subs.get(event.type, ())) + list(self._subs.get(WILDCARD, ()))
        for cb in targets:
            try:
                cb(event)
            except Exception:
                # Un suscriptor que falla nunca debe tumbar al publicador.
                log.exception("Error en un suscriptor de %s", event.type)

    def emit(self, event_type: str, agent_id: str | None = None,
             task_id: int | None = None, **payload: Any) -> Event:
        """Atajo para crear y publicar un evento."""
        ev = Event(type=event_type, payload=payload, agent_id=agent_id, task_id=task_id)
        self.publish(ev)
        return ev

    def persist_to(self, store: Any) -> Callable[[], None]:
        """Guarda en ``store`` todos los eventos salvo los efímeros."""
        def _save(ev: Event) -> None:
            if ev.type not in EPHEMERAL:
                store.insert_event(ev)
        return self.subscribe(WILDCARD, _save)
