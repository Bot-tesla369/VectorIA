"""Vista MCP: pegar la configuración, activar servidores y probarlos."""
from __future__ import annotations

import json
from typing import Callable

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (QHBoxLayout, QInputDialog, QLineEdit, QListWidget, QListWidgetItem,
                             QMessageBox, QPlainTextEdit, QVBoxLayout, QWidget)

from ...mcp.manager import EXAMPLE, McpError, McpManager
from ..widgets.common import button, label
from ..worker import run_async

HELP = ("1. Pega la configuración «mcpServers» y guarda.  2. Selecciona un servidor y pulsa "
        "Activar.  3. En Agentes, márcalo en «Servidores MCP».\n"
        "${projectDir} = carpeta del proyecto · ${secret:nombre} = secreto guardado en el "
        "llavero. Los servidores se ejecutan en tu equipo, con tus permisos.")


class McpView(QWidget):
    def __init__(self, manager: McpManager, project_path: Callable[[], str | None],
                 parent: QWidget | None = None):
        super().__init__(parent)
        self.manager = manager
        self.project_path = project_path
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 18, 24, 18)
        lay.addWidget(label("Servidores MCP", "H2"))
        lay.addWidget(label(HELP, "Muted", wrap=True))
        self.editor = QPlainTextEdit()
        lay.addWidget(self.editor, 3)
        row = QHBoxLayout()
        for text, style, slot in (("Guardar", "Primary", self.save),
                                  ("Insertar ejemplo", "Ghost", self.insert_example),
                                  ("Guardar secreto…", "Ghost", self.add_secret)):
            b = button(text, style)
            b.clicked.connect(slot)
            row.addWidget(b)
        row.addStretch()
        lay.addLayout(row)
        self.list = QListWidget()
        lay.addWidget(self.list, 2)
        row = QHBoxLayout()
        self.activate_btn = button("Activar…", "Primary")
        self.activate_btn.clicked.connect(self.activate)
        row.addWidget(self.activate_btn)
        for text, slot in (("Desactivar", self.deactivate), ("Probar", self.test)):
            b = button(text, "Ghost")
            b.clicked.connect(slot)
            row.addWidget(b)
        row.addStretch()
        lay.addLayout(row)
        self.status = label("", "Muted", wrap=True)
        self.status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(self.status)
        self.reload()

    def reload(self) -> None:
        self.editor.setPlainText(self.manager.config_text())
        self.refresh()

    def refresh(self) -> None:
        current = self.selected()
        self.list.clear()
        for name, cfg in self.manager.servers().items():
            state = "● activo" if self.manager.is_active(name) else "○ sin activar"
            item = QListWidgetItem(f"{state}   {name}   —   {cfg.command_line()}")
            item.setData(Qt.ItemDataRole.UserRole, name)
            self.list.addItem(item)
            if name == current:
                self.list.setCurrentItem(item)
        if self.list.count() and self.list.currentRow() < 0:
            self.list.setCurrentRow(0)

    def selected(self) -> str | None:
        item = self.list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def save(self) -> None:
        text = self.editor.toPlainText() or '{"mcpServers": {}}'
        self.setEnabled(False)
        def done(errors):
            self.setEnabled(True)
            self.status.setText("✗ " + "\n✗ ".join(errors) if errors else "✓ Guardado")
            if not errors:
                self.refresh()
        run_async(lambda: self.manager.save_config(text), done, self.failure)

    def failure(self, error):
        self.setEnabled(True)
        self.status.setText("Error: " + self.manager.safe_text(str(error)))

    def insert_example(self) -> None:
        if self.editor.toPlainText().strip():
            self.status.setText("Borra el contenido para insertar el ejemplo.")
            return
        self.editor.setPlainText(json.dumps(EXAMPLE, indent=2))
        self.status.setText("Ejemplo: acceso a los archivos del proyecto (necesita npx).")

    def add_secret(self) -> None:
        name, ok = QInputDialog.getText(self, "Secreto MCP", "Nombre (el de ${secret:nombre}):")
        if not ok or not name.strip():
            return
        value, ok = QInputDialog.getText(self, "Secreto MCP", f"Valor de «{name.strip()}»:",
                                         QLineEdit.EchoMode.Password)
        if not ok or not value:
            return
        self.setEnabled(False)
        def done(_):
            self.setEnabled(True)
            self.status.setText("✓ Guardado en el llavero")
        run_async(lambda: self.manager.set_secret(name.strip(), value), done, self.failure)

    def activate(self) -> None:
        name = self.selected()
        if not name:
            return
        cfg = self.manager.servers()[name]
        text = (f"VectorIA ejecutará en tu equipo, con tus permisos:\n\n{cfg.command_line()}\n\n"
                "Actívalo solo si confías en ese programa. Si cambia la configuración habrá "
                "que activarlo de nuevo.")
        if QMessageBox.question(self, f"Activar «{name}»", text) \
                == QMessageBox.StandardButton.Yes:
            self.manager.activate(name)
            self.refresh()

    def deactivate(self) -> None:
        if name := self.selected():
            self.setEnabled(False)
            def done(_):
                self.setEnabled(True)
                self.refresh()
            run_async(lambda: self.manager.deactivate(name), done, self.failure)

    def test(self) -> None:
        name = self.selected()
        if not name:
            return
        project = self.project_path()
        self.status.setText("Arrancando… (la primera vez puede tardar si npx descarga el paquete)")

        def job() -> list[str]:
            return [t["name"] for t in self.manager.session(name, project).list_tools()]

        def done(names: list[str]) -> None:
            self.status.setText(f"✓ {name}: {len(names)} herramientas\n" + ", ".join(names))

        def fail(e: Exception) -> None:
            self.status.setText(f"✗ {name}: " + self.manager.safe_text(
                str(e) if isinstance(e, McpError) else type(e).__name__))

        run_async(job, done, fail)
