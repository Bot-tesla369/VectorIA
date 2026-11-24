"""Visor de diff de solo lectura con resaltado propio (sin verdes: paleta roja)."""
from __future__ import annotations

from PyQt6.QtGui import QColor, QFont, QSyntaxHighlighter, QTextCharFormat
from PyQt6.QtWidgets import QPlainTextEdit, QWidget

from .. import theme as T


def _fmt(fg: str, bg: str | None = None, bold: bool = False) -> QTextCharFormat:
    f = QTextCharFormat()
    f.setForeground(QColor(fg))
    if bg:
        f.setBackground(QColor(bg))
    if bold:
        f.setFontWeight(QFont.Weight.Bold)
    return f


class DiffHighlighter(QSyntaxHighlighter):
    ADD = _fmt("#ffd0d6", "#2a0610")
    DEL = _fmt(T.MUTED, "#141414")
    HUNK = _fmt(T.AMBER)
    FILE = _fmt(T.ACCENT, bold=True)

    def highlightBlock(self, text: str) -> None:  # noqa: N802
        if text.startswith(("+++", "---", "diff --git")):
            self.setFormat(0, len(text), self.FILE)
        elif text.startswith("@@"):
            self.setFormat(0, len(text), self.HUNK)
        elif text.startswith("+"):
            self.setFormat(0, len(text), self.ADD)
        elif text.startswith("-"):
            self.setFormat(0, len(text), self.DEL)


class DiffView(QPlainTextEdit):
    def __init__(self, text: str = "", parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("Code")
        self.setReadOnly(True)
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self._hl = DiffHighlighter(self.document())
        self.setPlainText(text or "(sin cambios)")
