"""Vista de chat: lista de mensajes con Markdown."""
from __future__ import annotations

import time

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QTextDocument
from PyQt6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QScrollArea, QSizePolicy, QVBoxLayout,
                             QWidget)

from .. import theme as T
from ..widgets.common import clear_layout, label


_MD_FEATURES = (QTextDocument.MarkdownFeature.MarkdownDialectGitHub
                | QTextDocument.MarkdownFeature.MarkdownNoHTML)


def markdown_to_html(text: str) -> str:
    """Convierte Markdown a HTML con Qt, ignorando cualquier HTML crudo del texto.

    Así el contenido de un agente nunca puede inyectar HTML en la interfaz.
    """
    doc = QTextDocument()
    doc.setMarkdown(text, _MD_FEATURES)
    return doc.toHtml()


class MessageBubble(QFrame):
    """Un mensaje. ``author_type``: user | agent | system | coordination."""

    def __init__(self, author_type: str, author: str, content: str, color: str | None = None,
                 ts: float | None = None, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName({"user": "BubbleUser", "system": "BubbleSystem",
                            "coordination": "BubbleSystem"}.get(author_type, "Bubble"))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 10)
        lay.setSpacing(4)
        head = QHBoxLayout()
        name = label(author, "H3")
        if color:
            name.setStyleSheet(f"color: {color};")
        head.addWidget(name)
        head.addStretch()
        head.addWidget(label(time.strftime("%H:%M", time.localtime(ts or time.time())), "Dim"))
        lay.addLayout(head)

        body = QLabel(markdown_to_html(content))
        body.setObjectName("MsgBody")
        body.setTextFormat(Qt.TextFormat.RichText)
        body.setWordWrap(True)
        body.setOpenExternalLinks(False)
        body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse
                                     | Qt.TextInteractionFlag.LinksAccessibleByMouse)
        body.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        if author_type in ("system", "coordination"):
            body.setStyleSheet(f"color: {T.MUTED};")
        self.body = body
        lay.addWidget(body)


class ChatView(QWidget):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.inner = QWidget()
        self.inner_lay = QVBoxLayout(self.inner)
        self.inner_lay.setContentsMargins(28, 20, 28, 20)
        self.inner_lay.setSpacing(10)
        self.inner_lay.addStretch()
        self.scroll.setWidget(self.inner)
        lay.addWidget(self.scroll)
        self.scroll.verticalScrollBar().rangeChanged.connect(self._stick_bottom)
        self._stick = True
        self.show_welcome()

    def show_welcome(self) -> None:
        self.add_message(
            "system", "VectorIA",
            "**Bienvenido.** Escribe una petición abajo y el orquestador la repartirá entre tu "
            "equipo de agentes.\n\n"
            "- `@agente` habla directamente con un agente.\n"
            "- `/plan`, `/detener`, `/equipo`, `/coste`, `/limpiar` son comandos.\n"
            "- `Ctrl+K` abre la paleta de comandos; `Ctrl+1/2/3` cambia de vista.\n\n"
            "Fase 0: la conexión con proveedores llega en la Fase 1.")

    def add_message(self, author_type: str, author: str, content: str,
                    color: str | None = None, ts: float | None = None) -> MessageBubble:
        sb = self.scroll.verticalScrollBar()
        self._stick = sb.value() >= sb.maximum() - 24
        bubble = MessageBubble(author_type, author, content, color, ts)
        self.inner_lay.insertWidget(self.inner_lay.count() - 1, bubble)
        return bubble

    def clear(self) -> None:
        clear_layout(self.inner)
        self.inner_lay.addStretch()

    def _stick_bottom(self, _min: int, maximum: int) -> None:
        if self._stick:
            self.scroll.verticalScrollBar().setValue(maximum)
