"""T-027: un coste con llamadas sin tarifa se presenta como parcial, nunca como total.

Solo cambia lo que se muestra: límites y bloqueos de presupuesto siguen igual (P-024).
"""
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
from vectoria.providers.mock import MockProvider, Script
from vectoria.providers.pricing import format_cost, format_total
from vectoria.providers.registry import ProviderRegistry
from vectoria.security.secrets import MemorySecretStore
from vectoria.store import Store


class FormatTest(unittest.TestCase):
    def test_labels(self):
        self.assertEqual(format_cost(None), "sin precio")
        self.assertEqual(format_cost(None, 3), "sin precio")
        self.assertEqual(format_cost(0.42), "$0.42")
        self.assertEqual(format_cost(0.42, 1), "≥ $0.42 (parcial)")
        self.assertEqual(format_total(1.5, 0), "$1.50")
        self.assertEqual(format_total(1.5, 2), "≥ $1.50")


class CoverageTest(TempHomeTestCase):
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
        self.registry = ProviderRegistry(MemorySecretStore({"openai": "clave-falsa-de-test"}))
        cfg = self.registry.get("openai")
        cfg.pricing = {"con-precio": {"input": 1000.0, "output": 1000.0}}
        cfg.budget_daily_usd = 1000.0
        self.us = MockProvider("openai", region="US", delay=0)
        self.registry._instances["openai"] = self.us
        self.chat = ChatService(self.store, self.registry, self.bus, Settings(),
                                agents=agents, skills=skills)
        self.conv = self.store.create_conversation(None, "c")

    def tearDown(self):
        self.chat.shutdown()
        self.store.close()
        super().tearDown()

    def send(self, provider="openai", model="con-precio", fallback=()):
        a = self.chat.agents.get("asistente")
        a.provider, a.model, a.fallback = provider, model, list(fallback)
        a.tools = ["recall"]
        _, fut = self.chat.send(self.conv, "hola", self.chat.target_for(a))
        fut.result(10)
        return [e for e in self.events if e.type == E.AGENT_MESSAGE
                and e.payload.get("kind") == "final"][-1].payload

    def test_priced_run_is_complete(self):
        p = self.send()
        self.assertEqual(p["unpriced"], 0)
        self.assertGreater(p["cost_usd"], 0)
        self.assertEqual(self.store.unpriced_today(), 0)

    def test_mixed_run_is_partial(self):
        """Primera llamada con tarifa; tras la herramienta, una reserva sin tarifa."""
        self.us.scripts.extend([
            Script(text="uso", tool_calls=[("recall", {"name": "x"})]), Script(error="server")])
        other = MockProvider("deepseek", region="CN", delay=0, scripts=["fin"])
        self.registry._instances["deepseek"] = other
        self.registry.secrets.set("deepseek", "otra-clave-falsa-de-test")
        self.send(fallback=["deepseek/sin-precio"])
        p = [e for e in self.events if e.payload.get("kind") == "final"][-1].payload
        self.assertEqual(p["unpriced"], 1)
        self.assertGreater(p["cost_usd"], 0)
        self.assertEqual(self.store.unpriced_today(), 1)
        self.assertEqual(self.store.unpriced_today(provider="openai"), 0)
        self.assertEqual(self.store.unpriced_today(provider="deepseek"), 1)

    def test_all_unpriced_has_no_amount(self):
        p = self.send(model="otro")
        self.assertIsNone(p["cost_usd"])
        self.assertEqual(p["unpriced"], 1)

    def test_simulated_provider_is_not_a_gap(self):
        p = self.send(provider="mock", model="mock-rapido")
        self.assertEqual(p["unpriced"], 0)
        self.assertEqual(self.store.unpriced_today(), 0)

    def test_budget_warning_says_at_least_and_threshold_is_unchanged(self):
        self.registry.get("openai").budget_daily_usd = 0.001
        self.chat.approve_budget_override("openai")
        self.store.record_usage("openai", "otro", 1, 1, None)
        self.send()
        warn = [e for e in self.events if e.type == E.BUDGET_WARNING][-1].payload
        self.assertIn("al menos", warn["text"])
        self.assertIn("1 llamada", warn["text"])

    def test_task_coverage(self):
        self.store.execute("INSERT INTO tasks(title, status, created_at, updated_at) "
                           "VALUES ('t','pending',0,0)")
        tid = self.store.query("SELECT id FROM tasks")[0]["id"]
        self.store.record_usage("openai", "con-precio", 1, 1, 0.5, task_id=tid)
        self.store.record_usage("openai", "otro", 1, 1, None, task_id=tid)
        self.assertEqual((self.store.task_cost(tid), self.store.task_unpriced(tid)), (0.5, 1))


if __name__ == "__main__":
    unittest.main()
