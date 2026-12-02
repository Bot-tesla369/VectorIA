"""Vista «Agentes»: lista, editor con pestañas Formulario/Markdown y memoria."""
from __future__ import annotations

import logging
import os
from typing import Any

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QColor, QIcon
from PyQt6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QHBoxLayout,
                             QInputDialog, QLineEdit, QListWidget, QListWidgetItem, QMessageBox,
                             QPlainTextEdit, QScrollArea, QSpinBox, QSplitter, QTabWidget,
                             QVBoxLayout, QWidget)

from ...agents import scope
from ...agents.definition import (COMMAND_MODES, ID_RE, ROLES, WRITE_MODES,
                                  AgentError, AgentRepository, new_agent_template, render,
                                  split_frontmatter)
from ...agents.memory import AgentMemory, AgentMemoryError
from ...agents.skills import SkillRepository
from ...providers import cli_models
from ...providers.cli import EFFORTS
from ...providers.registry import ProviderRegistry
from ...store import Store
from ...tools.registry import LAST_BUILT_PHASE, TOOLS, availability_note
from .. import theme as T
from ..widgets.common import button, dot_pixmap, label
from ..widgets.model_list import fill_models, model_value
from ..worker import run_async

log = logging.getLogger("vectoria.ui.agents")

ROLE_NAMES = {"orchestrator": "Orquestador", "worker": "Trabajador", "reviewer": "Revisor",
              "researcher": "Investigador"}
