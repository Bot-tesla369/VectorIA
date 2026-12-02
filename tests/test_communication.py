"""Intercambios ejecutados con identidades distintas; sin red ni datos personales."""
import threading
import unittest
from dataclasses import replace

from helpers import TempHomeTestCase
from vectoria import paths, events as E
from vectoria.agents.definition import AgentRepository, new_agent_template, parse
from vectoria.agents.skills import SkillRepository
from vectoria.agents.scope import set_enabled
from vectoria.chat import ChatService
from vectoria.config import Settings
from vectoria.events import EventBus
from vectoria.providers.mock import MockProvider, Script
from vectoria.providers.registry import ProviderRegistry
from vectoria.security.secrets import MemorySecretStore
from vectoria.store import Store


class CommunicationTest(TempHomeTestCase):
    def setUp(self):
        super().setUp()
        paths.ensure_dirs()
        self.store = Store()
        self.bus = EventBus()
        self.events = []
        self.bus.subscribe("*", self.events.append)
        self.agents = AgentRepository()
        for aid in ("asistente", "prueba1", "prueba2"):
            self.agents.save_text(new_agent_template(aid, "mock", aid))
        self.mock = MockProvider(delay=0)
        self.registry = ProviderRegistry(MemorySecretStore())
        self.registry._instances["mock"] = self.mock
        self.chat = ChatService(self.store, self.registry, self.bus, Settings(), max_workers=1,
                                agents=self.agents, skills=SkillRepository())
        self.conv = self.store.create_conversation(None, "Comunicación")

    def tearDown(self):
        self.chat.shutdown()
        self.store.close()
        super().tearDown()

    def send(self, scripts, target=None):
        self.mock.scripts.extend(scripts)
        target = target or self.chat.target_for(self.agents.get("asistente"))
        _, future = self.chat.send(self.conv, "Consulta a prueba1 y devuelve el saldo.", target)
        return future.result(5)

    @staticmethod
    def ask(to="prueba1", text="Calcula 100 - 35 - 20"):
        return Script(tool_calls=[("send_message", {"to": to, "text": text})])

    def test_new_agent_has_communication_enabled(self):
        agent, _ = parse(new_agent_template("nuevo", "gemini", "modelo"))
        self.assertIn("send_message", agent.tools)

    def test_real_dispatch_returns_answer_with_one_pool_worker(self):
        self.send([self.ask(), "100 - 35 - 20 = S/45.", "Te quedan S/45."])
        self.assertEqual([r.model for r in self.mock.requests],
                         ["asistente", "prueba1", "asistente"])
        self.assertIn("S/45", self.mock.requests[-1].messages[-1].content)
        self.assertIn("respuesta de @prueba1", self.mock.requests[-1].messages[-1].content)
        self.assertIn("send_message", [t.name for t in self.mock.requests[0].tools])
        replies = [r for r in self.store.list_messages(self.conv) if r["agent_id"] == "prueba1"]
        self.assertEqual(len(replies), 1)
        self.assertIn("S/45", replies[0]["content"])
        self.assertTrue(any(e.type == E.AGENT_MESSAGE and e.agent_id == "prueba1"
                            and e.payload.get("kind") == "final" for e in self.events))

    def test_two_agent_calls_when_sender_turn_ends_with_dispatch(self):
        target = replace(self.chat.target_for(self.agents.get("asistente")),
                         terminal_tools=("send_message",))
        result = self.send([self.ask(), "Te quedan S/45."], target)
        self.assertEqual([r.model for r in self.mock.requests], ["asistente", "prueba1"])
        self.assertEqual(result.terminal[0], "send_message")

    def test_unknown_recipient_does_not_run(self):
        self.send([self.ask("ausente"), "No se envió."])
        self.assertEqual(len(self.mock.requests), 2)
        self.assertIn("no existe", self.mock.requests[-1].messages[-1].content)

    def test_handoff_runs_recipient_once_without_a_second_sender_call(self):
        for sender, receiver in (("asistente", "prueba1"), ("prueba1", "asistente")):
            start = len(self.mock.requests)
            target = self.chat.target_for(self.agents.get(sender))
            result = self.send([Script(tool_calls=[
                ("delegate_task", {"to": receiver, "text": "Calcula 2+2"}),
                ("delegate_task", {"to": "prueba2", "text": "No ejecutar"}),
            ]), "Es 4."], target)
            self.assertEqual(result.terminal[0], "delegate_task")
            self.assertEqual([r.model for r in self.mock.requests[start:]], [sender, receiver])
            rows = self.store.list_messages(self.conv)
            self.assertEqual((rows[-1]["agent_id"], rows[-1]["content"]), (receiver, "Es 4."))

    def test_cycles_are_rejected_and_normal_answer_returns(self):
        self.send([self.ask(), self.ask("asistente"), "Te quedan S/45.", "Saldo: S/45."])
        self.assertEqual([r.model for r in self.mock.requests],
                         ["asistente", "prueba1", "prueba1", "asistente"])
        self.assertIn("evita ciclos", self.mock.requests[2].messages[-1].content)

    def test_exchange_budget_is_shared_across_recipients(self):
        self.chat.settings.set("communication.max_exchanges", 1)
        self.send([self.ask(), self.ask("prueba2"), "Resultado.", "Final."])
        self.assertNotIn("prueba2", [r.model for r in self.mock.requests])
        self.assertIn("límite", self.mock.requests[2].messages[-1].content)

    def test_disabled_tool_stays_disabled(self):
        agent = self.agents.get("asistente")
        agent.tools.remove("send_message")
        self.send([self.ask(), "No se envió."], self.chat.target_for(agent))
        self.assertNotIn("send_message", [t.name for t in self.mock.requests[0].tools])
        self.assertIn("permiso", self.mock.requests[-1].messages[-1].content)

    def test_provider_failure_is_not_reported_as_delivery(self):
        self.send([self.ask(), Script(error="server"), "La consulta falló."])
        self.assertIn("no completó", self.mock.requests[-1].messages[-1].content)
        self.assertTrue(self.mock.requests[-1].messages[-1].is_error)

    def test_private_context_is_preserved_for_recipient(self):
        agent = self.agents.get("prueba1")
        agent.provider = "deepseek"
        self.agents.save(agent)
        self.registry.has_key = lambda _: True
        # El remitente usa el transporte falso bajo un perfil API para probar la política,
        # sin que la protección de demos detenga antes el envío.
        self.registry.get("mock").type = "openai_compat"
        target = replace(self.chat.target_for(self.agents.get("asistente")), sensitivity="privado")
        self.send([self.ask(), "Bloqueado por política."], target)
        self.assertEqual(len(self.mock.requests), 2)
        self.assertIn("China", self.mock.requests[-1].messages[-1].content)

    def test_cancellation_is_shared_with_child(self):
        entered, release = threading.Event(), threading.Event()

        def responder(req):
            if req.model == "asistente":
                return self.ask()
            entered.set()
            release.wait(3)
            return "Respuesta tardía"

        self.mock.responder = responder
        rid, future = self.chat.send(self.conv, "Consulta", self.chat.target_for(
            self.agents.get("asistente")))
        self.assertTrue(entered.wait(3))
        self.chat.cancel(rid)
        release.set()
        future.result(5)
        self.assertFalse(self.chat.busy())
        self.assertTrue(any(e.payload.get("kind") == "cancelled" for e in self.events))

    def test_disabled_recipient_in_project_does_not_run(self):
        project = str(self.home / "project")
        set_enabled(project, "prueba1", False)
        self.send([self.ask(), "No se envió."], self.chat.target_for(
            self.agents.get("asistente"), project))
        self.assertEqual(len(self.mock.requests), 2)
        self.assertIn("no existe", self.mock.requests[-1].messages[-1].content)

    def test_recipient_uses_project_override(self):
        project = str(self.home / "project")
        from pathlib import Path
        repo = AgentRepository(Path(project) / ".vectoria" / "agents")
        repo.save_text(new_agent_template("prueba1", "mock", "modelo-proyecto"))
        self.send([self.ask(), "S/45", "Final"], self.chat.target_for(
            self.agents.get("asistente"), project))
        self.assertEqual(self.mock.requests[1].model, "modelo-proyecto")

    def test_recipient_budget_stops_dispatch(self):
        agent = self.agents.get("prueba1")
        agent.budget_daily_usd = 0
        self.agents.save(agent)
        self.send([self.ask(), "No se envió."])
        self.assertEqual(len(self.mock.requests), 2)
        self.assertIn("No enviado", self.mock.requests[-1].messages[-1].content)
        self.assertFalse(any(e.payload.get("kind") == "coordination" for e in self.events))

    def test_secret_is_redacted_before_child_request(self):
        from vectoria.security.redact import register_secret, forget_secret
        secret = "clave-de-prueba-sintetica-123456789"
        register_secret(secret)
        try:
            self.send([self.ask(text="Comprueba " + secret), "Respuesta", "Final"])
            self.assertNotIn(secret, str(self.mock.requests[1]))
            self.assertNotIn(secret, str([dict(r) for r in self.store.list_messages(self.conv)]))
        finally:
            forget_secret(secret)

    def test_worker_can_consult_another_agent_and_submit_result(self):
        from vectoria.orchestration.approvals import Approvals
        from vectoria.orchestration.orchestrator import Orchestrator
        from vectoria.orchestration.taskboard import TaskBoard
        board = TaskBoard(self.store, self.bus)
        orch = Orchestrator(self.chat, board, Approvals(self.store, self.bus))
        try:
            task = board.create_plan("consulta", [{"title": "Saldo", "description": "Consulta",
                "acceptance": "Saldo correcto", "assignee": "asistente", "depends_on": []}],
                ["asistente"], conversation_id=self.conv)[0]
            agent = replace(self.agents.get("asistente"), tools=["send_message", "submit_result"])
            target = orch._target(agent, task, {"submit_result": lambda args: (True, "Entregado")},
                                  ("submit_result",))
            self.mock.scripts.extend([self.ask(), "S/45", Script(tool_calls=[
                ("submit_result", {"summary": "Saldo confirmado: S/45"})])])
            _, terminal = orch._run_agent(target, "Consulta el saldo", task, threading.Event(), "worker")
            self.assertEqual(terminal[0], "submit_result")
            self.assertEqual([r.model for r in self.mock.requests],
                             ["asistente", "prueba1", "asistente"])
        finally:
            orch.shutdown()

    def test_repeated_consultations_keep_recipient_previous_turns(self):
        self.send([self.ask(text="Primera pregunta"), "Primera respuesta",
                   self.ask(text="Segunda pregunta"), "Segunda respuesta", "Final"])
        second = self.mock.requests[3]
        self.assertEqual(second.model, "prueba1")
        self.assertIn("Primera respuesta", second.messages[0].content)
        self.assertNotIn("Consulta a prueba1 y devuelve el saldo.", second.messages[0].content)
        self.assertTrue(any(m.role == "user" and "Primera pregunta" in m.content
                            for m in second.messages))

    def test_sender_messages_are_context_not_own_assistant_turns(self):
        self.send([self.ask(), "S/45", "Final"])
        history = self.chat._history(self.conv, "asistente", "mock", "Continúa")
        own = [m.content for m in history if m.role == "assistant"]
        self.assertNotIn("Calcula 100 - 35 - 20", own)

    def test_sender_is_omitted_from_own_roster_and_chain_keeps_reply_to(self):
        self.send([
            self.ask("prueba1"),
            self.ask("prueba2", "Verifica dato"),
            "Dato OK",
            "Resumen para asistente",
            "Listo",
        ])
        self.assertNotIn("@asistente:", self.mock.requests[0].system)
        p1_tokens = [e for e in self.events
                     if e.type == E.AGENT_TOKEN and e.agent_id == "prueba1"]
        self.assertTrue(p1_tokens)
        self.assertTrue(all(e.payload.get("to") == "asistente" for e in p1_tokens))
        p1_thinking = [e for e in self.events
                       if e.type == E.AGENT_STATUS and e.agent_id == "prueba1"
                       and e.payload.get("status") == "thinking"]
        self.assertGreaterEqual(len(p1_thinking), 2)
        self.assertTrue(all(e.payload.get("to") == "asistente" for e in p1_thinking))

    def test_orchestrator_keeps_terminal_recipients_blocked(self):
        self.agents.save_text(new_agent_template("claude", "claude-cli", "default"))
        from vectoria.communication import bind_communication, Exchange
        target = self.chat.target_for(self.agents.get("asistente"))
        bound = bind_communication(
            self.chat, target, self.conv, threading.Event(), Exchange(4),
            ("asistente",), allow_terminal=False)
        self.assertNotIn("@claude:", bound.extra_context[-1])
        ok, msg = bound.executor.handlers["send_message"]({"to": "claude", "text": "hola"})
        self.assertFalse(ok)
        self.assertIn("API", msg)


