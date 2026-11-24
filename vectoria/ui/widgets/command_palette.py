"""Paleta de comandos (Ctrl+K): búsqueda difusa simple sobre acciones."""
from __future__ import annotations

from typing import Callable

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QKeyEvent
from PyQt6.QtWidgets import QDialog, QLineEdit, QListWidget, QListWidgetItem, QVBoxLayout, QWidget

Command = tuple[str, str, Callable[[], None]]  # (título, atajo, acción)


def _matches(query: str, text: str) -> bool:
    """Coincidencia difusa: las letras de ``query`` aparecen en orden en ``text``."""
    it = iter(text.lower())
    return all(ch in it for ch in query.lower() if not ch.isspace())


class CommandPalette(QDialog):
    def __init__(self, commands: list[Command], parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("Paleta de comandos")
        self.setModal(True)
        self.resize(520, 380)
        self.commands = commands
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 12)
        self.search = QLineEdit()
        self.search.setObjectName("Search")
        self.search.setPlaceholderText("Buscar comando…")
        self.search.textChanged.connect(self._filter)
        self.search.installEventFilter(self)
        lay.addWidget(self.search)
        self.list = QListWidget()
        self.list.itemActivated.connect(self._run)
        lay.addWidget(self.list, 1)
        self._filter("")

    def _filter(self, q: str) -> None:
        self.list.clear()
        for title, shortcut, action in self.commands:
            if _matches(q, title):
                item = QListWidgetItem(f"{title}" + (f"    {shortcut}" if shortcut else ""))
                item.setData(Qt.ItemDataRole.UserRole, action)
                self.list.addItem(item)
        if self.list.count():
            self.list.setCurrentRow(0)

    def eventFilter(self, obj, ev) -> bool:  # noqa: N802
        if obj is self.search and isinstance(ev, QKeyEvent) and ev.type() == QKeyEvent.Type.KeyPress:
            if ev.key() in (Qt.Key.Key_Down, Qt.Key.Key_Up):
                row = self.list.currentRow() + (1 if ev.key() == Qt.Key.Key_Down else -1)
                self.list.setCurrentRow(max(0, min(self.list.count() - 1, row)))
                return True
            if ev.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                item = self.list.currentItem()
                if item:
                    self._run(item)
                return True
        return super().eventFilter(obj, ev)

    def _run(self, item: QListWidgetItem) -> None:
        action = item.data(Qt.ItemDataRole.UserRole)
        self.accept()
        if action:
            action()
