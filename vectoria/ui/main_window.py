"""Ventana principal de VectorIA."""
from __future__ import annotations

import logging
from pathlib import Path

from PyQt6.QtCore import QByteArray, QSize, Qt
from PyQt6.QtGui import QAction, QCloseEvent, QIcon, QKeySequence, QShortcut
from PyQt6.QtWidgets import (QFileDialog, QFrame, QHBoxLayout, QMainWindow, QMenu,
                             QMessageBox, QPushButton, QStackedWidget, QSystemTrayIcon, QVBoxLayout, QWidget)

from .. import APP_NAME, events
from ..chat import BudgetExceeded, ChatService, ChatTarget
from ..config import Settings
from ..events import Event, EventBus
from ..providers.base import ProviderError
from ..providers.pricing import format_cost
from ..providers.registry import ProviderRegistry
from ..store import Store
from . import theme as T
from .bridge import QtBridge
from .views.audit import AuditView
from .views.chat import ChatView
from .views.file_preview import FilePreviewView
from .views.placeholder import PlaceholderView
from .views.providers import ProvidersView
from .views.settings import SettingsView
from .widgets.command_palette import CommandPalette
from .widgets.common import button, icon, label
from .widgets.input_bar import SLASH_COMMANDS, InputBar
from .widgets.right_panel import RightPanel
from .widgets.sidebar import Sidebar

log = logging.getLogger("vectoria.ui")

# Pestañas principales (barra superior).
TABS = [("chat", "Chat", "Ctrl+1"), ("office", "Oficina", "Ctrl+2"), ("tasks", "Tareas", "Ctrl+3")]

PLACEHOLDERS = {
    "office": ("Oficina", "Vista en tiempo real de lo que hace cada agente.",
               "Cada agente tendrá su escritorio con avatar, anillo de estado y un bocadillo con su "
               "última acción. Las entregas se animan entre escritorios y hay una **Sala de "
               "revisión**. En reposo no se redibuja nada.", "Fase 5"),
    "tasks": ("Tareas", "Tablero kanban del trabajo del equipo.",
              "Columnas **Pendiente · En curso · Revisión · Listo para integrar · Hecho**. Cada "
              "tarjeta abrirá su detalle con descripción, agente, herramientas usadas, diff y coste.",
              "Fase 3"),
    "agents": ("Agentes", "Define tu equipo: rol, modelo, herramientas, permisos y presupuesto.",
               "Cada agente es un `AGENT.md` con frontmatter YAML. El editor tendrá pestañas "
               "**Formulario** y **Markdown** con validación estricta.", "Fase 2"),
    "skills": ("Skills", "Instrucciones reutilizables, compatibles con Claude Code.",
               "Carpetas `skills/<nombre>/SKILL.md`. Solo texto: nunca se ejecutan. Divulgación "
               "progresiva con `use_skill`.", "Fase 2"),
    "plugins": ("Plugins", "Paquetes declarativos de agentes, skills y servidores MCP.",
                "Un plugin es solo un paquete de archivos (`plugin.yaml`, `agents/`, `skills/`, "
                "`mcp.json`). **Nunca** se importa código Python de un plugin.", "Fase 6"),
}


