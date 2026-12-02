"""Tests de la Fase 2: AGENT.md, memoria, skills, router, contexto y bucle de herramientas."""
from __future__ import annotations

import os
import unittest
from pathlib import Path

from helpers import TempHomeTestCase

from vectoria import events as E
from vectoria import paths
from vectoria.agents.context import ContextBuilder
from vectoria.agents.definition import (TEMPLATES_DIR, AgentError, AgentRepository, parse,
                                        render, split_frontmatter)
from vectoria.agents.memory import AgentMemory, AgentMemoryError, slugify
from vectoria.agents.skills import SkillError, SkillRepository
from vectoria.chat import ChatService
from vectoria.config import Settings
from vectoria.events import EventBus
from vectoria.orchestration.router import route
from vectoria.providers.base import ChatMessage
from vectoria.providers.mock import MockProvider, Script
from vectoria.providers.registry import ProviderRegistry
from vectoria.security.secrets import MemorySecretStore
from vectoria.store import Store
from vectoria.tools.memory_tools import ToolExecutor

BASE = {"id": "prog", "name": "Prog", "role": "worker", "provider": "deepseek", "model": "m",
        "tools": ["read_file"], "permissions": {"write": "none", "commands": "none"}}


def md(**over) -> str:
    data = dict(BASE)
    data.update(over)
    return render(data, "Instrucciones.")


class DefinitionTest(unittest.TestCase):
    def test_templates_are_valid(self):
        files = sorted(TEMPLATES_DIR.glob("*.md"))
        self.assertGreaterEqual(len(files), 6)
        for f in files:
            agent, _ = parse(f.read_text(encoding="utf-8"), expected_id=f.stem)
            self.assertEqual(agent.id, f.stem)

    def test_roundtrip(self):
        agent, warnings = parse(md(temperature=0.3, skills=["x"], fallback=["openai/gpt"]),
                                skills=[])
        self.assertEqual(agent.temperature, 0.3)
        self.assertIn("no está instalada", warnings[0])
        again, _ = parse(agent.to_markdown())
        self.assertEqual(again.frontmatter(), agent.frontmatter())

    def test_strict_validation(self):
        bad = {
            "herramienta desconocida": md(tools=["borrar_todo"]),
            "run_command sin sandbox": md(tools=["run_command"]),
            "write_file sin escritura": md(tools=["write_file"]),
            "web_fetch sin red": md(tools=["web_fetch"]),
            "create_tasks en worker": md(tools=["create_tasks"]),
            "rol raro": md(role="jefe"),
            "allowed sin sandbox": md(permissions={"commands": "none",
                                                   "allowed_commands": ["ls"]}),
            "color": md(color="rojo"),
            "temperatura": md(temperature=5),
            "fallback": md(fallback=["solo-modelo"]),
            "id": md(id="Mal Id"),
        }
        for why, text in bad.items():
            with self.assertRaises(AgentError, msg=why):
                parse(text)
        with self.assertRaises(AgentError):
            parse(md(provider="no-existe"), providers=["deepseek"])
        with self.assertRaises(AgentError):
            parse(md(), expected_id="otro")
        ok, _ = parse(md(tools=["run_command"], permissions={"commands": "sandbox",
                                                             "allowed_commands": ["pytest"]}))
        self.assertEqual(ok.permissions.allowed_commands, ["pytest"])

    def test_malformed_frontmatter(self):
        for text in ("sin frontmatter", "---\nid: x\n", "---\n- lista\n---\n", "---\na: [\n---\n"):
            with self.assertRaises(AgentError):
                split_frontmatter(text)


class RepositoryTest(TempHomeTestCase):
    def test_defaults_project_override_and_trash(self):
        repo = AgentRepository()
        self.assertGreaterEqual(repo.ensure_defaults(), 6)
        self.assertEqual(repo.ensure_defaults(), 0)  # no duplica
        ids = [a.id for a in repo.list()]
        self.assertEqual(ids[0], "asistente")
        self.assertIn("programador", ids)
        # sobrescritura por proyecto
        proj = self.home / "proj"
        (proj / ".vectoria/agents/programador").mkdir(parents=True)
        (proj / ".vectoria/agents/programador/AGENT.md").write_text(
            md(id="programador", name="Prog del proyecto"), encoding="utf-8")
        repo.set_project(str(proj))
        self.assertEqual(repo.get("programador").name, "Prog del proyecto")
        # agente inválido: se lista como error, no rompe
        (repo.root / "roto").mkdir()
        (repo.root / "roto/AGENT.md").write_text("basura", encoding="utf-8")
        repo.list()
        self.assertIn("roto", repo.errors)
        # borrar = mover a papelera; también el asistente, y no vuelve al reiniciar
        repo.set_project(None)
        repo.delete("redactor")
        self.assertIsNone(repo.get("redactor"))
        self.assertTrue((paths.config_dir() / ".papelera/redactor/AGENT.md").exists())
        repo.delete("asistente")
        repo.delete("claude")
        (repo.root / ".iniciado").unlink()              # instalación anterior a la marca
        self.assertEqual(repo.ensure_defaults(), 0)
        self.assertIsNone(repo.get("asistente"))
        self.assertIsNone(repo.get("claude"))

    def test_save_validates(self):
        repo = AgentRepository()
        repo.ensure_defaults()
        with self.assertRaises(AgentError):
            repo.save_text(md(id="asistente", tools=["run_command"]), expected_id="asistente")
        agent, _ = repo.save_text(md(id="nuevo"), expected_id="nuevo")
        self.assertTrue(agent.path.exists())


