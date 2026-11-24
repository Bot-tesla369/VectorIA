"""Vista de auditoría: consulta de solo lectura de ``audit_log``."""
from __future__ import annotations

import json
import time

from PyQt6.QtWidgets import (QAbstractItemView, QHBoxLayout, QHeaderView, QTableWidget,
                             QTableWidgetItem, QVBoxLayout, QWidget)

from ...store import Store
from ..widgets.common import button, label

COLUMNS = ["Fecha", "Quién", "Acción", "Objetivo", "Resultado", "Detalle"]


class AuditView(QWidget):
    def __init__(self, store: Store, parent: QWidget | None = None):
        super().__init__(parent)
        self.store = store
        lay = QVBoxLayout(self)
        lay.setContentsMargins(32, 28, 32, 20)
        lay.setSpacing(6)
        head = QHBoxLayout()
        col = QVBoxLayout()
        col.addWidget(label("Auditoría", "H1"))
        col.addWidget(label("Registro de solo inserción de todo lo que hacen los agentes y la app.",
                            "Muted"))
        head.addLayout(col, 1)
        refresh = button("Actualizar", "Ghost")
        refresh.clicked.connect(self.refresh)
        head.addWidget(refresh)
        lay.addLayout(head)
        lay.addSpacing(10)

        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setAlternatingRowColors(True)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        hh.setStretchLastSection(True)
        lay.addWidget(self.table, 1)

    def refresh(self) -> None:
        rows = self.store.list_audit(limit=1000)
        self.table.setRowCount(len(rows))
        for r, row in enumerate(rows):
            try:
                detail = json.dumps(json.loads(row["detail_json"]), ensure_ascii=False)
            except (TypeError, ValueError):
                detail = row["detail_json"] or ""
            values = [time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(row["ts"])),
                      row["actor"], row["action"], row["target"] or "", row["result"] or "",
                      detail if detail != "{}" else ""]
            for c, v in enumerate(values):
                self.table.setItem(r, c, QTableWidgetItem(str(v)))

    def showEvent(self, e) -> None:  # noqa: N802
        super().showEvent(e)
        self.refresh()
