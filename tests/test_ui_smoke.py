"""Smoke test de la UI con ``QT_QPA_PLATFORM=offscreen``."""
from __future__ import annotations

import os
import time
import unittest
import warnings

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from helpers import TempHomeTestCase  # noqa: E402

from PyQt6.QtCore import QtMsgType, qInstallMessageHandler  # noqa: E402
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


class MainWindowSmokeTest(TempHomeTestCase):
    def setUp(self):
        super().setUp()
        from vectoria.ui import theme as T
        _app.setPalette(T.palette())
        _app.setStyleSheet(T.QSS)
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

    def tearDown(self):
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
        win.show()
        _app.processEvents()
        return win

    def test_open_navigate_close(self):
        win = self._window()
        for key in ("office", "tasks", "agents", "skills", "plugins", "providers", "audit",
                    "settings", "chat"):
            win.go(key)
            _app.processEvents()
            self.assertIs(win.stack.currentWidget(), win.views[key])
        self.assertTrue(win.tab_btns["chat"].isChecked())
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
        win.preview_file(str(proj / "a.py"))
        self.assertIn("print('hola')", win.preview.text.toPlainText())
        win.preview_file(str(proj / "bin.dat"))
        self.assertIn("binario", win.preview.note.text())
        win.close()
        self.assertEqual(_qt_messages, [], _qt_messages)


if __name__ == "__main__":
    unittest.main()
