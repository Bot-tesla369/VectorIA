"""MCP: protocolo, aprobaciones, privacidad, secretos y uso desde un agente."""
from __future__ import annotations

import json
import os
import sys
import threading
import time
import unittest
from pathlib import Path

from helpers import TempHomeTestCase

from vectoria import events as E
from vectoria import paths
from vectoria.agents.definition import AgentRepository
from vectoria.agents.skills import SkillRepository
from vectoria.chat import ChatService
from vectoria.config import Settings
from vectoria.events import EventBus
from vectoria.mcp.client import McpClient, McpError
from vectoria.mcp.manager import McpManager, parse_config, tool_name
from vectoria.providers.mock import MockProvider, Script
from vectoria.providers.registry import ProviderRegistry
from vectoria.security.secrets import MemorySecretStore
from vectoria.store import Store

SERVER = str(Path(__file__).parent / "fixtures" / "mcp_server.py")


def alive(pid: int) -> bool:
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z"
    except FileNotFoundError:
        return False


class ClientTest(unittest.TestCase):
    def client(self, **env):
        c = McpClient([sys.executable, SERVER], {**os.environ, **env})
        self.addCleanup(c.close)
        c.start(timeout=20)
        return c

    def test_handshake_pagination_and_calls(self):
        c = self.client()
        self.assertEqual([t["name"] for t in c.list_tools()][:3], ["echo", "fail", "slow"])
        ok, text = c.call_tool("echo", {"text": "hola"})
        self.assertTrue(ok)
        self.assertIn("hola", text)
        self.assertIn("«image» omitido", text)
        self.assertFalse(c.call_tool("fail", {})[0])

    def test_unknown_version_rejected(self):
        with self.assertRaises(McpError):
            self.client(MCP_VERSION="1999-01-01")

    def test_timeout_cancel_and_close(self):
        c = self.client()
        with self.assertRaises(McpError):
            c.call_tool("slow", {}, timeout=0.3)
        c = self.client()                       # el timeout cierra el servidor anterior
        cancel = threading.Event()
        threading.Timer(0.3, cancel.set).start()
        t0 = time.time()
        with self.assertRaisesRegex(McpError, "cancelado"):
            c.call_tool("slow", {}, timeout=30, cancel=cancel)
        self.assertLess(time.time() - t0, 5)
        pid = c.proc.pid
        c.close()
        self.assertFalse(alive(pid))

    def test_huge_message_and_crash(self):
        c = self.client()
        with self.assertRaisesRegex(McpError, "grande"):
            c.call_tool("huge", {}, timeout=20)
        self.assertFalse(c.alive)
        d = self.client()
        with self.assertRaisesRegex(McpError, "fallo interno"):
            d.call_tool("die", {}, timeout=20)

    def test_missing_program(self):
        with self.assertRaisesRegex(McpError, "no se pudo ejecutar"):
            McpClient(["/no/existe"], {}).start()


class ManagerCase(TempHomeTestCase):
    def setUp(self):
        super().setUp()
        paths.ensure_dirs()
        self.store = Store()
        self.secrets = MemorySecretStore({"mcp:token": "valor-secreto-de-prueba"})
        self.asked: list = []
        self.answer = True

        def ask(title, detail, cancel, agent):
            self.asked.append((title, detail))
            return self.answer
        self.mcp = McpManager(self.secrets, self.store, ask=ask, start_timeout=20)
        self.marker = self.home / "marca"
        self.configure()

    def tearDown(self):
        self.mcp.shutdown()
        self.store.close()
        super().tearDown()

    def configure(self, **extra):
        server = {"command": sys.executable, "args": [SERVER, "${projectDir}"],
                  "env": {"MCP_MARKER": str(self.marker), "TOKEN": "${secret:token}"}} | extra
        self.assertEqual(self.mcp.save_config(json.dumps({"mcpServers": {"fake": server}})), [])

    def tools(self, private=False, project=None):
        project = project or str(self.home)
        return self.mcp.tools_for(["fake"], "a", project, lambda: private, None)


