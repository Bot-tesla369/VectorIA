"""Vista de chat: selector de agente/modelo, mensajes con Markdown y streaming."""
from __future__ import annotations

import time

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QTextDocument
from PyQt6.QtWidgets import (QComboBox, QFrame, QHBoxLayout, QLabel, QScrollArea, QSizePolicy,
                             QVBoxLayout, QWidget)

from ...providers.registry import ProviderRegistry
from .. import theme as T
from ..widgets.common import clear_layout, label, button
from ..widgets.model_list import fill_models, model_value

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
    """Selector rápido: agente activo y su proveedor/modelo (se guarda en su AGENT.md)."""

    agent_changed = pyqtSignal(str)
    native_command = pyqtSignal(str, str)
    model_changed = pyqtSignal(str, str, str)  # agente, proveedor, modelo

    def __init__(self, registry: ProviderRegistry, parent: QWidget | None = None):
        super().__init__(parent)
        self.registry = registry
        lay = QHBoxLayout(self)
        lay.setContentsMargins(28, 10, 28, 4)
        lay.setSpacing(8)
        self.dot = label("●", "H3")
        lay.addWidget(self.dot)
        self.agent = QComboBox()
        self.agent.setMinimumWidth(170)
        self.agent.currentIndexChanged.connect(self._agent_changed)
        lay.addWidget(self.agent)
        lay.addWidget(label("·", "Dim"))
        self.provider = QComboBox()
        self.provider.setMinimumWidth(190)
        self.provider.currentIndexChanged.connect(self._provider_changed)
        lay.addWidget(self.provider)
        self.model = QComboBox()
        self.model.setMinimumWidth(240)
        self.model.activated.connect(lambda _i: self._emit_model())
        lay.addWidget(self.model)
        self.hint = label("", "Dim")
        lay.addWidget(self.hint)
        self.native_button = button('Configurar /model', 'Ghost')
        self.native_button.clicked.connect(lambda: self.native_command.emit(self.current_agent(), '/model'))
        lay.addWidget(self.native_button)
        lay.addStretch()
        self._loading = False
        self._agents: dict[str, object] = {}

    def load(self, agents: list, active: str) -> None:
        """``agents``: lista de ``AgentDef``."""
        self._loading = True
        self._agents = {a.id: a for a in agents}
        self.agent.clear()
        for a in agents:
            self.agent.addItem(f"{a.name}  (@{a.id})", a.id)
        idx = self.agent.findData(active)
        self.agent.setCurrentIndex(max(0, idx))
        self._loading = False
        self._show_agent()

    def _show_agent(self) -> None:
        a = self._agents.get(self.current_agent())
        self._loading = True
        self.provider.clear()
        current = self.registry.get(a.provider) if a is not None else None
        # El selector está oculto para agentes CLI. Consultar claves aquí abriría el llavero.
        cli = current is not None and current.enabled and current.type == "cli"
        offered = [current] if cli else self.registry.selectable()
        if current is not None and current not in offered:
            offered = [*offered, current]      # el que ya usa el agente siempre se muestra
        for cfg in offered:
            if not cfg.enabled:
                continue
            suffix = "" if self.registry.has_key(cfg.id) else "  (sin clave)"
            self.provider.addItem(f"{cfg.name}{suffix}", cfg.id)
        if a is not None:
            self.dot.setStyleSheet(f"color: {a.color};")
            idx = self.provider.findData(a.provider)
            self.provider.setCurrentIndex(max(0, idx))
            self._fill_models(a.model)
        self._loading = False
        self._update_hint()

    def _fill_models(self, model: str) -> None:
        provider = self.provider.currentData() or ""
        fill_models(self.model, self.registry, provider, model,
                    lambda: self._models_ready(provider))
        line = self.model.lineEdit()
        if line is not None and not line.property("wired"):
            line.setProperty("wired", True)
            line.editingFinished.connect(self._emit_model)

    def _models_ready(self, provider: str) -> None:
        if self.current_provider() == provider:
            self._fill_models(self.current_model())

    def _agent_changed(self) -> None:
        if self._loading:
            return
        self._show_agent()
        self.agent_changed.emit(self.current_agent())

    def _provider_changed(self) -> None:
        if self._loading:
            return
        cfg = self.registry.get(self.current_provider())
        self._fill_models(cfg.default_model if cfg else "")
        self._emit_model()

    def _emit_model(self) -> None:
        if self._loading:
            return
        a = self._agents.get(self.current_agent())
        if a is None:
            return
        self._update_hint()
        if (a.provider, a.model) != (self.current_provider(), self.current_model()):
            self.model_changed.emit(a.id, self.current_provider(), self.current_model())

    def _update_hint(self) -> None:
        cfg = self.registry.get(self.provider.currentData() or "")
        if cfg is None:
            self.hint.setText("")
            return
        cli = cfg.type == 'cli'
        self.model.setVisible(not cli)
        self.provider.setVisible(not cli)
        self.native_button.setVisible(cli)
        agent = self._agents.get(self.current_agent())
        chosen = [agent.model or 'default', agent.extra.get('effort', '')] if agent else []
        self.hint.setText(' · '.join(['CLI', *filter(None, chosen)]) if cli else
                          (f"región {cfg.region}" if cfg.region != "CN" else "⚠ región CN"))
        self.hint.setStyleSheet(f"color: {T.AMBER};" if cfg.region == "CN" else "")

    def current_agent(self) -> str:
        return self.agent.currentData() or ""

    def current_provider(self) -> str:
        return self.provider.currentData() or ""

    def current_model(self) -> str:
        return model_value(self.model)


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
        self._previous_segments: dict[str, list[str]] = {}
        self._dirty: set[str] = set()
        self._flush = QTimer(self)
        self._flush.setInterval(STREAM_FLUSH_MS)
        self._flush.timeout.connect(self._flush_streams)
        self.show_welcome()

    def show_welcome(self) -> None:
        self.add_message(
            "system", "VectorIA",
            "**Bienvenido.** Lo que escribas va al agente activo (arriba). Con el "
            "**Orquestador** activo, tu petición se divide en tareas que el equipo ejecuta en "
            "paralelo y un revisor valida; `@id` habla con un agente concreto.\n\n"
            "- `/demo` muestra un equipo simulado trabajando, sin gastar tokens.\n"
            "- `/plan` resume el plan actual; las aprobaciones salen en el panel derecho.\n"
            "- Configura tus claves en **APIs** (se guardan en el llavero del sistema).\n"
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

    def pause_stream(self, request_id: str) -> None:
        """Cierra el tramo anterior al envío y deja el siguiente al pie del chat."""
        self._dirty.discard(request_id)
        bubble = self.streams.pop(request_id, None)
        if bubble is None:
            return
        if bubble.text.strip():
            self._previous_segments.setdefault(request_id, []).append(bubble.text)
            bubble.set_text(bubble.text.strip())
            bubble.set_footer("")
        else:
            self.inner_lay.removeWidget(bubble)
            bubble.hide()
            bubble.deleteLater()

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
                      color: str | None = None, error: str | None = None,
                      *, delegated: bool = False) -> None:
        for previous in self._previous_segments.pop(request_id, []):
            if text.lstrip().startswith(previous.strip()):
                text = text.lstrip()[len(previous.strip()):].lstrip()
        if delegated and not text.strip():
            self.pause_stream(request_id)
            self._previous_segments.pop(request_id, None)
            return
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

    def add_tool_line(self, text: str, ok: bool, request_id: str | None = None) -> None:
        """Llamada a herramienta plegada en una línea («🔧 remember … ✓»).

        Se coloca justo antes de la burbuja en curso de esa petición.
        """
        sb = self.scroll.verticalScrollBar()
        self._stick = sb.value() >= sb.maximum() - 24
        lb = label(f"🔧 {text} {'✓' if ok else '✗'}", "Dim")
        lb.setTextFormat(Qt.TextFormat.PlainText)
        lb.setContentsMargins(14, 0, 0, 0)
        bubble = self.streams.get(request_id or "")
        idx = self.inner_lay.indexOf(bubble) if bubble is not None else -1
        self.inner_lay.insertWidget(idx if idx >= 0 else self.inner_lay.count() - 1, lb)

    def clear(self) -> None:
        self.streams.clear()
        self._previous_segments.clear()
        self._dirty.clear()
        clear_layout(self.inner)
        self.inner_lay.addStretch()

    def _stick_bottom(self, _min: int, maximum: int) -> None:
        if self._stick:
            self.scroll.verticalScrollBar().setValue(maximum)
