"""Vista de ajustes (Fase 0: rutas y límites principales)."""
from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (QCheckBox, QFormLayout, QFrame, QGridLayout, QSpinBox,
                             QVBoxLayout, QWidget)

from ... import paths
from ...config import Settings
from ..widgets.common import button, label


class SettingsView(QWidget):
    def __init__(self, settings: Settings, parent: QWidget | None = None):
        super().__init__(parent)
        self.settings = settings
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

    def save(self) -> None:
        s = self.settings
        s.set("orchestration.max_parallel_agents", self.parallel.value())
        s.set("limits.max_tool_calls_per_task", self.tool_calls.value())
        s.set("limits.max_review_cycles", self.review.value())
        s.set("orchestration.require_plan_approval", self.plan_approval.isChecked())
        s.save()
        self.saved.setText("✓ Guardado")
