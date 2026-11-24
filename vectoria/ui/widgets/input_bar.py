"""Barra de entrada: texto multilínea, Enter envía, Shift+Enter salto de línea."""
from __future__ import annotations

from PyQt6.QtCore import QSize, Qt, pyqtSignal
from PyQt6.QtGui import QKeyEvent
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QPlainTextEdit, QPushButton, QWidget

from .common import button, icon

SLASH_COMMANDS = {
    "/plan": "Muestra el plan actual del orquestador",
    "/detener": "Detiene a todos los agentes",
    "/equipo": "Muestra el estado del equipo",
    "/coste": "Muestra el coste de hoy",
    "/limpiar": "Limpia la vista del chat",
}


class Composer(QPlainTextEdit):
    submitted = pyqtSignal()

    MIN_LINES = 1
    MAX_LINES = 8

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("Composer")
        self.setPlaceholderText("Escribe…  @agente · /comando   (Enter envía · Shift+Enter nueva línea)")
        self.setTabChangesFocus(True)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.document().contentsChanged.connect(self._fit_height)
        self._fit_height()

    def keyPressEvent(self, e: QKeyEvent) -> None:  # noqa: N802 (API de Qt)
        if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if e.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                self.insertPlainText("\n")
            else:
                self.submitted.emit()
            return
        super().keyPressEvent(e)

    def _fit_height(self) -> None:
        # En QPlainTextEdit la altura del documento se mide en líneas.
        line_h = self.fontMetrics().lineSpacing()
        lines = max(self.MIN_LINES, min(self.MAX_LINES, int(self.document().size().height())))
        doc_margin = int(self.document().documentMargin() * 2)
        frame = self.frameWidth() * 2
        self.setFixedHeight(lines * line_h + doc_margin + frame + 20)  # 20 = padding del QSS
        self.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded if lines >= self.MAX_LINES
            else Qt.ScrollBarPolicy.ScrollBarAlwaysOff)


class InputBar(QFrame):
    """Emite ``send(text)`` al enviar y ``stop()`` al pulsar ⏹."""

    send = pyqtSignal(str)
    stop = pyqtSignal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("TopBar")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 12)
        lay.setSpacing(8)

        # Micrófono oculto hasta que exista un backend de dictado (Fase 6).
        self.mic_btn = QPushButton()
        self.mic_btn.setObjectName("Ghost")
        self.mic_btn.setIcon(icon("mic"))
        self.mic_btn.setIconSize(QSize(18, 18))
        self.mic_btn.setToolTip("Dictado (próximamente)")
        self.mic_btn.setVisible(False)
        lay.addWidget(self.mic_btn, 0, Qt.AlignmentFlag.AlignBottom)

        self.editor = Composer()
        self.editor.submitted.connect(self._submit)
        lay.addWidget(self.editor, 1)

        self.stop_btn = button("", "Danger", tip="Detener todo (Ctrl+.)", icon_name="stop")
        self.stop_btn.clicked.connect(self.stop.emit)
        lay.addWidget(self.stop_btn, 0, Qt.AlignmentFlag.AlignBottom)

        self.send_btn = button("Enviar", "Primary", tip="Enviar (Enter)")
        self.send_btn.clicked.connect(self._submit)
        lay.addWidget(self.send_btn, 0, Qt.AlignmentFlag.AlignBottom)

    def _submit(self) -> None:
        text = self.editor.toPlainText().strip()
        if not text:
            return
        self.editor.clear()
        self.send.emit(text)

    def focus(self) -> None:
        self.editor.setFocus()