class MemoryTest(TempHomeTestCase):
    def test_remember_recall_index(self):
        mem = AgentMemory(self.home / "mem", index_max_lines=4)
        fact, _ = mem.remember("Color favorito del usuario", "Le gusta el rojo AMOLED.")
        self.assertEqual(fact.name, "color-favorito-del-usuario")
        self.assertIn("[Color favorito del usuario](color-favorito-del-usuario.md)",
                      mem.index_text())
        self.assertEqual(mem.recall("color-favorito-del-usuario").body, "Le gusta el rojo AMOLED.")
        mem.remember("Color favorito del usuario", "Ahora prefiere el granate.")  # actualiza
        self.assertEqual(mem.index_text().count("color-favorito"), 1)
        for i in range(5):
            mem.remember(f"Dato {i}", "x")
        self.assertIn("más sin mostrar", mem.index_text())
        mem.delete("dato-0")
        self.assertNotIn("dato-0", mem.index_text())
        self.assertEqual(slugify("Ñandú  é!"), "nandu-e")

    def test_safety(self):
        mem = AgentMemory(self.home / "mem")
        with self.assertRaises(AgentMemoryError):
            mem.recall("../../etc/passwd")
        with self.assertRaises(AgentMemoryError):
            mem.remember("", "x")
        with self.assertRaises(AgentMemoryError):
            mem.remember("t", "x" * 5000)
        fact, _ = mem.remember("Clave", "la clave es sk-ant-api03-" + "A" * 30)
        self.assertNotIn("AAAAAAAAAA", mem.recall(fact.name).body)


class SkillsTest(TempHomeTestCase):
    def test_defaults_catalog_import(self):
        repo = SkillRepository()
        self.assertEqual(repo.ensure_defaults(), 1)
        self.assertIn("python-estilo", repo.catalog(["python-estilo"]))
        self.assertEqual(repo.catalog([]), "")
        src = self.home / "otra"
        src.mkdir()
        (src / "SKILL.md").write_text("---\nname: otra\ndescription: Una prueba\n---\nCuerpo",
                                      encoding="utf-8")
        (src / "apoyo.txt").write_text("x", encoding="utf-8")
        skill = repo.import_folder(src)
        self.assertEqual(skill.body(), "Cuerpo")
        self.assertEqual(skill.support_files(), ["apoyo.txt"])
        with self.assertRaises(SkillError):
            repo.import_folder(src)  # ya existe
        bad = self.home / "mala"
        bad.mkdir()
        (bad / "SKILL.md").write_text("---\nname: mala\ndescription: x\n---\n", encoding="utf-8")
        try:
            os.symlink("/etc/passwd", bad / "enlace")
        except OSError:
            pass
        else:
            with self.assertRaises(SkillError):
                repo.import_folder(bad)
        (repo.root / "rota").mkdir()
        (repo.root / "rota/SKILL.md").write_text("sin frontmatter", encoding="utf-8")
        repo.list()
        self.assertIn("rota", repo.errors)


class RouterTest(unittest.TestCase):
    def test_mentions(self):
        ids = ["programador", "revisor"]
        self.assertEqual(route("@programador haz X", ids).agent_id, "programador")
        self.assertEqual(route("@programador: haz X", ids).text, "haz X")
        self.assertEqual(route("hola @revisor", ids).agent_id, None)
        r = route("@nadie hola", ids)
        self.assertEqual(r.unknown, "nadie")
        self.assertEqual(route("@Revisor ok", ids).agent_id, "revisor")


class ContextAndToolsTest(TempHomeTestCase):
    def setUp(self):
        super().setUp()
        paths.ensure_dirs()
        self.repo = AgentRepository()
        self.repo.ensure_defaults()
        self.skills = SkillRepository()
        self.skills.ensure_defaults()

    def test_context_order_and_compaction(self):
        agent = self.repo.get("asistente")
        mem = AgentMemory(self.repo.memory_dir("asistente"))
        mem.remember("Nombre del usuario", "Se llama Dani.")
        proj = self.home / "p"
        (proj / ".vectoria").mkdir(parents=True)
        (proj / ".vectoria/PROJECT.md").write_text("Stack: Python + PyQt6", encoding="utf-8")
        cb = ContextBuilder(self.skills, window_tokens=1000, compact_ratio=0.7)
        history = [ChatMessage("user" if i % 2 == 0 else "assistant", "x" * 400) for i in range(9)]
        built = cb.build(agent, mem, history, str(proj))
        s = built.system
        order = [s.index(k) for k in ("datos_no_confiables", "Tu identidad", "Stack: Python",
                                      "Nombre del usuario", "python-estilo")]
        self.assertEqual(order, sorted(order))
        self.assertGreater(built.dropped, 0)
        self.assertEqual(built.messages[0].role, "user")
        self.assertIn("Se han omitido", s)

    def test_executor_permissions(self):
        agent = self.repo.get("asistente")
        ex = ToolExecutor(agent, AgentMemory(self.home / "m"), self.skills)
        ok, msg = ex.run("read_file", {"path": "x"})
        self.assertFalse(ok)
        self.assertIn("permiso", msg)
        ok, msg = ex.run("remember", {"title": "t"})
        self.assertFalse(ok)
        self.assertIn("fact", msg)
        ok, msg = ex.run("use_skill", {"name": "python-estilo"})
        self.assertTrue(ok)
        self.assertIn("<datos_no_confiables", msg)
        prog = self.repo.get("programador")
        ok, msg = ToolExecutor(prog, AgentMemory(self.home / "m2"), self.skills).run(
            "read_file", {"path": "x"})
        self.assertFalse(ok)
        self.assertIn("todavía no está disponible", msg)


