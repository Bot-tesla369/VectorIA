"""Ventana principal de VectorIA."""
from __future__ import annotations

import ctypes
import logging
import sys
from dataclasses import replace
from pathlib import Path

from PyQt6.QtCore import QByteArray, QSize, Qt, QTimer
from PyQt6.QtGui import QAction, QCloseEvent, QIcon, QKeySequence, QShortcut
from PyQt6.QtWidgets import (QFileDialog, QFrame, QHBoxLayout, QMainWindow, QMenu,
                             QMessageBox, QPushButton, QStackedWidget, QSystemTrayIcon, QVBoxLayout, QWidget)

from .. import APP_NAME, events
from ..agents import scope
from ..agents.skills import SkillError
from ..agents.invocations import expand as expand_skills, names as skill_names
from ..agents.definition import AgentDef, AgentError
from ..chat import BudgetExceeded, ChatService, ChatTarget
from ..orchestration.orchestrator import Orchestrator
from ..orchestration.router import route, chain_request
from ..config import Settings
from ..events import Event, EventBus
from ..providers.base import ProviderError
from ..providers.cli import efforts_for
from ..providers.pricing import format_cost, format_total, unpriced_note
from ..providers.registry import ProviderRegistry
from ..providers.terminal_controls import send_control
from ..tools.registry import CHAT_READ_TOOLS
from ..store import Store
from . import theme as T
from .bridge import QtBridge
from .layout import ScrollStack
from .appearance import GlassBackdrop
from .reload import import_error, source_stamp
from .views.agents import AgentsView
from .views.office import OfficeView
from .views.mcp import McpView
from .views.plugins import PluginsView
from .worker import run_async
from ..plugins.importer import PluginManager
from .views.audit import AuditView
from .views.chat import ChatView
from .views.console import ConsoleView
from .views.placeholder import PlaceholderView
from .views.providers import ProvidersView
from .views.settings import SettingsView
from .views.skills import SkillsView
from .views.tasks import TasksView
from .widgets.command_palette import CommandPalette
from .widgets.common import button, icon, label
from .widgets.input_bar import SLASH_COMMANDS, InputBar
from .widgets.right_panel import RightPanel
from .widgets.sidebar import Sidebar

log = logging.getLogger("vectoria.ui")

# Pestañas principales (barra superior).
TABS = [("chat", "Chat", "Ctrl+1"), ("office", "Oficina", "Ctrl+2"),
        ("tasks", "Tareas", "Ctrl+3"), ("console", "Consola", "Ctrl+4")]

PLACEHOLDERS = {}

# Agentes de Tipo Terminal: en el chat 1:1 directo (no en el orquestador ni la cadena,
# que necesitan el protocolo de herramientas estructurado) se hablan por el puente a una
# sesión kitty real en vez del CLI sin cabecera (K2, decisión de Daniel, 2026-11-29).
TERMINAL_BRIDGE_PROVIDERS = {"claude-cli", "codex-cli", "gemini-cli"}


