"""Vista «Agentes»: lista, editor con pestañas Formulario/Markdown y memoria."""
from __future__ import annotations

import logging
from typing import Any

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QColor, QIcon
from PyQt6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QHBoxLayout,
                             QInputDialog, QLineEdit, QListWidget, QListWidgetItem, QMessageBox,
                             QPlainTextEdit, QScrollArea, QSpinBox, QSplitter, QTabWidget,
                             QVBoxLayout, QWidget)

from ...agents import scope
from ...agents.definition import (COMMAND_MODES, DEFAULT_AGENT, ID_RE, ROLES, WRITE_MODES,
                                  AgentError, AgentRepository, new_agent_template, render,
                                  split_frontmatter)
from ...agents.memory import AgentMemory, AgentMemoryError
from ...agents.skills import SkillRepository
from ...providers.cli import EFFORTS
from ...providers.registry import ProviderRegistry
from ...store import Store
from ...tools.registry import LAST_BUILT_PHASE, TOOLS, availability_note
from .. import theme as T
from ..widgets.common import button, dot_pixmap, label

log = logging.getLogger("vectoria.ui.agents")

ROLE_NAMES = {"orchestrator": "Orquestador", "worker": "Trabajador", "reviewer": "Revisor",
              "researcher": "Investigador"}
KIND_NAMES = (("API", "api"), ("Terminal (CLI)", "cli"))
EFFORT_NAMES = {"low": "Bajo", "medium": "Medio", "high": "Alto", "xhigh": "Muy alto",
                "max": "Máximo"}


def _checklist() -> QListWidget:
    lw = QListWidget()
    lw.setMinimumHeight(120)
    lw.setSelectionMode(QListWidget.SelectionMode.NoSelection)
    return lw


def _set_checked(lw: QListWidget, names: list[str], items: list[tuple[str, str]]) -> None:
    lw.clear()
    for name, tip in items:
        it = QListWidgetItem(name)
        it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        it.setCheckState(Qt.CheckState.Checked if name in names else Qt.CheckState.Unchecked)
        it.setToolTip(tip)
        it.setData(Qt.ItemDataRole.UserRole, name)
        lw.addItem(it)
    for extra in names:  # nombres desconocidos: se muestran para que se vean al validar
        if not lw.findItems(extra, Qt.MatchFlag.MatchExactly):
            it = QListWidgetItem(extra)
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(Qt.CheckState.Checked)
            it.setData(Qt.ItemDataRole.UserRole, extra)
            lw.addItem(it)


def _checked(lw: QListWidget) -> list[str]:
    return [lw.item(i).data(Qt.ItemDataRole.UserRole) for i in range(lw.count())
            if lw.item(i).checkState() == Qt.CheckState.Checked]


