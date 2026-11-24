"""Vista de chat: selector de agente/modelo, mensajes con Markdown y streaming."""
from __future__ import annotations

import time

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QTextDocument
from PyQt6.QtWidgets import (QComboBox, QFrame, QHBoxLayout, QLabel, QScrollArea, QSizePolicy,
                             QVBoxLayout, QWidget)

from ...providers.registry import ProviderRegistry
from .. import theme as T
from ..widgets.common import clear_layout, label

_MD_FEATURES = (QTextDocument.MarkdownFeature.MarkdownDialectGitHub
                | QTextDocument.MarkdownFeature.MarkdownNoHTML)

STREAM_FLUSH_MS = 60


def markdown_to_html(text: str) -> str:
    """Convierte Markdown a HTML con Qt, ignorando cualquier HTML crudo del texto.

    Así el contenido de un agente nunca puede inyectar HTML en la interfaz.
    """
    doc = QTextDocument()
    doc.setMarkdown(text, _MD_FEATURES)
    return doc.toHtml()


class MessageBubble(QFrame):
    """Un mensaje. ``author_type``: user | agent | system | coordination | error."""

    def __init__(self, author_type: str, author: str, content: str, color: str | None = None,
                 ts: float | None = None, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName({"user": "BubbleUser", "system": "BubbleSystem",
                            "coordination": "BubbleSystem", "error": "AccentCard"}
                           .get(author_type, "Bubble"))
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

        body = QLabel()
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
        self.footer = label("", "Dim")
        self.footer.setVisible(False)
        lay.addWidget(self.footer)
        self.text = ""
        self.set_text(content)

    def set_text(self, text: str, cursor: bool = False) -> None:
        self.text = text
        self.body.setText(markdown_to_html(text + (" ▍" if cursor else "")))

    def set_footer(self, text: str) -> None:
        self.footer.setText(text)
        self.footer.setVisible(bool(text))


class TargetBar(QFrame):
    """Selector rápido del agente activo: proveedor y modelo."""

    changed = pyqtSignal(str, str)  # proveedor, modelo

    def __init__(self, registry: ProviderRegistry, parent: QWidget | None = None):
        super().__init__(parent)
        self.registry = registry
        lay = QHBoxLayout(self)
        lay.setContentsMargins(28, 10, 28, 4)
        lay.setSpacing(8)
        self.agent = label("● Asistente", "H3")
        self.agent.setStyleSheet(f"color: {T.ACCENT};")
        lay.addWidget(self.agent)
        lay.addWidget(label("1:1 ·", "Dim"))
        self.provider = QComboBox()
        self.provider.setMinimumWidth(190)
        self.provider.currentIndexChanged.connect(self._provider_changed)
        lay.addWidget(self.provider)
        self.model = QComboBox()
        self.model.setEditable(True)
        self.model.setMinimumWidth(240)
        self.model.currentTextChanged.connect(self._emit)
        lay.addWidget(self.model)
        self.hint = label("", "Dim")
        lay.addWidget(self.hint)
        lay.addStretch()
        self._loading = False

    def load(self, provider_id: str, model: str) -> None:
        self._loading = True
        self.provider.clear()
        for cfg in self.registry.all():
            if not cfg.enabled:
                continue
            suffix = "" if self.registry.has_key(cfg.id) else "  (sin clave)"
            self.provider.addItem(f"{cfg.name}{suffix}", cfg.id)
        idx = self.provider.findData(provider_id)
        self.provider.setCurrentIndex(max(0, idx))
        self._fill_models(model if idx >= 0 else "")
        self._loading = False
        self._update_hint()

    def _fill_models(self, model: str) -> None:
        cfg = self.registry.get(self.provider.currentData() or "")
        self.model.blockSignals(True)
        self.model.clear()
        if cfg:
            names = list(dict.fromkeys([m for m in [cfg.default_model, *cfg.suggested_models,
                                                    *cfg.pricing.keys()] if m]))
            self.model.addItems(names)
            self.model.setCurrentText(model or cfg.default_model)
        self.model.blockSignals(False)

    def _provider_changed(self) -> None:
        if self._loading:
            return
        self._fill_models("")
        self._emit()

    def _update_hint(self) -> None:
        cfg = self.registry.get(self.provider.currentData() or "")
        if cfg is None:
            self.hint.setText("")
            return
        region = f"región {cfg.region}"
        self.hint.setText(region if cfg.region != "CN" else "⚠ región CN")
        self.hint.setStyleSheet(f"color: {T.AMBER};" if cfg.region == "CN" else "")

    def _emit(self, *_: object) -> None:
        if self._loading:
            return
        self._update_hint()
        self.changed.emit(self.current_provider(), self.current_model())

    def current_provider(self) -> str:
        return self.provider.currentData() or ""

    def current_model(self) -> str:
        return self.model.currentText().strip()


class ChatView(QWidget):
    def __init__(self, registry: ProviderRegistry | None = None, parent: QWidget | None = None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.target: TargetBar | None = None
        if registry is not None:
            self.target = TargetBar(registry)
            lay.addWidget(self.target)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.inner = QWidget()
        self.inner_lay = QVBoxLayout(self.inner)
        self.inner_lay.setContentsMargins(28, 14, 28, 20)
        self.inner_lay.setSpacing(10)
        self.inner_lay.addStretch()
        self.scroll.setWidget(self.inner)
        lay.addWidget(self.scroll)
        self.scroll.verticalScrollBar().rangeChanged.connect(self._stick_bottom)
        self._stick = True
        # Streaming: burbujas por petición y repintado agrupado.
        self.streams: dict[str, MessageBubble] = {}
        self._dirty: set[str] = set()
        self._flush = QTimer(self)
        self._flush.setInterval(STREAM_FLUSH_MS)
        self._flush.timeout.connect(self._flush_streams)
        self.show_welcome()

    def show_welcome(self) -> None:
        self.add_message(
            "system", "VectorIA",
            "**Bienvenido.** Ahora mismo hablas 1:1 con el **Asistente**; elige arriba el "
            "proveedor y el modelo. El orquestador y el equipo llegan en las fases 2–3.\n\n"
            "- Configura tus claves en **APIs** (se guardan en KWallet).\n"
            "- `/detener` o `Ctrl+.` cancela la respuesta en curso; `/coste` muestra el gasto.\n"
            "- `Ctrl+K` abre la paleta de comandos; `Ctrl+1/2/3` cambia de vista.")

    def add_message(self, author_type: str, author: str, content: str,
                    color: str | None = None, ts: float | None = None) -> MessageBubble:
        sb = self.scroll.verticalScrollBar()
        self._stick = sb.value() >= sb.maximum() - 24
        bubble = MessageBubble(author_type, author, content, color, ts)
        self.inner_lay.insertWidget(self.inner_lay.count() - 1, bubble)
        return bubble

    # --------------------------------------------------------------- streaming
    def start_stream(self, request_id: str, author: str, color: str | None = None) -> MessageBubble:
        bubble = self.streams.get(request_id)
        if bubble is None:
            bubble = self.add_message("agent", author, "", color)
            bubble.set_text("", cursor=True)
            self.streams[request_id] = bubble
        return bubble

    def set_thinking(self, request_id: str, author: str, color: str | None = None) -> None:
        bubble = self.start_stream(request_id, author, color)
        if not bubble.text:
            bubble.set_footer("💭 Pensando…")

    def append_token(self, request_id: str, author: str, text: str,
                     color: str | None = None) -> None:
        bubble = self.start_stream(request_id, author, color)
        if not bubble.text:
            bubble.set_footer("")
        bubble.text += text
        self._dirty.add(request_id)
        if not self._flush.isActive():
            self._flush.start()

    def _flush_streams(self) -> None:
        sb = self.scroll.verticalScrollBar()
        self._stick = sb.value() >= sb.maximum() - 24
        for rid in list(self._dirty):
            b = self.streams.get(rid)
            if b is not None:
                b.set_text(b.text, cursor=True)
        self._dirty.clear()
        self._flush.stop()  # en reposo no hay temporizador activo

    def finish_stream(self, request_id: str, author: str, text: str, footer: str,
                      color: str | None = None, error: str | None = None) -> None:
        self._dirty.discard(request_id)
        if not self._dirty:
            self._flush.stop()
        bubble = self.streams.pop(request_id, None)
        if bubble is None and (text or not error):
            bubble = self.add_message("agent", author, text, color)
        if bubble is not None:
            bubble.set_text(text or ("*(sin texto)*" if not error else ""))
            bubble.set_footer(footer)
            if error and not text:
                bubble.setVisible(False)
        if error:
            self.add_message("error", "Error", error)

    def clear(self) -> None:
        self.streams.clear()
        self._dirty.clear()
        clear_layout(self.inner)
        self.inner_lay.addStretch()

    def _stick_bottom(self, _min: int, maximum: int) -> None:
        if self._stick:
            self.scroll.verticalScrollBar().setValue(maximum)
