"""Utilidades de widgets compartidas por toda la UI."""
from __future__ import annotations

from PyQt6.QtCore import QSize, Qt
from PyQt6.QtGui import QColor, QIcon, QPainter, QPixmap
from PyQt6.QtWidgets import QFrame, QLabel, QPushButton, QWidget

from .. import theme as T

# Nombre del icono en el tema del sistema → SVG propio de respaldo.
_THEME_NAMES = {
    "send": "document-send",
    "stop": "process-stop",
    "mic": "audio-input-microphone",
    "folder": "folder-open",
    "files": "document-multiple",
    "agents": "system-users",
    "skills": "bookmarks",
    "plugins": "plugins",
    "api": "network-connect",
    "audit": "security-high",
    "settings": "configure",
    "chat": "dialog-messages",
    "office": "view-grid",
    "tasks": "view-task",
    "panel-left": "sidebar-collapse-left",
    "panel-right": "sidebar-collapse-right",
    "check": "dialog-ok",
    "close": "window-close",
}

_cache: dict[str, QIcon] = {}


def icon(name: str, prefer_theme: bool = False) -> QIcon:
    """Icono por nombre corto.

    Por defecto usa nuestros SVG rojos (estética uniforme). Con ``prefer_theme``
    intenta primero el tema del sistema (Reversal-red-dark) y cae al SVG propio.
    """
    key = f"{name}:{prefer_theme}"
    if key in _cache:
        return _cache[key]
    fallback = QIcon(str(T.ASSETS_DIR / "icons" / f"{name}.svg"))
    if prefer_theme and name in _THEME_NAMES and QIcon.hasThemeIcon(_THEME_NAMES[name]):
        ic = QIcon.fromTheme(_THEME_NAMES[name], fallback)
    else:
        ic = fallback
    _cache[key] = ic
    return ic


def label(text: str = "", obj: str | None = None, wrap: bool = False) -> QLabel:
    lb = QLabel(text)
    if obj:
        lb.setObjectName(obj)
    lb.setWordWrap(wrap)
    return lb


def button(text: str = "", obj: str | None = None, tip: str | None = None,
           icon_name: str | None = None, checkable: bool = False) -> QPushButton:
    b = QPushButton(text)
    if obj:
        b.setObjectName(obj)
    if tip:
        b.setToolTip(tip)
    if icon_name:
        b.setIcon(icon(icon_name))
        b.setIconSize(QSize(18, 18))
    b.setCheckable(checkable)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    return b


def separator() -> QFrame:
    f = QFrame()
    f.setObjectName("Separator")
    return f


def dot_pixmap(color: str, size: int = 10) -> QPixmap:
    """Círculo de color para indicadores de estado."""
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(color))
    p.drawEllipse(0, 0, size, size)
    p.end()
    return pm


def clear_layout(widget: QWidget) -> None:
    """Elimina todos los widgets hijos del layout de ``widget``."""
    lay = widget.layout()
    if lay is None:
        return
    while lay.count():
        item = lay.takeAt(0)
        w = item.widget()
        if w is not None:
            w.hide()
            w.setParent(None)
            w.deleteLater()
