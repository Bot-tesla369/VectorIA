"""Panel derecho: estado del equipo y cola de aprobaciones."""
from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from ...providers.pricing import format_total, unpriced_note
from .. import theme as T
from .common import button, clear_layout, dot_pixmap, label, separator


class AgentRow(QFrame):
    def __init__(self, name: str, model: str, status: str, cost: float, unpriced: int = 0,
                 parent: QWidget | None = None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.setSpacing(8)
        self.dot = QLabel()
        self.dot.setPixmap(dot_pixmap(T.STATUS_COLORS.get(status, T.DIM)))
        self.dot.setToolTip(T.STATUS_NAMES.get(status, status))
        lay.addWidget(self.dot, 0, Qt.AlignmentFlag.AlignTop)
        col = QVBoxLayout()
        col.setSpacing(0)
        col.addWidget(label(name, "H3"))
        line = label(f"{model} · {format_total(cost, unpriced)} hoy", "Dim")
        if unpriced:
            line.setToolTip(f"Mínimo: {unpriced_note(unpriced)}.")
        col.addWidget(line)
        lay.addLayout(col, 1)


class RightPanel(QFrame):
    decide = pyqtSignal(int, bool)   # id de aprobación, aprobada
    view = pyqtSignal(int)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("RightPanel")
        self.setFixedWidth(270)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 18, 14, 14)
        lay.setSpacing(6)

        lay.addWidget(label("EQUIPO", "Section"))
        self.team_box = QWidget()
        QVBoxLayout(self.team_box).setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.team_box)
        self.set_team([])

        lay.addSpacing(8)
        lay.addWidget(separator())
        head = QHBoxLayout()
        head.addWidget(label("APROBACIONES", "Section"))
        head.addStretch()
        self.badge = label("0", "BadgeOff")
        head.addWidget(self.badge)
        lay.addLayout(head)
        self.approvals_box = QWidget()
        QVBoxLayout(self.approvals_box).setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.approvals_box)
        self.set_approvals([])
        lay.addStretch()

    def set_team(self, agents: list[dict]) -> None:
        clear_layout(self.team_box)
        box = self.team_box.layout()
        if not agents:
            box.addWidget(label("Aún no hay agentes. Créalos en «Agentes».", "Dim", wrap=True))
            return
        for a in agents:
            box.addWidget(AgentRow(a["name"], a.get("model", "—"), a.get("status", "idle"),
                                   a.get("cost", 0.0), a.get("unpriced", 0)))

    def set_approvals(self, items: list[dict]) -> None:
        clear_layout(self.approvals_box)
        n = len(items)
        self.badge.setText(str(n))
        self.badge.setObjectName("Badge" if n else "BadgeOff")
        self.badge.style().unpolish(self.badge)
        self.badge.style().polish(self.badge)
        box = self.approvals_box.layout()
        if not items:
            box.addWidget(label("Nada pendiente.", "Dim"))
            return
        for it in items:
            card = QFrame()
            card.setObjectName("AccentCard")
            cl = QVBoxLayout(card)
            cl.setContentsMargins(10, 8, 10, 8)
            cl.setSpacing(4)
            cl.addWidget(label(it.get("kind_name", it.get("kind", "")).upper(), "Section"))
            cl.addWidget(label(it.get("title", "Aprobación"), "H3", wrap=True))
            row = QHBoxLayout()
            row.setSpacing(4)
            view = button("Ver", "Ghost")
            view.clicked.connect(lambda _=False, i=it["id"]: self.view.emit(i))
            deny = button("Denegar", "Danger")
            deny.clicked.connect(lambda _=False, i=it["id"]: self.decide.emit(i, False))
            ok = button("Aprobar", "Primary")
            ok.clicked.connect(lambda _=False, i=it["id"]: self.decide.emit(i, True))
            row.addWidget(view)
            row.addStretch()
            row.addWidget(deny)
            row.addWidget(ok)
            cl.addLayout(row)
            box.addWidget(card)