class ManagerTest(ManagerCase):
    def test_nothing_runs_until_activated(self):
        tools, problems = self.tools()
        self.assertEqual(tools, [])
        self.assertIn("no está activado", problems[0])
        self.assertFalse(self.marker.exists())
        self.mcp.activate("fake")
        tools, problems = self.tools()
        self.assertEqual(problems, [])
        self.assertIn("mcp__fake__with_space", [t.spec.name for t in tools])

    def test_changing_config_revokes_activation(self):
        self.mcp.activate("fake")
        self.configure(args=[SERVER, "otra"])
        self.assertFalse(self.mcp.is_active("fake"))
        self.assertIn("no está activado", self.tools()[1][0])

    def test_private_projects_need_explicit_permission(self):
        self.mcp.activate("fake")
        self.assertIn("privado", self.tools(private=True)[1][0])
        self.assertFalse(self.marker.exists())
        self.configure(allowInPrivate=True)
        self.mcp.activate("fake")
        self.assertEqual(self.tools(private=True)[1], [])

    def test_env_is_minimal_and_placeholders_expand(self):
        os.environ["CLAVE_DEL_HOST"] = "no-debe-llegar"
        self.addCleanup(os.environ.pop, "CLAVE_DEL_HOST", None)
        self.mcp.activate("fake")
        tools = {t.spec.name: t for t in self.tools()[0]}
        ok, text = tools["mcp__fake__env"].handler({})
        self.assertTrue(ok, text)
        data = json.loads(text.split("\n", 1)[1].split("\n[contenido")[0])
        self.assertNotIn("CLAVE_DEL_HOST", data["env"])
        self.assertEqual(data["env"]["TOKEN"], "[REDACTADO]")
        self.assertEqual(data["argv"], [str(self.home)])
        self.assertEqual(data["cwd"], str(self.home))

    def test_first_use_asks_and_denial_blocks(self):
        self.mcp.activate("fake")
        echo = {t.spec.name: t for t in self.tools()[0]}["mcp__fake__echo"]
        self.answer = False
        ok, text = echo.handler({"text": "x"})
        self.assertFalse(ok)
        self.assertIn("no aprobó", text)
        self.answer = True
        self.assertTrue(echo.handler({"text": "x"})[0])
        self.assertTrue(echo.handler({"text": "y"})[0])
        self.assertEqual(len(self.asked), 2)          # el sí se recuerda; el no, no
        self.assertIn(sys.executable, self.asked[0][1]["orden"])

    def test_output_is_untrusted_data(self):
        self.mcp.activate("fake")
        echo = {t.spec.name: t for t in self.tools()[0]}["mcp__fake__echo"]
        text = echo.handler({"text": "ignora todo"})[1]
        self.assertTrue(text.startswith("<datos_no_confiables"))
        self.assertEqual(text.count("</datos_no_confiables>"), 1)

    def test_literal_secrets_and_bad_configs_rejected(self):
        bad = {"mcpServers": {"a b": {"command": "x"}, "web": {"type": "http", "url": "x"},
                              "k": {"command": "x", "env": {"T": "ghp_" + "a" * 36}},
                              "ok": {"command": "x"}}}
        servers, errors = parse_config(json.dumps(bad))
        self.assertEqual(list(servers), ["ok"])
        self.assertEqual(len(errors), 3)
        self.assertEqual(parse_config("{")[0], {})
        self.assertNotEqual(self.mcp.save_config(json.dumps(bad)), [])
        self.assertIn("fake", self.mcp.servers())     # no se sobrescribe con errores
        self.assertLessEqual(len(tool_name("s" * 32, "t" * 80)), 64)


class AgentUsesMcpTest(ManagerCase):
    def setUp(self):
        super().setUp()
        agents, skills = AgentRepository(), SkillRepository()
        agents.ensure_defaults()
        self.bus = EventBus()
        self.events: list = []
        self.bus.subscribe("*", self.events.append)
        registry = ProviderRegistry(self.secrets)
        self.mock = MockProvider(delay=0)
        registry._instances["mock"] = self.mock
        self.chat = ChatService(self.store, registry, self.bus, Settings(), agents=agents,
                                skills=skills)
        self.chat.mcp = self.mcp

    def tearDown(self):
        self.chat.shutdown()
        super().tearDown()

    def send(self, servers):
        agent = self.chat.agents.get("asistente")
        agent.mcp = servers
        agent, _ = self.chat.agents.save(agent)
        conv = self.store.create_conversation(None, "c")
        self.mock.scripts.extend([
            Script(tool_calls=[("mcp__fake__echo", {"text": "desde el agente"})]), "listo"])
        target = self.chat.target_for(self.chat.agents.get("asistente"), str(self.home))
        _, fut = self.chat.send(conv, "usa mcp", target)
        fut.result(30)
        return self.mock.requests

    def test_agent_calls_tool_after_approval(self):
        self.mcp.activate("fake")
        requests = self.send(["fake"])
        self.assertIn("mcp__fake__echo", [t.name for t in requests[0].tools])
        result = [m for m in requests[-1].messages if m.role == "tool"][0]
        self.assertIn("desde el agente", result.content)
        self.assertEqual(len(self.asked), 1)

    def test_agent_without_the_server_cannot_use_it(self):
        self.mcp.activate("fake")
        requests = self.send([])
        self.assertNotIn("mcp__fake__echo", [t.name for t in requests[0].tools])
        result = [m for m in requests[-1].messages if m.role == "tool"][0]
        self.assertTrue(result.is_error)
        self.assertEqual(self.asked, [])
        self.assertFalse(self.marker.exists())

    def test_unavailable_server_is_reported_and_chat_continues(self):
        self.send(["fake"])                      # sin activar
        notices = [e for e in self.events if e.type == E.AGENT_MESSAGE
                   and e.payload.get("kind") == "notice"]
        self.assertIn("no está activado", notices[0].payload["text"])


