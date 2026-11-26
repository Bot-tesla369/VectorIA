"""T-030: una tarea usa los agentes, la memoria y las skills de **su** proyecto.

Aunque la interfaz esté en otro proyecto, nada de ese otro proyecto viaja al proveedor.
"""
from __future__ import annotations

import time
import unittest

from helpers import TempHomeTestCase

from vectoria import events as E
from vectoria import paths
from vectoria.agents.definition import AgentRepository
from vectoria.agents.memory import AgentMemory
from vectoria.agents.skills import SkillRepository
from vectoria.chat import ChatService
from vectoria.config import Settings
from vectoria.events import EventBus
from vectoria.orchestration.approvals import Approvals
from vectoria.orchestration.orchestrator import Orchestrator
from vectoria.orchestration.taskboard import TERMINAL, TaskBoard
from vectoria.providers.mock import MockProvider, Script
from vectoria.providers.registry import ProviderRegistry
from vectoria.security.secrets import MemorySecretStore
from vectoria.store import Store

ROLES = {"programador": "worker", "revisor": "reviewer", "orquestador": "orchestrator"}


class ProjectScopeTest(TempHomeTestCase):
    def setUp(self):
        super().setUp()
        paths.ensure_dirs()
        self.store = Store()
        self.bus = EventBus()
        self.settings = Settings()
        self.settings.set("orchestration.require_plan_approval", False)
        self.agents, self.skills = AgentRepository(), SkillRepository()
        self.agents.ensure_defaults()
        for aid in ROLES:
            self.configure(self.agents.get(aid), "GLOBAL")
        self.registry = ProviderRegistry(MemorySecretStore())
        self.mock = MockProvider(delay=0, responder=self.respond)
        self.registry._instances["mock"] = self.mock
        self.chat = ChatService(self.store, self.registry, self.bus, self.settings,
                                agents=self.agents, skills=self.skills)
        self.board = TaskBoard(self.store, self.bus)
        self.orch = Orchestrator(self.chat, self.board, Approvals(self.store, self.bus))
        self.done: list = []
        self.bus.subscribe(E.AGENT_MESSAGE, lambda e: self.done.append(e)
                           if e.payload.get("kind") == "summary" else None)
        self.a, self.pa = self.project("A", "normal")
        self.b, self.pb = self.project("B", "privado")
        # La interfaz está en B.
        self.agents.set_project(str(self.b))
        self.skills.set_project(str(self.b))

    def tearDown(self):
        self.orch.shutdown()
        self.chat.shutdown()
        self.store.close()
        super().tearDown()

    def configure(self, agent, mark: str, repo: AgentRepository | None = None):
        agent.provider, agent.model = "mock", "mock-rapido"
        agent.permissions.write = agent.permissions.commands = "none"
        agent.permissions.allowed_commands = []
        extra = {"worker": ["submit_result"], "reviewer": ["approve", "request_changes"],
                 "orchestrator": []}[agent.role]
        agent.tools = ["remember", "recall", "use_skill", *extra]
        agent.skills = ["guia"]
        agent.instructions = f"INSTRUCCIONES-{mark}-{agent.id}\n"
        (repo or self.agents).save(agent)

    def project(self, mark: str, sensitivity: str):
        """Proyecto con agentes, memoria y una skill propios, marcados con su letra."""
        root = self.home / mark
        meta = paths.project_meta_dir(root)
        for aid in ROLES:
            base = self.agents.get(aid)
            d = meta / "agents" / aid
            d.mkdir(parents=True)
            base.instructions = f"INSTRUCCIONES-{mark}-{aid}\n"
            base.name = f"{aid}-{mark}"
            (d / "AGENT.md").write_text(base.to_markdown(), encoding="utf-8")
            AgentMemory(d / "memory", 50).remember(f"RECUERDO-{mark}-{aid}", "dato")
        skill = meta / "skills" / "guia"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text(
            f"---\nname: guia\ndescription: DESCRIPCION-{mark}\n---\nCUERPO-{mark}\n")
        return root, self.store.add_project(mark, str(root), sensitivity)

    def respond(self, req):
        tools = {t.name for t in req.tools}
        used_skill = any(m.role == "tool" for m in req.messages)
        if "submit_result" in tools:
            if not used_skill:
                return Script(tool_calls=[("use_skill", {"name": "guia"})])
            return Script(tool_calls=[("submit_result", {"summary": "entrega"})])
        if "approve" in tools:
            return Script(tool_calls=[("approve", {"notes": "ok"})])
        return "resumen"

    def sent(self) -> str:
        return "\n".join(r.system + "\n".join(m.content for m in r.messages)
                         for r in self.mock.requests)

    def test_task_of_a_never_sends_anything_of_b(self):
        conv = self.store.create_conversation(self.pa, "c")
        self.board.create_plan("p", [{"title": "t", "assignee": "programador"}],
                               ["programador"], conv, self.pa, "pending")
        self.orch.kick()
        deadline = time.time() + 10
        while time.time() < deadline and not self.done:
            time.sleep(0.02)
        self.assertEqual([t.status for t in self.board.plan("p")], ["approved"])
        sent = self.sent()
        for aid in ROLES:                                   # trabajo, revisión y resumen
            self.assertIn(f"INSTRUCCIONES-A-{aid}", sent)
        for expected in ("RECUERDO-A-programador", "RECUERDO-A-revisor", "DESCRIPCION-A",
                         "CUERPO-A"):
            self.assertIn(expected, sent)
        for leaked in ("INSTRUCCIONES-B", "RECUERDO-B", "DESCRIPCION-B", "CUERPO-B", "-B —"):
            self.assertNotIn(leaked, sent)
        self.assertTrue(all(t.status in TERMINAL for t in self.board.plan("p")))

    def test_planning_roster_and_messages_belong_to_the_plan_project(self):
        agent = self.agents.for_project(str(self.a)).get("orquestador")
        conv = self.store.create_conversation(self.pa, "c")
        target = self.orch.planning_target(agent, conv, self.pa, str(self.a))
        self.assertIn("programador-A", "\n".join(target.extra_context))
        self.assertNotIn("programador-B", "\n".join(target.extra_context))
        self.assertIn("RECUERDO-A-orquestador", target.executor.memory.index_text())
        self.assertEqual(target.executor.skills.get("guia").description, "DESCRIPCION-A")

    def test_task_without_project_uses_global_agents(self):
        conv = self.store.create_conversation(None, "c")
        self.board.create_plan("g", [{"title": "t", "assignee": "programador"}],
                               ["programador"], conv, None, "pending")
        self.orch.kick()
        deadline = time.time() + 10
        while time.time() < deadline and not self.done:
            time.sleep(0.02)
        sent = self.sent()
        self.assertIn("INSTRUCCIONES-GLOBAL-programador", sent)
        self.assertNotIn("INSTRUCCIONES-B", sent)
        self.assertNotIn("RECUERDO-B", sent)

    def test_chat_in_current_project_is_unchanged(self):
        agent = self.agents.get("programador")
        target = self.chat.target_for(agent, str(self.b))
        self.assertIn("RECUERDO-B-programador", target.executor.memory.index_text())
        self.assertEqual(target.executor.skills.get("guia").description, "DESCRIPCION-B")


if __name__ == "__main__":
    unittest.main()