KIND_NAMES = (("API", "api"), ("Terminal (CLI)", "cli"))
EFFORT_NAMES = {"minimal": "Mínimo", "low": "Bajo", "medium": "Medio", "high": "Alto",
                "xhigh": "Muy alto", "max": "Máximo", "ultra": "Ultra"}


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
    """Campos del frontmatter + instrucciones, y proyectos donde aparece el agente."""

    def __init__(self, registry: ProviderRegistry, skills: SkillRepository,
                 mcp_servers=lambda: [], parent: QWidget | None = None):
        super().__init__(parent)
        self.mcp_servers = mcp_servers
        self.registry = registry
        self.skills = skills
        self._extra: dict[str, Any] = {}
        self._catalog: dict[str, cli_models.CliModel] = {}
        self._gemini_asked = False
        self._had_plugins = False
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
        self.model.setMaxVisibleItems(20)
        self.effort = QComboBox()
        self.model.currentIndexChanged.connect(
            lambda _=None: self._fill_efforts(self.effort.currentData() or ""))
        self.effort.setToolTip("Nivel de razonamiento (Claude Code, Codex, Gemini, Anthropic).")
        self.cli_comm = QCheckBox("Permitir comunicación con otros agentes")
        self.cli_comm.setToolTip(
            "En el chat 1:1 permite enviar y recibir mensajes con otros agentes vía VectorIA.")
        self.cli_comm.toggled.connect(self._sync_cli_comm)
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
        self.plugin_list = _checklist()
        self.project_list = _checklist()
        self.color = QLineEdit()
        self.instructions = QPlainTextEdit()
        self.instructions.setMinimumHeight(180)
        for lbl, w in (("Id", self.id), ("Nombre", self.name), ("Rol", self.role),
                       ("Tipo", self.kind), ("Proveedor", self.provider), ("Modelo", self.model),
                       ("Esfuerzo", self.effort), ("Comunicación", self.cli_comm)):
            form.addRow(lbl, w)
        self._form_layout = form
        form.addRow("Temperatura", self._wrap(trow))
        form.addRow("Máx. tokens", self.max_tokens)
        form.addRow("Presupuesto diario", self.budget)
        form.addRow("Herramientas", self.tools)
        form.addRow("Permisos", self.network)
        form.addRow("Escritura", self.write)
        form.addRow("Comandos", self.commands)
        form.addRow("Comandos permitidos", self.allowed)
        form.addRow("Skills sueltas", self.skill_list)
        form.addRow("Plugins", self.plugin_list)
        form.addRow("Servidores MCP", self.mcp_list)
        form.addRow("Proyectos", self.project_list)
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

    def _fill_providers(self, select: str = "", model: str | None = None) -> None:
        """Repuebla «Proveedor» filtrado por «Tipo» (API/Terminal), a ``select`` si procede."""
        want_cli = self.kind.currentData() == "cli"
        self.provider.blockSignals(True)
        self.provider.clear()
        for cfg in self.registry.selectable():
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
        self._fill_models(select=model)

    def _is_cli(self) -> bool:
        return self.kind.currentData() == "cli"

    def _show_connection_fields(self):
        cli = self._is_cli()
        self._form_layout.setRowVisible(self.cli_comm, cli)
        if cli:
            has_send = any(
                self.tools.item(i).data(Qt.ItemDataRole.UserRole) == "send_message"
                and self.tools.item(i).checkState() == Qt.CheckState.Checked
                for i in range(self.tools.count())
            )
            self.cli_comm.blockSignals(True)
            self.cli_comm.setChecked(has_send)
            self.cli_comm.blockSignals(False)
        for widget in (self.max_tokens, self.budget, self.tools, self.network, self.write,
                       self.commands, self.allowed, self.mcp_list,
                       self.temperature.parentWidget()):
            self._form_layout.setRowVisible(widget, not cli)

    def _sync_cli_comm(self, checked: bool) -> None:
        state = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
        for i in range(self.tools.count()):
            it = self.tools.item(i)
            if it.data(Qt.ItemDataRole.UserRole) == "send_message":
                it.setCheckState(state)
                break

    def model_value(self) -> str:
        return model_value(self.model)

    def _fill_models(self, *_args: Any, select: str | None = None) -> None:
        provider = self.provider.currentData() or ""
        cfg = self.registry.get(provider)
        cli = self._is_cli()
        if select is None:      # cambio a mano: el predeterminado del nuevo proveedor
            select = "" if cli or not cfg else cfg.default_model
        self.model.blockSignals(True)
        self._catalog = {m.id: m for m in cli_models.catalog(provider)} if cli else {}
        if cli:
            self.model.clear()
            self.model.setEditable(False)
            for m in self._catalog.values():
                self.model.addItem(m.label, m.id)
            if select and select not in self._catalog:
                self.model.addItem(f"{select} (fuera de la lista)", select)
            self.model.setCurrentIndex(max(0, self.model.findData(select or "default")))
        else:
            fill_models(self.model, self.registry, provider, select,
                        lambda: self._models_ready(provider))
        self.model.blockSignals(False)
        self._fill_efforts(self.effort.currentData() or "")
        if hasattr(self, "_form_layout"):
            self._show_connection_fields()
        if provider == "gemini-cli" and not self._gemini_asked:
            self._gemini_asked = True
            run_async(cli_models.refresh_gemini, self._gemini_ready)

    def _models_ready(self, provider: str) -> None:
        """Llegó el listado del proveedor: se amplía sin cambiar lo elegido."""
        if self.provider.currentData() == provider:
            effort = self.effort.currentData() or ""
            self._fill_models(select=self.model_value())
            self._fill_efforts(effort)

    def _gemini_ready(self, ok: bool) -> None:
        if ok:
            self._models_ready("gemini-cli")

    def _fill_efforts(self, select: str = "") -> None:
        entry = self._catalog.get(self.model_value())
        efforts = entry.efforts if entry else EFFORTS
        required = bool(entry and entry.effort_required)
        self.effort.blockSignals(True)
        self.effort.clear()
        if not required:
            self.effort.addItem("Por defecto", "")
        for e in efforts:
            self.effort.addItem(EFFORT_NAMES.get(e, e), e)
        idx = self.effort.findData(select)
        if idx < 0:
            idx = self.effort.findData("medium") if required else 0
        self.effort.setCurrentIndex(max(0, idx))
        self.effort.blockSignals(False)

    def load_projects(self, agent_id: str, projects: list) -> None:
        """Marcado: el agente aparece en ese proyecto."""
        self.project_list.clear()
        for p in projects:
            it = QListWidgetItem(p["name"])
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            on = agent_id not in scope.disabled(p["path"])
            it.setCheckState(Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)
            it.setToolTip(p["path"])
            it.setData(Qt.ItemDataRole.UserRole, p["path"])
            self.project_list.addItem(it)
        if not projects:
            it = QListWidgetItem("Añade proyectos en la barra lateral.")
            it.setFlags(Qt.ItemFlag.NoItemFlags)
            self.project_list.addItem(it)

    def save_projects(self, agent_id: str) -> None:
        for i in range(self.project_list.count()):
            it = self.project_list.item(i)
            path = it.data(Qt.ItemDataRole.UserRole)
            if not path or not os.path.isdir(path):     # no recrear carpetas borradas
                continue
            on = it.checkState() == Qt.CheckState.Checked
            if on == (agent_id in scope.disabled(path)):
                scope.set_enabled(path, agent_id, on)

    def load(self, data: dict[str, Any], body: str) -> None:
        known = {"id", "name", "role", "provider", "model", "effort", "temperature", "max_tokens",
                 "tools", "permissions", "budget_daily_usd", "skills", "plugins", "color",
                 "mcp"}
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
        self._fill_providers(provider_id, str(data.get("model") or ""))
        self._fill_efforts(str(data.get("effort") or ""))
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
        selected_tools = list(data.get("tools") or [])
        _set_checked(self.tools, selected_tools, tool_items)
        self.cli_comm.blockSignals(True)
        self.cli_comm.setChecked("send_message" in selected_tools)
        self.cli_comm.blockSignals(False)
        for i in range(self.tools.count()):
            info = TOOLS.get(self.tools.item(i).data(Qt.ItemDataRole.UserRole))
            if info and info.phase > LAST_BUILT_PHASE:
                self.tools.item(i).setForeground(QColor(T.MUTED))
        perms = data.get("permissions") or {}
        self.network.setChecked(perms.get("network") is True)
        self.write.setCurrentText(str(perms.get("write", "none")))
        self.commands.setCurrentText(str(perms.get("commands", "none")))
        self.allowed.setText(", ".join(perms.get("allowed_commands") or []))
        library = self.skills.plugins()
        skills = list(data.get("skills") or [])
        packaged = {s for p in library.values() for s in p["skills"]}
        _set_checked(self.skill_list, skills,
                     [(s.name, s.description) for s in self.skills.list()
                      if s.name not in packaged or s.name in skills])
        self._had_plugins = "plugins" in data
        shared = [n for n, p in library.items() if p["shared"]]
        _set_checked(self.plugin_list,
                     list(data.get("plugins") or []) if self._had_plugins else shared,
                     [(n, f"{p['description']}\nSkills: {', '.join(p['skills'])}".strip())
                      for n, p in library.items()])
        _set_checked(self.mcp_list, list(data.get("mcp") or []),
                     [(n, "Servidor MCP (vista MCP)") for n in self.mcp_servers()])
        self.color.setText(str(data.get("color", "#ff1744")))
        self.instructions.setPlainText(body.strip())

    def dump(self) -> tuple[dict[str, Any], str]:
        fm: dict[str, Any] = {
            "id": self.id.text().strip(), "name": self.name.text().strip(),
            "role": self.role.currentData(), "provider": self.provider.currentData() or "",
            "model": self.model_value(),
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
        if self._had_plugins or self.plugin_list.count():
            fm["plugins"] = _checked(self.plugin_list)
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
                 mcp_servers=lambda: [], project_path=lambda: None, projects=lambda: []):
        super().__init__(parent)
        self.repo = repo
        self.registry = registry
        self.skills = skills
        self.store = store
        self.memory_factory = memory_factory
        self.project_path = project_path
        self.projects = projects
        self.current: str | None = None
        self._last_tab = 0
        lay = QVBoxLayout(self)
        lay.setContentsMargins(32, 28, 32, 16)
        lay.setSpacing(6)
        lay.addWidget(label("Agentes", "H1"))
        lay.addWidget(label('Almacén de agentes · CLI usa su terminal y comandos /. '
                            'API usa proveedor, modelo y permisos. En «Proyectos» eliges dónde aparece '
                            'cada uno; @id lo selecciona en el chat.', 'Muted', wrap=True))
        lay.addSpacing(8)
        split = QSplitter(Qt.Orientation.Horizontal)
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        self.list = QListWidget()
        self.list.currentItemChanged.connect(self._on_select)
        ll.addWidget(self.list, 1)
        for text, kind in (('＋ Agente CLI', 'cli'), ('＋ Agente API', 'api')):
            new = button(text, 'Ghost')
            new.clicked.connect(lambda _, k=kind: self.new_agent(k))
            ll.addWidget(new)
        duplicate = button('Duplicar agente…', 'Ghost')
        duplicate.clicked.connect(self.duplicate_agent)
        ll.addWidget(duplicate)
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
        for cli, title in ((True, 'CLI · terminales'), (False, 'APIs · modelos remotos')):
            header = QListWidgetItem(title)
            header.setFlags(Qt.ItemFlag.ItemIsEnabled)
            font = header.font()
            font.setBold(True)
            header.setFont(font)
            header.setForeground(QColor(T.ACCENT))
            self.list.addItem(header)
            group = [a for a in agents if bool(self.registry.get(a.provider) and
                     self.registry.get(a.provider).type == 'cli') == cli]
            for a in group:
                it = QListWidgetItem(f"{a.name}  ·  {ROLE_NAMES.get(a.role, a.role)}")
                it.setIcon(QIcon(dot_pixmap(a.color, 10)))
                tip = f"@{a.id} · {a.provider}/{a.model or 'sin modelo'}"
                if a.id in off:
                    it.setForeground(QColor(T.MUTED))
                    tip += "\nNo aparece en el proyecto abierto."
                it.setToolTip(tip)
                it.setData(Qt.ItemDataRole.UserRole, a.id)
                self.list.addItem(it)
        for aid, errs in self.repo.errors.items():
            it = QListWidgetItem(f"⚠ {aid} (inválido)")
            it.setForeground(QColor(T.AMBER))
            it.setToolTip("\n".join(errs))
            it.setData(Qt.ItemDataRole.UserRole, aid)
            self.list.addItem(it)
        self.list.blockSignals(False)
        if not agents and not self.repo.errors:
            self.current = None
            self.form.setEnabled(False)
            self.markdown.clear()
            self.del_btn.setEnabled(False)
            self.status.setText("No hay agentes. Crea uno con «＋».")
        ids = [a.id for a in agents]
        target = select if select in ids or select in self.repo.errors else (ids[0] if ids else None)
        for i in range(self.list.count()):
            if self.list.item(i).data(Qt.ItemDataRole.UserRole) == target:
                self.list.setCurrentRow(i)
                break

    def _on_select(self, item: QListWidgetItem | None, _prev: Any = None) -> None:
        if not item or not item.data(Qt.ItemDataRole.UserRole):
            return
        self.open_agent(item.data(Qt.ItemDataRole.UserRole))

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
        self.form.load_projects(agent_id, self.projects())
        self.memory.load(self.memory_factory(agent_id))
        self.del_btn.setEnabled(True)
        errs = self.repo.errors.get(agent_id)
        self.status.setText(("⚠ " + " · ".join(errs)) if errs else f"Perfil guardado · @{agent_id}")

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
        self.form.save_projects(agent.id)
        self.store.audit("usuario", "agent.save", agent.id, "ok",
                         {"provider": agent.provider, "model": agent.model, "tools": agent.tools})
        self.refresh(agent.id)
        self.status.setText("✓ Guardado" + (" · " + " · ".join(warnings) if warnings else ""))
        self.agents_changed.emit()

    def new_agent(self, kind="api") -> None:
        aid, ok = QInputDialog.getText(self, "Nuevo agente", "Id (minúsculas, sin espacios):")
        aid = aid.strip().lower()
        if not ok or not aid:
            return
        if not ID_RE.match(aid) or self.repo.get(aid):
            QMessageBox.warning(self, "Nuevo agente", "Id inválido o ya existente.")
            return
        choices = [cfg for cfg in self.registry.selectable() if (cfg.type == 'cli') == (kind == 'cli')]
        default = next((cfg for cfg in choices if cfg.enabled and self.registry.has_key(cfg.id)),
                       choices[0] if choices else None)
        if default is None:
            self.status.setText('Configura un proveedor de ese tipo antes de crear el agente.')
            return
        model = default.default_model or ('default' if kind == 'cli' else '')
        text = new_agent_template(aid, default.id, model)
        self.repo.save_text(text, expected_id=aid)
        self.store.audit("usuario", "agent.create", aid, "ok")
        self.refresh(aid)
        self.agents_changed.emit()

    def duplicate_agent(self):
        agent = self.repo.get(self.current or '')
        if agent is None:
            return
        aid, ok = QInputDialog.getText(self, 'Duplicar agente', 'Nuevo id (sin memoria ni conversaciones):')
        aid = aid.strip().lower()
        if not ok:
            return
        if not ID_RE.fullmatch(aid) or self.repo.get(aid):
            self.status.setText('Id inválido o ya existente.')
            return
        fm = agent.frontmatter()
        fm.update(id=aid, name=agent.name + ' · copia')
        self.repo.save_text(render(fm, agent.instructions), expected_id=aid)
        self.refresh(aid)
        self.agents_changed.emit()

    def delete_agent(self) -> None:
        if not self.current:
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