class MainWindow(QMainWindow):
    def __init__(self, store: Store, settings: Settings, bus: EventBus,
                 registry: ProviderRegistry, chat: ChatService):
        super().__init__()
        self.store = store
        self.settings = settings
        self.bus = bus
        self.registry = registry
        self.chat_service = chat
        self.agent_status = "idle"
        self.bridge = QtBridge(bus, self)
        self.bridge.event.connect(self._on_event)
        self.current_view = "chat"
        self.conversation_id: int | None = None

        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(QIcon(str(T.ASSETS_DIR / "vectoria.svg")))
        self.resize(1440, 900)
        self.setMinimumSize(1000, 640)

        root = QWidget()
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
        self.sidebar.file_activated.connect(self.preview_file)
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
        self.cost_label = label("$0.00 hoy", "Cost")
        self.cost_label.setToolTip("Gasto total de hoy en APIs")
        tl.addWidget(self.cost_label)
        self.right_toggle = self._tool_button("panel-right", "Mostrar/ocultar panel del equipo (Ctrl+J)")
        self.right_toggle.clicked.connect(self.toggle_right_panel)
        tl.addWidget(self.right_toggle)
        cl.addWidget(top)

        self.stack = QStackedWidget()
        self.views: dict[str, QWidget] = {}
        self.chat = ChatView(registry)
        assert self.chat.target is not None
        self.chat.target.load(settings.get("chat.provider", "mock"), settings.get("chat.model", ""))
        self.chat.target.changed.connect(self._target_changed)
        self._add_view("chat", self.chat)
        self.providers_view = ProvidersView(registry, store)
        self.providers_view.providers_changed.connect(self._providers_changed)
        self._add_view("providers", self.providers_view)
        for key, (title, sub, text, phase) in PLACEHOLDERS.items():
            self._add_view(key, PlaceholderView(title, sub, text, phase))
        self.audit_view = AuditView(store)
        self._add_view("audit", self.audit_view)
        self._add_view("settings", SettingsView(settings))
        self.preview = FilePreviewView()
        self._add_view("preview", self.preview)
        cl.addWidget(self.stack, 1)
        body.addWidget(center, 1)

        # ------------------------------------------------------ panel derecho
        self.right = RightPanel()
        body.addWidget(self.right)

        # ------------------------------------------------------ barra de entrada
        self.input = InputBar()
        self.input.send.connect(self.on_send)
        self.input.stop.connect(self.stop_all)
        outer.addWidget(self.input)

        self._setup_shortcuts()
        self._setup_tray()
        self._restore_state()
        self.refresh_projects()
        self.refresh_cost()
        self.refresh_team()
        self.input.focus()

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
        if key != "preview":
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

    def palette_commands(self) -> list[tuple[str, str, object]]:
        cmds: list[tuple[str, str, object]] = [
            (f"Ir a {text}", sc, (lambda k=key: self.go(k))) for key, text, sc in TABS]
        for key, title in (("agents", "Agentes"), ("skills", "Skills"), ("plugins", "Plugins"),
                           ("providers", "APIs"), ("audit", "Auditoría"), ("settings", "Ajustes")):
            cmds.append((f"Ir a {title}", "", (lambda k=key: self.go(k))))
        cmds += [
            ("Nueva conversación", "Ctrl+N", self.new_conversation),
            ("Detener todo", "Ctrl+.", self.stop_all),
            ("Abrir carpeta de proyecto…", "", self.choose_project),
            ("Mostrar/ocultar barra lateral", "Ctrl+B", self.toggle_sidebar),
            ("Mostrar/ocultar panel del equipo", "Ctrl+J", self.toggle_right_panel),
        ]
        return cmds

    def open_palette(self) -> None:
        CommandPalette(self.palette_commands(), self).exec()

    # --------------------------------------------------------------- proyectos
    def refresh_projects(self) -> None:
        current = self.settings.get("last_project_id")
        projects = self.store.list_projects()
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
        self.settings.set("last_project_id", project_id)
        self.settings.save()
        self.conversation_id = None
        self.refresh_projects()

    def preview_file(self, path: str) -> None:
        self.preview.show_file(path)
        self.go("preview")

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

    def _target_changed(self, provider: str, model: str) -> None:
        self.settings.set("chat.provider", provider)
        self.settings.set("chat.model", model)
        self.refresh_team()

    def _providers_changed(self) -> None:
        assert self.chat.target is not None
        self.chat.target.load(self.chat.target.current_provider() or
                              self.settings.get("chat.provider", "mock"),
                              self.chat.target.current_model())
        self.refresh_team()

    def _sensitivity(self) -> str:
        pid = self.settings.get("last_project_id")
        row = self.store.get_project(pid) if pid is not None else None
        return row["sensitivity"] if row is not None else "normal"

    def current_target(self) -> ChatTarget:
        assert self.chat.target is not None
        return ChatTarget(self.chat.target.current_provider(), self.chat.target.current_model(),
                          max_tokens=int(self.settings.get("chat.max_tokens", 8192)))

    def on_send(self, text: str) -> None:
        self.go("chat")
        if text.startswith("/"):
            self.run_slash(text)
            return
        conv = self._ensure_conversation()
        target = self.current_target()
        self.chat.add_message("user", "Tú", text)
        self.bus.emit(events.USER_MESSAGE, text=text, conversation_id=conv)
        self._dispatch(conv, text, target)

    def _dispatch(self, conv: int, text: str, target: ChatTarget) -> None:
        try:
            self.chat_service.send(conv, text, target, self._sensitivity())
        except BudgetExceeded as e:
            answer = QMessageBox.question(
                self, "Presupuesto agotado",
                f"{e.detail}.\n\n¿Quieres superar el presupuesto de hoy para este proveedor?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No)
            if answer == QMessageBox.StandardButton.Yes:
                self.chat_service.approve_budget_override(target.provider_id)
                self._dispatch(conv, text, target)
            else:
                self.chat.add_message("error", "Presupuesto", e.user_message())
        except ProviderError as e:
            self.chat.add_message("error", "No enviado", e.user_message())

    def run_slash(self, text: str) -> None:
        cmd = text.split()[0].lower()
        if cmd == "/limpiar":
            self.chat.clear()
        elif cmd == "/detener":
            self.stop_all()
        elif cmd == "/coste":
            rows = self.store.query(
                "SELECT provider, model, SUM(input_tokens) AS i, SUM(output_tokens) AS o, "
                "SUM(cost_usd) AS c, COUNT(*) AS n FROM usage WHERE created_at >= ? "
                "GROUP BY provider, model ORDER BY c DESC", (self._midnight(),))
            lines = [f"Gasto de hoy: **${self.store.cost_today():.4f}**", ""]
            lines += [f"- `{r['provider']}/{r['model']}`: {r['n']} llamadas, "
                      f"{r['i']}→{r['o']} tokens, {format_cost(r['c'])}" for r in rows]
            self.chat.add_message("system", "Coste", "\n".join(lines))
        elif cmd == "/equipo":
            t = self.current_target()
            self.chat.add_message("system", "Equipo", f"**Asistente** · `{t.provider_id}/{t.model}` "
                                  f"· {self.agent_status}. El resto del equipo llega en la Fase 2.")
        elif cmd in SLASH_COMMANDS:
            self.chat.add_message("system", "VectorIA", f"`{cmd}` estará disponible en una fase posterior.")
        else:
            lines = "\n".join(f"- `{c}` — {d}" for c, d in SLASH_COMMANDS.items())
            self.chat.add_message("system", "VectorIA", f"Comando desconocido `{cmd}`. Disponibles:\n\n{lines}")

    def stop_all(self) -> None:
        self.bus.emit(events.STOP_ALL)
        self.store.audit("usuario", "control.stop_all", None, "ok")

    # ---------------------------------------------------------------- eventos
    def _on_event(self, ev: Event) -> None:
        p = ev.payload
        if ev.type == events.AGENT_TOKEN:
            self.chat.append_token(p["request_id"], "Asistente", p.get("text", ""), T.ACCENT)
        elif ev.type == events.AGENT_STATUS:
            self.agent_status = p.get("status", "idle")
            if self.agent_status == "thinking":
                if p.get("detail") == "razonando":
                    self.chat.set_thinking(p["request_id"], "Asistente", T.ACCENT)
                else:
                    self.chat.start_stream(p["request_id"], "Asistente", T.ACCENT)
            self.refresh_team()
        elif ev.type == events.AGENT_MESSAGE:
            kind = p.get("kind")
            if kind == "notice":
                self.chat.add_message("system", "Filtro de secretos", p.get("text", ""))
                return
            usage = p.get("usage") or {}
            footer = f"{p.get('provider', '')}/{p.get('model', '')}"
            if usage:
                footer += (f" · {usage.get('input_tokens', 0)}→{usage.get('output_tokens', 0)} "
                           f"tokens · {format_cost(p.get('cost_usd'))}")
            if kind == "cancelled":
                footer += " · ⏹ cancelado"
            self.chat.finish_stream(p["request_id"], "Asistente", p.get("text", ""), footer,
                                    T.ACCENT, error=p.get("error") if kind == "error" else None)
        elif ev.type == events.COST_UPDATED:
            self.refresh_cost()
            self.refresh_team()
        elif ev.type == events.BUDGET_WARNING:
            self.chat.add_message("system", "Presupuesto", "⚠ " + p.get("text", ""))
            self.notify("Presupuesto", p.get("text", ""))
        elif ev.type == events.STOP_ALL:
            self.chat.add_message("system", "VectorIA", "⏹ Se ha pedido detener a todos los agentes.")

    def refresh_team(self) -> None:
        t = self.current_target()
        self.right.set_team([{"name": "Asistente", "model": f"{t.provider_id}/{t.model}",
                              "status": self.agent_status,
                              "cost": self.store.cost_today(agent_id="asistente")}])

    @staticmethod
    def _midnight() -> float:
        import time
        lt = time.localtime()
        return time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))

    def refresh_cost(self) -> None:
        self.cost_label.setText(f"${self.store.cost_today():.2f} hoy")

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

    def notify(self, title: str, text: str) -> None:
        """Notificación de escritorio (KDE) a través de la bandeja."""
        if self.tray is not None:
            self.tray.showMessage(title, text, self.windowIcon(), 6000)

    # ------------------------------------------------------------------ estado
    def _restore_state(self) -> None:
        geo = self.settings.get("ui.window_geometry") or ""
        if geo:
            self.restoreGeometry(QByteArray.fromBase64(geo.encode()))
        self.sidebar.setVisible(not self.settings.get("ui.sidebar_collapsed", False))
        self.right.setVisible(not self.settings.get("ui.right_panel_collapsed", False))
        last = self.settings.get("ui.last_view", "chat")
        self.go(last if last in self.views and last != "preview" else "chat")

    def closeEvent(self, e: QCloseEvent) -> None:  # noqa: N802
        self.settings.set("ui.window_geometry", bytes(self.saveGeometry().toBase64()).decode())
        try:
            self.settings.save()
        except OSError:
            log.exception("No se pudieron guardar los ajustes")
        self.chat_service.cancel_all()
        self.bridge.close()
        if self.tray is not None:
            self.tray.hide()
        super().closeEvent(e)