class AgentForm(QWidget):
    """Campos del frontmatter + instrucciones."""

    def __init__(self, registry: ProviderRegistry, skills: SkillRepository,
                 mcp_servers=lambda: [], parent: QWidget | None = None):
        super().__init__(parent)
        self.mcp_servers = mcp_servers
        self.registry = registry
        self.skills = skills
        self._extra: dict[str, Any] = {}
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        inner = QWidget()
        form = QFormLayout(inner)
        form.setContentsMargins(4, 10, 12, 10)
        form.setVerticalSpacing(8)
        self.id = QLineEdit()
        self.id.setReadOnly(True)
        self.name = QLineEdit()
        self.role = QComboBox()
        for r in ROLES:
            self.role.addItem(ROLE_NAMES[r], r)
        self.kind = QComboBox()
        for text, value in KIND_NAMES:
            self.kind.addItem(text, value)
        self.kind.currentIndexChanged.connect(lambda _=None: self._fill_providers(select=""))
        self.provider = QComboBox()
        self.provider.currentIndexChanged.connect(self._fill_models)
        self.model = QComboBox()
        self.model.setEditable(True)
        self.effort = QComboBox()
        self.effort.addItem("Por defecto", "")
        for e in EFFORTS:
            self.effort.addItem(EFFORT_NAMES.get(e, e), e)
        self.effort.setToolTip("Nivel de razonamiento (Claude Code, Codex, Anthropic).")
        self.temp_on = QCheckBox("Fijar temperatura")
        self.temperature = QDoubleSpinBox()
        self.temperature.setRange(0, 2)
        self.temperature.setSingleStep(0.1)
        self.temp_on.toggled.connect(self.temperature.setEnabled)
        trow = QHBoxLayout()
        trow.addWidget(self.temp_on)
        trow.addWidget(self.temperature)
        trow.addStretch()
        self.max_tokens = QSpinBox()
        self.max_tokens.setRange(1, 200_000)
        self.max_tokens.setSingleStep(1000)
        self.budget = QDoubleSpinBox()
        self.budget.setRange(0, 10_000)
        self.budget.setPrefix("$ ")
        self.budget.setSpecialValueText("Sin límite")
        self.tools = _checklist()
        self.network = QCheckBox("Acceso a red (siempre con aprobación)")
        self.write = QComboBox()
        self.write.addItems(WRITE_MODES)
        self.commands = QComboBox()
        self.commands.addItems(COMMAND_MODES)
        self.allowed = QLineEdit()
        self.allowed.setPlaceholderText("python3, pytest, npm test")
        self.skill_list = _checklist()
        self.mcp_list = _checklist()
        self.color = QLineEdit()
        self.instructions = QPlainTextEdit()
        self.instructions.setMinimumHeight(180)
        for lbl, w in (("Id", self.id), ("Nombre", self.name), ("Rol", self.role),
                       ("Tipo", self.kind), ("Proveedor", self.provider), ("Modelo", self.model),
                       ("Esfuerzo", self.effort)):
            form.addRow(lbl, w)
        form.addRow("Temperatura", self._wrap(trow))
        form.addRow("Máx. tokens", self.max_tokens)
        form.addRow("Presupuesto diario", self.budget)
        form.addRow("Herramientas", self.tools)
        form.addRow("Permisos", self.network)
        form.addRow("Escritura", self.write)
        form.addRow("Comandos", self.commands)
        form.addRow("Comandos permitidos", self.allowed)
        form.addRow("Skills", self.skill_list)
        form.addRow("Servidores MCP", self.mcp_list)
        form.addRow("Color", self.color)
        form.addRow("Instrucciones", self.instructions)
        scroll.setWidget(inner)
        outer.addWidget(scroll)

    @staticmethod
    def _wrap(layout: QHBoxLayout) -> QWidget:
        w = QWidget()
        layout.setContentsMargins(0, 0, 0, 0)
        w.setLayout(layout)
        return w

    def _fill_providers(self, select: str = "") -> None:
        """Repuebla «Proveedor» filtrado por «Tipo» (API/Terminal), a ``select`` si procede."""
        want_cli = self.kind.currentData() == "cli"
        self.provider.blockSignals(True)
        self.provider.clear()
        for cfg in self.registry.all():
            if (cfg.type == "cli") == want_cli:
                self.provider.addItem(f"{cfg.name} ({cfg.region})", cfg.id)
        idx = self.provider.findData(select)
        if idx < 0 and select:
            cfg = self.registry.get(select)
            label = f"{cfg.name} ({cfg.region})" if cfg else f"{select} (no existe)"
            self.provider.addItem(label, select)
            idx = self.provider.count() - 1
        self.provider.setCurrentIndex(max(0, idx))
        self.provider.blockSignals(False)
        self._fill_models()

    def _fill_models(self) -> None:
        cfg = self.registry.get(self.provider.currentData() or "")
        current = self.model.currentText()
        self.model.clear()
        if cfg:
            self.model.addItems(list(dict.fromkeys(
                [m for m in [cfg.default_model, *cfg.suggested_models, *cfg.pricing] if m])))
        self.model.setCurrentText(current)

    def load(self, data: dict[str, Any], body: str) -> None:
        known = {"id", "name", "role", "provider", "model", "effort", "temperature", "max_tokens",
                 "tools", "permissions", "budget_daily_usd", "skills", "color", "mcp"}
        self._extra = {k: v for k, v in data.items() if k not in known}
        self.id.setText(str(data.get("id", "")))
        self.name.setText(str(data.get("name", "")))
        self.role.setCurrentIndex(max(0, self.role.findData(data.get("role", "worker"))))
        provider_id = str(data.get("provider") or "")
        cfg0 = self.registry.get(provider_id)
        self.kind.blockSignals(True)
        self.kind.setCurrentIndex(max(0, self.kind.findData("cli" if cfg0 and cfg0.type == "cli"
                                                             else "api")))
        self.kind.blockSignals(False)
        self.model.setCurrentText("")
        self._fill_providers(provider_id)
        self.model.setCurrentText(str(data.get("model") or ""))
        self.effort.setCurrentIndex(max(0, self.effort.findData(str(data.get("effort") or ""))))
        temp = data.get("temperature")
        self.temp_on.setChecked(temp is not None)
        self.temperature.setEnabled(temp is not None)
        self.temperature.setValue(float(temp) if isinstance(temp, (int, float)) else 0.7)
        mt = data.get("max_tokens", 8192)
        self.max_tokens.setValue(mt if isinstance(mt, int) else 8192)
        b = data.get("budget_daily_usd")
        self.budget.setValue(float(b) if isinstance(b, (int, float)) else 0)
        tool_items = [(n, f"{t.description} {availability_note(n)}".strip())
                      for n, t in TOOLS.items()]
        _set_checked(self.tools, list(data.get("tools") or []), tool_items)
        for i in range(self.tools.count()):
            info = TOOLS.get(self.tools.item(i).data(Qt.ItemDataRole.UserRole))
            if info and info.phase > LAST_BUILT_PHASE:
                self.tools.item(i).setForeground(QColor(T.MUTED))
        perms = data.get("permissions") or {}
        self.network.setChecked(perms.get("network") is True)
        self.write.setCurrentText(str(perms.get("write", "none")))
        self.commands.setCurrentText(str(perms.get("commands", "none")))
        self.allowed.setText(", ".join(perms.get("allowed_commands") or []))
        _set_checked(self.skill_list, list(data.get("skills") or []),
                     [(s.name, s.description) for s in self.skills.list()])
        _set_checked(self.mcp_list, list(data.get("mcp") or []),
                     [(n, "Servidor MCP (vista MCP)") for n in self.mcp_servers()])
        self.color.setText(str(data.get("color", "#ff1744")))
        self.instructions.setPlainText(body.strip())

    def dump(self) -> tuple[dict[str, Any], str]:
        fm: dict[str, Any] = {
            "id": self.id.text().strip(), "name": self.name.text().strip(),
            "role": self.role.currentData(), "provider": self.provider.currentData() or "",
            "model": self.model.currentText().strip(),
        }
        if self.effort.currentData():
            fm["effort"] = self.effort.currentData()
        if self.temp_on.isChecked():
            fm["temperature"] = round(self.temperature.value(), 2)
        fm["max_tokens"] = self.max_tokens.value()
        fm["tools"] = _checked(self.tools)
        fm["permissions"] = {
            "network": self.network.isChecked(), "write": self.write.currentText(),
            "commands": self.commands.currentText(),
            "allowed_commands": [c.strip() for c in self.allowed.text().split(",") if c.strip()]}
        fm["budget_daily_usd"] = self.budget.value() or None
        fm["skills"] = _checked(self.skill_list)
        if _checked(self.mcp_list):
            fm["mcp"] = _checked(self.mcp_list)
        fm["color"] = self.color.text().strip()
        fm.update(self._extra)
        return fm, self.instructions.toPlainText()