class _FakeBridgeSession:
    def __init__(self, agent_id: str, cwd: str):
        self.agent_id = agent_id
        self.directory = cwd
        self.context: dict[str, str] = {}
        self.lock = threading.Lock()


class _FakeTerminalBridge:
    def __init__(self, handler):
        self.handler = handler
        self.sessions: dict[tuple[str, str], _FakeBridgeSession] = {}
        self.calls: list[tuple[str, str, dict[str, str], str]] = []
        self._lock = threading.Lock()

    def ensure_open(self, agent_id: str, provider_id: str, label: str, cwd: str | None = None,
                    model: str = "", effort: str = ""):
        key = (agent_id, cwd or "")
        with self._lock:
            if key not in self.sessions:
                self.sessions[key] = _FakeBridgeSession(agent_id, cwd or "")
            return self.sessions[key]

    def ask(self, session: _FakeBridgeSession, text: str, cancel: threading.Event,
            context: dict[str, str] | None = None, heading: str = "Petición de Daniel:"):
        from vectoria.providers.terminal_replies import Reply
        with session.lock:
            if cancel.is_set():
                return Reply(), True
            new = {k: v for k, v in (context or {}).items() if session.context.get(k) != v}
            with self._lock:
                self.calls.append((session.agent_id, text, dict(new), heading))
            session.context.update(new)
            res = self.handler(session.agent_id, text, new, heading, cancel)
            if cancel.is_set():
                return Reply(), True
            return res, False