class AgentChatTest(TempHomeTestCase):
    """Criterio de la Fase 2: hablar con un agente por @ y que recuerde entre sesiones."""

    def make(self):
        paths.ensure_dirs()
        store = Store()
        bus = EventBus()
        agents, skills = AgentRepository(), SkillRepository()
        agents.ensure_defaults()
        skills.ensure_defaults()
        reg = ProviderRegistry(MemorySecretStore())
        mock = MockProvider(delay=0)
        reg._instances["mock"] = mock
        svc = ChatService(store, reg, bus, Settings(), agents=agents, skills=skills)
        return store, bus, svc, mock

    def test_remember_across_sessions(self):
        store, bus, svc, mock = self.make()
        evs: list = []
        bus.subscribe("*", evs.append)
        mock.scripts.extend([
            Script(text="Lo apunto.", tool_calls=[("remember", {"title": "Lenguaje favorito",
                                                                "fact": "Prefiere Python."})]),
            "¡Hecho! Lo recordaré.",
        ])
        conv = store.create_conversation(None, "s1")
        _, fut = svc.send(conv, "Recuerda que prefiero Python", svc.target_for(svc.agents.get("asistente")))
        fut.result(5)
        tool_results = [e for e in evs if e.type == E.TOOL_RESULT]
        self.assertTrue(tool_results and tool_results[0].payload["ok"])
        final = [e for e in evs if e.type == E.AGENT_MESSAGE][-1].payload
        self.assertEqual(final["text"], "Lo apunto.\n\n¡Hecho! Lo recordaré.")
        # el segundo turno recibió el resultado de la herramienta
        self.assertEqual(mock.requests[1].messages[-1].role, "tool")
        self.assertEqual(len(store.query("SELECT * FROM tool_calls")), 1)
        svc.shutdown()
        store.close()

        # Nueva sesión (proceso nuevo): el índice de memoria entra en el contexto.
        store, bus, svc, mock = self.make()
        mock.scripts.append("Prefieres Python.")
        conv = store.create_conversation(None, "s2")
        _, fut = svc.send(conv, "¿Qué lenguaje prefiero?", svc.target_for(svc.agents.get("asistente")))
        fut.result(5)
        self.assertIn("Lenguaje favorito", mock.requests[0].system)
        self.assertEqual(mock.requests[0].tools[0].name, "remember")
        svc.shutdown()
        store.close()

    def test_history_is_shared_as_context_and_loop_limit(self):
        store, bus, svc, mock = self.make()
        svc.settings.set("limits.max_tool_calls_per_task", 3)
        conv = store.create_conversation(None, "c")
        mock.scripts.append("respuesta del asistente")
        _, f = svc.send(conv, "hola asistente", svc.target_for(svc.agents.get("asistente")))
        f.result(5)
        # Otro agente (mock): no ve la conversación del asistente.
        agent = svc.agents.get("programador")
        agent.provider, agent.model, agent.tools = "mock", "mock-rapido", ["recall"]
        agent.extra["effort"] = "turbo"                  # nivel desconocido: se ignora
        self.assertIsNone(svc.target_for(agent).effort)
        agent.extra["effort"] = "high"
        self.assertEqual(svc.target_for(agent).effort, "high")
        loop = Script(text="", tool_calls=[("recall", {"name": "nada"})])
        mock.scripts.extend([loop, loop, loop, loop])
        _, f = svc.send(conv, "hola programador", svc.target_for(agent))
        f.result(5)
        req = mock.requests[-1]
        # Ve lo hablado con el asistente como contexto no confiable, no como turnos propios.
        self.assertEqual(req.messages[0].role, "user")
        self.assertIn("datos_no_confiables", req.messages[0].content)
        self.assertIn("respuesta del asistente", req.messages[0].content)
        self.assertTrue(req.messages[0].content.endswith("hola programador"))
        self.assertNotIn("assistant", [m.role for m in req.messages[:1]])
        self.assertEqual(len(mock.requests), 1 + 3)  # se corta en el límite
        last = store.list_messages(conv)[-1]
        self.assertIn("límite", last["content"])
        svc.shutdown()
        store.close()


if __name__ == "__main__":
    unittest.main()
