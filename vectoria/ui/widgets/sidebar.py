"""Barra lateral izquierda: marca, proyecto, árbol de archivos y navegación."""
from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import QDir, QModelIndex, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QFileSystemModel
from PyQt6.QtWidgets import (QAbstractItemView, QFrame, QMenu, QPushButton,
                             QTreeView, QVBoxLayout, QWidget)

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

# Carpetas que no tiene sentido mostrar en el árbol.
_HIDDEN_DIRS = {".git", "__pycache__", "node_modules", ".venv", "venv", ".mypy_cache"}


class FileTree(QTreeView):
    """Árbol de solo lectura del proyecto."""

    file_activated = pyqtSignal(str)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.model_ = QFileSystemModel(self)
        self.model_.setReadOnly(True)
        self.model_.setFilter(QDir.Filter.AllDirs | QDir.Filter.Files | QDir.Filter.NoDotAndDotDot
                              | QDir.Filter.Hidden)
        self.model_.setNameFilterDisables(False)
        self.setModel(self.model_)
        for col in (1, 2, 3):
            self.setColumnHidden(col, True)
        self.setHeaderHidden(True)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setDragEnabled(False)
        self.setAnimated(False)
        self.setIndentation(14)
        self.setIconSize(QSize(16, 16))
        self.activated.connect(self._on_activated)
        self.clicked.connect(self._on_activated)
        self.model_.directoryLoaded.connect(self._hide_noise)
        self._root = ""

    def set_root(self, path: str | None) -> None:
        if not path:
            self.setVisible(False)
            return
        self._root = path
        idx = self.model_.setRootPath(path)
        self.setRootIndex(idx)
        self.setVisible(True)

    def _hide_noise(self, directory: str) -> None:
        parent = self.model_.index(directory)
        for row in range(self.model_.rowCount(parent)):
            idx = self.model_.index(row, 0, parent)
            if self.model_.fileName(idx) in _HIDDEN_DIRS:
                self.setRowHidden(row, parent, True)

    def _on_activated(self, idx: QModelIndex) -> None:
        if not self.model_.isDir(idx):
            self.file_activated.emit(self.model_.filePath(idx))


class Sidebar(QFrame):
    navigate = pyqtSignal(str)
    open_project = pyqtSignal()
    project_selected = pyqtSignal(int)
    file_activated = pyqtSignal(str)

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

        lay.addWidget(label("PROYECTO", "Section"))
        self.project_btn = QPushButton("Sin proyecto  ▾")
        self.project_btn.setObjectName("ProjectButton")
        self.project_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.project_menu = QMenu(self)
        self.project_btn.clicked.connect(self._show_project_menu)
        lay.addWidget(self.project_btn)

        self.files_toggle = button("▸  Archivos", "SectionToggle", checkable=True)
        self.files_toggle.toggled.connect(self._toggle_files)
        lay.addWidget(self.files_toggle)
        self.tree = FileTree()
        self.tree.file_activated.connect(self.file_activated.emit)
        self.tree.setVisible(False)
        lay.addWidget(self.tree, 1)

        # Relleno que ocupa el espacio libre cuando el árbol está plegado.
        self._filler = QWidget()
        lay.addWidget(self._filler, 1)

        lay.addSpacing(6)
        self.nav_btns: dict[str, QPushButton] = {}
        for key, text, ic in NAV_ITEMS:
            b = button(f"  {text}", "NavButton", icon_name=ic, checkable=True)
            b.clicked.connect(lambda _=False, k=key: self.navigate.emit(k))
            self.nav_btns[key] = b
            lay.addWidget(b)
        self._project_path: str | None = None

    # ----------------------------------------------------------- proyectos
    def set_projects(self, projects: list, current_id: int | None) -> None:
        self.project_menu.clear()
        current = None
        for p in projects:
            act = self.project_menu.addAction(p["name"])
            act.setToolTip(p["path"])
            act.triggered.connect(lambda _=False, pid=p["id"]: self.project_selected.emit(pid))
            if p["id"] == current_id:
                current = p
        if projects:
            self.project_menu.addSeparator()
        self.project_menu.addAction("Abrir carpeta…").triggered.connect(self.open_project.emit)
        if current is not None:
            self.project_btn.setText(f"{current['name']}  ▾")
            self.project_btn.setToolTip(current["path"])
            self._project_path = current["path"]
        else:
            self.project_btn.setText("Sin proyecto  ▾")
            self.project_btn.setToolTip("Abre una carpeta para empezar")
            self._project_path = None
        self._toggle_files(self.files_toggle.isChecked())

    def _show_project_menu(self) -> None:
        self.project_menu.setMinimumWidth(self.project_btn.width())
        self.project_menu.popup(self.project_btn.mapToGlobal(self.project_btn.rect().bottomLeft()))

    def _toggle_files(self, on: bool) -> None:
        self.files_toggle.setText(("▾" if on else "▸") + "  Archivos")
        show = on and bool(self._project_path) and Path(self._project_path).is_dir()
        if show:
            self.tree.set_root(self._project_path)
        self.tree.setVisible(show)
        self._filler.setVisible(not show)

    def set_active(self, key: str) -> None:
        for k, b in self.nav_btns.items():
            b.setChecked(k == key)
