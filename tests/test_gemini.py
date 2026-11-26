"""Gemini por la API compatible con OpenAI: la firma de las herramientas vuelve intacta.

Sin red. La documentación (aistudio.google.com/docs/thought-signatures, 2026-11-25) exige
devolver la firma en Gemini 3 y 4 o responde 400; el nombre exacto del campo en la API
compatible no está documentado allí, así que se conserva todo lo añadido a la llamada.
"""
from __future__ import annotations

import time
import unittest

from helpers import TempHomeTestCase
from test_providers import KEY, Recorder, sse, stream_resp

from vectoria import events as E
from vectoria import paths
from vectoria.agents.definition import AgentRepository
from vectoria.agents.skills import SkillRepository
from vectoria.chat import ChatService
from vectoria.config import Settings
from vectoria.events import EventBus
from vectoria.orchestration.approvals import Approvals
from vectoria.orchestration.orchestrator import Orchestrator
from vectoria.orchestration.taskboard import TaskBoard
from vectoria.providers.registry import ProviderRegistry
from vectoria.security.secrets import MemorySecretStore
from vectoria.store import Store

MODEL = "gemini-3.5-flash-lite"
SIGNATURE = {"google": {"thought_signature": "FIRMA-OPACA"}}


def call(name: str, args: str, signed: bool = True, ident: str = "c1") -> dict:
    tc = {"index": 0, "id": ident, "type": "function",
          "function": {"name": name, "arguments": args}}
    if signed:
        tc["extra_content"] = SIGNATURE
    return tc


def reply(*calls: dict, text: str = ""):
    delta: dict = {"tool_calls": list(calls)} if calls else {"content": text}
    return stream_resp(sse((None, {"choices": [{"delta": delta, "finish_reason":
                                                "tool_calls" if calls else "stop"}]}),
                           (None, "[DONE]")))


class GeminiCase(TempHomeTestCase):
    def setUp(self):
        super().setUp()
        paths.ensure_dirs()
        self.store, self.bus = Store(), EventBus()
        self.settings = Settings()
        agents, skills = AgentRepository(), SkillRepository()
        agents.ensure_defaults()
        skills.ensure_defaults()
        for aid in ("investigador", "redactor", "revisor"):   # como en el equipo de Daniel
            agents.delete(aid)
        agents.use_model("gemini", MODEL)
        self.rec: Recorder | None = None
        self.registry = ProviderRegistry(MemorySecretStore({"gemini": KEY, "openai": KEY}),
                                         transport_factory=lambda _p: self.rec.transport())
        self.chat = ChatService(self.store, self.registry, self.bus, self.settings,
                                agents=agents, skills=skills)

    def tearDown(self):
        self.chat.shutdown()
        self.store.close()
        super().tearDown()

    def ask(self, agent_id: str, *responses, fallback=()):
        self.rec = Recorder(*responses)
        agent = self.chat.agents.get(agent_id)
        agent.fallback = list(fallback)
        conv = self.store.create_conversation(None, "c")
        _, fut = self.chat.send(conv, "hola", self.chat.target_for(agent))
        fut.result(10)

    def sent_calls(self, i: int) -> list[dict]:
        return [tc for m in self.rec.body(i)["messages"] if m["role"] == "assistant"
                for tc in m.get("tool_calls", [])]


class SignatureTest(GeminiCase):
    def test_signature_returns_with_the_same_call(self):
        self.ask("asistente", reply(call("recall", '{"name": "x"}')), reply(text="listo"))
        self.assertEqual(self.sent_calls(1)[0]["extra_content"], SIGNATURE)
        self.assertNotIn("FIRMA-OPACA", "".join(self.store.conn.iterdump()))

    def test_several_calls_with_the_same_index_are_not_merged(self):
        self.ask("asistente", reply(call("recall", '{"name": "a"}', ident="c1"),
                                    call("recall", '{"name": "b"}', signed=False, ident="c2")),
                 reply(text="listo"))
        calls = self.sent_calls(1)
        self.assertEqual([c["function"]["name"] for c in calls], ["recall", "recall"])
        self.assertIn("extra_content", calls[0])
        self.assertNotIn("extra_content", calls[1])

    def test_signature_never_goes_to_another_provider(self):
        import httpx
        self.ask("asistente", reply(call("recall", '{"name": "x"}')),
                 httpx.Response(401, json={"error": {"message": "x"}}), reply(text="otro"),
                 fallback=["openai/m"])
        self.assertEqual(self.rec.requests[2].url.host, "api.openai.com")
        self.assertNotIn("FIRMA-OPACA", self.rec.requests[2].content.decode())


class FirstTaskTest(GeminiCase):
    def test_one_task_from_request_to_summary(self):
        """La tarea de prueba sin archivos, con orquestador y programador y sin revisor."""
        orch = Orchestrator(self.chat, TaskBoard(self.store, self.bus),
                            Approvals(self.store, self.bus))
        summaries: list = []
        self.bus.subscribe(E.AGENT_MESSAGE, lambda e: summaries.append(e)
                           if e.payload.get("kind") == "summary" else None)
        plan = ('{"tasks": [{"title": "Cinco consejos", "assignee": "programador", '
                '"description": "Escribe 5 consejos", "acceptance": "5 puntos"}]}')
        self.rec = Recorder(reply(call("create_tasks", plan)),
                            reply(call("submit_result", '{"summary": "1. Descansa"}')),
                            reply(text="Hecho."))
        try:
            conv = self.store.create_conversation(None, "c")
            target = orch.planning_target(self.chat.agents.get("orquestador"), conv, None, None)
            self.chat.send(conv, "plan de una tarea", target)[1].result(10)

            def wait(kind):
                deadline = time.time() + 10
                while time.time() < deadline:
                    found = [a for a in orch.approvals.pending() if a["kind"] == kind]
                    if found:
                        return found[0]["id"]
                    time.sleep(0.02)
                self.fail(f"no llegó la aprobación «{kind}»")

            orch.approvals.resolve(wait("plan"), True)
            orch.approvals.resolve(wait("review"), True)
            deadline = time.time() + 10
            while time.time() < deadline and not summaries:
                time.sleep(0.02)
            self.assertIn("1 de 1", summaries[0].payload["text"])
            self.assertEqual(len(self.rec.requests), 3)       # tres peticiones en total
        finally:
            orch.shutdown()


if __name__ == "__main__":
    unittest.main()
