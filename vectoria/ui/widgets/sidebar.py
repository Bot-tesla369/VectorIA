"""Barra lateral izquierda: marca, lista de proyectos y navegación."""
from __future__ import annotations

from PyQt6.QtCore import Qt, QUrl, pyqtSignal
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import (QFrame, QListWidget, QListWidgetItem, QMenu, QPushButton,
                             QVBoxLayout, QWidget)

from ... import __version__
from .common import button, label

# (clave de vista, texto, icono)
NAV_ITEMS = [
    ("agents", "Agentes", "agents"),
    ("skills", "Skills", "skills"),
    ("mcp", "MCP", "plugins"),
    ("plugins", "Plugins", "plugins"),
    ("providers", "APIs", "api"),
    ("audit", "Auditoría", "audit"),
    ("settings", "Ajustes", "settings"),
]

class Sidebar(QFrame):
    navigate = pyqtSignal(str)
    open_project = pyqtSignal()
    project_selected = pyqtSignal(int)
    project_removed = pyqtSignal(int)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("Sidebar")
        self.setFixedWidth(240)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 18, 12, 14)
        lay.setSpacing(4)

        lay.addWidget(label("VectorIA", "Brand"))
        lay.addWidget(label(f"EQUIPO DE IA · {__version__}", "BrandSub"))
        lay.addSpacing(14)

        lay.addWidget(label("PROYECTOS", "Section"))
        self.projects = QListWidget()
        self.projects.setMinimumHeight(0)
        self.projects.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.projects.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.projects.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.projects.customContextMenuRequested.connect(self._project_menu)
        self.projects.itemClicked.connect(self._select)
        self.projects.itemActivated.connect(self._select)
        lay.addWidget(self.projects, 1)
        add = button("+ Añadir proyecto", "Ghost")
        add.clicked.connect(lambda _=False: self.open_project.emit())
        lay.addWidget(add)

        lay.addSpacing(6)
        self.nav_btns: dict[str, QPushButton] = {}
        for key, text, ic in NAV_ITEMS:
            b = button(f"  {text}", "NavButton", icon_name=ic, checkable=True)
            b.clicked.connect(lambda _=False, k=key: self.navigate.emit(k))
            self.nav_btns[key] = b
            lay.addWidget(b)
        self._current: int | None = None

    # ----------------------------------------------------------- proyectos
    def set_projects(self, projects: list, current_id: int | None) -> None:
        self._current = current_id
        self.projects.clear()
        for p in projects:
            item = QListWidgetItem(p["name"])
            item.setToolTip(p["path"])
            item.setData(Qt.ItemDataRole.UserRole, p["id"])
            self.projects.addItem(item)
            if p["id"] == current_id:
                self.projects.setCurrentItem(item)

    def _select(self, item: QListWidgetItem) -> None:
        pid = item.data(Qt.ItemDataRole.UserRole)
        if pid != self._current:        # repetir clic no reinicia la conversación
            self.project_selected.emit(pid)

    def _project_menu(self, pos) -> None:
        item = self.projects.itemAt(pos)
        if item is None:
            return
        pid, path = item.data(Qt.ItemDataRole.UserRole), item.toolTip()
        menu = QMenu(self)
        menu.addAction("Abrir carpeta").triggered.connect(
            lambda _=False: QDesktopServices.openUrl(QUrl.fromLocalFile(path)))
        menu.addAction("Quitar de la lista").triggered.connect(
            lambda _=False: self.project_removed.emit(pid))
        menu.exec(self.projects.viewport().mapToGlobal(pos))

    def set_active(self, key: str) -> None:
        for k, b in self.nav_btns.items():
            b.setChecked(k == key)
