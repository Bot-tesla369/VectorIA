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

    def test_api_agent_communication_is_visible(self):
        from vectoria.agents.definition import new_agent_template
        from vectoria.providers.mock import Script
        from vectoria.ui.views.chat import MessageBubble
        self.chat.agents.save_text(new_agent_template("prueba1", "mock", "prueba1"))
        sender = self.chat.agents.get("asistente")
        sender.tools.append("send_message") if "send_message" not in sender.tools else None
        self.chat.agents.save(sender)
        mock = self.registry._instances["mock"]
        mock.scripts.extend([
            Script(tool_calls=[("send_message", {"to": "prueba1", "text": "Calcula 100-35-20"})]),
            "Te quedan S/45.", "Prueba1 confirmó: S/45."])
        win = self._window()
        win.on_send("@asistente consulta a @prueba1")
        deadline = time.monotonic() + 5
        while self.chat.busy() and time.monotonic() < deadline:
            _app.processEvents()
            time.sleep(0.01)
        _app.processEvents()
        self.assertFalse(self.chat.busy())
        order = [win.chat.inner_lay.itemAt(i).widget()
                 for i in range(win.chat.inner_lay.count())]
        self.assertEqual([b.text for b in order if isinstance(b, MessageBubble)][-3:],
                         ["Calcula 100-35-20", "Te quedan S/45.", "Prueba1 confirmó: S/45."])
        self.assertEqual(len(mock.requests), 3)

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
        # Un mismo modelo en todos los agentes (la confirmación se prueba aparte).
        self.assertEqual(win.apply_model_to_agents("deepseek", "modelo-x"),
                         len(self.chat.agents.list()))
        self.assertEqual({(a.provider, a.model) for a in self.chat.agents.list()},
                         {("deepseek", "modelo-x")})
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
        self.assertEqual(win.cost_label.text(), "API $1.50 · CLI — hoy")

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
        self.assertTrue(win.cost_label.text().startswith("API ≥ "), win.cost_label.text())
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

    def test_projects_list(self):
        ids = []
        for name in ("proyecto", "otro"):
            (self.home / name).mkdir()
            ids.append(self.store.add_project(name, str(self.home / name)))
        pid, other = ids
        win = self._window()
        win.set_project(pid)
        listed = win.sidebar.projects
        self.assertEqual([listed.item(i).text() for i in range(listed.count())], ["otro", "proyecto"])
        self.assertEqual(listed.currentItem().text(), "proyecto")
        win.sidebar._select(listed.item(0))                  # clic: cambia de proyecto
        self.assertEqual(win.settings.get("last_project_id"), other)
        win.remove_project(other)                            # quitar solo oculta
        self.assertEqual(listed.count(), 1)
        self.assertIsNone(win.settings.get("last_project_id"))
        self.assertIsNotNone(self.store.get_project(other))
        self.assertTrue((self.home / "otro").is_dir())
        win.set_project(other)                               # volver a añadirlo lo muestra
        self.assertEqual(listed.count(), 2)
        win.set_project(pid)
        # Chat 1:1 con proyecto: lectura sí; escribir y ejecutar, no.
        agent = win.agents["programador"]
        tools = win.current_target(agent).executor.available()
        self.assertIn("read_file", tools)
        for name in ("write_file", "apply_patch", "run_command", "git_commit"):
            self.assertNotIn(name, tools)
        win.close()
        self.assertEqual(_qt_messages, [], _qt_messages)

    def test_cli_chat_does_not_read_api_keys_until_the_api_panel_opens(self):
        from unittest.mock import patch

        self.settings.set("chat.agent", "claude")
        with patch.object(self.registry.secrets, "get", wraps=self.registry.secrets.get) as get:
            win = self._window()
            self.assertEqual(win.active_agent().id, "claude")
            get.assert_not_called()
            win.go("providers")
            _app.processEvents()
            self.assertTrue(get.called)

    def test_chat_to_terminal_type_agent_uses_the_kitty_bridge(self):
        """Chat 1:1 con un agente Tipo Terminal: K2, no CliProvider (decisión de Daniel)."""
        from unittest.mock import MagicMock, patch
        from vectoria.providers.terminal_bridge import TerminalBridge

        win = self._window()
        win.terminal_bridge = TerminalBridge(poll_interval=0.01, ready_idle=0.02,
                                             ready_timeout=0.05, max_wait=2)
        fake_proc = MagicMock()
        fake_proc.poll.return_value = None
        log = self.home / "claude" / "projects" / "p" / "s.jsonl"
        log.parent.mkdir(parents=True)

        sent: list[str] = []

        def fake_remote(_socket, *args, data=None, **_kw):
            if data is None:
                return "TUI de Claude: pantalla con razonamiento"
            sent.append(data[6:-6])                                          # sin corchetes
            rows = [{"type": "user", "message": {"content": data[6:-6]}},
                    {"type": "assistant", "message": {"stop_reason": "end_turn", "content": [
                        {"type": "thinking", "thinking": "pienso"}]}},
                    {"type": "assistant", "message": {"stop_reason": "end_turn", "usage": {
                        "input_tokens": 20, "output_tokens": 6, "cache_read_input_tokens": 50},
                        "content": [
                        {"type": "text", "text": "Hola, soy Claude"}]}}]
            with log.open("a", encoding="utf-8") as f:
                f.write("".join(json.dumps(r) + "\n" for r in rows))
            return ""

        with patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(self.home / "claude")}), \
             patch("vectoria.providers.terminal_bridge.is_windows", return_value=False), \
             patch("vectoria.providers.terminal_bridge.shutil.which", return_value="/usr/bin/kitty"), \
             patch("vectoria.providers.terminal_bridge.resolve_command", return_value="/usr/bin/claude"), \
             patch("vectoria.providers.terminal_bridge.subprocess.Popen", return_value=fake_proc), \
             patch("vectoria.providers.terminal_bridge._kitty_remote", side_effect=fake_remote):
            for text in ("hola", "otra"):
                win.agent_status.pop("claude", None)
                win.on_send(f"@claude {text}")
                deadline = time.monotonic() + 5
                while win.agent_status.get("claude") != "idle" and time.monotonic() < deadline:
                    _app.processEvents()
                    time.sleep(0.01)
        first, second = sent
        self.assertIn(self.chat.agents.get("claude").instructions.strip(), first)
        self.assertIn("claude/memory", first)
        self.assertTrue(first.endswith("Petición de Daniel:\nhola"))
        self.assertEqual(second, "otra")                 # el contexto no se repite
        self.assertEqual(win.agent_status.get("claude"), "idle")
        self.assertTrue(win.terminal_bridge.is_open("claude"))
        row = self.store.query(
            "SELECT * FROM messages WHERE author_type='agent' AND agent_id='claude' "
            "ORDER BY id DESC LIMIT 1")[0]
        self.assertEqual(row["content"], "Hola, soy Claude")
        self.assertEqual(json.loads(row["meta_json"])["usage"]["input_tokens"], 70)
        self.assertIn("CLI 152 tok", win.cost_label.text())
        self.assertIn("100 de entrada leídos de caché", win.cost_label.toolTip())
        self.assertEqual(self.store.unpriced_today(), 0)
        self.assertEqual(win.chat.streams, {})          # la burbuja de streaming ya se cerró

    def test_console_terminal_hint_follows_agent_model_and_effort(self):
        win = self._window()
        win.on_send("/modelo @claude opus")
        win.on_send("/esfuerzo @claude high")
        claude_row = next(r for r in win.console.rows if r.profile == "claude")
        self.assertIn("opus", claude_row._hint())
        self.assertIn("high", claude_row._hint())
        gemini_row = next(r for r in win.console.rows if r.profile == "antigravity")
        self.assertEqual(gemini_row._hint(), "")              # sin agente gemini-cli configurado

    def test_project_agent_scope(self):
        proj, other = self.home / "con_proyecto", self.home / "otro_proyecto"
        proj.mkdir()
        other.mkdir()
        pid = self.store.add_project("con_proyecto", str(proj))
        other_id = self.store.add_project("otro_proyecto", str(other))
        win = self._window()
        win.set_project(pid)
        self.assertIn("claude", win.agents)                 # visible por defecto
        view = win.agents_view
        view.refresh("claude")
        checks = view.form.project_list
        self.assertEqual([checks.item(i).text() for i in range(checks.count())],
                         ["con_proyecto", "otro_proyecto"])
        checks.item(0).setCheckState(Qt.CheckState.Unchecked)
        view.save()
        self.assertNotIn("claude", win.agents)               # fuera de ese proyecto…
        self.assertIn("claude", json.loads((proj / ".vectoria/agents_scope.json")
                                           .read_text())["disabled"])
        self.assertFalse((other / ".vectoria").exists())     # sin cambios, no se escribe
        win.set_project(other_id)
        self.assertIn("claude", win.agents)                  # … pero disponible en el otro
        view.open_agent("claude")                            # se puede reactivar desde aquí
        self.assertEqual(checks.item(0).checkState(), Qt.CheckState.Unchecked)
        checks.item(0).setCheckState(Qt.CheckState.Checked)
        view.save()
        win.set_project(pid)
        self.assertIn("claude", win.agents)

    def test_cli_model_and_effort_are_chosen_from_lists(self):
        from unittest.mock import patch
        from vectoria.providers.cli_models import CliModel
        models = [CliModel("default", "Predeterminado del CLI", ("low", "high")),
                  CliModel("gemini-4-neon", "Gemini 4 Neon", ("low", "high"), True),
                  CliModel("orquestador", "Orquestador")]
        win = self._window()
        view = win.agents_view
        with patch("vectoria.ui.views.agents.cli_models.catalog", return_value=models):
            view.open_agent("claude")
            form = view.form
            self.assertFalse(form.model.isEditable())
            self.assertEqual(form.model.count(), 3)
            form.model.setCurrentIndex(form.model.findData("gemini-4-neon"))
            self.assertEqual([form.effort.itemData(i) for i in range(form.effort.count())],
                             ["low", "high"])               # el modelo exige un esfuerzo
            form.effort.setCurrentIndex(form.effort.findData("high"))
            view.save()
            saved = self.chat.agents.get("claude")
            self.assertEqual((saved.model, saved.extra["effort"]), ("gemini-4-neon", "high"))
            form.model.setCurrentIndex(form.model.findData("orquestador"))
            view.save()
            self.assertNotIn("effort", self.chat.agents.get("claude").extra)
        view.open_agent("asistente")
        self.assertFalse(view.form.model.isEditable())      # API: también lista

    def test_api_models_are_chosen_from_a_list(self):
        from vectoria.providers import api_models
        api_models.remember("gemini", ["gemini-uno", "text-embedding-004", "gemini-dos"])
        win = self._window()
        view = win.agents_view
        view.open_agent("asistente")
        form = view.form
        offered = [form.provider.itemData(i) for i in range(form.provider.count())]
        self.assertTrue({"openrouter", "ollama"}.isdisjoint(offered))
        form.provider.setCurrentIndex(form.provider.findData("gemini"))
        self.assertFalse(form.model.isEditable())
        names = [form.model.itemData(i) for i in range(form.model.count())]
        self.assertEqual(names, ["", "gemini-uno", "gemini-dos"])      # sin embeddings
        form.model.setCurrentIndex(2)
        view.save()
        self.assertEqual(self.chat.agents.get("asistente").model, "gemini-dos")
        offered = [form.provider.itemData(i) for i in range(form.provider.count())]
        self.assertNotIn("mock", offered)

    def test_every_agent_can_be_deleted(self):
        from unittest.mock import patch
        from PyQt6.QtWidgets import QMessageBox
        win = self._window()
        view = win.agents_view
        with patch("vectoria.ui.views.agents.QMessageBox.question",
                   return_value=QMessageBox.StandardButton.Yes):
            for agent in list(self.chat.agents.list()):
                view.open_agent(agent.id)
                self.assertTrue(view.del_btn.isEnabled(), agent.id)
                view.delete_agent()
        self.assertEqual(self.chat.agents.list(), [])
        self.assertEqual(win.agents, {})
        self.assertFalse(view.del_btn.isEnabled())
        win.on_send("hola")                                   # sin agentes no falla
        self.assertEqual(_qt_messages, [], _qt_messages)

    def test_agent_plugins_are_selected_per_agent(self):
        from unittest.mock import patch
        self.chat.skills.create("de-plugin", "Skill empaquetada", "texto")
        library = {"idiomas": {"name": "idiomas", "description": "Vocabulario",
                               "skills": ["de-plugin"], "shared": True}}
        win = self._window()
        view = win.agents_view
        with patch.object(type(view.skills), "plugins", return_value=library):
            view.open_agent("claude")
            plugins = view.form.plugin_list
            self.assertEqual(plugins.item(0).checkState(), Qt.CheckState.Checked)  # compartido
            names = [view.form.skill_list.item(i).text()
                     for i in range(view.form.skill_list.count())]
            self.assertNotIn("de-plugin", names)             # va dentro de su plugin
            view.save()
            agent = self.chat.agents.get("claude")
            self.assertEqual(agent.plugins, ["idiomas"])
            self.assertIn("de-plugin", self.chat.skills.native_catalog([], agent.plugins))
            plugins.item(0).setCheckState(Qt.CheckState.Unchecked)
            view.save()
            agent = self.chat.agents.get("claude")
            self.assertEqual(agent.plugins, [])
            self.assertNotIn("de-plugin", self.chat.skills.allowed_names([], agent.plugins))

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

    def test_cli_sections_and_native_command_routing(self):
        from unittest.mock import patch
        win = self._window()
        view = win.agents_view
        view.refresh('claude')
        headers = [view.list.item(i).text() for i in range(view.list.count())
                   if not view.list.item(i).data(Qt.ItemDataRole.UserRole)]
        self.assertEqual(headers, ['CLI · terminales', 'APIs · modelos remotos'])
        self.assertTrue(view.form._is_cli())
        win.chat.target.load(list(win.agents.values()), 'claude')
        self.assertTrue(win.chat.target.model.isHidden())
        self.assertFalse(win.chat.target.native_button.isHidden())
        with patch.object(win, 'configure_terminal') as configure, patch.object(win, '_dispatch_bridge') as ask:
            win.on_send('/model')
            configure.assert_called_once_with('claude', '/model')
            configure.reset_mock()
            win.on_send('@chatgpt /status')
            configure.assert_called_once_with('chatgpt', '/status')
            ask.assert_not_called()
        view.open_agent('asistente')
        self.assertFalse(view.form._is_cli())

    def test_double_slash_is_universal_and_unknown_skill_stays_local(self):
        from unittest.mock import patch
        from vectoria.agents.invocations import set_alias
        win = self._window()
        self.chat.skills.create('creador', 'Crear un plugin', 'INSTRUCCIONES DE PRUEBA')
        set_alias('creador-plugin', 'creador', self.chat.skills)
        with patch.object(win, '_dispatch_bridge') as cli:
            win.on_send('@claude //creador-plugin crea un ejemplo')
            self.assertIn('INSTRUCCIONES DE PRUEBA', cli.call_args.args[1])
            self.assertIn('creador', cli.call_args.args[2].skills)
        with patch.object(win, '_dispatch') as api:
            win.on_send('@asistente //creador crea otro ejemplo')
            self.assertIn('INSTRUCCIONES DE PRUEBA', api.call_args.args[1])
            before = api.call_count
            win.on_send('@asistente //no-existe ejemplo')
            self.assertEqual(api.call_count, before)
        self.assertNotIn('creador', self.chat.agents.get('asistente').skills)
        win._refresh_composer()
        self.assertIn('creador-plugin', win.input.editor._skills)

    def test_duplicate_agent_does_not_copy_memory(self):
        from unittest.mock import patch
        win = self._window()
        view = win.agents_view
        view.open_agent('claude')
        with patch('vectoria.ui.views.agents.QInputDialog.getText', return_value=('claude-dos', True)):
            view.duplicate_agent()
        duplicate = self.chat.agents.get('claude-dos')
        self.assertEqual(duplicate.provider, 'claude-cli')
        self.assertEqual(duplicate.model, self.chat.agents.get('claude').model)
        memory = self.chat.agents.root / 'claude-dos/memory'
        self.assertEqual(list(memory.glob('*.md')), [])

    def test_terminal_bridge_agent_communication_and_cli_comm_checkbox(self):
        from vectoria.agents.definition import new_agent_template, parse
        from vectoria.providers.base import Usage
        from vectoria.providers.terminal_replies import Reply
        from vectoria.ui.views.chat import MessageBubble

        gemini_tpl, _ = parse(new_agent_template("gemini", "gemini-cli", "default"))
        gemini_tpl.role = "orchestrator"
        self.chat.agents.save(gemini_tpl)
        win = self._window()

        # Editor de agentes: cli_comm visible en CLI, oculto en API, sincronizado con send_message.
        view = win.agents_view
        view.open_agent("claude")
        self.assertFalse(view.form.cli_comm.isHidden())
        self.assertTrue(view.form.cli_comm.isChecked())
        view.form.cli_comm.setChecked(False)
        view.save()
        self.assertNotIn("send_message", self.chat.agents.get("claude").tools)
        view.form.cli_comm.setChecked(True)
        view.save()
        self.assertIn("send_message", self.chat.agents.get("claude").tools)
        view.open_agent("asistente")
        self.assertTrue(view.form.cli_comm.isHidden())

        # Chat 1:1: @gemini (role=orchestrator, gemini-cli) usa TerminalBridge y coordina con @claude.
        turns = {"gemini": 0}

        class FakeSession:
            def __init__(self, agent_id):
                self.agent_id = agent_id
                self.context = {}

        class FakeBridge:
            def __init__(self):
                self.sessions = {}

            def ensure_open(self, agent_id, *_args, **_kw):
                return self.sessions.setdefault(agent_id, FakeSession(agent_id))

            def ask(self, session, text, _cancel, context=None, heading="Petición de Daniel:"):
                session.context.update({k: v for k, v in (context or {}).items()})
                if session.agent_id == "gemini":
                    turns["gemini"] += 1
                    if turns["gemini"] == 1:
                        return Reply(
                            "Plan listo.\n<vectoria_send to=\"claude\">Investiga API</vectoria_send>",
                            usage=Usage(120, 20),
                        ), False
                    return Reply("Resumen final tras Claude.", usage=Usage(140, 25)), False
                return Reply("Hallazgo de Claude.", usage=Usage(60, 15)), False

        win.terminal_bridge = FakeBridge()
        win.on_send("@gemini planifica e investiga")
        deadline = time.monotonic() + 5
        while self.chat.busy() and time.monotonic() < deadline:
            _app.processEvents()
            time.sleep(0.01)
        self._pump(lambda: False, 0.1)
        self.assertFalse(self.chat.busy())
        bubbles = [win.chat.inner_lay.itemAt(i).widget()
                   for i in range(win.chat.inner_lay.count())]
        texts = [b.text for b in bubbles if isinstance(b, MessageBubble)]
        self.assertEqual(texts[-4:], [
            "Plan listo.",
            "Investiga API",
            "Hallazgo de Claude.",
            "Resumen final tras Claude.",
        ])
        self.assertIn("CLI", win.cost_label.text())
        win.close()
        self.assertEqual(_qt_messages, [], _qt_messages)


if __name__ == "__main__":
    unittest.main()
