"""Ejecutar funciones bloqueantes fuera del hilo de la UI y recibir el resultado por señal."""
from __future__ import annotations

import logging
from typing import Any, Callable

from PyQt6.QtCore import QObject, QRunnable, QThreadPool, pyqtSignal

log = logging.getLogger("vectoria.ui.worker")

_alive: set["_Task"] = set()   # evita que el recolector borre las señales antes de tiempo


class _Signals(QObject):
    done = pyqtSignal(object)
    failed = pyqtSignal(object)


class _Task(QRunnable):
    def __init__(self, fn: Callable[[], Any]):
        super().__init__()
        self.fn = fn
        self.signals = _Signals()
        self.setAutoDelete(False)

    def run(self) -> None:
        try:
            result = self.fn()
        except Exception as e:  # se entrega a la UI
            self.signals.failed.emit(e)
        else:
            self.signals.done.emit(result)


def run_async(fn: Callable[[], Any], on_done: Callable[[Any], None] | None = None,
              on_error: Callable[[Exception], None] | None = None) -> None:
    task = _Task(fn)
    _alive.add(task)

    def _finish(handler: Callable[[Any], None] | None, value: Any) -> None:
        _alive.discard(task)
        if handler:
            handler(value)
        elif isinstance(value, Exception):
            log.error("Tarea en segundo plano falló: %s", value)

    task.signals.done.connect(lambda v: _finish(on_done, v))
    task.signals.failed.connect(lambda e: _finish(on_error, e))
    QThreadPool.globalInstance().start(task)
