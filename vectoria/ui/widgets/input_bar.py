"""Barra de entrada: texto multilínea, Enter envía, Shift+Enter salto de línea."""
from __future__ import annotations

from PyQt6.QtCore import QSize, QStringListModel, Qt, pyqtSignal
from PyQt6.QtGui import QKeyEvent, QTextCursor
from PyQt6.QtWidgets import (QCompleter, QFrame, QHBoxLayout, QPlainTextEdit, QPushButton,
                             QWidget)

from .common import button, icon
from ...providers.native_commands import commands_for

SLASH_COMMANDS = {
    "/cadena": "Claude planifica → Codex implementa → Claude revisa (requiere aprobación)",
    "/demo": "Equipo simulado trabajando (sin gastar tokens)",
    "/plan": "Muestra el plan actual del orquestador",
    "/detener": "Detiene a todos los agentes",
    "/equipo": "Muestra el estado del equipo",
    "/coste": "Muestra el gasto API y los tokens CLI de hoy",
    "/modelo": "Ver o cambiar el modelo: /modelo @claude opus",
    "/esfuerzo": "Nivel de razonamiento (Claude Code, Codex, Anthropic): /esfuerzo @chatgpt high",
    "/limpiar": "Limpia la vista del chat",
}


class Composer(QPlainTextEdit):
    submitted = pyqtSignal()

    MIN_LINES = 1
    MAX_LINES = 8

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("Composer")
        self.setPlaceholderText("Escribe…  @agente · //skill · /comando   (Enter envía · Shift+Enter nueva línea)")
        self.setTabChangesFocus(True)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.document().contentsChanged.connect(self._fit_height)
        self._fit_height()
        # Autocompletado de @agentes y /comandos.
        self._agents: list[str] = []
        self._skills: list[str] = []
        self._provider = ""
        self._providers: dict[str, str] = {}
        self._model = QStringListModel(self)
        self.completer = QCompleter(self._model, self)
        self.completer.setWidget(self)
        self.completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.completer.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        self.completer.activated.connect(self._insert_completion)

    def set_agents(self, agent_ids: list[str]) -> None:
        self._agents = list(agent_ids)

    def set_context(self, provider: str, skills: list[str], providers: dict[str, str]):
        self._provider, self._skills, self._providers = provider, skills, providers

    def _current_word(self) -> str:
        tc = self.textCursor()
        text = tc.block().text()[:tc.positionInBlock()]
        return text.split()[-1] if text and not text[-1].isspace() else ""

    def _insert_completion(self, completion: str) -> None:
        completion = completion.split(" · ", 1)[0]
        word = self._current_word()
        tc = self.textCursor()
        tc.movePosition(QTextCursor.MoveOperation.Left, QTextCursor.MoveMode.KeepAnchor, len(word))
        tc.insertText(completion + " ")
        self.setTextCursor(tc)

    def _update_completer(self) -> None:
        word = self._current_word()
        if word.startswith("@"):
            items = [f"@{a}" for a in self._agents]
        elif word.startswith('//'):
            items = ['//' + name for name in self._skills]
        elif word.startswith('/'):
            parts = self.toPlainText().strip().split()
            mention = parts[0][1:] if parts and parts[0].startswith('@') else ''
            provider = self._providers.get(mention, self._provider)
            commands = {**SLASH_COMMANDS, **commands_for(provider)}
            items = [f'{name} · {description}' for name, description in commands.items()]
        else:
            self.completer.popup().hide()
            return
        self._model.setStringList(items)
        self.completer.setCompletionPrefix(word)
        if self.completer.completionCount() == 0 or \
                (self.completer.completionCount() == 1 and self.completer.currentCompletion() == word):
            self.completer.popup().hide()
            return
        rect = self.cursorRect()
        rect.setWidth(min(650, max(320, self.width())))
        self.completer.complete(rect)

    def keyPressEvent(self, e: QKeyEvent) -> None:  # noqa: N802 (API de Qt)
        popup = self.completer.popup()
        if popup.isVisible() and e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter,
                                             Qt.Key.Key_Tab, Qt.Key.Key_Escape):
            if e.key() == Qt.Key.Key_Escape:
                popup.hide()
                return
            idx = popup.currentIndex()
            choice = idx.data() if idx.isValid() else self.completer.currentCompletion()
            popup.hide()
            if choice:
                self._insert_completion(choice)
            return
        if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if e.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                self.insertPlainText("\n")
            else:
                self.submitted.emit()
            return
        super().keyPressEvent(e)
        if e.text() or e.key() == Qt.Key.Key_Backspace:
            self._update_completer()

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
