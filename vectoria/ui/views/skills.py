"""Vista «Skills»: catálogo, edición de SKILL.md, creación e importación."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (QFileDialog, QHBoxLayout, QInputDialog, QListWidget,
                             QListWidgetItem, QMessageBox, QPlainTextEdit, QSplitter, QVBoxLayout,
                             QWidget)

from ...agents.skills import SkillError, SkillRepository
from ...store import Store
from ..widgets.common import button, label


class SkillsView(QWidget):
    def __init__(self, repo: SkillRepository, store: Store, parent: QWidget | None = None):
        super().__init__(parent)
        self.repo = repo
        self.store = store
        self.current: str | None = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(32, 28, 32, 16)
        lay.setSpacing(6)
        lay.addWidget(label("Skills", "H1"))
        lay.addWidget(label("Instrucciones reutilizables con el formato de Claude Code "
                            "(skills/<nombre>/SKILL.md). Son solo texto: nunca se ejecutan. Al "
                            "agente solo le llega el nombre y la descripción; el resto lo carga "
                            "con use_skill.", "Muted", wrap=True))
        lay.addSpacing(8)
        split = QSplitter(Qt.Orientation.Horizontal)
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        self.list = QListWidget()
        self.list.currentItemChanged.connect(self._on_select)
        ll.addWidget(self.list, 1)
        new = button("＋ Nueva skill", "Ghost")
        new.clicked.connect(self.new_skill)
        ll.addWidget(new)
        imp = button("Importar carpeta…", "Ghost")
        imp.clicked.connect(self.import_skill)
        ll.addWidget(imp)
        left.setMaximumWidth(300)
        split.addWidget(left)
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(16, 0, 0, 0)
        self.editor = QPlainTextEdit()
        self.editor.setObjectName("Code")
        rl.addWidget(self.editor, 1)
        self.status = label("", "Dim", wrap=True)
        rl.addWidget(self.status)
        row = QHBoxLayout()
        row.addStretch()
        save = button("Guardar", "Primary")
        save.clicked.connect(self.save)
        row.addWidget(save)
        rl.addLayout(row)
        split.addWidget(right)
        split.setStretchFactor(1, 1)
        lay.addWidget(split, 1)

    def showEvent(self, e) -> None:  # noqa: N802
        super().showEvent(e)
        self.refresh(self.current)

    def refresh(self, select: str | None = None) -> None:
        skills = self.repo.list()
        self.list.blockSignals(True)
        self.list.clear()
        for s in skills:
            it = QListWidgetItem(s.name)
            it.setToolTip(s.description)
            it.setData(Qt.ItemDataRole.UserRole, s.name)
            self.list.addItem(it)
        for name, err in self.repo.errors.items():
            it = QListWidgetItem(f"⚠ {name}")
            it.setToolTip(err)
            self.list.addItem(it)
        self.list.blockSignals(False)
        target = select or (skills[0].name if skills else None)
        for i in range(self.list.count()):
            if self.list.item(i).data(Qt.ItemDataRole.UserRole) == target:
                self.list.setCurrentRow(i)
                return
        self.editor.clear()

    def _on_select(self, item: QListWidgetItem | None, _prev: Any = None) -> None:
        name = item.data(Qt.ItemDataRole.UserRole) if item else None
        skill = self.repo.get(name) if name else None
        if not skill:
            return
        self.current = name
        self.editor.setPlainText((skill.path / "SKILL.md").read_text(encoding="utf-8"))
        files = skill.support_files()
        self.status.setText(f"{skill.path}" + (f" · archivos: {', '.join(files)}" if files else ""))

    def save(self) -> None:
        if not self.current:
            return
        try:
            skill = self.repo.save_text(self.current, self.editor.toPlainText())
        except SkillError as e:
            QMessageBox.warning(self, "Skill", str(e))
            return
        self.store.audit("usuario", "skill.save", skill.name, "ok")
        self.status.setText("✓ Guardada")

    def new_skill(self) -> None:
        name, ok = QInputDialog.getText(self, "Nueva skill", "Nombre (minúsculas, sin espacios):")
        if not ok or not name.strip():
            return
        desc, ok = QInputDialog.getText(self, "Nueva skill", "Descripción (cuándo usarla):")
        if not ok:
            return
        try:
            skill = self.repo.create(name.strip(), desc.strip() or name.strip(),
                                     "# Instrucciones\n\nEscribe aquí la skill.")
        except SkillError as e:
            QMessageBox.warning(self, "Skill", str(e))
            return
        self.store.audit("usuario", "skill.create", skill.name, "ok")
        self.refresh(skill.name)

    def import_skill(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Carpeta de la skill (con SKILL.md)",
                                                str(Path.home()))
        if not path:
            return
        try:
            skill = self.repo.import_folder(Path(path))
        except SkillError as e:
            QMessageBox.warning(self, "Importar skill", str(e))
            return
        self.store.audit("usuario", "skill.import", skill.name, "ok", {"origen": path})
        self.refresh(skill.name)
