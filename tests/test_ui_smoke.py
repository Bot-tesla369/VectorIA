"""Smoke test de la UI con ``QT_QPA_PLATFORM=offscreen``."""
from __future__ import annotations

import json
import os
import time
import unittest
import warnings

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from helpers import TempHomeTestCase  # noqa: E402

from PyQt6.QtCore import Qt, QtMsgType, qInstallMessageHandler  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from vectoria import paths  # noqa: E402
from vectoria.config import Settings  # noqa: E402
from vectoria.events import COST_UPDATED, EventBus  # noqa: E402
from vectoria.store import Store  # noqa: E402
from vectoria.providers.mock import MockProvider  # noqa: E402

_app = QApplication.instance() or QApplication([])
_qt_messages: list[str] = []


def _handler(mode, _ctx, msg):
    if mode in (QtMsgType.QtWarningMsg, QtMsgType.QtCriticalMsg, QtMsgType.QtFatalMsg):
        _qt_messages.append(msg)
    if mode in (QtMsgType.QtCriticalMsg, QtMsgType.QtFatalMsg):
        import sys
        print(f"[Qt] {msg}", file=sys.stderr, flush=True)


class MainWindowSmokeTest(TempHomeTestCase):
    def setUp(self):
        super().setUp()
        from vectoria.ui import theme as T
        _app.setPalette(T.palette())
        _app.setStyleSheet(T.QSS)
        self._windows = []
        _qt_messages.clear()
        qInstallMessageHandler(_handler)
        paths.ensure_dirs()
        self.store = Store()
        self.settings = Settings()
        self.bus = EventBus()
        self.bus.persist_to(self.store)
        from vectoria.chat import ChatService
        from vectoria.providers.registry import ProviderRegistry
        from vectoria.security.secrets import MemorySecretStore
        from vectoria.agents.definition import AgentRepository
        from vectoria.agents.skills import SkillRepository
        self.registry = ProviderRegistry(MemorySecretStore())
        self.registry._instances["mock"] = MockProvider(delay=0)
        agents, skills = AgentRepository(), SkillRepository()
        agents.ensure_defaults()
        skills.ensure_defaults()
        self.chat = ChatService(self.store, self.registry, self.bus, self.settings,
                                agents=agents, skills=skills)
        from vectoria.orchestration.approvals import Approvals
        from vectoria.orchestration.orchestrator import Orchestrator
        from vectoria.orchestration.taskboard import TaskBoard
        self.orch = Orchestrator(self.chat, TaskBoard(self.store, self.bus),
                                 Approvals(self.store, self.bus))
        from vectoria.mcp.manager import McpManager
        self.chat.mcp = McpManager(self.registry.secrets, self.store)

    def tearDown(self):
        for win in self._windows:
            win.close()
        _app.processEvents()
        qInstallMessageHandler(None)
        self.orch.shutdown()
        self.chat.shutdown()
        self.store.close()
        super().tearDown()

    def _window(self):
        from vectoria.ui.main_window import MainWindow
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            win = MainWindow(self.store, self.settings, self.bus, self.registry, self.chat, self.orch)
        self._windows.append(win)
        win.show()
        _app.processEvents()
        return win

    def test_model_and_effort_commands(self):
        win = self._window()
        win.on_send("/modelo @claude opus")
        win.on_send("/esfuerzo @chatgpt high")
        win.on_send("/esfuerzo @chatgpt turbo")
        agents = self.chat.agents
        self.assertEqual(agents.get("claude").model, "opus")
        self.assertEqual(agents.get("chatgpt").extra.get("effort"), "high")
        self.assertIn("effort: high", agents.read_text("chatgpt"))
        win.on_send("/esfuerzo @chatgpt default")
        self.assertNotIn("effort", agents.get("chatgpt").extra)
        win.on_send("/modelo @claude")                    # solo muestra opciones
        self.assertEqual(agents.get("claude").model, "opus")

    def test_open_navigate_close(self):
        win = self._window()
        for key in ("office", "tasks", "console", "agents", "skills", "mcp", "plugins", "providers",
                    "audit", "settings", "chat"):
            win.go(key)
            _app.processEvents()
            self.assertIs(win.stack.currentWidget(), win.views[key])
        self.assertTrue(win.tab_btns["chat"].isChecked())

        # MCP: pegar el ejemplo, guardar y dar acceso a un agente (sin ejecutar nada).
        # Modelo local en todos los agentes (la confirmación se prueba aparte).
        self.assertEqual(win.apply_model_to_agents("ollama", "modelo-local"),
                         len(self.chat.agents.list()))
        self.assertEqual({(a.provider, a.model) for a in self.chat.agents.list()},
                         {("ollama", "modelo-local")})
        win.apply_model_to_agents("mock", "mock-rapido")
        view = win.mcp_view
        view.insert_example()
        view.save()
        deadline = time.monotonic() + 5
        while not view.isEnabled() and time.monotonic() < deadline:
            _app.processEvents()
            time.sleep(.01)
        self.assertEqual(view.status.text(), "✓ Guardado")
        self.assertEqual(view.selected(), "archivos")
        self.assertIn("sin activar", view.list.currentItem().text())
        win.agents_view.form.load({"id": "x", "provider": "mock", "mcp": ["archivos"]}, "texto")
        self.assertEqual(win.agents_view.form.dump()[0]["mcp"], ["archivos"])
        self.assertFalse(win.reload_btn.isVisible())
        win.go("audit")
        self.assertTrue(win.sidebar.nav_btns["audit"].isChecked())
        self.assertFalse(win.tab_btns["chat"].isChecked())

        # Enviar un mensaje: streaming con el proveedor de prueba y respuesta guardada.
        self.registry._instances["mock"].scripts.append("Respuesta **simulada** completa")
        win.chat.target.agent.setCurrentIndex(win.chat.target.agent.findData("asistente"))
        win.input.editor.setPlainText("Hola equipo")
        win.input._submit()
        self.assertEqual(win.stack.currentWidget(), win.chat)
        deadline = time.time() + 5
        while self.chat.busy() and time.time() < deadline:
            _app.processEvents()
            time.sleep(0.01)
        for _ in range(20):
            _app.processEvents()
        msgs = self.store.list_messages(win.conversation_id)
        self.assertEqual([m["author_type"] for m in msgs], ["user", "agent"])
        self.assertEqual(msgs[1]["content"], "Respuesta **simulada** completa")
        self.assertEqual(win.chat.streams, {})
        self.assertFalse(win.chat._flush.isActive())  # en reposo, sin temporizador

        # Comandos con barra.
        win.on_send("/coste")
        win.on_send("/limpiar")
        win.stop_all()
        self.assertTrue(any(r["action"] == "control.stop_all" for r in self.store.list_audit()))

        # Coste desde un evento de otro hilo/fuente.
        self.store.record_usage("mock", "m", 1, 1, 1.5)
        self.bus.emit(COST_UPDATED)
        _app.processEvents()
        self.assertEqual(win.cost_label.text(), "$1.50 hoy")

        # Plegar paneles y paleta de comandos.
        win.toggle_sidebar()
        win.toggle_right_panel()
        self.assertFalse(win.sidebar.isVisible())
        self.assertFalse(win.right.isVisible())
        self.assertGreater(len(win.palette_commands()), 8)

        win.close()
        _app.processEvents()
        self.assertTrue(Settings().get("ui.sidebar_collapsed"))
        self.assertEqual(_qt_messages, [], _qt_messages)

    def test_demo_through_ui(self):
        win = self._window()
        win.on_send("/demo crea un juego")
        self._pump(lambda: bool(self.orch.approvals.pending()))
        pending = self.orch.approvals.pending()
        self.assertEqual(len(win.right.approvals_box.findChildren(type(win.right.badge))) > 0, True)
        win.decide_approval(pending[0]["id"], True)
        self.assertIs(win.stack.currentWidget(), win.tasks_view)
        self._pump(lambda: all(t.status == "approved" for t in self.orch.board.recent())
                   and not self.orch.running(), 20)
        self._pump(lambda: False, 0.5)
        done_col = win.tasks_view.counts[3].text()
        self.assertEqual(done_col, "3")
        # Costes parciales (T-027): una llamada sin tarifa se ve como mínimo en todas partes.
        from vectoria.ui.views.tasks import TaskDetail
        task = self.orch.board.recent()[0]
        self.store.record_usage("openai", "sin-tarifa", 1, 1, None, task_id=task.id)
        win.refresh_cost()
        self.assertTrue(win.cost_label.text().startswith("≥ "), win.cost_label.text())
        win.on_send("/coste")
        win._refresh_team_now()
        win.tasks_view.refresh()
        win.providers_view.detail.show_provider("openai")
        self.assertIn("sin tarifa", win.providers_view.detail.spent.text())
        detail = TaskDetail(task, self.store, [task.assignee], win.tasks_view.actions, win)
        detail.deleteLater()
        win.close()
        self.assertEqual(_qt_messages, [], _qt_messages)

    def test_office_live_and_idle_cpu(self):
        """Criterio Fase 5: estados y entregas en tiempo real; en reposo, sin redibujar."""
        from vectoria.ui.views.office import DeskItem
        win = self._window()
        win.go("office")
        office = win.office
        self.assertGreaterEqual(len(office.desks), 6)
        self.assertTrue(office.desks["orquestador"].central)
        self.assertFalse(office.anim.active)          # recién abierta: nada que animar
        seen_status, links = set(), [0]
        orig_link = office.link

        def counting(*a, **k):
            links[0] += 1
            return orig_link(*a, **k)
        office.link = counting
        orig_status = DeskItem.set_status

        def track(desk, status):
            seen_status.add(status)
            return orig_status(desk, status)
        DeskItem.set_status = track
        try:
            win.start_demo(stay="office")
            self._pump(lambda: bool(self.orch.approvals.pending()))
            win.decide_approval(self.orch.approvals.pending()[0]["id"], True)
            self.assertIs(win.stack.currentWidget(), office)   # la demo se queda en la oficina
            self._pump(lambda: all(t.status == "approved" for t in self.orch.board.recent())
                       and not self.orch.running(), 20)
        finally:
            DeskItem.set_status = orig_status
        self.assertTrue({"thinking", "tool"} <= seen_status, seen_status)
        self.assertGreaterEqual(links[0], 4)            # asignaciones y entregas animadas
        self.assertTrue(any(office.activity[a] for a in ("asistente", "programador")))
        # Clic y doble clic
        office.show_detail("programador")
        self.assertTrue(office.detail.isVisible())
        office.open_chat.emit("revisor")
        self.assertEqual(win.chat.target.current_agent(), "revisor")
        # Esperar a que terminen las animaciones: el temporizador se detiene solo.
        self._pump(lambda: not office.anim.active, 8)
        self.assertFalse(office.anim.active)
        self.assertEqual(office.cards, {})
        cpu0 = time.process_time()
        self._pump(lambda: False, 2.0)
        cpu = time.process_time() - cpu0
        self.assertLess(cpu, 0.4, f"CPU en reposo: {cpu:.3f}s en 2s")
        win.close()
        self.assertEqual(_qt_messages, [], _qt_messages)

    def _pump(self, cond, timeout=10.0):
        deadline = time.time() + timeout
        while time.time() < deadline and not cond():
            _app.processEvents()
            time.sleep(0.01)
        for _ in range(30):
            _app.processEvents()

    def test_project_and_preview(self):
        proj = self.home / "proyecto"
        proj.mkdir()
        (proj / "a.py").write_text("print('hola')\n", encoding="utf-8")
        (proj / "bin.dat").write_bytes(b"\x00\x01\x02")
        pid = self.store.add_project("proyecto", str(proj))
        win = self._window()
        win.set_project(pid)
        self.assertTrue(win.sidebar.project_btn.text().startswith("proyecto"))
        win.sidebar.files_toggle.setChecked(True)
        _app.processEvents()
        self.assertTrue(win.sidebar.tree.isVisible())
        # Chat 1:1 con proyecto: lectura sí; escribir y ejecutar, no.
        agent = win.agents["programador"]
        tools = win.current_target(agent).executor.available()
        self.assertIn("read_file", tools)
        for name in ("write_file", "apply_patch", "run_command", "git_commit"):
            self.assertNotIn(name, tools)
        win.preview_file(str(proj / "a.py"))
        self.assertIn("print('hola')", win.preview.text.toPlainText())
        win.preview_file(str(proj / "bin.dat"))
        self.assertIn("binario", win.preview.note.text())
        win.close()
        self.assertEqual(_qt_messages, [], _qt_messages)

    def test_project_agent_scope(self):
        proj = self.home / "con_proyecto"
        proj.mkdir()
        pid = self.store.add_project("con_proyecto", str(proj))
        win = self._window()
        win.set_project(pid)
        self.assertIn("claude", win.agents)                 # activo por defecto
        view = win.agents_view
        view.refresh()

        def item_for(agent_id):
            return next(view.list.item(i) for i in range(view.list.count())
                        if view.list.item(i).data(Qt.ItemDataRole.UserRole) == agent_id)

        item_for("claude").setCheckState(Qt.CheckState.Unchecked)
        self.assertNotIn("claude", win.agents)               # desactivado: fuera del chat…
        self.assertTrue(any(i.data(Qt.ItemDataRole.UserRole) == "claude"
                            for i in [view.list.item(i) for i in range(view.list.count())]))
        self.assertIn("claude", json.loads((proj / ".vectoria/agents_scope.json")
                                           .read_text())["disabled"])
        win.set_project(None)
        self.assertIn("claude", win.agents)                  # … pero solo en ese proyecto
        win.set_project(pid)
        self.assertNotIn("claude", win.agents)
        item_for("claude").setCheckState(Qt.CheckState.Checked)
        self.assertIn("claude", win.agents)                  # reactivado

    def test_quarter_screen(self):
        win=self._window()
        for width,height in ((940,480),(900,440),(1440,900),(900,440)):
            win.resize(width,height); _app.processEvents()
            for key in win.views:
                win.go(key); _app.processEvents()
                self.assertLessEqual(win.width(),width,key)
                self.assertLessEqual(win.height(),height,key)
                if width < 1000:
                    self.assertFalse(win.sidebar.isVisible())
                    self.assertFalse(win.right.isVisible())
            print('VectorIA:',width,height,'real',win.width(),win.height(),'mínimo',win.minimumSizeHint().width(),win.minimumSizeHint().height())
        win.go('chat'); _app.processEvents()
        if os.environ.get("TILING_SCREENSHOT"):
            win.grab().save(os.environ["TILING_SCREENSHOT"])
        win.toggle_sidebar(); _app.processEvents()
        self.assertTrue(win.sidebar.isVisible())
        self.assertLessEqual(win.width(),900)


if __name__ == "__main__":
    unittest.main()
