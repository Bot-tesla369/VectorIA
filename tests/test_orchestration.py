"""Tests de la Fase 3: tablero, aprobaciones y flujo completo del orquestador con «mock»."""
from __future__ import annotations

import threading
import time
import unittest

from helpers import TempHomeTestCase

from vectoria import events as E
from vectoria import paths
from vectoria.agents.definition import AgentRepository
from vectoria.agents.skills import SkillRepository
from vectoria.chat import ChatService
from vectoria.config import Settings
from vectoria.events import EventBus
from vectoria.orchestration.approvals import Approvals
from vectoria.orchestration.orchestrator import Orchestrator
from vectoria.orchestration.taskboard import TaskBoard, TaskError, check_cycles
from vectoria.providers.mock import MockProvider, Script
from vectoria.providers.registry import ProviderRegistry
from vectoria.security.secrets import MemorySecretStore
from vectoria.store import Store

AGENTS = ["programador", "investigador"]


def spec(title, assignee="programador", deps=()):
    return {"title": title, "assignee": assignee, "depends_on": list(deps),
            "description": "d", "acceptance": "a"}


class TaskBoardTest(TempHomeTestCase):
    def setUp(self):
        super().setUp()
        paths.ensure_dirs()
        self.store = Store()
        self.board = TaskBoard(self.store, EventBus())

    def tearDown(self):
        self.store.close()
        super().tearDown()

    def test_migration_and_dependencies(self):
        self.assertEqual(self.store.schema_version(), 2)
        tasks = self.board.create_plan("p1", [spec("A"), spec("B", "investigador"),
                                              spec("C", deps=[1, 2])], AGENTS, status="pending")
        a, b, c = tasks
        self.assertEqual(c.depends_on, [a.id, b.id])
        self.assertEqual([t.id for t in self.board.ready()], [a.id, b.id])
        self.board.update(a.id, status="approved")
        self.assertEqual([t.id for t in self.board.ready()], [b.id])
        self.board.update(b.id, status="done")
        self.assertEqual([t.id for t in self.board.ready()], [c.id])
        self.assertIn("Listo para integrar", self.board.summary("p1"))

    def test_validation(self):
        cases = [[], [spec("")], [spec("A", "nadie")], [spec("A", deps=[1])],
                 [spec("A", deps=[2]), spec("B", deps=[1])], [spec("A", deps=[9])],
                 [spec("A", deps=["x"])], [spec(f"T{i}") for i in range(20)]]
        for c in cases:
            with self.assertRaises(TaskError, msg=str(c)[:60]):
                self.board.create_plan("p", c, AGENTS)
        self.assertEqual(self.board.recent(), [])
        with self.assertRaises(TaskError):
            check_cycles({1: [3], 2: [1], 3: [2]})
        with self.assertRaises(TaskError):
            self.board.update(1, title="x")


class ApprovalsTest(TempHomeTestCase):
    def test_request_resolve_once(self):
        paths.ensure_dirs()
        store, bus = Store(), EventBus()
        ap = Approvals(store, bus)
        got = []
        ap.on("plan", lambda d, ok: got.append((d["plan_id"], ok)))
        aid = ap.request("plan", "Plan", {"plan_id": "p"})
        self.assertEqual(len(ap.pending()), 1)
        self.assertTrue(ap.resolve(aid, True))
        self.assertFalse(ap.resolve(aid, False))  # ya resuelta
        self.assertEqual(got, [("p", True)])
        self.assertEqual(ap.pending(), [])
        store.close()


