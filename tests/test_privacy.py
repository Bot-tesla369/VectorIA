"""T-017: un proyecto privado nunca envía nada a proveedores CN, venga de donde venga.

Los proveedores son espías en memoria (sin red): cada petición que reciben equivale a un
envío real.
"""
from __future__ import annotations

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
from vectoria.orchestration.taskboard import TERMINAL, TaskBoard
from vectoria.providers.base import ProviderError
from vectoria.providers.mock import MockProvider, Script
from vectoria.providers.registry import ProviderRegistry
from vectoria.security.policy import ensure_project_yaml
from vectoria.security.secrets import MemorySecretStore
from vectoria.store import Store

CN = ("deepseek", "modelo-cn")
LOCAL = ("mock", "mock-rapido")


class PrivacyTest(TempHomeTestCase):
    def setUp(self):
        super().setUp()
        paths.ensure_dirs()
        self.store = Store()
        self.bus = EventBus()
        self.settings = Settings()
        self.settings.set("orchestration.require_plan_approval", False)
        agents, skills = AgentRepository(), SkillRepository()
        agents.ensure_defaults()
        skills.ensure_defaults()
        self.registry = ProviderRegistry(MemorySecretStore({"deepseek": "clave-falsa-de-test"}))
        self.local = MockProvider(delay=0, responder=self._respond)
        self.cn = MockProvider("deepseek", region="CN", delay=0, responder=self._respond)
        self.registry._instances.update(mock=self.local, deepseek=self.cn)
        self.chat = ChatService(self.store, self.registry, self.bus, self.settings,
                                agents=agents, skills=skills)
        self.board = TaskBoard(self.store, self.bus)
        self.approvals = Approvals(self.store, self.bus)
        self.orch = Orchestrator(self.chat, self.board, self.approvals)
        self.summaries: list = []
        self.bus.subscribe(E.AGENT_MESSAGE, lambda ev: self.summaries.append(ev)
                           if ev.payload.get("kind") == "summary" else None)
        self.dir = self.home / "proyecto"
        self.dir.mkdir()
        self.assign(orquestador=LOCAL, programador=LOCAL, revisor=LOCAL)

    def tearDown(self):
        self.orch.shutdown()
        self.chat.shutdown()
        self.store.close()
        super().tearDown()

    # ------------------------------------------------------------------ util
    def _respond(self, req):
        tools = {t.name for t in req.tools}
        if "submit_result" in tools:
            return Script(text="hecho", tool_calls=[("submit_result", {"summary": "entrega"})])
        if "approve" in tools:
            return Script(text="ok", tool_calls=[("approve", {"notes": "ok"})])
        return "resumen del modelo"

    def assign(self, **by_agent):
        for aid, (provider, model) in by_agent.items():
            a = self.chat.agents.get(aid)
            a.provider, a.model = provider, model
            a.permissions.write, a.permissions.commands = "none", "none"
            a.permissions.allowed_commands = []
            a.tools = [t for t in a.tools if t not in ("write_file", "apply_patch", "run_command",
                                                       "git_commit")]
            self.chat.agents.save(a)

    def project(self, sensitivity="privado") -> int:
        return self.store.add_project("p", str(self.dir), sensitivity)

    def run_plan(self, pid: int, plan_id: str = "plan-t") -> list:
        conv = self.store.create_conversation(pid, "c")
        self.board.create_plan(plan_id, [{"title": "Dato confidencial", "assignee": "programador"}],
                               ["programador"], conv, pid, "pending")
        self.orch.kick()
        deadline = time.time() + 10
        while time.time() < deadline and not self.summaries:
            tasks = self.board.plan(plan_id)
            if self.approvals.pending() and not self.orch.running() \
                    and any(t.status not in TERMINAL for t in tasks):
                break
            time.sleep(0.02)
        self.assertTrue(self.orch.wait_idle(5))
        return self.board.plan(plan_id)

    def blocks(self) -> int:
        return len(self.store.query("SELECT * FROM audit_log WHERE action='policy.block'"))

    # --------------------------------------------------------------- bloqueos
    def test_private_worker_on_cn_sends_nothing(self):
        self.assign(programador=CN)
        task = self.run_plan(self.project())[0]
        self.assertEqual(len(self.cn.requests), 0)
        self.assertEqual(task.status, "failed")
        self.assertIn("privado", task.result)
        self.assertEqual(self.blocks(), 1)

    def test_private_reviewer_on_cn_sends_nothing(self):
        self.assign(revisor=CN)
        task = self.run_plan(self.project())[0]
        self.assertEqual(len(self.cn.requests), 0)
        self.assertEqual(task.status, "failed")
        self.assertIn("revisión", task.result)
        self.assertEqual(self.blocks(), 1)

    def test_private_summary_on_cn_sends_nothing(self):
        self.assign(orquestador=CN)
        task = self.run_plan(self.project())[0]
        self.assertEqual(task.status, "approved")
        self.assertEqual(len(self.cn.requests), 0)
        self.assertEqual(len(self.summaries), 1)             # queda el resumen sin modelo
        self.assertIn("1 de 1", self.summaries[0].payload["text"])
        self.assertEqual(self.blocks(), 1)

    def test_private_by_project_yaml_only(self):
        """``sensitivity: privado`` en project.yaml basta aunque la base diga «normal»."""
        ensure_project_yaml(str(self.dir)).write_text("sensitivity: privado\n")
        self.assign(programador=CN)
        self.run_plan(self.project("normal"))
        self.assertEqual(len(self.cn.requests), 0)

    def test_unreadable_or_invalid_project_yaml_fails_closed(self):
        f = ensure_project_yaml(str(self.dir))
        pid = self.project("normal")
        target = self.chat.target_for(self.chat.agents.get("programador"), str(self.dir))
        target.provider_id, target.model = CN
        for content in ("sensitivity: [roto\n", "sensitivity: Privada\n", "sensitivity:\n",
                        "- una lista\n"):
            f.write_text(content)
            with self.assertRaises(ProviderError, msg=content) as ctx:
                self.chat.preflight(target)
            self.assertEqual(ctx.exception.kind, "policy")
        self.assertIsNotNone(pid)

    def test_missing_project_row_fails_closed(self):
        """Una tarea cuyo proyecto ya no se encuentra se trata como privada."""
        self.assign(programador=CN)
        pid = self.project("normal")
        conv = self.store.create_conversation(None, "c")
        self.board.create_plan("plan-h", [{"title": "t", "assignee": "programador"}],
                               ["programador"], conv, pid, "pending")
        self.orch.store.get_project = lambda _pid: None   # metadatos perdidos
        self.orch.kick()
        self.assertTrue(self.orch.wait_idle(10))
        self.assertEqual(len(self.cn.requests), 0)

    def test_sensitivity_changed_during_plan(self):
        """Pasa a privado entre el trabajo y la revisión: la revisión CN ya no sale."""
        self.assign(programador=CN, revisor=CN)
        pid = self.project("normal")

        def respond(req):
            self.store.execute("UPDATE projects SET sensitivity='privado' WHERE id=?", (pid,))
            return self._respond(req)
        self.cn.responder = respond
        task = self.run_plan(pid)[0]
        self.assertEqual(len(self.cn.requests), 1)           # solo la anterior al cambio
        self.assertEqual(task.status, "failed")

    def test_sensitivity_changed_between_tool_calls(self):
        """El cambio también corta la siguiente llamada del mismo agente."""
        self.assign(programador=CN)
        pid = self.project("normal")

        def respond(_req):
            self.store.execute("UPDATE projects SET sensitivity='privado' WHERE id=?", (pid,))
            return Script(text="sigo", tool_calls=[("recall", {"name": "x"})])
        self.cn.responder = respond
        task = self.run_plan(pid)[0]
        self.assertEqual(len(self.cn.requests), 1)
        self.assertEqual(task.status, "failed")

    def test_chat_keeps_blocking(self):
        self.project("privado")
        a = self.chat.agents.get("programador")
        a.provider, a.model = CN
        conv = self.store.create_conversation(None, "c")
        # por la sensibilidad declarada (como la pasa la UI)...
        with self.assertRaises(ProviderError):
            self.chat.send(conv, "hola", self.chat.target_for(a), "privado")
        # ...y por la del propio proyecto aunque no se declare.
        with self.assertRaises(ProviderError):
            self.chat.send(conv, "hola", self.chat.target_for(a, str(self.dir)))
        self.assertEqual(len(self.cn.requests), 0)
        self.assertEqual(self.store.list_messages(conv), [])

    def test_declared_private_chat_stays_private_in_the_loop(self):
        a = self.chat.agents.get("programador")
        a.provider, a.model = LOCAL
        target = self.chat.target_for(a)
        conv = self.store.create_conversation(None, "c")
        _, fut = self.chat.send(conv, "hola", target, "privado")
        fut.result(10)
        self.assertEqual(len(self.local.requests), 1)

    # -------------------------------------------------------------- permitido
    def test_private_allows_local_and_us(self):
        us = MockProvider("openai", region="US", delay=0, responder=self._respond)
        self.registry._instances["openai"] = us
        self.registry.secrets.set("openai", "otra-clave-falsa-de-test")
        self.assign(revisor=("openai", "modelo-us"))
        task = self.run_plan(self.project())[0]
        self.assertEqual(task.status, "approved")
        self.assertEqual((len(self.local.requests), len(us.requests)), (2, 1))
        self.assertEqual(self.blocks(), 0)

    def test_normal_project_keeps_using_cn(self):
        self.assign(orquestador=CN, programador=CN, revisor=CN)
        task = self.run_plan(self.project("normal"))[0]
        self.assertEqual(task.status, "approved")
        self.assertEqual(len(self.cn.requests), 3)           # trabajo, revisión y resumen
        self.assertEqual(self.blocks(), 0)


if __name__ == "__main__":
    unittest.main()
