"""Vista previa e importación declarativa; descarga y copia fuera del hilo gráfico."""
from __future__ import annotations

from typing import Callable
from pathlib import Path

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLineEdit, QListWidget,
                             QListWidgetItem, QFileDialog, QMessageBox, QCheckBox)

from ...plugins.importer import PluginManager, Source
from ..widgets.common import button, label
from ..worker import run_async


class PluginsView(QWidget):
    changed = pyqtSignal()

    def __init__(self, manager: PluginManager, chat_model: Callable[[], tuple[str, str]], parent=None):
        super().__init__(parent)
        self.manager, self.chat_model = manager, chat_model
        self.source: Source | None = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 18, 24, 18)
        layout.addWidget(label('Plugins y skills', 'H2'))
        layout.addWidget(label('Importa solo texto y configuración. Hooks, comandos y scripts no se '
                               'ejecutan. MCP se añade sin activar. Las actualizaciones conservan tus ediciones.',
                               'Muted', wrap=True))
        row = QHBoxLayout()
        self.url = QLineEdit()
        self.url.setPlaceholderText('https://github.com/dueño/repo.git o dueño/repo')
        row.addWidget(self.url)
        self.fetch_btn = button('Vincular GitHub', 'Primary')
        self.url.returnPressed.connect(lambda: self.inspect(self.url.text()))
        self.fetch_btn.clicked.connect(lambda: self.inspect(self.url.text()))
        row.addWidget(self.fetch_btn)
        self.folder_btn = button('Elegir carpeta…', 'Ghost')
        self.folder_btn.clicked.connect(self.choose_folder)
        row.addWidget(self.folder_btn)
        layout.addLayout(row)
        self.components = QListWidget()
        layout.addWidget(self.components)
        self.shared = QCheckBox('Compartir skills con los agentes de VectorIA')
        self.shared.setChecked(True)
        layout.addWidget(self.shared)
        self.install_btn = button('Instalar selección', 'Primary')
        self.install_btn.clicked.connect(self.install)
        layout.addWidget(self.install_btn)
        self.installed = QListWidget()
        layout.addWidget(self.installed)
        self.update_btn = button('↻ Actualizar selección', 'Primary')
        self.update_btn.clicked.connect(self.update)
        updates = QHBoxLayout()
        updates.addWidget(self.update_btn)
        self.update_all_btn = button('↻ Actualizar todos', 'Ghost')
        self.update_all_btn.clicked.connect(self.update_all)
        updates.addWidget(self.update_all_btn)
        layout.addLayout(updates)
        self.remove_btn = button('Quitar selección…', 'Ghost')
        self.remove_btn.clicked.connect(self.remove)
        layout.addWidget(self.remove_btn)
        self.status = label('', 'Muted', wrap=True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.status)
        self.refresh()

    def busy(self, value: bool):
        for w in (self.fetch_btn, self.folder_btn, self.install_btn, self.remove_btn, self.update_btn, self.update_all_btn, self.shared, self.url):
            w.setEnabled(not value)

    def fail(self, error):
        self.busy(False)
        self.status.setText(f'Error: {error}')

    def refresh(self):
        self.installed.clear()
        for record in self.manager.installed():
            item = QListWidgetItem(f'{record["origin"]} · {record.get("commit", "")[:8] or "local"}'
                                   f' · {len(record.get("skills", []))} skills')
            item.setData(Qt.ItemDataRole.UserRole, record['id'])
            self.installed.addItem(item)

    def choose_folder(self):
        folder = QFileDialog.getExistingDirectory(self, 'Carpeta del plugin o de skills')
        if folder:
            self.inspect(folder, local=True)

    def inspect(self, value: str, local=False):
        self.busy(True)
        self.status.setText('Leyendo componentes…')
        self.components.clear()
        if self.source:
            self.source.close()
            self.source = None

        def job():
            source = Source.folder(Path(value)) if local else Source.github(value)
            try:
                components, warnings = source.inspect()
                return source, components, warnings
            except Exception:
                source.close()
                raise

        def done(result):
            self.source, components, warnings = result
            for c in components:
                item = QListWidgetItem(f'{c.kind}: {c.name} — {c.id}')
                item.setData(Qt.ItemDataRole.UserRole, c.id)
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(Qt.CheckState.Checked if c.kind == "skill" else Qt.CheckState.Unchecked)
                self.components.addItem(item)
            self.busy(False)
            self.status.setText(f'{len(components)} componentes. Skills marcadas; revisa e instala la selección.\n' +
                                '\n'.join(warnings[:100]))
        run_async(job, done, self.fail)

    def install(self):
        if self.source is None:
            return
        selected = [self.components.item(i).data(Qt.ItemDataRole.UserRole)
                    for i in range(self.components.count())
                    if self.components.item(i).checkState() == Qt.CheckState.Checked]
        provider, model = self.chat_model()
        source = self.source
        shared = self.shared.isChecked()
        self.busy(True)
        def done(_):
            self.busy(False)
            self.refresh()
            self.changed.emit()
            self.status.setText('Instalado. MCP sigue sin activar; revisa las skills y los agentes.')
        run_async(lambda: self.manager.install(source, selected, provider, model, shared=shared), done, self.fail)

    def update(self):
        item = self.installed.currentItem()
        if item is None:
            self.status.setText('Selecciona una instalación para actualizarla desde su origen.')
            return
        ident = item.data(Qt.ItemDataRole.UserRole)
        self.busy(True)
        self.status.setText('Actualizando desde el origen; comprobando tus archivos…')
        def done(commit):
            self.busy(False)
            self.refresh()
            self.changed.emit()
            self.status.setText(f'Actualizado · {commit[:8] or "carpeta local"}. '
                                'Las skills compartidas ya están disponibles. MCP sigue sin activar.')
        run_async(lambda: self.manager.update(ident), done, self.fail)

    def update_all(self):
        records = self.manager.installed()
        self.busy(True)
        self.status.setText('Actualizando instalaciones desde sus orígenes…')
        def job():
            updated, errors = 0, []
            for record in records:
                try:
                    self.manager.update(record['id'])
                    updated += 1
                except (ValueError, OSError) as error:
                    errors.append(f'{record["origin"]}: {error}')
            return updated, errors
        def done(result):
            updated, errors = result
            self.busy(False)
            self.refresh()
            self.changed.emit()
            self.status.setText(f'{updated} instalaciones actualizadas. ' + '\n'.join(errors))
        run_async(job, done, self.fail)

    def remove(self):
        item = self.installed.currentItem()
        if item is None:
            return
        if QMessageBox.question(self, 'Quitar plugin', 'Mover sus archivos instalados a la papelera?') \
                != QMessageBox.StandardButton.Yes:
            return
        ident = item.data(Qt.ItemDataRole.UserRole)
        self.busy(True)
        def done(_):
            self.busy(False)
            self.refresh()
            self.changed.emit()
            self.status.setText('Quitado; archivos conservados en la papelera de plugins.')
        run_async(lambda: self.manager.remove(ident), done, self.fail)
