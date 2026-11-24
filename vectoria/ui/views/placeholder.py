"""Vista vacía con título y explicación (para secciones aún no implementadas)."""
from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QFrame, QVBoxLayout, QWidget

from ..widgets.common import label


class PlaceholderView(QWidget):
    def __init__(self, title: str, subtitle: str, body: str, phase: str,
                 parent: QWidget | None = None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(32, 28, 32, 28)
        lay.setSpacing(6)
        lay.addWidget(label(title, "H1"))
        lay.addWidget(label(subtitle, "Muted", wrap=True))
        lay.addSpacing(18)
        card = QFrame()
        card.setObjectName("Card")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(20, 18, 20, 18)
        cl.addWidget(label(phase, "Accent"))
        body_lb = label(body, "Muted", wrap=True)
        body_lb.setTextFormat(Qt.TextFormat.MarkdownText)
        cl.addWidget(body_lb)
        lay.addWidget(card)
        lay.addStretch()