class TerminalCommunicationTest(TempHomeTestCase):
    def setUp(self):
        super().setUp()
        paths.ensure_dirs()
        self.store = Store()
        self.bus = EventBus()
        self.events = []
        self.bus.subscribe("*", self.events.append)
        self.agents = AgentRepository()
        self.agents.save_text(new_agent_template("gemini", "gemini-cli", "default"))
        self.agents.save_text(new_agent_template("claude", "claude-cli", "default"))
        self.agents.save_text(new_agent_template("chatgpt", "codex-cli", "default"))
        self.agents.save_text(new_agent_template("revisor", "mock", "mock-rapido"))
        self.mock = MockProvider(delay=0)
        self.registry = ProviderRegistry(MemorySecretStore())
        self.registry._instances["mock"] = self.mock
        self.chat = ChatService(self.store, self.registry, self.bus, Settings(), max_workers=2,
                                agents=self.agents, skills=SkillRepository())
        self.conv = self.store.create_conversation(None, "Terminales")

    def tearDown(self):
        self.chat.shutdown()
        self.store.close()
        super().tearDown()

    def test_parse_terminal_directives_handles_fences_multiline_and_unclosed(self):
        from vectoria.communication import parse_terminal_directives
        raw = (
            "Plan inicial.\n"
            "```markdown\n"
            "<vectoria_send to=\"claude\">esto es solo un ejemplo</vectoria_send>\n"
            "```\n"
            "  <vectoria_send to='@Claude'>\n"
            "Investiga el módulo:\n"
            "```python\n"
            "print('ok')\n"
            "```\n"
            "  </vectoria_send>\n"
            "<VECTORIA_DELEGATE to=chatgpt>Implementa cambios</VECTORIA_DELEGATE>\n"
            "<vectoria_send to=\"revisor\">sin cerrar"
        )
        visible, dirs = parse_terminal_directives(raw)
        self.assertIn("Plan inicial.", visible)
        self.assertIn("esto es solo un ejemplo", visible)
        self.assertIn("<vectoria_send to=\"revisor\">sin cerrar", visible)
        self.assertEqual(len(dirs), 2)
        self.assertEqual(dirs[0].kind, "send")
        self.assertEqual(dirs[0].to, "claude")
        self.assertIn("print('ok')", dirs[0].text)
        self.assertEqual(dirs[1].kind, "delegate")
        self.assertEqual(dirs[1].to, "chatgpt")
        self.assertEqual(dirs[1].text, "Implementa cambios")

    def test_terminal_parallel_dispatch_and_context_continuity(self):
        from vectoria.providers.base import Usage
        from vectoria.providers.terminal_replies import Reply
        barrier = threading.Barrier(2, timeout=3)
        gemini_turns = [0]

        def handler(aid, text, _new, _heading, _cancel):
            if aid == "gemini":
                gemini_turns[0] += 1
                if gemini_turns[0] == 1:
                    return Reply(
                        "Plan listo. Reparto tareas:\n"
                        "<vectoria_send to=\"claude\">Investiga la API</vectoria_send>\n"
                        "<vectoria_send to=\"chatgpt\">Implementa el endpoint</vectoria_send>",
                        usage=Usage(100, 30, 20),
                    )
                return Reply("Proyecto completado según investigación e implementación.",
                             usage=Usage(150, 25, 40))
            barrier.wait()
            if aid == "claude":
                return Reply("Hallazgos: usar httpx.", usage=Usage(80, 20, 10))
            return Reply("Endpoint implementado.", usage=Usage(90, 35, 15))

        self.chat.terminal_bridge = _FakeTerminalBridge(handler)
        _, fut = self.chat.send_terminal(self.conv, "Crea el endpoint", self.agents.get("gemini"))
        result = fut.result(5)
        self.assertEqual(result, "Proyecto completado según investigación e implementación.")

        calls_by = {}
        for aid, text, new, heading in self.chat.terminal_bridge.calls:
            calls_by.setdefault(aid, []).append((text, new, heading))

        self.assertEqual(len(calls_by["gemini"]), 2)
        # Primer turno: recibe comunicación y contexto una sola vez; segundo turno: no repite contexto.
        self.assertIn("communication", calls_by["gemini"][0][1])
        self.assertIn("@claude:", calls_by["gemini"][0][1]["communication"])
        self.assertIn("@chatgpt:", calls_by["gemini"][0][1]["communication"])
        self.assertEqual(calls_by["gemini"][1][1], {})
        self.assertEqual(calls_by["gemini"][1][2], "")
        self.assertIn("Hallazgos: usar httpx.", calls_by["gemini"][1][0])
        self.assertIn("Endpoint implementado.", calls_by["gemini"][1][0])

        # Destinatarios reciben identidad del remitente sin "Petición de Daniel:".
        for peer in ("claude", "chatgpt"):
            self.assertEqual(len(calls_by[peer]), 1)
            self.assertEqual(calls_by[peer][0][2], "")
            self.assertIn("Mensaje de Gemini (@gemini)", calls_by[peer][0][0])

        cli_rows = {r["provider"]: dict(r) for r in self.store.cli_usage_today()}
        self.assertEqual((cli_rows["gemini-cli"]["i"], cli_rows["gemini-cli"]["o"]), (250, 55))
        self.assertEqual((cli_rows["claude-cli"]["i"], cli_rows["claude-cli"]["o"]), (80, 20))
        self.assertEqual((cli_rows["codex-cli"]["i"], cli_rows["codex-cli"]["o"]), (90, 35))

    def test_terminal_delegate_closes_sender_and_preserves_usage_without_visible_text(self):
        from vectoria.providers.base import Usage
        from vectoria.providers.terminal_replies import Reply

        def handler(aid, _text, _new, _heading, _cancel):
            if aid == "gemini":
                return Reply("<vectoria_delegate to=\"chatgpt\">Resuelve directo</vectoria_delegate>",
                             usage=Usage(40, 10))
            return Reply("Hecho directamente.", usage=Usage(60, 15))

        self.chat.terminal_bridge = _FakeTerminalBridge(handler)
        _, fut = self.chat.send_terminal(self.conv, "Delega esto", self.agents.get("gemini"))
        self.assertIsNone(fut.result(5))
        self.assertEqual([c[0] for c in self.chat.terminal_bridge.calls], ["gemini", "chatgpt"])
        cli_rows = {r["provider"]: dict(r) for r in self.store.cli_usage_today()}
        self.assertEqual((cli_rows["gemini-cli"]["i"], cli_rows["gemini-cli"]["o"]), (40, 10))
        self.assertEqual((cli_rows["codex-cli"]["i"], cli_rows["codex-cli"]["o"]), (60, 15))

    def test_terminal_chain_cycles_limits_scope_and_secret_redaction(self):
        from vectoria.providers.terminal_replies import Reply
        from vectoria.security.redact import forget_secret, register_secret

        turns = {"gemini": 0, "claude": 0}

        def handler(aid, text, _new, _heading, _cancel):
            if aid == "gemini":
                turns["gemini"] += 1
                if turns["gemini"] == 1:
                    return Reply("<vectoria_send to=\"claude\">Consulta a chatgpt</vectoria_send>")
                return Reply("Final: " + ("ok" if "Código listo" in text else "fallo"))
            if aid == "claude":
                turns["claude"] += 1
                if turns["claude"] == 1:
                    return Reply(
                        "<vectoria_send to=\"gemini\">ciclo</vectoria_send>\n"
                        "<vectoria_send to=\"chatgpt\">escribe código</vectoria_send>"
                    )
                return Reply("Código listo según chatgpt y ciclo bloqueado: " +
                             ("sí" if "evita ciclos" in text else "no"))
            return Reply("Código listo")

        self.chat.terminal_bridge = _FakeTerminalBridge(handler)
        _, fut = self.chat.send_terminal(self.conv, "Cadena", self.agents.get("gemini"))
        self.assertEqual(fut.result(5), "Final: ok")
        self.assertEqual(turns["gemini"], 2)  # el ciclo no reentró a gemini

        # Límite de intercambios y agente desactivado en el proyecto.
        project = str(self.home / "proj")
        set_enabled(project, "claude", False)
        self.chat.settings.set("communication.max_exchanges", 1)
        secret = "token-secreto-terminal-987654321"
        register_secret(secret)
        seen_chatgpt: list[str] = []
        turns["gemini"] = 0
        try:
            def handler2(aid, text, _new, _heading, _cancel):
                if aid == "gemini":
                    turns["gemini"] += 1
                    if turns["gemini"] == 1:
                        return Reply(
                            "<vectoria_send to=\"claude\">desactivado</vectoria_send>\n"
                            f"<vectoria_send to=\"chatgpt\">usa {secret}</vectoria_send>"
                        )
                    return Reply("Cerrado")
                seen_chatgpt.append(text)
                return Reply("<vectoria_send to=\"revisor\">tercero</vectoria_send>"
                             if "usa" in text else "Listo")

            self.chat.terminal_bridge = _FakeTerminalBridge(handler2)
            _, fut2 = self.chat.send_terminal(self.conv, "Prueba", self.agents.get("gemini"),
                                              project_path=project)
            self.assertEqual(fut2.result(5), "Cerrado")
            self.assertNotIn(secret, seen_chatgpt[0])
            self.assertIn("límite", seen_chatgpt[1])
            self.assertIn("no existe", self.chat.terminal_bridge.calls[-1][1])
        finally:
            forget_secret(secret)

    def test_mixed_terminal_and_api_chat_communication(self):
        from vectoria.providers.terminal_replies import Reply
        # API -> Terminal y Terminal -> API usando MockProvider bajo tipo openai_compat.
        self.registry.get("mock").type = "openai_compat"
        self.agents.save_text(new_agent_template("api_uno", "mock", "api-uno"))

        def handler(aid, text, _new, _heading, _cancel):
            if aid == "claude":
                if "Pregunta para API" in text:
                    return Reply("<vectoria_send to=\"api_uno\">¿Cuánto es 3+4?</vectoria_send>")
                return Reply("API dijo: " + ("7" if "7" in text else "?"))
            return Reply("ok")

        self.chat.terminal_bridge = _FakeTerminalBridge(handler)
        self.mock.scripts.extend(["7"])
        _, fut = self.chat.send_terminal(self.conv, "Pregunta para API", self.agents.get("claude"))
        self.assertEqual(fut.result(5), "API dijo: 7")

        self.mock.scripts.extend([
            Script(tool_calls=[("send_message", {"to": "claude", "text": "Saluda brevemente"})]),
            "Claude respondió correctamente.",
        ])
        target = self.chat.target_for(self.agents.get("api_uno"))
        _, fut2 = self.chat.send(self.conv, "Habla con @claude", target)
        res = fut2.result(5)
        self.assertEqual(res.text, "Claude respondió correctamente.")

    def test_terminal_cancellation_stops_active_request(self):
        from vectoria.providers.terminal_replies import Reply
        entered, release = threading.Event(), threading.Event()

        def handler(_aid, _text, _new, _heading, _cancel):
            entered.set()
            release.wait(3)
            return Reply("Tarde")

        self.chat.terminal_bridge = _FakeTerminalBridge(handler)
        rid, fut = self.chat.send_terminal(self.conv, "Espera", self.agents.get("gemini"))
        self.assertTrue(entered.wait(3))
        self.chat.cancel(rid)
        release.set()
        self.assertIsNone(fut.result(5))
        self.assertFalse(self.chat.busy())
        self.assertTrue(any(e.payload.get("kind") == "cancelled" for e in self.events))


if __name__ == "__main__":
    unittest.main()
