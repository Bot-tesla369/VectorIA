"""Vista de ajustes (Fase 0: rutas y límites principales)."""
from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (QCheckBox, QComboBox, QFormLayout, QFrame, QGridLayout,
                             QHBoxLayout, QSpinBox, QVBoxLayout, QWidget)

from ... import paths
from ...config import Settings
from ..widgets.common import button, label


class SettingsView(QWidget):
    def __init__(self, settings: Settings, store=None, sandbox=None, project_path=None,
                 parent: QWidget | None = None):
        super().__init__(parent)
        self.settings = settings
        self.store = store
        self.sandbox = sandbox
        self.project_path = project_path or (lambda: None)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(32, 28, 32, 28)
        lay.setSpacing(6)
        lay.addWidget(label("Ajustes", "H1"))
        lay.addWidget(label("Todo se guarda en local. Nada sale de tu equipo salvo las llamadas a "
                            "las APIs que autorices.", "Muted", wrap=True))
        lay.addSpacing(14)

        card = QFrame()
        card.setObjectName("Card")
        form = QFormLayout(card)
        form.setContentsMargins(20, 18, 20, 18)
        form.setVerticalSpacing(10)
        form.setHorizontalSpacing(18)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.FieldsStayAtSizeHint)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)

        self.parallel = QSpinBox()
        self.parallel.setMinimumWidth(110)
        self.parallel.setRange(1, 10)
        self.parallel.setValue(int(settings.get("orchestration.max_parallel_agents", 3)))
        form.addRow("Agentes en paralelo", self.parallel)

        self.tool_calls = QSpinBox()
        self.tool_calls.setMinimumWidth(110)
        self.tool_calls.setRange(1, 200)
        self.tool_calls.setValue(int(settings.get("limits.max_tool_calls_per_task", 25)))
        form.addRow("Máx. herramientas por tarea", self.tool_calls)

        self.review = QSpinBox()
        self.review.setMinimumWidth(110)
        self.review.setRange(0, 10)
        self.review.setValue(int(settings.get("limits.max_review_cycles", 2)))
        form.addRow("Máx. ciclos de revisión", self.review)

        self.plan_approval = QCheckBox("Pedir mi aprobación antes de ejecutar un plan")
        self.plan_approval.setChecked(bool(settings.get("orchestration.require_plan_approval", True)))
        form.addRow("", self.plan_approval)

        save = button("Guardar", "Primary")
        save.clicked.connect(self.save)
        form.addRow("", save)
        self.saved = label("", "Dim")
        form.addRow("", self.saved)
        lay.addWidget(card)

        # --- sandbox
        lay.addSpacing(14)
        sb = QFrame()
        sb.setObjectName("Card")
        sl = QVBoxLayout(sb)
        sl.setContentsMargins(20, 18, 20, 18)
        sl.addWidget(label("Sandbox (Podman)", "H3"))
        sl.addWidget(label("Los comandos de los agentes solo se ejecutan dentro de un contenedor "
                           "sin red, sin privilegios y sin tus variables de entorno. Si no hay "
                           "imagen, los comandos quedan desactivados.", "Muted", wrap=True))
        row = QHBoxLayout()
        self.sb_status = label("", "Dim", wrap=True)
        row.addWidget(self.sb_status, 1)
        self.build_btn = button("Construir imagen…", "Primary")
        self.build_btn.clicked.connect(self.build_image)
        row.addWidget(self.build_btn)
        sl.addLayout(row)
        lay.addWidget(sb)

        # --- proyecto
        lay.addSpacing(14)
        pc = QFrame()
        pc.setObjectName("Card")
        pl = QVBoxLayout(pc)
        pl.setContentsMargins(20, 18, 20, 18)
        pl.addWidget(label("Proyecto actual", "H3"))
        self.proj_label = label("", "Muted", wrap=True)
        pl.addWidget(self.proj_label)
        prow = QHBoxLayout()
        prow.addWidget(label("Sensibilidad"))
        self.sensitivity = QComboBox()
        self.sensitivity.addItem("Normal", "normal")
        self.sensitivity.addItem("Privado (nunca a proveedores CN)", "privado")
        self.sensitivity.activated.connect(self.save_sensitivity)
        prow.addWidget(self.sensitivity)
        prow.addStretch()
        self.yaml_btn = button("Abrir/crear project.yaml", "Ghost")
        self.yaml_btn.setToolTip("Lista blanca de comandos y comando de tests del proyecto")
        self.yaml_btn.clicked.connect(self.open_project_yaml)
        prow.addWidget(self.yaml_btn)
        pl.addLayout(prow)
        lay.addWidget(pc)

        lay.addSpacing(14)
        info = QFrame()
        info.setObjectName("Card")
        il = QGridLayout(info)
        il.setContentsMargins(20, 18, 20, 18)
        il.setHorizontalSpacing(18)
        il.setColumnStretch(1, 1)
        for row, (name, p) in enumerate((("Configuración", paths.config_dir()),
                                         ("Base de datos", paths.db_path()),
                                         ("Logs", paths.log_dir()))):
            il.addWidget(label(name), row, 0)
            lb = label(str(p), "Muted", wrap=True)
            lb.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            il.addWidget(lb, row, 1)
        lay.addWidget(info)
        lay.addStretch()

    def showEvent(self, e) -> None:  # noqa: N802
        super().showEvent(e)
        self.refresh_status()

    def refresh_status(self) -> None:
        if self.sandbox is None:
            self.sb_status.setText("Sandbox no configurado.")
            self.build_btn.setEnabled(False)
        else:
            from ..worker import run_async
            self.sb_status.setText("Comprobando…")
            run_async(self.sandbox.status,
                      lambda r: self.sb_status.setText(("✓ " if r[0] else "✗ ") + r[1]),
                      lambda e: self.sb_status.setText(f"✗ {e}"))
        path = self.project_path()
        row = None
        if path and self.store is not None:
            rows = self.store.query("SELECT * FROM projects WHERE path=?", (path,))
            row = rows[0] if rows else None
        self.proj_label.setText(path or "Ningún proyecto abierto (ábrelo en la barra lateral).")
        for w in (self.sensitivity, self.yaml_btn):
            w.setEnabled(row is not None)
        if row is not None:
            self.sensitivity.setCurrentIndex(max(0, self.sensitivity.findData(row["sensitivity"])))

    def save_sensitivity(self) -> None:
        path = self.project_path()
        if not path or self.store is None:
            return
        value = self.sensitivity.currentData()
        self.store.execute("UPDATE projects SET sensitivity=? WHERE path=?", (value, path))
        self.store.audit("usuario", "project.sensitivity", path, value)

    def open_project_yaml(self) -> None:
        path = self.project_path()
        if not path:
            return
        from PyQt6.QtCore import QUrl
        from PyQt6.QtGui import QDesktopServices
        from ...security.policy import ensure_project_yaml
        f = ensure_project_yaml(path)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(f)))

    def build_image(self) -> None:
        if self.sandbox is None:
            return
        from PyQt6.QtWidgets import QMessageBox
        cmd = " ".join(self.sandbox.build_command())
        if QMessageBox.question(
                self, "Construir sandbox",
                "Se descargará la imagen base de Fedora (registry.fedoraproject.org) y se "
                "instalarán python3, pytest, git y nodejs. Es la única vez que el sandbox usa "
                f"red. Puede tardar varios minutos.\n\nComando:\n{cmd}\n\n¿Continuar?") \
                != QMessageBox.StandardButton.Yes:
            return
        if self.store is not None:
            self.store.audit("usuario", "sandbox.build", self.sandbox.image, "aprobado")
        from ..worker import run_async
        self.build_btn.setEnabled(False)
        self.sb_status.setText("Construyendo la imagen… (puedes seguir usando la app)")

        def done(res) -> None:
            self.build_btn.setEnabled(True)
            if self.store is not None:
                self.store.audit("sandbox", "sandbox.build", self.sandbox.image,
                                 "ok" if res.exit_code == 0 else f"exit {res.exit_code}")
            if res.exit_code == 0:
                self.refresh_status()
            else:
                self.sb_status.setText("✗ Falló la construcción:\n" + res.output[-600:])

        def fail(e: Exception) -> None:
            self.build_btn.setEnabled(True)
            self.sb_status.setText(f"✗ {e}")

        run_async(self.sandbox.build, done, fail)

    def save(self) -> None:
        s = self.settings
        s.set("orchestration.max_parallel_agents", self.parallel.value())
        s.set("limits.max_tool_calls_per_task", self.tool_calls.value())
        s.set("limits.max_review_cycles", self.review.value())
        s.set("orchestration.require_plan_approval", self.plan_approval.isChecked())
        s.save()
        self.saved.setText("✓ Guardado")