class MemoryPanel(QWidget):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.memory: AgentMemory | None = None
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 10, 0, 0)
        left = QVBoxLayout()
        self.list = QListWidget()
        self.list.currentItemChanged.connect(self._show)
        left.addWidget(self.list, 1)
        self.info = label("", "Dim", wrap=True)
        left.addWidget(self.info)
        lw = QWidget()
        lw.setLayout(left)
        lw.setMaximumWidth(300)
        lay.addWidget(lw)
        right = QVBoxLayout()
        self.title = QLineEdit()
        self.body = QPlainTextEdit()
        right.addWidget(self.title)
        right.addWidget(self.body, 1)
        row = QHBoxLayout()
        row.addStretch()
        self.del_btn = button("Borrar recuerdo", "Danger")
        self.del_btn.clicked.connect(self._delete)
        self.save_btn = button("Guardar recuerdo", "Primary")
        self.save_btn.clicked.connect(self._save)
        row.addWidget(self.del_btn)
        row.addWidget(self.save_btn)
        right.addLayout(row)
        lay.addLayout(right, 1)

    def load(self, memory: AgentMemory) -> None:
        self.memory = memory
        self.list.clear()
        facts = memory.list()
        for f in facts:
            it = QListWidgetItem(f.title)
            it.setData(Qt.ItemDataRole.UserRole, f.name)
            self.list.addItem(it)
        self.info.setText(f"{len(facts)} recuerdos · en el contexto solo entra el índice "
                          "(MEMORY.md); el agente lee cada uno con «recall».")
        self.title.clear()
        self.body.clear()
        enabled = bool(facts)
        self.del_btn.setEnabled(enabled)
        self.save_btn.setEnabled(enabled)
        if facts:
            self.list.setCurrentRow(0)

    def _show(self, item: QListWidgetItem | None, _prev: Any = None) -> None:
        if not item or not self.memory:
            return
        try:
            f = self.memory.recall(item.data(Qt.ItemDataRole.UserRole))
        except AgentMemoryError as e:
            self.body.setPlainText(str(e))
            return
        self.title.setText(f.title)
        self.body.setPlainText(f.body)

    def _save(self) -> None:
        item = self.list.currentItem()
        if item and self.memory:
            self.memory.update(item.data(Qt.ItemDataRole.UserRole), self.title.text(),
                               self.body.toPlainText())
            item.setText(self.title.text())

    def _delete(self) -> None:
        item = self.list.currentItem()
        if not item or not self.memory:
            return
        if QMessageBox.question(self, "Borrar recuerdo", f"¿Borrar «{item.text()}»?") \
                != QMessageBox.StandardButton.Yes:
            return
        self.memory.delete(item.data(Qt.ItemDataRole.UserRole))
        self.load(self.memory)


