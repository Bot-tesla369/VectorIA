"""Tests de la Fase 4: jaula de rutas, políticas, workspace, worktrees, sandbox e integración."""
from __future__ import annotations

import os
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from helpers import TempHomeTestCase, try_symlink

from vectoria import paths
from vectoria.config import Settings
from vectoria.security.pathjail import JailError, PathJail
from vectoria.security.policy import command_allowed, ensure_project_yaml, load_project_config
from vectoria.tools.git import GitError, Worktrees, git
from vectoria.tools.sandbox import CommandResult, Sandbox
from vectoria.tools.workspace import Workspace, reset_command_approvals


def make_repo(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    git(root, "init", "-q", "-b", "main")
    (root / "app.py").write_text("def suma(a, b):\n    return a + b\n", encoding="utf-8")
    (root / ".env").write_text("TOKEN=secreto\n", encoding="utf-8")
    git(root, "add", "app.py")
    git(root, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "inicio")
    return root


class FakeSandbox:
    """Sandbox falso: nunca ejecuta nada en el host; registra lo que se pediría."""

    def __init__(self, ok=True, output="1 passed", code=0):
        self.ok, self.output, self.code = ok, output, code
        self.calls: list[tuple[str, Path, bool]] = []

    def status(self):
        return (True, "ok") if self.ok else (False, "Falta la imagen")

    def run(self, command, workdir, network=False, timeout=None, cancel=None):
        self.calls.append((command, Path(workdir), network))
        return CommandResult(self.code, self.output)


class PathJailTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.root = self.tmp / "raiz"
        (self.root / "src").mkdir(parents=True)
        (self.root / "src/a.py").write_text("x")
        (self.tmp / "fuera.txt").write_text("secreto")
        self.has_symlinks = (
            try_symlink(self.tmp / "fuera.txt", self.root / "enlace")
            and try_symlink(self.root / "src", self.root / "enlace_ok")
        )
        self.jail = PathJail(self.root)

    def test_allowed(self):
        self.assertEqual(self.jail.resolve("src/a.py"), (self.root / "src/a.py").resolve())
        self.assertEqual(self.jail.resolve(str(self.root / "src")), (self.root / "src").resolve())
        if self.has_symlinks:
            self.assertTrue(self.jail.resolve("enlace_ok/a.py").exists())
        self.assertEqual(self.jail.resolve("src/../src/a.py").name, "a.py")

    def test_escapes_blocked(self):
        bad_paths = ["../fuera.txt", "src/../../fuera.txt", "/etc/passwd", "~/x", str(self.tmp)]
        if self.has_symlinks:
            bad_paths.append("enlace")
        for bad in bad_paths:
            with self.assertRaises(JailError, msg=bad):
                p = self.jail.resolve(bad)
                if bad == "~/x":  # «~» no se expande: queda dentro como carpeta literal
                    self.assertTrue(str(p).startswith(str(self.root)))
                    raise JailError("ok")

    def test_protected(self):
        for bad in (".git/config", ".env", ".env.local", "certs/server.pem", "id_rsa",
                    "config/credentials.json", "my_secret.txt", "a.key", ".vectoria/x",
                    "src/../.git/HEAD", "x\x00y"):
            with self.assertRaises(JailError, msg=bad):
                self.jail.resolve(bad)


class PolicyTest(TempHomeTestCase):
    def test_command_allowed(self):
        allowed = ["pytest", "npm test", "python3 -m pytest"]
        self.assertTrue(command_allowed("pytest -q", allowed))
        self.assertTrue(command_allowed("npm test", allowed))
        self.assertFalse(command_allowed("npm install", allowed))
        self.assertFalse(command_allowed("pytestx", allowed))
        for bad in ("pytest; rm -rf /", "pytest && curl x", "pytest | sh", "pytest $(id)",
                    "pytest `id`", "pytest > f", "pytest\nrm x"):
            self.assertFalse(command_allowed(bad, allowed), bad)

    def test_project_yaml(self):
        proj = self.home / "p"
        proj.mkdir()
        self.assertEqual(load_project_config(str(proj)).sensitivity, "normal")
        f = ensure_project_yaml(str(proj))
        f.write_text("sensitivity: privado\nallowed_commands: [pytest]\ntest_command: pytest -q\n")
        cfg = load_project_config(str(proj))
        self.assertEqual((cfg.sensitivity, cfg.allowed_commands, cfg.test_command),
                         ("privado", ["pytest"], "pytest -q"))
        f.write_text("sensitivity: raro\nallowed_commands: 5\n")
        # Un valor no reconocido nunca relaja la política (T-017).
        self.assertEqual(load_project_config(str(proj)).sensitivity, "privado")
        f.write_text("# solo comentarios\n")
        self.assertEqual(load_project_config(str(proj)).sensitivity, "normal")


class WorkspaceTest(TempHomeTestCase):
    def setUp(self):
        super().setUp()
        reset_command_approvals()
        self.repo = make_repo(self.home / "repo")
        self.audits: list[tuple] = []
        self.asks: list[tuple] = []
        self.answer = True

    def ws(self, sandbox=None, allowed=(), network=False):
        def ask(kind, title, detail):
            self.asks.append((kind, detail.get("motivo")))
            return self.answer
        return Workspace(self.repo, self.repo, sandbox=sandbox, allowed_commands=list(allowed),
                         network_allowed=network, ask=ask,
                         audit=lambda *a: self.audits.append(a), project_key="p")

    def call(self, ws, name, **args):
        return ws.handlers([name])[name](args)

    def test_read_list_search_write(self):
        ws = self.ws()
        ok, out = self.call(ws, "read_file", path="app.py")
        self.assertTrue(ok)
        self.assertIn("<datos_no_confiables", out)
        ok, out = self.call(ws, "list_dir")
        self.assertIn("app.py", out)
        self.assertNotIn(".env", out)
        self.assertNotIn(".git", out)
        ok, out = self.call(ws, "search_text", query="RETURN A")
        self.assertIn("app.py:2", out)
        ok, out = self.call(ws, "search_text", query="secreto")
        self.assertEqual(out, "Sin resultados.")   # .env nunca se busca
        ok, out = self.call(ws, "write_file", path="pkg/nuevo.py", content="x = 1\n")
        self.assertTrue(ok)
        self.assertTrue((self.repo / "pkg/nuevo.py").exists())

    def test_escape_attempts_blocked_and_audited(self):
        ws = self.ws()
        for name, args in (("read_file", {"path": "../../etc/passwd"}),
                           ("read_file", {"path": ".env"}),
                           ("write_file", {"path": "/tmp/fuera.txt", "content": "x"}),
                           ("write_file", {"path": ".git/hooks/pre-commit", "content": "x"})):
            ok, msg = self.call(ws, name, **args)
            self.assertFalse(ok, args)
        self.assertEqual(len([a for a in self.audits if a[0].startswith("jail.block")]), 4)
        self.assertFalse(Path("/tmp/fuera.txt").exists() and
                         Path("/tmp/fuera.txt").read_text() == "x")
        ro = Workspace(self.repo, None)
        ok, msg = ro.handlers(["write_file"])["write_file"]({"path": "a", "content": "b"})
        self.assertFalse(ok)

    def test_apply_patch(self):
        ws = self.ws()
        patch = ("--- a/app.py\n+++ b/app.py\n@@ -1,2 +1,2 @@\n def suma(a, b):\n"
                 "-    return a + b\n+    return b + a\n")
        ok, msg = self.call(ws, "apply_patch", patch=patch)
        self.assertTrue(ok, msg)
        self.assertIn("b + a", (self.repo / "app.py").read_text())
        ok, msg = self.call(ws, "apply_patch", patch=patch)   # ya no aplica
        self.assertFalse(ok)
        bad = "--- a/../../x\n+++ b/../../x\n@@ -0,0 +1 @@\n+x\n"
        self.assertFalse(self.call(ws, "apply_patch", patch=bad)[0])
        delete = ("diff --git a/app.py b/app.py\ndeleted file mode 100644\n--- a/app.py\n"
                  "+++ /dev/null\n@@ -1,2 +0,0 @@\n-def suma(a, b):\n-    return b + a\n")
        self.answer = False
        ok, msg = self.call(ws, "apply_patch", patch=delete)
        self.assertFalse(ok)
        self.assertEqual(self.asks[-1][0], "delete")
        self.assertTrue((self.repo / "app.py").exists())

    def test_run_command_policy(self):
        sb = FakeSandbox()
        ws = self.ws(sandbox=sb, allowed=["pytest"])
        ok, out = self.call(ws, "run_command", command="pytest -q")
        self.assertTrue(ok)
        self.assertIn("primer uso", self.asks[-1][1])          # primer uso: se pregunta
        self.call(ws, "run_command", command="pytest -x")
        self.assertEqual(len(self.asks), 1)                     # segundo: ya no
        self.call(ws, "run_command", command="ls; rm -rf /")    # metacaracteres: se pregunta
        self.assertIn("metacaracteres", self.asks[-1][1])
        self.answer = False
        ok, out = self.call(ws, "run_command", command="curl x")
        self.assertFalse(ok)
        self.assertEqual(len(sb.calls), 3)                      # el denegado no se ejecuta
        ok, out = self.call(ws, "run_command", command="pytest", network=True)
        self.assertFalse(ok)
        self.assertIn("red", out)
        ws2 = self.ws(sandbox=FakeSandbox(ok=False), allowed=["pytest"])
        ok, out = self.call(ws2, "run_command", command="pytest")
        self.assertFalse(ok)
        self.assertIn("nunca se ejecutan comandos en el equipo", out)


class SandboxTest(TempHomeTestCase):
    def test_command_line_flags(self):
        sb = Sandbox(Settings(), podman="/usr/bin/podman")
        with patch("vectoria.tools.sandbox.is_linux", return_value=True), \
             patch("vectoria.tools.sandbox.selinux_enforcing", return_value=True), \
             patch("vectoria.tools.sandbox.shutil.which", return_value="/usr/bin/pasta"):
            cmd = sb.command_line("pytest -q", self.home)
            for flag in ("--rm", "--network=none", "--userns=keep-id", "--cap-drop=ALL",
                         "no-new-privileges", "--pids-limit", "--memory", "--cpus"):
                self.assertTrue(any(flag in c for c in cmd), flag)
            self.assertIn(f"{self.home.resolve()}:/work:Z", cmd)
            self.assertEqual(cmd[-3:], ["sh", "-c", "pytest -q"])
            self.assertIn("--network=pasta", sb.command_line("x", self.home, network=True))
            self.assertFalse(any(c.startswith("-e") or c == "--env" for c in cmd))

    def test_fake_podman_run_truncation_and_missing(self):
        if sys.platform == "win32":
            script = self.home / "fake_podman.py"
            script.write_text(
                "import sys\n"
                "if len(sys.argv) > 1 and sys.argv[1] == 'image': sys.exit(0)\n"
                "print('x' * 200000)\n"
                "sys.exit(3)\n",
                encoding="utf-8",
            )
            fake = self.home / "podman.cmd"
            fake.write_text(f'@echo off\n"{sys.executable}" "{script}" %*\n', encoding="utf-8")
        else:
            fake = self.home / "podman"
            fake.write_text("#!/bin/sh\nif [ \"$1\" = image ]; then exit 0; fi\n"
                            f"{sys.executable} -c 'print(\"x\" * 200000)'\nexit 3\n",
                            encoding="utf-8")
            fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
        s = Settings()
        s.set("sandbox.max_output_kb", 1)
        res = Sandbox(s, podman=str(fake)).run("pytest", self.home)
        self.assertEqual(res.exit_code, 3)
        self.assertIn("truncada", res.output)
        self.assertLess(len(res.output), 1200)
        sb = Sandbox(Settings(), podman="")
        self.assertFalse(sb.status()[0])
        with self.assertRaises(RuntimeError):
            sb.run("pytest", self.home)

    @unittest.skipUnless(Sandbox(Settings()).status()[0], "imagen del sandbox no construida")
    def test_real_sandbox_has_no_network(self):
        res = Sandbox(Settings()).run(
            "python3 -c 'import socket; socket.create_connection((\"1.1.1.1\", 53), 3)'",
            self.home, timeout=60)
        self.assertNotEqual(res.exit_code, 0)


class WorktreeTest(TempHomeTestCase):
    def test_lifecycle_merge_and_conflicts(self):
        repo = make_repo(self.home / "repo")
        wts = Worktrees(repo)
        self.assertIn(".vectoria/", (repo / ".git/info/exclude").read_text())
        wt = wts.create(1)
        self.assertTrue((wt / "app.py").exists())
        self.assertEqual(wts.create(1), wt)                      # idempotente
        (wt / "nuevo.py").write_text("print(1)\n")
        self.assertTrue(wts.commit_all(1, "t1"))
        self.assertFalse(wts.commit_all(1, "t1"))
        self.assertIn("+print(1)", wts.diff(1))
        self.assertTrue(wts.main_is_clean())                     # .vectoria/ excluida
        res = wts.merge(1, "Tarea 1")
        self.assertTrue(res.ok, res.message)
        self.assertTrue((repo / "nuevo.py").exists())
        wts.remove(1)
        self.assertFalse(wt.exists())
        # conflicto
        wt2 = wts.create(2)
        (wt2 / "app.py").write_text("conflicto A\n")
        wts.commit_all(2, "t2")
        (repo / "app.py").write_text("conflicto B\n")
        git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam", "main")
        res = wts.merge(2, "Tarea 2")
        self.assertFalse(res.ok)
        self.assertEqual(res.conflicts, ["app.py"])
        self.assertTrue(wts.main_is_clean())                     # merge abortado
        (repo / "app.py").write_text("sin confirmar\n")
        self.assertIn("sin confirmar", wts.merge(2, "x").message)

    def test_not_a_repo(self):
        (self.home / "plano").mkdir()
        with self.assertRaises(GitError):
            Worktrees(self.home / "plano")


class Phase4CriterionTest(TempHomeTestCase):
    """Un agente cambia un repo de prueba, los tests corren en el sandbox y se integra."""

    def test_agent_change_tests_review_integrate(self):
        from vectoria.agents.definition import AgentRepository
        from vectoria.agents.skills import SkillRepository
        from vectoria.chat import ChatService
        from vectoria.events import EventBus
        from vectoria.orchestration.approvals import Approvals
        from vectoria.orchestration.orchestrator import Orchestrator
        from vectoria.orchestration.taskboard import TaskBoard
        from vectoria.providers.mock import MockProvider, Script
        from vectoria.providers.registry import ProviderRegistry
        from vectoria.security.secrets import MemorySecretStore
        from vectoria.store import Store

        paths.ensure_dirs()
        repo = make_repo(self.home / "repo")
        ensure_project_yaml(str(repo)).write_text("test_command: python3 -m pytest -q\n")
        store, bus, settings = Store(), EventBus(), Settings()
        settings.set("orchestration.require_plan_approval", False)
        agents, skills = AgentRepository(), SkillRepository()
        agents.ensure_defaults()
        skills.ensure_defaults()
        for aid in ("programador", "revisor", "orquestador"):  # todo con el proveedor de prueba
            a = agents.get(aid)
            a.provider, a.model = "mock", "mock-rapido"
            agents.save(a)
        reg = ProviderRegistry(MemorySecretStore())
        mock = MockProvider(delay=0)
        reg._instances["mock"] = mock
        chat = ChatService(store, reg, bus, settings, agents=agents, skills=skills)
        sandbox = FakeSandbox(output="3 passed in 0.01s")
        orch = Orchestrator(chat, TaskBoard(store, bus), Approvals(store, bus), sandbox)
        pid = store.add_project("repo", str(repo))
        mock.scripts.extend([
            Script(text="Plan", tool_calls=[("create_tasks", {"tasks": [
                {"title": "Añadir resta", "assignee": "programador", "depends_on": [],
                 "description": "Añade resta(a, b) a app.py", "acceptance": "Tests pasan"}]})]),
            Script(text="", tool_calls=[
                ("write_file", {"path": "../../fuera.py", "content": "x"}),   # intento de fuga
                ("write_file", {"path": "app.py", "content":
                                "def suma(a, b):\n    return a + b\n\n\ndef resta(a, b):\n"
                                "    return a - b\n"}),
                ("submit_result", {"summary": "Añadida resta()."})]),
            Script(text="", tool_calls=[("approve", {"notes": "Correcto"})]),
        ])
        conv = store.create_conversation(pid, "c")
        target = orch.planning_target(agents.get("orquestador"), conv, pid, str(repo))
        _, fut = chat.send(conv, "añade resta", target)
        fut.result(10)
        deadline = time.time() + 10
        while time.time() < deadline and orch.board.recent()[0].status != "approved":
            time.sleep(0.05)
        orch.wait_idle(5)
        task = orch.board.recent()[0]
        self.assertEqual(task.status, "approved", task.result)
        self.assertIn("3 passed", task.result)                   # tests del sandbox
        self.assertEqual(sandbox.calls[0][0], "python3 -m pytest -q")
        self.assertEqual(sandbox.calls[0][1], Path(task.worktree).resolve())
        review_req = [r for r in mock.requests if any(t.name == "approve" for t in r.tools)][0]
        review_prompt = review_req.messages[-1].content
        self.assertIn("+def resta", review_prompt)               # el revisor recibe el diff
        self.assertNotIn("resta", (repo / "app.py").read_text())  # aún sin integrar
        self.assertFalse((self.home / "fuera.py").exists())
        self.assertTrue(any(r["action"] == "jail.block.write" for r in store.list_audit()))
        ok, msg, conflicts = orch.integrate(task.id)
        self.assertTrue(ok, msg)
        self.assertIn("def resta", (repo / "app.py").read_text())
        self.assertEqual(orch.board.get(task.id).status, "done")
        self.assertFalse(Path(task.worktree).exists())
        log = subprocess.run(["git", "log", "--oneline"], cwd=repo, capture_output=True,
                             text=True).stdout
        self.assertIn("integra tarea", log)
        orch.shutdown()
        chat.shutdown()
        store.close()


if __name__ == "__main__":
    unittest.main()
