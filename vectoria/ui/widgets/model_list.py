"""Desplegable de modelos de un proveedor, compartido por «Agentes» y el chat."""
from __future__ import annotations

from typing import Callable

from PyQt6.QtWidgets import QComboBox

from ...providers import api_models
from ...providers.registry import ProviderRegistry
from ..worker import run_async

_asked: set[tuple[int, str]] = set()        # listas ya pedidas en esta ejecución


def model_value(combo: QComboBox) -> str:
    if combo.isEditable():
        return combo.currentText().strip()
    return str(combo.currentData() or "")


def fill_models(combo: QComboBox, registry: ProviderRegistry, pid: str, select: str,
                refresh: Callable[[], None]) -> None:
    """Lista cerrada; solo se puede escribir si el proveedor no ofrece ningún modelo.

    ``refresh`` se llama cuando llega el listado del proveedor.
    """
    cfg = registry.get(pid)
    names = api_models.choices(cfg) if cfg else []
    if select and select not in names:
        names.insert(0, select)
    blocked = combo.blockSignals(True)
    combo.clear()
    combo.setEditable(not names)
    combo.setMaxVisibleItems(20)
    combo.setToolTip("")
    if names:
        if not select:
            combo.addItem("Elige un modelo…", "")
        for name in names:
            combo.addItem(name, name)
        combo.setCurrentIndex(max(0, combo.findData(select)))
    else:
        combo.lineEdit().setPlaceholderText("Guarda la clave en APIs para ver los modelos")
    combo.blockSignals(blocked)

    key = (id(registry), pid)
    if cfg is None or cfg.type in ("cli", "mock") or key in _asked or not registry.has_key(pid):
        return
    _asked.add(key)

    def done(count: int) -> None:
        if count:
            refresh()

    def fail(error: Exception) -> None:
        _asked.discard(key)                 # se reintenta al volver a abrir
        combo.setToolTip(f"No se pudo obtener la lista: {error}")

    run_async(lambda: api_models.refresh(registry, pid), done, fail)
