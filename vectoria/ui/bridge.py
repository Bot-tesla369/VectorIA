"""Puente entre el ``EventBus`` del core y las señales Qt.

Los eventos pueden publicarse desde cualquier hilo; la señal se entrega en el
hilo de la UI (conexión en cola automática), así que los widgets nunca se
tocan desde hilos de trabajo.
"""
from __future__ import annotations

from PyQt6.QtCore import QObject, pyqtSignal

from ..events import WILDCARD, Event, EventBus


class QtBridge(QObject):
    event = pyqtSignal(object)  # Event

    def __init__(self, bus: EventBus, parent: QObject | None = None):
        super().__init__(parent)
        self.bus = bus
        self._unsubscribe = bus.subscribe(WILDCARD, self._forward)

    def _forward(self, ev: Event) -> None:
        self.event.emit(ev)

    def close(self) -> None:
        self._unsubscribe()
