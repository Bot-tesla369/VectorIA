"""Fondo translúcido en Linux/macOS y opaco en Windows 11; texto e iconos conservan su opacidad."""
from __future__ import annotations

import sys

from PyQt6.QtGui import QColor, QPainter
from PyQt6.QtWidgets import QWidget

BACKGROUND_OPACITY = 0.72


class GlassBackdrop(QWidget):
    def __init__(self, parent=None, *, objectName="Root"):
        super().__init__(parent, objectName=objectName)

    def paintEvent(self, event):
        painter = QPainter(self)
        # Source reemplaza el alfa en cada repintado, sin acumular opacidad.
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        opaque = sys.platform == "win32" or self.window().isFullScreen()
        opacity = 1.0 if opaque else BACKGROUND_OPACITY
        painter.fillRect(event.rect(), QColor.fromRgbF(0, 0, 0, opacity))