class AgentsView(QWidget):
    agents_changed = pyqtSignal()

    def __init__(self, repo: AgentRepository, registry: ProviderRegistry, skills: SkillRepository,
                 store: Store, memory_factory, parent: QWidget | None = None,
                 mcp_servers=lambda: [], project_path=lambda: None):
        super().__init__(parent)
        self.repo = repo
        self.registry = registry
        self.skills = skills
        self.store = store
        self.memory_factory = memory_factory
        self.project_path = project_path
        self.current: str | None = None
        self._last_tab = 0
        lay = QVBoxLayout(self)
        lay.setContentsMargins(32, 28, 32, 16)
        lay.setSpacing(6)
        lay.addWidget(label("Agentes", "H1"))
        lay.addWidget(label("Cada agente es un AGENT.md con su rol, modelo, herramientas, permisos y "
                            "presupuesto. Lo que no está permitido explícitamente está prohibido. "
                            "Habla con uno escribiendo @id en la barra. La casilla de la lista lo "
                            "activa o no en el proyecto abierto.", "Muted", wrap=True))
        lay.addSpacing(8)
        split = QSplitter(Qt.Orientation.Horizontal)
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        self.list = QListWidget()
        self.list.currentItemChanged.connect(self._on_select)
        self.list.itemChanged.connect(self._toggle_project_agent)
        ll.addWidget(self.list, 1)
        new = button("＋ Nuevo agente", "Ghost")
        new.clicked.connect(self.new_agent)
        ll.addWidget(new)
        left.setMinimumWidth(230)
        left.setMaximumWidth(300)
        split.addWidget(left)

        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(16, 0, 0, 0)
        self.tabs = QTabWidget()
        self.form = AgentForm(registry, skills, mcp_servers)
        self.markdown = QPlainTextEdit()
        self.markdown.setObjectName("Code")
        self.memory = MemoryPanel()
        self.tabs.addTab(self.form, "Formulario")
        self.tabs.addTab(self.markdown, "Markdown")
        self.tabs.addTab(self.memory, "Memoria")
        self.tabs.currentChanged.connect(self._tab_changed)
        rl.addWidget(self.tabs, 1)
        self.status = label("", "Dim", wrap=True)
        rl.addWidget(self.status)
        row = QHBoxLayout()
        self.del_btn = button("Mover a la papelera", "Danger")
        self.del_btn.clicked.connect(self.delete_agent)
        row.addWidget(self.del_btn)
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
        agents = self.repo.list()
        off = scope.disabled(self.project_path())
        self.list.blockSignals(True)
        self.list.clear()
        for a in agents:
            it = QListWidgetItem(f"{a.name}  ·  {ROLE_NAMES.get(a.role, a.role)}")
            it.setIcon(QIcon(dot_pixmap(a.color, 10)))
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(Qt.CheckState.Unchecked if a.id in off else Qt.CheckState.Checked)
            it.setToolTip(f"@{a.id} · {a.provider}/{a.model or 'sin modelo'}\n"
                          "Casilla: activo en el proyecto abierto.")
            it.setData(Qt.ItemDataRole.UserRole, a.id)
            self.list.addItem(it)
        for aid, errs in self.repo.errors.items():
            it = QListWidgetItem(f"⚠ {aid} (inválido)")
            it.setForeground(QColor(T.AMBER))
            it.setToolTip("\n".join(errs))
            it.setData(Qt.ItemDataRole.UserRole, aid)
            self.list.addItem(it)
        self.list.blockSignals(False)
        target = select or (agents[0].id if agents else None)
        for i in range(self.list.count()):
            if self.list.item(i).data(Qt.ItemDataRole.UserRole) == target:
                self.list.setCurrentRow(i)
                break

    def _on_select(self, item: QListWidgetItem | None, _prev: Any = None) -> None:
        if not item:
            return
        self.open_agent(item.data(Qt.ItemDataRole.UserRole))

    def _toggle_project_agent(self, item: QListWidgetItem) -> None:
        aid = item.data(Qt.ItemDataRole.UserRole)
        if not aid:
            return
        scope.set_enabled(self.project_path(), aid, item.checkState() == Qt.CheckState.Checked)
        self.agents_changed.emit()

    def open_agent(self, agent_id: str) -> None:
        self.current = agent_id
        path = self.repo.root / agent_id / "AGENT.md"
        agent = self.repo.get(agent_id)
        if agent and agent.path:
            path = agent.path
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as e:
            self.status.setText(f"No se puede leer: {e}")
            return
        self.markdown.setPlainText(text)
        try:
            data, body = split_frontmatter(text)
            self.form.load(data, body)
            self.form.setEnabled(True)
        except AgentError as e:
            self.form.setEnabled(False)
            self.tabs.setCurrentWidget(self.markdown)
            self.status.setText("⚠ " + str(e))
        self.memory.load(self.memory_factory(agent_id))
        self.del_btn.setEnabled(agent_id != DEFAULT_AGENT)
        errs = self.repo.errors.get(agent_id)
        self.status.setText(("⚠ " + " · ".join(errs)) if errs else str(path))

    def _tab_changed(self, idx: int) -> None:
        # Formulario ↔ Markdown editan el mismo archivo: se sincroniza al cambiar.
        if self._last_tab == 0 and idx == 1 and self.form.isEnabled():
            fm, body = self.form.dump()
            self.markdown.setPlainText(render(fm, body))
        elif self._last_tab == 1 and idx == 0:
            try:
                data, body = split_frontmatter(self.markdown.toPlainText())
                self.form.load(data, body)
                self.form.setEnabled(True)
            except AgentError as e:
                self.status.setText("⚠ " + str(e))
                self.tabs.blockSignals(True)
                self.tabs.setCurrentIndex(1)
                self.tabs.blockSignals(False)
                idx = 1
        self._last_tab = idx

    def _current_text(self) -> str:
        if self.tabs.currentIndex() == 0 and self.form.isEnabled():
            fm, body = self.form.dump()
            return render(fm, body)
        return self.markdown.toPlainText()

    def save(self) -> None:
        if not self.current:
            return
        text = self._current_text()
        try:
            agent, warnings = self.repo.save_text(
                text, providers=[c.id for c in self.registry.all()],
                skills=[s.name for s in self.skills.list()], expected_id=self.current)
        except AgentError as e:
            QMessageBox.warning(self, "No se puede guardar",
                                "Corrige estos problemas:\n\n• " + "\n• ".join(e.errors))
            return
        self.store.audit("usuario", "agent.save", agent.id, "ok",
                         {"provider": agent.provider, "model": agent.model, "tools": agent.tools})
        self.refresh(agent.id)
        self.status.setText("✓ Guardado" + (" · " + " · ".join(warnings) if warnings else ""))
        self.agents_changed.emit()

    def new_agent(self) -> None:
        aid, ok = QInputDialog.getText(self, "Nuevo agente", "Id (minúsculas, sin espacios):")
        aid = aid.strip().lower()
        if not ok or not aid:
            return
        if not ID_RE.match(aid) or self.repo.get(aid):
            QMessageBox.warning(self, "Nuevo agente", "Id inválido o ya existente.")
            return
        default = self.registry.get("mock")
        text = new_agent_template(aid, "mock", default.default_model if default else "mock-rapido")
        self.repo.save_text(text, expected_id=aid)
        self.store.audit("usuario", "agent.create", aid, "ok")
        self.refresh(aid)
        self.agents_changed.emit()

    def delete_agent(self) -> None:
        if not self.current or self.current == DEFAULT_AGENT:
            return
        if QMessageBox.question(self, "Agente", f"¿Mover «{self.current}» a la papelera?") \
                != QMessageBox.StandardButton.Yes:
            return
        try:
            self.repo.delete(self.current)
        except AgentError as e:
            QMessageBox.warning(self, "Agente", str(e))
            return
        self.store.audit("usuario", "agent.delete", self.current, "papelera")
        self.current = None
        self.refresh()
        self.agents_changed.emit()
