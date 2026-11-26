"""T-001: proveedores de reserva (``fallback``) sin saltarse política, presupuesto ni cancelación."""
from __future__ import annotations

import unittest

from helpers import TempHomeTestCase

from vectoria import events as E
from vectoria import paths
from vectoria.agents.definition import AgentRepository
from vectoria.agents.skills import SkillRepository
from vectoria.chat import ChatService
from vectoria.config import Settings
from vectoria.events import EventBus
from vectoria.providers.base import ProviderError
from vectoria.providers.mock import MockProvider, Script
from vectoria.providers.registry import ProviderRegistry
from vectoria.security.secrets import MemorySecretStore
from vectoria.store import Store


class CutOff(MockProvider):
    """Emite parte de la respuesta y falla."""

    def chat(self, req, on_token, cancel, on_reasoning=None):
        self.requests.append(req)
        on_token("a medias")
        raise ProviderError("server", "cortado")


class FallbackTest(TempHomeTestCase):
    def setUp(self):
        super().setUp()
        paths.ensure_dirs()
        self.store = Store()
        self.bus = EventBus()
        self.events: list = []
        self.bus.subscribe("*", self.events.append)
        agents, skills = AgentRepository(), SkillRepository()
        agents.ensure_defaults()
        skills.ensure_defaults()
        self.registry = ProviderRegistry(MemorySecretStore(
            {"openai": "clave-falsa-uno", "deepseek": "clave-falsa-dos"}))
        self.primary = MockProvider(delay=0)
        self.us = MockProvider("openai", region="US", delay=0)
        self.cn = MockProvider("deepseek", region="CN", delay=0)
        self.registry._instances.update(mock=self.primary, openai=self.us, deepseek=self.cn)
        self.chat = ChatService(self.store, self.registry, self.bus, Settings(),
                                agents=agents, skills=skills)
        self.conv = self.store.create_conversation(None, "c")

    def tearDown(self):
        self.chat.shutdown()
        self.store.close()
        super().tearDown()

    def send(self, fallback, sensitivity="normal"):
        a = self.chat.agents.get("asistente")
        a.provider, a.model, a.fallback = "mock", "mock-rapido", list(fallback)
        _, fut = self.chat.send(self.conv, "hola", self.chat.target_for(a), sensitivity)
        fut.result(10)
        return self.store.list_messages(self.conv)[-1]

    def final(self):
        return [e for e in self.events if e.type == E.AGENT_MESSAGE
                and e.payload.get("kind") in ("final", "error")][-1].payload

    def audits(self, action="provider.fallback"):
        return self.store.query("SELECT * FROM audit_log WHERE action=?", (action,))

    def test_uses_reserve_when_primary_fails(self):
        self.primary.scripts.append(Script(error="server"))
        self.us.scripts.append("respuesta de reserva")
        msg = self.send(["openai/modelo-b"])
        self.assertIn("respuesta de reserva", msg["content"])
        self.assertIn('"provider": "openai"', msg["meta_json"])
        self.assertEqual(self.us.requests[0].model, "modelo-b")
        self.assertEqual(self.final()["provider"], "openai")
        self.assertEqual(len(self.audits()), 1)
        usage = self.store.query("SELECT provider, model FROM usage")
        self.assertEqual([tuple(r) for r in usage], [("openai", "modelo-b")])
        notices = [e for e in self.events if e.payload.get("kind") == "notice"]
        self.assertEqual(notices[0].payload["title"], "Proveedor de reserva")

    def test_model_with_slash_and_chain(self):
        self.primary.scripts.append(Script(error="network"))
        self.us.scripts.append(Script(error="rate_limit"))
        self.cn.scripts.append("tercero")
        msg = self.send(["openai/org/modelo", "deepseek/otro"])
        self.assertEqual(self.us.requests[0].model, "org/modelo")
        self.assertIn("tercero", msg["content"])

    def test_private_project_skips_cn_reserve(self):
        self.primary.scripts.append(Script(error="server"))
        self.us.scripts.append("permitido")
        msg = self.send(["deepseek/x", "openai/y"], sensitivity="privado")
        self.assertEqual(len(self.cn.requests), 0)
        self.assertIn("permitido", msg["content"])
        self.assertEqual(len(self.audits("policy.block")), 1)

    def test_only_cn_reserve_in_private_keeps_original_error(self):
        self.primary.scripts.append(Script(error="server"))
        self.send(["deepseek/x"], sensitivity="privado")
        self.assertEqual(len(self.cn.requests), 0)
        self.assertIn("Error del servidor", self.final()["error"])

    def test_skips_unusable_reserves(self):
        cfg = self.registry.get("openai")
        cfg.budget_daily_usd = 0.0                              # presupuesto agotado
        self.primary.scripts.append(Script(error="server"))
        self.cn.scripts.append("último")
        msg = self.send(["noexiste/m", "openai/m", "deepseek/m"])
        self.assertEqual(len(self.us.requests), 0)
        self.assertIn("último", msg["content"])

    def test_errors_that_never_fall_back(self):
        for kind in ("bad_request", "refusal", "policy", "budget", "cancelled"):
            self.primary.scripts.append(Script(error=kind))
            self.send(["openai/m"])
        self.assertEqual(len(self.us.requests), 0)

    def test_no_fallback_after_partial_output(self):
        self.registry._instances["mock"] = CutOff(delay=0)
        msg = self.send(["openai/m"])
        self.assertEqual(len(self.us.requests), 0)
        self.assertEqual(msg["content"], "a medias")

    def reserve_cut(self, kind="server"):
        """El principal falla sin texto; la reserva emite algo y se interrumpe."""
        class ReserveCut(MockProvider):
            def chat(self, req, on_token, cancel, on_reasoning=None):
                on_token("parcial-B")
                raise ProviderError(kind, "cortado")
        self.primary.scripts.append(Script(error="server"))
        self.registry._instances["openai"] = ReserveCut("openai", region="US", delay=0)
        return self.send(["openai/modelo-b"])

    def assert_attributed_to_reserve(self, msg):
        self.assertEqual(msg["content"], "parcial-B")
        self.assertIn('"provider": "openai"', msg["meta_json"])
        self.assertIn('"model": "modelo-b"', msg["meta_json"])
        event = [e for e in self.events if e.type == E.AGENT_MESSAGE
                 and e.payload.get("kind") in ("error", "cancelled")][-1].payload
        self.assertEqual((event["provider"], event["model"]), ("openai", "modelo-b"))
        self.assertEqual(self.audits("chat")[-1]["target"], "openai/modelo-b")

    def test_error_after_fallback_names_the_reserve(self):
        self.assert_attributed_to_reserve(self.reserve_cut("server"))

    def test_cancel_after_fallback_names_the_reserve(self):
        self.assert_attributed_to_reserve(self.reserve_cut("cancelled"))

    def test_error_without_fallback_names_the_primary(self):
        self.registry._instances["mock"] = CutOff(delay=0)
        msg = self.send([])
        self.assertIn('"provider": "mock"', msg["meta_json"])
        self.assertEqual(self.audits("chat")[-1]["target"], "mock/mock-rapido")

    def test_segments_of_different_providers_are_listed(self):
        self.primary.scripts.extend([
            Script(text="de A", tool_calls=[("recall", {"name": "x"})]), Script(error="server")])
        self.us.scripts.append("de B")
        msg = self.send(["openai/modelo-b"])
        self.assertIn('"segments": ["mock/mock-rapido", "openai/modelo-b"]', msg["meta_json"])

    def test_all_fail(self):
        self.primary.scripts.append(Script(error="server"))
        self.us.scripts.append(Script(error="quota"))
        self.send(["openai/m"])
        self.assertIn("Sin saldo", self.final()["error"])

    def test_stays_on_reserve_within_the_run(self):
        self.primary.scripts.append(Script(error="server"))
        self.us.scripts.extend([Script(text="uso memoria", tool_calls=[("recall", {"name": "x"})]),
                                "fin"])
        self.send(["openai/m"])
        self.assertEqual((len(self.primary.requests), len(self.us.requests)), (1, 2))

    def test_demo_never_uses_reserves(self):
        from vectoria.orchestration.approvals import Approvals
        from vectoria.orchestration.orchestrator import Orchestrator
        from vectoria.orchestration.taskboard import TaskBoard
        orch = Orchestrator(self.chat, TaskBoard(self.store, self.bus),
                            Approvals(self.store, self.bus))
        try:
            a = self.chat.agents.get("orquestador")
            a.fallback = ["openai/m"]
            target = orch.planning_target(a, self.conv, None, None, demo=True)
            self.assertEqual(target.fallback, [])
            self.assertEqual(orch.planning_target(a, self.conv, None, None).fallback, ["openai/m"])
        finally:
            orch.shutdown()


if __name__ == "__main__":
    unittest.main()
