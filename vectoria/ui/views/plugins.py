"""Vista previa e importación declarativa; descarga y copia fuera del hilo gráfico."""
from __future__ import annotations

from typing import Callable
from pathlib import Path

from PyQt6.QtCore import Qt, QSize, QUrl, pyqtSignal
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLineEdit, QListWidget,
                             QListWidgetItem, QFileDialog, QMessageBox, QCheckBox, QSplitter, QInputDialog)

from ...plugins.importer import PluginManager, Source
from ...agents.skills import SkillRepository, SkillError
from ...agents.invocations import set_alias, aliases
from ..widgets.common import button, label
from ..worker import run_async


class PluginsView(QWidget):
    changed = pyqtSignal()
    skill_requested = pyqtSignal(str)

    def __init__(self, manager: PluginManager, chat_model: Callable[[], tuple[str, str]], parent=None):
        super().__init__(parent)
        self.manager, self.chat_model = manager, chat_model
        self.source: Source | None = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 18, 24, 18)
        layout.setSpacing(10)
        layout.addWidget(label('Biblioteca de plugins', 'H2'))
        layout.addWidget(label('Tus plugins por carpeta. Invoca cualquier skill con //nombre '
                               'desde el chat de un agente CLI o API.', 'Muted', wrap=True))
        row = QHBoxLayout()
        self.url = QLineEdit()
        self.url.setPlaceholderText('Añadir repositorio · https://github.com/dueño/repo.git')
        row.addWidget(self.url, 1)
        self.fetch_btn = button('Vincular', 'Primary')
        self.url.returnPressed.connect(lambda: self.inspect(self.url.text()))
        self.fetch_btn.clicked.connect(lambda: self.inspect(self.url.text()))
        row.addWidget(self.fetch_btn)
        self.folder_btn = button('Carpeta…', 'Ghost')
        self.folder_btn.clicked.connect(self.choose_folder)
        row.addWidget(self.folder_btn)
        self.zip_btn = button('ZIP…', 'Ghost')
        self.zip_btn.clicked.connect(self.choose_zip)
        row.addWidget(self.zip_btn)
        layout.addLayout(row)
        self.components = QListWidget()
        self.components.setMaximumHeight(150)
        self.components.hide()
        layout.addWidget(self.components)
        self.shared = QCheckBox('Disponible por defecto para agentes sin plugins elegidos')
        self.shared.setChecked(True)
        self.shared.hide()
        layout.addWidget(self.shared)
        self.install_btn = button('Instalar selección', 'Primary')
        self.install_btn.clicked.connect(self.install)
        self.install_btn.hide()
        layout.addWidget(self.install_btn)
        head = QHBoxLayout()
        self.count = label('', 'H3')
        head.addWidget(self.count)
        head.addStretch()
        self.update_all_btn = button('↻ Actualizar todos', 'Ghost')
        self.update_all_btn.clicked.connect(self.update_all)
        head.addWidget(self.update_all_btn)
        layout.addLayout(head)
        self.search = QLineEdit()
        self.search.setPlaceholderText('Buscar plugins o skills…')
        self.search.textChanged.connect(self.filter_library)
        layout.addWidget(self.search)
        split = QSplitter(Qt.Orientation.Horizontal)
        self.installed = QListWidget()
        self.installed.setSpacing(6)
        self.installed.setWordWrap(True)
        self.installed.setMinimumHeight(140)
        self.installed.currentItemChanged.connect(self.show_package)
        split.addWidget(self.installed)
        detail = QWidget()
        dl = QVBoxLayout(detail)
        dl.setContentsMargins(12, 0, 0, 0)
        self.detail = label('Selecciona un plugin para ver sus skills.', 'Muted', wrap=True)
        self.detail.setTextFormat(Qt.TextFormat.PlainText)
        dl.addWidget(self.detail)
        self.package_skills = QListWidget()
        self.package_skills.setMinimumHeight(100)
        self.package_skills.itemDoubleClicked.connect(
            lambda item: self.skill_requested.emit(item.data(Qt.ItemDataRole.UserRole)))
        dl.addWidget(self.package_skills, 1)
        alias = button('Crear acceso //…', 'Ghost')
        alias.clicked.connect(self.create_alias)
        dl.addWidget(alias)
        split.addWidget(detail)
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 1)
        split.setSizes([460, 520])
        layout.addWidget(split, 1)
        actions = QHBoxLayout()
        self.update_btn = button('↻ Actualizar origen', 'Primary')
        self.update_btn.clicked.connect(self.update)
        actions.addWidget(self.update_btn)
        self.open_btn = button('Abrir carpeta', 'Ghost')
        self.open_btn.clicked.connect(self.open_folder)
        actions.addWidget(self.open_btn)
        self.export_btn = button('Exportar ZIP…', 'Ghost')
        self.export_btn.clicked.connect(self.export_zip)
        actions.addWidget(self.export_btn)
        self.remove_btn = button('Quitar origen…', 'Ghost')
        self.remove_btn.clicked.connect(self.remove)
        actions.addWidget(self.remove_btn)
        layout.addLayout(actions)
        self.status = label('Solo texto y referencias; scripts y hooks no se ejecutan. MCP se '
                            'instala sin activar.', 'Muted', wrap=True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.status)
        self.refresh()

    def busy(self, value: bool):
        for w in (self.fetch_btn, self.folder_btn, self.install_btn, self.remove_btn, self.update_btn, self.update_all_btn, self.shared, self.url, self.zip_btn, self.open_btn, self.export_btn):
            w.setEnabled(not value)

    def fail(self, error):
        self.busy(False)
        self.status.setText(f'Error: {error}')

    def refresh(self):
        current = self.installed.currentItem()
        selected = current.data(Qt.ItemDataRole.UserRole + 1)['folder'] if current else ''
        self.installed.clear()
        try:
            library = self.manager.library()
        except (OSError, ValueError) as error:
            self.status.setText(f'No se puede leer la biblioteca: {error}')
            library = []
        owned = {name for package in library for name in package['skills']}
        local = [skill.name for skill in SkillRepository().list() if skill.name not in owned]
        if local:
            from ... import paths
            library.append(dict(id=None, name='Mis skills locales', folder=str(paths.skills_dir()),
                                skills=local, shared=False, origin='Carpeta local', commit='', description=''))
        for package in library:
            count = len(package['skills'])
            state = 'Compartido' if package['shared'] else 'Acceso con // o asignación'
            item = QListWidgetItem(f'📁 {package["name"]}\n{count} skills · {state}\n'
                                   + ' · '.join('//' + name for name in package['skills'][:2])
                                   + (f' · +{count - 2} más' if count > 2 else ''))
            item.setSizeHint(QSize(230, 92))
            item.setData(Qt.ItemDataRole.UserRole, package['id'])
            item.setData(Qt.ItemDataRole.UserRole + 1, package)
            item.setToolTip(package['folder'])
            self.installed.addItem(item)
            if package['folder'] == selected:
                self.installed.setCurrentItem(item)
        self.count.setText(f'{len(library)} carpetas · {sum(len(p["skills"]) for p in library)} skills')
        if self.installed.currentRow() < 0 and self.installed.count():
            self.installed.setCurrentRow(0)
        self.filter_library(self.search.text())

    def filter_library(self, text):
        for i in range(self.installed.count()):
            item = self.installed.item(i)
            item.setHidden(text.casefold() not in item.text().casefold())
        current = self.installed.currentItem()
        if current and current.isHidden():
            for i in range(self.installed.count()):
                item = self.installed.item(i)
                if not item.isHidden():
                    self.installed.setCurrentItem(item)
                    break

    def show_package(self, item, _previous=None):
        self.package_skills.clear()
        if item is None:
            self.detail.setText('Selecciona un plugin.')
            return
        package = item.data(Qt.ItemDataRole.UserRole + 1)
        self.detail.setText(f'{package["name"]}\n{package["description"][:180]}\n'
                            f'{package["origin"]} · {package["commit"][:8] or "local"}\n'
                            'Doble clic en una skill para usarla en el chat.')
        mapping = aliases()
        for name in package['skills']:
            shortcuts = [a for a, target in mapping.items() if target == name and a != name]
            entry = QListWidgetItem('//' + name + (f' · //{shortcuts[0]}' if shortcuts else ''))
            entry.setData(Qt.ItemDataRole.UserRole, name)
            self.package_skills.addItem(entry)

    def selected_package(self):
        item = self.installed.currentItem()
        return item.data(Qt.ItemDataRole.UserRole + 1) if item else None

    def open_folder(self):
        package = self.selected_package()
        if package:
            QDesktopServices.openUrl(QUrl.fromLocalFile(package['folder']))

    def choose_zip(self):
        file, _ = QFileDialog.getOpenFileName(self, 'Importar plugin ZIP', '', 'Plugins (*.zip)')
        if file:
            self.inspect(file, local=True)

    def export_zip(self):
        package = self.selected_package()
        if not package or not package['id']:
            self.status.setText('Selecciona un plugin instalado para exportar su carpeta.')
            return
        file, _ = QFileDialog.getSaveFileName(self, 'Exportar plugin de texto',
                                             package['name'] + '.zip', 'ZIP (*.zip)')
        if not file:
            return
        self.busy(True)
        def done(_):
            self.busy(False)
            self.status.setText('ZIP exportado con los recursos de texto instalados.')
        run_async(lambda: self.manager.export_package(package['id'], package['folder'], Path(file)),
                  done, self.fail)

    def create_alias(self):
        item = self.package_skills.currentItem()
        if item is None:
            self.status.setText('Selecciona una skill para darle un acceso //.')
            return
        skill = item.data(Qt.ItemDataRole.UserRole)
        alias, ok = QInputDialog.getText(self, 'Acceso universal', 'Nombre después de //:', text=skill)
        if ok:
            try:
                set_alias(alias.strip(), skill, SkillRepository())
            except SkillError as error:
                self.fail(error)
                return
            self.changed.emit()
            self.show_package(self.installed.currentItem())
            self.status.setText(f'Acceso guardado: //{alias.strip()}')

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
            source = Source.local(Path(value)) if local else Source.github(value)
            try:
                components, warnings = source.inspect()
                return source, components, warnings
            except Exception:
                source.close()
                raise

        def done(result):
            self.source, components, warnings = result
            self.components.show()
            self.shared.show()
            self.install_btn.show()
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
            self.components.hide()
            self.install_btn.hide()
            self.shared.hide()
            self.changed.emit()
            self.status.setText('Instalado. MCP sigue sin activar; revisa las skills y los agentes.')
        run_async(lambda: self.manager.install(source, selected, provider, model, shared=shared), done, self.fail)

    def update(self):
        item = self.installed.currentItem()
        if item is None or not item.data(Qt.ItemDataRole.UserRole):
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
        if item is None or not item.data(Qt.ItemDataRole.UserRole):
            return
        if QMessageBox.question(self, 'Quitar origen',
                                '¿Mover todos los plugins de este origen a la papelera?') \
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