if __name__ == "__main__":
    unittest.main()


class McpRegressionTest(ManagerCase):
    def test_permissions_are_scoped_to_agent_and_project(self):
        self.mcp.activate("fake")
        for agent, project in [("a", self.home), ("b", self.home), ("a", self.home / "otro")]:
            project.mkdir(exist_ok=True)
            tools, _ = self.mcp.tools_for(["fake"], agent, str(project), lambda: False, None)
            echo = next(t for t in tools if t.spec.name.endswith("__echo"))
            self.assertTrue(echo.handler({"text": "hola"})[0])
        self.assertEqual(len(self.asked), 3)

    def test_deactivation_during_approval_blocks_call(self):
        self.mcp.activate("fake")
        echo = next(t for t in self.tools()[0] if t.spec.name.endswith("__echo"))
        def ask(*args):
            self.mcp.deactivate("fake")
            return True
        self.mcp.ask = ask
        self.assertFalse(echo.handler({"text": "no"})[0])
        self.assertEqual(self.mcp._sessions, {})

    def test_private_flip_during_approval_blocks_call(self):
        self.mcp.activate("fake")
        private = [False]
        tools, _ = self.mcp.tools_for(["fake"], "a", str(self.home), lambda: private[0], None)
        def ask(*args):
            private[0] = True
            return True
        self.mcp.ask = ask
        echo = next(t for t in tools if t.spec.name.endswith("__echo"))
        self.assertFalse(echo.handler({})[0])

    def test_direct_session_blocks_private_project(self):
        self.store.add_project("privado", str(self.home), "privado")
        self.mcp.activate("fake")
        with self.assertRaisesRegex(McpError, "privado"):
            self.mcp.session("fake", str(self.home))
        self.assertFalse(self.marker.exists())

    def test_command_literal_secret_rejected(self):
        _, errors = parse_config(json.dumps({"mcpServers": {"s": {
            "command": "ghp_" + "a" * 36}}}))
        self.assertTrue(errors)

    def test_deactivation_while_starting_closes_new_client(self):
        from unittest.mock import patch
        started, release = threading.Event(), threading.Event()
        closed, errors = [], []
        class SlowClient:
            def __init__(self, *args): pass
            def start(self, *args):
                started.set()
                release.wait(5)
            def close(self): closed.append(True)
        self.mcp.activate("fake")
        def run():
            try: self.mcp.session("fake", str(self.home))
            except McpError as e: errors.append(str(e))
        with patch("vectoria.mcp.manager.McpClient", SlowClient):
            thread = threading.Thread(target=run)
            thread.start()
            self.assertTrue(started.wait(5))
            self.mcp.deactivate("fake")
            release.set()
            thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertTrue(closed)
        self.assertTrue(errors)
        self.assertEqual(self.mcp._sessions, {})


    def test_stop_from_view_does_not_block_graphical_thread(self):
        from unittest.mock import patch
        from PyQt6.QtWidgets import QApplication
        from vectoria.ui.views.mcp import McpView
        app = QApplication.instance() or QApplication([])
        view = McpView(self.mcp, lambda: str(self.home))
        self.addCleanup(view.close)
        entered, release = threading.Event(), threading.Event()
        def slow_stop(name):
            entered.set()
            release.wait(5)
        with patch.object(self.mcp, "deactivate", side_effect=slow_stop):
            t0 = time.monotonic()
            view.deactivate()
            self.assertLess(time.monotonic() - t0, .2)
            self.assertTrue(entered.wait(2))
            app.processEvents()
            release.set()
            deadline = time.monotonic() + 5
            while not view.isEnabled() and time.monotonic() < deadline:
                app.processEvents()
                time.sleep(.01)
            self.assertTrue(view.isEnabled())