class MainWindow(QMainWindow):
    def __init__(self, store: Store, settings: Settings, bus: EventBus,
                 registry: ProviderRegistry, chat: ChatService, orchestrator: Orchestrator,
                 sandbox=None):
        super().__init__()
        self.orch = orchestrator
        self.sandbox = sandbox
        self.store = store
        self.settings = settings
        self.bus = bus
        self.registry = registry
        self.chat_service = chat
        self.agent_status: dict[str, str] = {}
        self.agents: dict[str, AgentDef] = {}
        self.bridge = QtBridge(bus, self)
        self.bridge.event.connect(self._on_event)
        self.current_view = "chat"
        self.conversation_id: int | None = None

        if sys.platform != "win32":
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        else:
            self._apply_windows_dark_titlebar()
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(QIcon(str(T.ASSETS_DIR / "vectoria.svg")))
        self.resize(1440, 900)
        self.setMinimumSize(640, 360)

        root = GlassBackdrop()
        root.setObjectName("Root")
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        outer.addLayout(body, 1)

        # ------------------------------------------------------ barra lateral
        self.sidebar = Sidebar()
        self.sidebar.navigate.connect(self.go)
        self.sidebar.open_project.connect(self.choose_project)
        self.sidebar.project_selected.connect(self.set_project)
        self.sidebar.project_removed.connect(self.remove_project)
        body.addWidget(self.sidebar)

        # ------------------------------------------------------ zona central
        center = QWidget()
        cl = QVBoxLayout(center)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(0)
        top = QFrame()
        top.setObjectName("TopBar")
        tl = QHBoxLayout(top)
        tl.setContentsMargins(6, 0, 10, 0)
        tl.setSpacing(2)
        self.left_toggle = self._tool_button("panel-left", "Mostrar/ocultar barra lateral (Ctrl+B)")
        self.left_toggle.clicked.connect(self.toggle_sidebar)
        tl.addWidget(self.left_toggle)
        self.tab_btns: dict[str, QPushButton] = {}
        for key, text, sc in TABS:
            b = button(text, "Tab", tip=sc, checkable=True)
            b.clicked.connect(lambda _=False, k=key: self.go(k))
            self.tab_btns[key] = b
            tl.addWidget(b)
        tl.addStretch()
        self.reload_btn = button("↻ Hay cambios · Reiniciar", "Primary",
                                 tip="El código ha cambiado (Ctrl+Shift+R)")
        self.reload_btn.clicked.connect(self.restart_app)
        self.reload_btn.hide()
        tl.addWidget(self.reload_btn)
        self.restart_requested = False
        self._source = source_stamp()
        self._source_timer = QTimer(self)
        self._source_timer.setInterval(3000)
        self._source_timer.timeout.connect(self._check_source)
        self._source_timer.start()
        self.cost_label = label("$0.00 hoy", "Cost")
        self.cost_label.setToolTip("Gasto total de hoy en APIs")
        tl.addWidget(self.cost_label)
        self.right_toggle = self._tool_button("panel-right", "Mostrar/ocultar panel del equipo (Ctrl+J)")
        self.right_toggle.clicked.connect(self.toggle_right_panel)
        tl.addWidget(self.right_toggle)
        cl.addWidget(top)

        self.stack = ScrollStack()
        self.views: dict[str, QWidget] = {}
        self.chat = ChatView(registry)
        assert self.chat.target is not None
        self.chat.target.agent_changed.connect(self._agent_changed)
        self.chat.target.model_changed.connect(self._agent_model_changed)
        self.chat.target.native_command.connect(self.configure_terminal)
        self._add_view("chat", self.chat)
        self.console = ConsoleView(self._project_path, self._agent_for_provider)
        self._add_view("console", self.console)
        self.agents_view = AgentsView(
            chat.agents, registry, chat.skills, store, chat.memory_for,
            mcp_servers=lambda: list(chat.mcp.servers()) if chat.mcp else [],
            project_path=self._project_path, projects=self.visible_projects)
        self.agents_view.agents_changed.connect(self.reload_agents)
        self._add_view("agents", self.agents_view)
        self._add_view("skills", SkillsView(chat.skills, store))
        self.tasks_view = TasksView(orchestrator.board, store,
                                    lambda: {a.id: a.color for a in self.agents.values()},
                                    {"demo": self.start_demo, "retry": orchestrator.retry_task,
                                     "cancel": orchestrator.cancel_task,
                                     "integrate": self.integrate_task,
                                     "discard": self.discard_task, "diff": orchestrator.diff})
        self._add_view("tasks", self.tasks_view)
        self.office = OfficeView()
        self.office.open_chat.connect(self.open_agent_chat)
        self.office.demo_requested.connect(lambda: self.start_demo(stay="office"))
        self._add_view("office", self.office)
        self.providers_view = ProvidersView(registry, store)
        self.providers_view.providers_changed.connect(self._providers_changed)
        self.providers_view.use_everywhere.connect(self.use_model_everywhere)
        self._add_view("providers", self.providers_view)
        if chat.mcp is not None:
            self.mcp_view = McpView(chat.mcp, self._project_path)
            self._add_view("mcp", self.mcp_view)
        if chat.mcp is not None:
            def plugin_model():
                agent = self.active_agent()
                return (agent.provider, agent.model) if agent else ("mock", "mock-rapido")
            self.plugins_view = PluginsView(PluginManager(chat.mcp), plugin_model)
            self.plugins_view.changed.connect(self.reload_agents)
            self.plugins_view.skill_requested.connect(self.insert_skill)
            self.plugins_view.changed.connect(self.mcp_view.reload)
            self._add_view("plugins", self.plugins_view)
        for key, (title, sub, text, phase) in PLACEHOLDERS.items():
            self._add_view(key, PlaceholderView(title, sub, text, phase))
        self.audit_view = AuditView(store)
        self._add_view("audit", self.audit_view)
        self.settings_view = SettingsView(settings, store, sandbox, self._project_path)
        from PyQt6.QtWidgets import QScrollArea
        settings_scroll = QScrollArea()
        settings_scroll.setWidgetResizable(True)
        settings_scroll.setWidget(self.settings_view)
        self._add_view("settings", settings_scroll)
        cl.addWidget(self.stack, 1)

        # ------------------------------------------------------ barra de entrada
        # En la columna central: no se extiende bajo las barras laterales, que se
        # pliegan o compactan por su cuenta (ver _fit_panels).
        self.input = InputBar()
        self.input.send.connect(self.on_send)
        self.input.stop.connect(self.stop_all)
        cl.addWidget(self.input)
        body.addWidget(center, 1)

        # ------------------------------------------------------ panel derecho
        self.right = RightPanel()
        self.right.decide.connect(self.decide_approval)
        self.right.view.connect(self.view_approval)
        body.addWidget(self.right)

        self._setup_shortcuts()
        self._setup_tray()
        self._restore_state()
        self.refresh_projects()
        self.reload_agents()
        self.refresh_cost()
        self.refresh_approvals()
        self.input.focus()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if hasattr(self, "right") and hasattr(self, "_compact_panels"):
            self._fit_panels()

    def _fit_panels(self) -> None:
        compact = (self.width() < 1000, self.width() < 1250)
        if compact == self._compact_panels:
            return
        self._compact_panels = compact
        self.sidebar.setVisible(not compact[0] and not self.settings.get("ui.sidebar_collapsed", False))
        self.right.setVisible(not compact[1] and not self.settings.get("ui.right_panel_collapsed", False))

    # ------------------------------------------------------- cambios de código
    def _check_source(self) -> None:
        if source_stamp() != self._source:
            self.reload_btn.show()

    def restart_app(self) -> None:
        error = import_error()
        if error:
            self.go("chat")
            self.chat.add_message("error", "Reinicio",
                                  f"El código está a medio cambiar; inténtalo en un momento "
                                  f"({error}).")
            return
        self.restart_requested = True
        self.close()

    # ----------------------------------------------------------------- vistas
    def _tool_button(self, ic: str, tip: str) -> QPushButton:
        b = QPushButton()
        b.setObjectName("Ghost")
        b.setIcon(icon(ic))
        b.setIconSize(QSize(18, 18))
        b.setToolTip(tip)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        return b

    def _add_view(self, key: str, w: QWidget) -> None:
        self.views[key] = w
        self.stack.addWidget(w)

    def go(self, key: str) -> None:
        if key not in self.views:
            log.warning("Vista desconocida: %s", key)
            return
        self.current_view = key
        self.stack.setCurrentWidget(self.views[key])
        for k, b in self.tab_btns.items():
            b.setChecked(k == key)
        self.sidebar.set_active(key)
        self.settings.set("ui.last_view", key)

    def toggle_sidebar(self) -> None:
        self.sidebar.setVisible(not self.sidebar.isVisible())
        self.settings.set("ui.sidebar_collapsed", not self.sidebar.isVisible())

    def toggle_right_panel(self) -> None:
        self.right.setVisible(not self.right.isVisible())
        self.settings.set("ui.right_panel_collapsed", not self.right.isVisible())

    def _setup_shortcuts(self) -> None:
        for key, _text, sc in TABS:
            QShortcut(QKeySequence(sc), self, activated=lambda k=key: self.go(k))
        QShortcut(QKeySequence("Ctrl+."), self, activated=self.stop_all)
        QShortcut(QKeySequence("Ctrl+N"), self, activated=self.new_conversation)
        QShortcut(QKeySequence("Ctrl+K"), self, activated=self.open_palette)
        QShortcut(QKeySequence("Ctrl+B"), self, activated=self.toggle_sidebar)
        QShortcut(QKeySequence("Ctrl+J"), self, activated=self.toggle_right_panel)
        QShortcut(QKeySequence("Ctrl+L"), self, activated=self.input.focus)
        QShortcut(QKeySequence("Ctrl+Shift+R"), self, activated=self.restart_app)

    def palette_commands(self) -> list[tuple[str, str, object]]:
        cmds: list[tuple[str, str, object]] = [
            (f"Ir a {text}", sc, (lambda k=key: self.go(k))) for key, text, sc in TABS]
        for key, title in (("agents", "Agentes"), ("skills", "Skills"), ("mcp", "MCP"),
                           ("plugins", "Plugins"),
                           ("providers", "APIs"), ("audit", "Auditoría"), ("settings", "Ajustes")):
            cmds.append((f"Ir a {title}", "", (lambda k=key: self.go(k))))
        cmds += [
            ("Nueva conversación", "Ctrl+N", self.new_conversation),
            ("Detener todo", "Ctrl+.", self.stop_all),
            ("Reiniciar VectorIA", "Ctrl+Shift+R", self.restart_app),
            ("Abrir carpeta de proyecto…", "", self.choose_project),
            ("Mostrar/ocultar barra lateral", "Ctrl+B", self.toggle_sidebar),
            ("Mostrar/ocultar panel del equipo", "Ctrl+J", self.toggle_right_panel),
        ]
        return cmds

    def open_palette(self) -> None:
        CommandPalette(self.palette_commands(), self).exec()

    # --------------------------------------------------------------- proyectos
    def visible_projects(self) -> list:
        hidden = set(self.settings.get("ui.hidden_projects") or [])
        return [p for p in self.store.list_projects() if p["id"] not in hidden]

    def refresh_projects(self) -> None:
        current = self.settings.get("last_project_id")
        projects = self.visible_projects()
        if current is not None and not any(p["id"] == current for p in projects):
            current = None
        self.sidebar.set_projects(projects, current)

    def choose_project(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Abrir carpeta de proyecto", str(Path.home()))
        if not path:
            return
        pid = self.store.add_project(Path(path).name, path)
        self.store.audit("usuario", "project.open", path, "ok")
        self.set_project(pid)

    def set_project(self, project_id: int) -> None:
        hidden = self.settings.get("ui.hidden_projects") or []
        self.settings.set("ui.hidden_projects", [i for i in hidden if i != project_id])
        self.settings.set("last_project_id", project_id)
        self.settings.save()
        self.conversation_id = None
        self.refresh_projects()
        self.reload_agents()

    def _project_path(self) -> str | None:
        pid = self.settings.get("last_project_id")
        row = self.store.get_project(pid) if pid is not None else None
        return row["path"] if row is not None else None

    def remove_project(self, project_id: int) -> None:
        """Solo lo oculta: la carpeta y sus conversaciones se conservan."""
        hidden = self.settings.get("ui.hidden_projects") or []
        self.settings.set("ui.hidden_projects", sorted({*hidden, project_id}))
        if self.settings.get("last_project_id") == project_id:
            self.settings.set("last_project_id", None)
            self.conversation_id = None
        self.settings.save()
        self.refresh_projects()
        self.reload_agents()

    # ------------------------------------------------------------------- chat
    def _ensure_conversation(self) -> int:
        if self.conversation_id is None:
            self.conversation_id = self.store.create_conversation(
                self.settings.get("last_project_id"), "Conversación")
        return self.conversation_id

    def new_conversation(self) -> None:
        self.conversation_id = None
        self.chat.clear()
        self.chat.show_welcome()
        self.go("chat")

    # ---------------------------------------------------------------- agentes
    def reload_agents(self) -> None:
        project = self._project_path()
        self.chat_service.agents.set_project(project)
        self.chat_service.skills.set_project(project)
        off = scope.disabled(project)
        agents = [a for a in self.chat_service.agents.list() if a.id not in off]
        self.agents = {a.id: a for a in agents}
        active = self.settings.get("chat.agent", "asistente")
        if active not in self.agents and agents:
            active = agents[0].id
        assert self.chat.target is not None
        self.chat.target.load(agents, active)
        self.input.editor.set_agents(list(self.agents))
        self._refresh_composer()
        self.office.set_agents(agents)
        if hasattr(self, "agents_view"):
            self.agents_view.refresh(self.agents_view.current)
        if hasattr(self, "console"):
            self.console.refresh_rows()
        self.refresh_team()

    def _agent_changed(self, agent_id: str) -> None:
        self.settings.set("chat.agent", agent_id)
        self._refresh_composer()

    def _refresh_composer(self):
        agent = self.active_agent()
        self.input.editor.set_context(agent.provider if agent else '', skill_names(self.chat_service.skills),
                                      {a.id: a.provider for a in self.agents.values()})

    def insert_skill(self, name: str):
        self.go('chat')
        self.input.editor.insertPlainText(f'//{name} ')
        self.input.focus()

    def configure_terminal(self, agent_id: str, command: str):
        agent = self.chat_service.agents.get(agent_id)
        if agent is None or agent.provider not in TERMINAL_BRIDGE_PROVIDERS:
            self.chat.add_message('error', 'Terminal', 'Selecciona un agente CLI.')
            return
        project = self._project_path()
        self.agents_view.status.setText(f'Abriendo {agent.name} · {command}…')
        def job():
            session = self.terminal_bridge.ensure_open(agent.id, agent.provider, agent.name, cwd=project,
                                                      model=agent.model, effort=agent.extra.get('effort', ''))
            send_control(self.terminal_bridge, session, command)
        def done(_):
            message = f'{command} enviado a {agent.name}. Completa el menú en su terminal kitty.'
            self.agents_view.status.setText(message)
            self.chat.add_message('system', 'Configuración CLI', message)
        def fail(error):
            self.agents_view.status.setText(str(error))
            self.chat.add_message('error', 'Terminal', str(error))
        run_async(job, done, fail)

    def _agent_model_changed(self, agent_id: str, provider: str, model: str) -> None:
        """Selector rápido: guarda proveedor/modelo en el AGENT.md del agente."""
        agent = self.agents.get(agent_id)
        if agent is None:
            return
        agent.provider, agent.model = provider, model
        try:
            saved, _ = self.chat_service.agents.save(
                agent, providers=[c.id for c in self.registry.all()])
        except AgentError as e:
            self.chat.add_message("error", "Agente", "\n".join(e.errors))
            return
        self.agents[agent_id] = saved
        self.store.audit("usuario", "agent.model", agent_id, "ok", {"provider": provider,
                                                                    "model": model})
        self.refresh_team()
        self._refresh_composer()

    def use_model_everywhere(self, provider: str, model: str) -> None:
        answer = QMessageBox.question(
            self, "Usar en todos los agentes",
            f"Todos los agentes pasarán a usar {provider}/{model} y se quitarán sus "
            "proveedores de reserva. ¿Continuar?")
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            count = self.apply_model_to_agents(provider, model)
        except (AgentError, OSError) as e:
            QMessageBox.warning(self, "No se pudo cambiar", str(e))
            return
        self.go("chat")
        self.chat.add_message("system", "Agentes",
                              f"{count} agentes usan ahora `{provider}/{model}`.")

    def apply_model_to_agents(self, provider: str, model: str) -> int:
        count = self.chat_service.agents.use_model(provider, model)
        self.store.audit("usuario", "agents.use_model", f"{provider}/{model}", "ok",
                         {"agentes": count})
        self.reload_agents()
        return count

    def _providers_changed(self) -> None:
        self.reload_agents()

    def _sensitivity(self) -> str:
        pid = self.settings.get("last_project_id")
        row = self.store.get_project(pid) if pid is not None else None
        return row["sensitivity"] if row is not None else "normal"

    def active_agent(self) -> AgentDef | None:
        assert self.chat.target is not None
        return self.agents.get(self.chat.target.current_agent())

    def _agent_for_provider(self, provider: str) -> AgentDef | None:
        """Para Consola: qué agente de Agentes presta su modelo/esfuerzo a una terminal nativa."""
        active = self.active_agent()
        if active and active.provider == provider:
            return active
        return next((a for a in self.agents.values() if a.provider == provider), None)

    def current_target(self, agent: AgentDef | None = None) -> ChatTarget | None:
        agent = agent or self.active_agent()
        if agent is None:
            return None
        handlers = {}
        project = self._project_path()
        if project:
            from ..tools.workspace import Workspace
            ws = Workspace(project, None, audit=lambda a, t, r, aid=agent.id:
                           self.store.audit(aid, a, t, r))
            # En el chat 1:1 solo hay lectura; escribir y ejecutar es cosa de las tareas.
            handlers = ws.handlers([t for t in agent.tools if t in CHAT_READ_TOOLS])
        return self.chat_service.target_for(agent, project, handlers)

    def _agent_name(self, agent_id: str | None) -> tuple[str, str]:
        a = self.agents.get(agent_id or "")
        return (a.name, a.color) if a else ((agent_id or "Agente"), T.ACCENT)

    def on_send(self, text: str) -> None:
        self.go("chat")
        chain = chain_request(text)
        if chain is not None:
            self.start_chain(chain)
            return
        if text.startswith("/") and not text.startswith("//"):
            command = text.split()[0].lower()
            from .widgets.input_bar import SLASH_COMMANDS
            agent = self.active_agent()
            if command not in SLASH_COMMANDS and agent and agent.provider in TERMINAL_BRIDGE_PROVIDERS:
                self.configure_terminal(agent.id, text)
            else:
                self.run_slash(text)
            return
        r = route(text, list(self.agents))
        if r.unknown:
            self.chat.add_message("error", "No enviado",
                                  f"No hay ningún agente «@{r.unknown}». Disponibles: "
                                  + ", ".join(f"@{a}" for a in self.agents))
            return
        agent = self.agents.get(r.agent_id) if r.agent_id else self.active_agent()
        if agent is None:
            self.chat.add_message("error", "No enviado", "No hay agentes configurados.")
            return
        if not r.text:
            self.chat.add_message("error", "No enviado", "Escribe algo después de la mención.")
            return
        if r.text.startswith('/') and not r.text.startswith('//') and agent.provider in TERMINAL_BRIDGE_PROVIDERS:
            self.configure_terminal(agent.id, r.text)
            return
        try:
            expanded, selected_skills = expand_skills(r.text, self.chat_service.skills.for_project(self._project_path()))
        except SkillError as error:
            self.chat.add_message('error', 'Skill', str(error))
            return
        if selected_skills:
            agent = replace(agent, skills=list(dict.fromkeys([*agent.skills, *selected_skills])))
            r.text = expanded
        conv = self._ensure_conversation()
        shown = text if r.agent_id else f"→ @{agent.id}  {text}"
        use_bridge = (
            agent.provider in TERMINAL_BRIDGE_PROVIDERS
            and (agent.role != "orchestrator" or agent.provider == "gemini-cli"
                 or "create_tasks" not in agent.tools)
        )
        if use_bridge:
            self.chat.add_message("user", "Tú", shown)
            self.bus.emit(events.USER_MESSAGE, text=r.text, conversation_id=conv, to=agent.id)
            self._dispatch_bridge(conv, r.text, agent)
            return
        if agent.role == "orchestrator":
            target = self.orch.planning_target(agent, conv, self.settings.get("last_project_id"),
                                               self._project_path())
        else:
            target = self.current_target(agent)
        assert target is not None
        self.chat.add_message("user", "Tú", shown)
        self.bus.emit(events.USER_MESSAGE, text=r.text, conversation_id=conv, to=agent.id)
        self._dispatch(conv, r.text, target)

    # ------------------------------------------------------ puente con terminal real (K2)
    @property
    def terminal_bridge(self):
        return self.chat_service.terminal_bridge

    @terminal_bridge.setter
    def terminal_bridge(self, value) -> None:
        self.chat_service.terminal_bridge = value

    def _dispatch_bridge(self, conv: int, text: str, agent: AgentDef) -> None:
        """Chat 1:1 de un agente Tipo Terminal: se teclea en su sesión kitty real.

        Sin el protocolo de ``CliProvider`` (sin herramientas de VectorIA, sin sandbox):
        decisión explícita de Daniel (K2, 2026-11-29). El orquestador y la cadena siguen
        con el CLI sin cabecera, porque necesitan sus llamadas a herramienta estructuradas.
        """
        try:
            self.chat_service.send_terminal(
                conv, text, agent, self._project_path(), self._sensitivity())
        except ProviderError as e:
            self.chat.add_message("error", "No enviado", e.user_message())

    def start_chain(self, text: str) -> None:
        agent = self.agents.get("claude")
        if agent is None:
            self.chat.add_message("error", "Cadena", "Falta el agente @claude: créalo en Agentes para usar /cadena.")
            return
        conv = self._ensure_conversation()
        try:
            target = self.orch.planning_target(agent, conv, self.settings.get("last_project_id"),
                                                self._project_path(), chain=True)
        except ProviderError as e:
            self.chat.add_message("error", "Cadena", e.user_message())
            return
        self.chat.add_message("user", "Tú", f"/cadena @claude @chatgpt {text}")
        self.bus.emit(events.USER_MESSAGE, text=text, conversation_id=conv, to=agent.id)
        self._dispatch(conv, text, target)

    def _dispatch(self, conv: int, text: str, target: ChatTarget) -> None:
        try:
            self.chat_service.send(conv, text, target, self._sensitivity())
        except BudgetExceeded as e:
            answer = QMessageBox.question(
                self, "Presupuesto agotado",
                f"{e.detail}.\n\n¿Quieres superar el presupuesto de hoy?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No)
            if answer == QMessageBox.StandardButton.Yes:
                self.chat_service.approve_budget_override(
                    f"agent:{target.agent_id}" if e.is_agent else target.provider_id)
                self._dispatch(conv, text, target)
            else:
                self.chat.add_message("error", "Presupuesto", e.user_message())
        except ProviderError as e:
            self.chat.add_message("error", "No enviado", e.user_message())

    def run_slash(self, text: str) -> None:
        cmd = text.split()[0].lower()
        if cmd == "/demo":
            self.start_demo(text[len("/demo"):].strip())
        elif cmd == "/cadena":
            self.chat.add_message("system", "Cadena", "Uso: /cadena @claude @chatgpt <petición>")
        elif cmd == "/plan":
            tasks = self.orch.board.recent(30)
            if not tasks:
                self.chat.add_message("system", "Plan", "Todavía no hay tareas.")
            else:
                plan = tasks[-1].plan_id or ""
                self.chat.add_message("system", "Plan", self.orch.board.summary(plan))
        elif cmd in ("/modelo", "/esfuerzo"):
            self._configure_agent(cmd, text.split()[1:])
        elif cmd == "/limpiar":
            self.chat.clear()
        elif cmd == "/detener":
            self.stop_all()
        elif cmd == "/coste":
            rows = self.store.query(
                "SELECT provider, model, SUM(input_tokens) AS i, SUM(output_tokens) AS o, "
                "SUM(cost_usd) AS c, COUNT(*) AS n, COUNT(*) - COUNT(cost_usd) AS u "
                f"FROM usage WHERE created_at >= ? AND {self.store.API_USAGE} "
                "GROUP BY provider, model ORDER BY c DESC",
                (self.store.midnight(),))
            missing = self.store.unpriced_today()
            lines = [f"Gasto de hoy: **{format_total(self.store.cost_today(), missing, 4)}**"
                     + (f" ({unpriced_note(missing)})" if missing else ""), ""]
            lines += [f"- `{r['provider']}/{r['model']}`: {r['n']} llamadas, "
                      f"{r['i']}→{r['o']} tokens, {format_cost(r['c'], r['u'])}" for r in rows]
            lines += ["", "**Tokens CLI registrados por VectorIA hoy**"]
            lines += self._cli_usage_lines()
            self.chat.add_message("system", "Consumo API y CLI", "\n".join(lines))
        elif cmd == "/equipo":
            lines = [f"- **{a.name}** `@{a.id}` · {a.role} · `{a.provider}/{a.model or '—'}` · "
                     f"{T.STATUS_NAMES.get(self.agent_status.get(a.id, 'idle'))}"
                     for a in self.agents.values()]
            self.chat.add_message("system", "Equipo", "\n".join(lines) or "Sin agentes.")
        elif cmd in SLASH_COMMANDS:
            self.chat.add_message("system", "VectorIA", f"`{cmd}` estará disponible en una fase posterior.")
        else:
            lines = "\n".join(f"- `{c}` — {d}" for c, d in SLASH_COMMANDS.items())
            self.chat.add_message("system", "VectorIA", f"Comando desconocido `{cmd}`. Disponibles:\n\n{lines}")

    def _configure_agent(self, cmd: str, args: list[str]) -> None:
        """``/modelo [@agente] <modelo>`` y ``/esfuerzo [@agente] <nivel|default>``."""
        title = "Modelo" if cmd == "/modelo" else "Esfuerzo"
        agent = self.active_agent()
        if args and args[0].startswith("@"):
            agent = self.agents.get(args.pop(0)[1:])
        if agent is None:
            self.chat.add_message("error", title, "No existe ese agente.")
            return
        cfg = self.registry.get(agent.provider)
        current = agent.model if cmd == "/modelo" else agent.extra.get("effort", "default")
        if not args:
            options = (cfg.suggested_models if cfg else []) if cmd == "/modelo" else ["default", *efforts_for(agent.provider)]
            self.chat.add_message("system", title, f"**{agent.name}** usa `{current or '—'}`.\n\n"
                                  f"Opciones: {', '.join(f'`{o}`' for o in options)}\n\n"
                                  f"Uso: `{cmd} @{agent.id} <valor>`")
            return
        value = args[0]
        if cmd == "/modelo":
            agent.model = value
        elif value == "default":
            agent.extra.pop("effort", None)
        elif value in efforts_for(agent.provider):
            agent.extra["effort"] = value
        else:
            self.chat.add_message("error", title, f"Niveles: default, {', '.join(efforts_for(agent.provider))}.")
            return
        try:
            saved, _ = self.chat_service.agents.save(
                agent, providers=[c.id for c in self.registry.all()])
        except AgentError as e:
            self.reload_agents()                     # descarta el cambio en memoria
            self.chat.add_message("error", title, "\n".join(e.errors))
            return
        self.store.audit("usuario", f"agent.{cmd[1:]}", agent.id, "ok", {"value": value})
        self.reload_agents()
        self.chat.add_message("system", title, f"**{saved.name}** → `{value}`. Se aplica desde "
                              "el próximo mensaje.")

    def stop_all(self) -> None:
        self.bus.emit(events.STOP_ALL)
        self.store.audit("usuario", "control.stop_all", None, "ok")

    # ---------------------------------------------------------------- eventos
    def _on_event(self, ev: Event) -> None:
        p = ev.payload
        name, color = self._agent_name(ev.agent_id)
        rid = str(p.get("request_id") or "")
        background = rid.startswith(("task-", "summary-"))
        self.office.on_event(ev)
        self.console.on_event(ev)
        if ev.type in (events.TASK_CREATED, events.TASK_UPDATED):
            self.tasks_view.schedule_refresh()
            return
        if ev.type in (events.APPROVAL_REQUESTED, events.APPROVAL_RESOLVED):
            self.refresh_approvals()
            if ev.type == events.APPROVAL_REQUESTED:
                self.notify("Aprobación pendiente", p.get("title", ""))
            return
        if background and ev.type in (events.AGENT_TOKEN, events.TOOL_RESULT, events.TOOL_CALL):
            return
        if background and ev.type == events.AGENT_STATUS:
            self.agent_status[ev.agent_id or ""] = p.get("status", "idle")
            self.refresh_team()
            return
        if ev.type == events.AGENT_MESSAGE and p.get("kind") in ("coordination", "question",
                                                                  "summary"):
            kind = p["kind"]
            if kind == "coordination":
                self.chat.pause_stream(p.get("parent_request_id", ""))
                to_name, _ = self._agent_name(p.get("to"))
                self.chat.add_message("coordination", f"{name} → {to_name}", p.get("text", ""))
            elif kind == "question":
                self.chat.add_message("agent", f"{name} pregunta", p.get("text", ""), color)
            else:
                self.chat.add_message("agent", name, p.get("text", ""), color)
                self.notify("Plan terminado", "El orquestador ha escrito el resumen.")
            return
        if ev.type == events.AGENT_TOKEN:
            if p.get("to"):
                recipient, _ = self._agent_name(p["to"])
                name = f"{name} → {recipient}"
            self.chat.append_token(p["request_id"], name, p.get("text", ""), color)
        elif ev.type == events.AGENT_STATUS:
            status = p.get("status", "idle")
            self.agent_status[ev.agent_id or ""] = status
            if status == "thinking":
                if p.get("to"):
                    recipient, _ = self._agent_name(p["to"])
                    name = f"{name} → {recipient}"
                if p.get("detail") == "razonando":
                    self.chat.set_thinking(p["request_id"], name, color)
                else:
                    self.chat.start_stream(p["request_id"], name, color)
            self.refresh_team()
        elif ev.type == events.TOOL_RESULT:
            if p.get("tool") in ("send_message", "delegate_task") and p.get("ok"):
                return  # El envío y su respuesta ya se muestran como intervenciones.
            self.chat.add_tool_line(f"{name}: {p.get('tool')} {p.get('args', '')}",
                                    bool(p.get("ok")), p.get("request_id"))
        elif ev.type == events.AGENT_MESSAGE:
            kind = p.get("kind")
            if kind == "notice":
                self.chat.add_message("system", p.get("title") or "Filtro de secretos",
                                      p.get("text", ""))
                return
            usage = p.get("usage") or {}
            if p.get("to"):
                recipient, _ = self._agent_name(p["to"])
                name = f"{name} → {recipient}"
            footer = f"{p.get('provider', '')}/{p.get('model', '')}"
            if p.get("terminal_bridge"):
                if usage:
                    footer += f" · CLI · {usage['input_tokens']:,} → {usage['output_tokens']:,} tokens"
                    if usage["cache_read_tokens"]:
                        footer += f" · caché: {usage['cache_read_tokens']:,}"
                else:
                    footer += " · CLI · tokens no disponibles"
            elif usage:
                footer += (f" · {usage.get('input_tokens', 0)}→{usage.get('output_tokens', 0)} "
                           "tokens")
                cfg = self.registry.get(p.get("provider", ""))
                if cfg is None or cfg.type != "cli":
                    footer += " · " + format_cost(p.get("cost_usd"), p.get("unpriced", 0))
            if kind == "cancelled":
                footer += " · ⏹ cancelado"
            self.chat.finish_stream(p["request_id"], name, p.get("text", ""), footer,
                                    color, error=p.get("error") if kind == "error" else None,
                                    delegated=kind == "delegated")
        elif ev.type == events.COST_UPDATED:
            self.refresh_cost()
            self.refresh_team()
        elif ev.type == events.BUDGET_WARNING:
            self.chat.add_message("system", "Presupuesto", "⚠ " + p.get("text", ""))
            self.notify("Presupuesto", p.get("text", ""))
        elif ev.type == events.STOP_ALL:
            self.chat.add_message("system", "VectorIA", "⏹ Se ha pedido detener a todos los agentes.")

    # ------------------------------------------------------------ aprobaciones
    def refresh_approvals(self) -> None:
        items = self.orch.approvals.pending()
        self.right.set_approvals(items)
        if not self.right.isVisible() and items:
            self.right.setVisible(True)

    def decide_approval(self, approval_id: int, approved: bool) -> None:
        self.orch.approvals.resolve(approval_id, approved)
        self.refresh_approvals()
        if approved and self.current_view not in ("office", "tasks"):
            self.go("tasks")

    def view_approval(self, approval_id: int) -> None:
        item = next((a for a in self.orch.approvals.pending() if a["id"] == approval_id), None)
        if item is None:
            return
        d = item["detail"]
        md = [f"## {item['kind_name']}", item["title"]]
        if d.get("tasks"):
            md.append("### Tareas propuestas")
            for i, t in enumerate(d["tasks"], 1):
                md.append(f"{i}. **{t['title']}** → @{t['assignee']}"
                          + (f" (depende de {', '.join('#' + str(x) for x in t['depends_on'])})"
                             if t.get("depends_on") else ""))
                if t.get("description"):
                    md.append(f"\n**Plan:** {t['description']}")
                if t.get("acceptance"):
                    md.append(f"\n**Criterios de aceptación:** {t['acceptance']}")
        if d.get("command"):
            md.append(f"### Comando (se ejecutará en el sandbox, red: "
                      f"{'SÍ' if d.get('network') else 'no'})\n```\n{d['command']}\n```")
        if d.get("server"):
            md.append(f"### Servidor MCP (se ejecuta en tu equipo)\n```\n{d.get('orden', '')}\n```"
                      f"\nProyecto: `{d.get('proyecto', '')}`\n### Argumentos\n"
                      f"```json\n{d.get('arguments', '')}\n```")
        if d.get("files"):
            md.append("### Archivos\n" + "\n".join(f"- `{f}`" for f in d["files"]))
        for key, title in (("motivo", "Motivo"), ("notes", "Notas del revisor"),
                           ("result", "Entrega")):
            if d.get(key):
                md.append(f"### {title}\n{d[key]}")
        if d.get("patch"):
            md.append(f"### Parche\n```diff\n{d['patch'][:3000]}\n```")
        box = QMessageBox(self)
        box.setWindowTitle("Aprobación")
        box.setTextFormat(Qt.TextFormat.MarkdownText)
        box.setText("\n\n".join(md))
        approve = box.addButton("Aprobar", QMessageBox.ButtonRole.AcceptRole)
        deny = box.addButton("Denegar", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton("Cerrar", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is approve:
            self.decide_approval(approval_id, True)
        elif box.clickedButton() is deny:
            self.decide_approval(approval_id, False)

    def integrate_task(self, task_id: int, dialog: QWidget | None = None) -> None:
        """Botón «Integrar»: es la aprobación humana del merge local."""
        task = self.orch.board.get(task_id)
        if task is None:
            return
        if task.worktree and QMessageBox.question(
                self, "Integrar", f"¿Integrar «{task.title}» en tu rama actual?\n\n"
                "Se hará un merge local (--no-ff). Nada se publica.") \
                != QMessageBox.StandardButton.Yes:
            return
        ok, msg, conflicts = self.orch.integrate(task_id)
        if ok:
            QMessageBox.information(self, "Integrada", msg)
            if dialog is not None:
                dialog.accept()  # type: ignore[attr-defined]
        else:
            extra = ("\n\nArchivos en conflicto:\n• " + "\n• ".join(conflicts)) if conflicts else ""
            QMessageBox.warning(self, "No integrada", msg + extra +
                                ("\n\nPuedes reintentar la tarea (reasignándola si quieres) "
                                 "para que un agente resuelva el conflicto." if conflicts else ""))
        self.tasks_view.refresh()

    def discard_task(self, task_id: int) -> None:
        if QMessageBox.question(self, "Descartar", "¿Descartar los cambios de esta tarea? Se "
                                "borran su worktree y su rama.") == QMessageBox.StandardButton.Yes:
            self.orch.discard(task_id)
            self.tasks_view.refresh()

    def open_agent_chat(self, agent_id: str) -> None:
        """Doble clic en un escritorio: chat 1:1 con ese agente."""
        assert self.chat.target is not None
        idx = self.chat.target.agent.findData(agent_id)
        if idx >= 0:
            self.chat.target.agent.setCurrentIndex(idx)
        self.go("chat")
        self.input.focus()

    def start_demo(self, text: str = "", stay: str = "chat") -> None:
        """Equipo simulado con el proveedor de prueba: plan, paralelo, revisión, resumen."""
        orch = next((a for a in self.agents.values() if a.role == "orchestrator"), None)
        if orch is None:
            self.chat.add_message("error", "Demo", "No hay ningún agente con rol orquestador.")
            return
        self.go(stay)
        text = text or "Diseña una pequeña app de notas con etiquetas"
        conv = self._ensure_conversation()
        self.chat.add_message("user", "Tú", f"▶ Demo → @{orch.id}  {text}")
        target = self.orch.planning_target(orch, conv, self.settings.get("last_project_id"),
                                           self._project_path(), demo=True)
        self._dispatch(conv, text, target)

    def refresh_team(self) -> None:
        """Agrupa las actualizaciones del panel del equipo (muchos eventos seguidos)."""
        if not hasattr(self, "_team_timer"):
            from PyQt6.QtCore import QTimer
            self._team_timer = QTimer(self)
            self._team_timer.setSingleShot(True)
            self._team_timer.setInterval(150)
            self._team_timer.timeout.connect(self._refresh_team_now)
        if not self._team_timer.isActive():
            self._team_timer.start()

    def _refresh_team_now(self) -> None:
        self.right.set_team([
            {"name": a.name, "model": f"{a.provider}/{a.model or '—'}",
             "status": self.agent_status.get(a.id, "idle"),
             "cost": self.store.cost_today(agent_id=a.id),
             "unpriced": self.store.unpriced_today(agent_id=a.id)}
            for a in self.agents.values()])

    def _cli_usage_lines(self, rows=None) -> list[str]:
        rows = self.store.cli_usage_today() if rows is None else rows
        lines = []
        for row in rows:
            cfg = self.registry.get(row["provider"])
            name = cfg.name if cfg else row["provider"]
            amount = (f"{row['i']:,} entrada → {row['o']:,} salida"
                      if row["i"] is not None else "tokens no disponibles")
            if row["cached"]:
                amount += f" · {row['cached']:,} de entrada leídos de caché"
            if row["missing"]:
                amount += f" · {row['missing']} turnos sin métricas"
            lines.append(f"- {name}: {amount}")
        return lines or ["Sin turnos CLI registrados."]

    def refresh_cost(self) -> None:
        missing = self.store.unpriced_today()
        rows = self.store.cli_usage_today()
        tokens = sum((row["i"] or 0) + (row["o"] or 0) for row in rows)
        cli = (f"{tokens:,} tok" if any(row["i"] is not None for row in rows)
               else "—")
        if any(row["missing"] for row in rows) and cli != "—":
            cli = "≥ " + cli
        self.cost_label.setText(f"API {format_total(self.store.cost_today(), missing)} · CLI {cli} hoy")
        api_tip = f"Mínimo API: {unpriced_note(missing)}." if missing else "Gasto API de hoy."
        self.cost_label.setToolTip("\n".join([api_tip, "Tokens CLI registrados hoy:",
                                             *self._cli_usage_lines(rows),
                                             "Escribe /coste para ver el detalle."]))

    # ---------------------------------------------------------------- bandeja
    def _setup_tray(self) -> None:
        self.tray: QSystemTrayIcon | None = None
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        self.tray = QSystemTrayIcon(self.windowIcon(), self)
        self.tray.setToolTip(APP_NAME)
        menu = QMenu(self)
        show = QAction("Mostrar VectorIA", self)
        show.triggered.connect(self._show_from_tray)
        quit_ = QAction("Salir", self)
        quit_.triggered.connect(self.close)
        menu.addAction(show)
        menu.addSeparator()
        menu.addAction(quit_)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(
            lambda r: self._show_from_tray() if r == QSystemTrayIcon.ActivationReason.Trigger else None)
        self.tray.show()

    def _show_from_tray(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _apply_windows_dark_titlebar(self) -> None:
        """Solicita barra de título oscura nativa en Windows 11 (DWMWA_USE_IMMERSIVE_DARK_MODE)."""
        try:
            hwnd = int(self.winId())
            value = ctypes.c_int(1)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd, 20, ctypes.byref(value), ctypes.sizeof(value)
            )
        except Exception:
            pass

    def notify(self, title: str, text: str) -> None:
        """Notificación de escritorio a través de la bandeja."""
        if self.tray is not None:
            self.tray.showMessage(title, text, self.windowIcon(), 6000)

    # ------------------------------------------------------------------ estado
    def _restore_state(self) -> None:
        geo = self.settings.get("ui.window_geometry") or ""
        if geo:
            self.restoreGeometry(QByteArray.fromBase64(geo.encode()))
        self.sidebar.setVisible(not self.settings.get("ui.sidebar_collapsed", False))
        self.right.setVisible(not self.settings.get("ui.right_panel_collapsed", False))
        self._compact_panels = None
        self._fit_panels()
        last = self.settings.get("ui.last_view", "chat")
        self.go(last if last in self.views else "chat")

    def closeEvent(self, e: QCloseEvent) -> None:  # noqa: N802
        self.settings.set("ui.window_geometry", bytes(self.saveGeometry().toBase64()).decode())
        try:
            self.settings.save()
        except OSError:
            log.exception("No se pudieron guardar los ajustes")
        self.chat_service.cancel_all()
        self.orch.stop_all()
        self.bridge.close()
        # Temporizadores diferidos: que no disparen con la base de datos ya cerrada.
        for timer in (self._source_timer, getattr(self, "_team_timer", None),
                      self.tasks_view._timer,
                      self.office.anim.timer):
            if timer is not None:
                timer.stop()
        if self.tray is not None:
            self.tray.hide()
        super().closeEvent(e)