class OrchestratorFlowTest(TempHomeTestCase):
    def setUp(self):
        super().setUp()
        paths.ensure_dirs()
        self.store = Store()
        self.bus = EventBus()
        self.bus.persist_to(self.store)
        self.settings = Settings()
        agents, skills = AgentRepository(), SkillRepository()
        agents.ensure_defaults()
        skills.ensure_defaults()
        self.registry = ProviderRegistry(MemorySecretStore())
        self.mock = MockProvider(delay=0.01)
        self.registry._instances["mock"] = self.mock
        self.chat = ChatService(self.store, self.registry, self.bus, self.settings,
                                agents=agents, skills=skills)
        self.board = TaskBoard(self.store, self.bus)
        self.approvals = Approvals(self.store, self.bus)
        self.orch = Orchestrator(self.chat, self.board, self.approvals)
        self.events: list = []
        self.bus.subscribe("*", self.events.append)
        self.conv = self.store.create_conversation(None, "c")

    def tearDown(self):
        self.orch.shutdown()
        self.chat.shutdown()
        self.store.close()
        super().tearDown()

    def plan(self, text="Crea una app de notas", demo=True):
        agent = self.chat.agents.get("orquestador")
        target = self.orch.planning_target(agent, self.conv, None, None, demo=demo)
        _, fut = self.chat.send(self.conv, text, target)
        fut.result(10)
        return target

    def test_demo_full_flow(self):
        """Criterio: petición → plan → 2 tareas en paralelo → cambios → aprobación → listas."""
        # Medir paralelismo: cuántas peticiones de trabajo están activas a la vez.
        active, peak, lock = [0], [0], threading.Lock()
        orig = self.mock.chat

        def tracking(req, on_token, cancel, on_reasoning=None):
            is_work = any(t.name == "submit_result" for t in req.tools)
            if is_work:
                with lock:
                    active[0] += 1
                    peak[0] = max(peak[0], active[0])
            try:
                time.sleep(0.15 if is_work else 0)
                return orig(req, on_token, cancel, on_reasoning)
            finally:
                if is_work:
                    with lock:
                        active[0] -= 1
        self.mock.chat = tracking

        self.plan()
        pending = self.approvals.pending()
        self.assertEqual([p["kind"] for p in pending], ["plan"])
        tasks = self.board.recent()
        self.assertEqual(len(tasks), 3)
        self.assertTrue(all(t.status == "proposed" for t in tasks))
        self.assertEqual(self.orch.running(), [])  # sin aprobar, no arranca nada

        self.approvals.resolve(pending[0]["id"], True)
        deadline = time.time() + 20
        while time.time() < deadline and any(t.status not in ("approved", "failed", "cancelled")
                                             for t in self.board.recent()):
            time.sleep(0.05)
        self.assertTrue(self.orch.wait_idle(10))
        tasks = {t.title: t for t in self.board.recent()}
        self.assertEqual({t.status for t in tasks.values()}, {"approved"},
                         {k: (v.status, v.result) for k, v in tasks.items()})
        self.assertEqual(peak[0], 2)  # las dos primeras tareas en paralelo
        prop = tasks["Preparar propuesta técnica"]
        self.assertEqual(prop.review_cycles, 1)
        self.assertIn("corregido", prop.result)
        final = tasks["Unir y documentar"]
        started = [e.ts for e in self.events if e.type == E.TASK_UPDATED and
                   e.task_id == final.id and e.payload["status"] == "in_progress"][0]
        approved = [e.ts for e in self.events if e.type == E.TASK_UPDATED and
                    e.task_id == prop.id and e.payload["status"] == "approved"][0]
        self.assertGreater(started, approved)  # respeta dependencias
        # Resumen final en el chat
        deadline = time.time() + 5
        while time.time() < deadline and not any(
                e.type == E.AGENT_MESSAGE and e.payload.get("kind") == "summary" for e in self.events):
            time.sleep(0.05)
        summary = [e for e in self.events if e.payload.get("kind") == "summary"]
        self.assertEqual(len(summary), 1)
        self.assertIn("3 de 3", summary[0].payload["text"])
        # Integrar (beta) pasa a «Hecho»
        self.orch.mark_integrated(prop.id)
        self.assertEqual(self.board.get(prop.id).status, "done")
        self.assertGreater(len(self.store.query("SELECT * FROM tool_calls WHERE task_id IS NOT NULL")), 4)

    def test_plan_denied_and_invalid_plan(self):
        self.mock.scripts.append(Script(text="", tool_calls=[("create_tasks", {"tasks": [
            {"title": "X", "assignee": "nadie"}]})]))
        self.mock.scripts.append("Lo siento, me equivoqué.")
        self.plan(demo=True)
        self.assertEqual(self.board.recent(), [])  # plan inválido rechazado
        self.plan()  # plan de demo válido
        ap = self.approvals.pending()[0]
        self.approvals.resolve(ap["id"], False)
        self.assertTrue(all(t.status == "cancelled" for t in self.board.recent()))

    def test_escalation_and_failure_cascade(self):
        self.settings.set("orchestration.require_plan_approval", False)
        self.settings.set("limits.max_review_cycles", 1)
        rejecter = Script(text="No", tool_calls=[("request_changes", {"notes": "mal"})])
        self.mock.responder = lambda req: (
            rejecter if any(t.name == "approve" for t in req.tools) else MockProvider._default(req))
        self.plan()
        deadline = time.time() + 15
        while time.time() < deadline and len(self.approvals.pending()) < 2:
            time.sleep(0.05)
        self.assertTrue(self.orch.wait_idle(10))
        esc = [p for p in self.approvals.pending() if p["kind"] == "review_escalation"]
        self.assertEqual(len(esc), 2)
        # el usuario rechaza una: falla y la dependiente se cancela en cascada
        self.approvals.resolve(esc[0]["id"], False)
        self.approvals.resolve(esc[1]["id"], True)
        self.assertTrue(self.orch.wait_idle(10))
        statuses = sorted(t.status for t in self.board.recent())
        self.assertEqual(statuses, ["approved", "cancelled", "failed"])

    def test_stop_all_cancels_running(self):
        self.settings.set("orchestration.require_plan_approval", False)
        self.mock.delay = 0.05
        self.mock.responder = lambda req: (
            Script(text=" ".join(["lento"] * 200)) if any(t.name == "submit_result" for t in req.tools)
            else MockProvider._default(req))
        self.plan()
        deadline = time.time() + 5
        while time.time() < deadline and not self.orch.running():
            time.sleep(0.02)
        self.bus.emit(E.STOP_ALL)
        self.assertTrue(self.orch.wait_idle(10))
        self.assertIn("cancelled", {t.status for t in self.board.recent()})

    def test_no_reviewer_escalates_to_user(self):
        self.settings.set("orchestration.require_plan_approval", False)
        self.chat.agents.delete("revisor")
        self.plan()
        deadline = time.time() + 10
        while time.time() < deadline and not self.approvals.pending():
            time.sleep(0.05)
        self.assertEqual(self.approvals.pending()[0]["kind"], "review")


if __name__ == "__main__":
    unittest.main()
