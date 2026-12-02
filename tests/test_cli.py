"""Integración de los clientes CLI sin red ni consumo de planes."""
import json
import os
from pathlib import Path
import sys
import threading
import time
from unittest.mock import patch

from helpers import ROOT, TempHomeTestCase
from vectoria import events as E, paths
from vectoria.agents.definition import AgentRepository
from vectoria.agents.skills import SkillRepository
from vectoria.chat import ChatService
from vectoria.config import Settings
from vectoria.events import EventBus
from vectoria.orchestration.approvals import Approvals
from vectoria.orchestration.orchestrator import Orchestrator
from vectoria.orchestration.router import chain_request
from vectoria.orchestration.taskboard import TaskBoard
from vectoria.providers.base import ChatMessage, ChatRequest, ProviderError
from vectoria.providers.cli import CliProvider, TOOL_PREFIX
from vectoria.providers.registry import ConfigError, ProviderRegistry, validate
from vectoria.security.secrets import MemorySecretStore
from vectoria.store import Store
from vectoria.tools.git import git
from vectoria.tools.registry import TOOLS

FAKE = ROOT / "tests/fixtures/fake_cli.py"


def action(name, **args):
    return TOOL_PREFIX + json.dumps({"name": name, "arguments": args}) + "\n"


class CliTest(TempHomeTestCase):
    def provider(self, profile="claude", mode="normal", state=None, **kwargs):
        return CliProvider("claude-cli" if profile == "claude" else "codex-cli",
                           command=[sys.executable, str(FAKE), profile, mode,
                                    str(state or self.home / "state.json")], **kwargs)

    def request(self, text="hola", tools=()):
        return ChatRequest("default", [ChatMessage("user", text)], tools=[TOOLS[t].spec() for t in tools])

    def test_text_streaming_usage_and_no_duplicate_claude(self):
        for profile in ("claude", "codex"):
            tokens, events = [], []
            response = self.provider(profile).chat(self.request(), tokens.append, threading.Event(),
                                                   on_event=events.append)
            self.assertEqual("".join(tokens), response.text)
            self.assertEqual(response.text.count("Hola desde el CLI"), 1)
            self.assertEqual(response.usage.input_tokens, 10)
            self.assertTrue(events)

    def test_env_is_allowlisted_and_cwd_is_empty(self):
        record = self.home / "record.json"
        with patch.dict(os.environ, {"OPENAI_API_KEY": "api-value", "ANTHROPIC_API_KEY": "api-value",
                                     "ANTHROPIC_AUTH_TOKEN": "token-value", "AWS_SECRET_ACCESS_KEY": "secret",
                                     "ANTHROPIC_BASE_URL": "https://example.invalid"}):
            self.provider(mode="inspect", state=record).chat(self.request(), None, threading.Event())
        data = json.loads(record.read_text())
        self.assertFalse(any(s in data["env_keys"] for s in ["OPENAI_API_KEY", "ANTHROPIC_API_KEY",
                                                              "ANTHROPIC_AUTH_TOKEN", "AWS_SECRET_ACCESS_KEY"]))
        self.assertNotEqual(data["cwd"], str(ROOT))
        self.assertFalse(Path(data["cwd"]).exists())
        self.assertEqual(data["args"][data["args"].index("--tools") + 1], "")
        self.assertIn("--safe-mode", data["args"])

    def test_auth_quota_missing_and_invalid_json(self):
        for mode, kind in (("auth", "auth"), ("api", "auth"), ("error", "quota"),
                           ("malformed", "bad_request")):
            for profile in ("claude", "codex"):
                with self.assertRaises(ProviderError) as ctx:
                    self.provider(profile, mode).chat(self.request(), None, threading.Event())
                self.assertEqual(ctx.exception.kind, kind)
        with self.assertRaises(ProviderError) as ctx:
            CliProvider("codex-cli", command=["/no/existe/vectoria-cli"]).chat(
                self.request(), None, threading.Event())
        self.assertEqual(ctx.exception.kind, "config")

    def test_large_output_is_stopped(self):
        with self.assertRaises(ProviderError) as ctx:
            self.provider(mode="huge", limit=4096).chat(self.request(), None, threading.Event())
        self.assertEqual(ctx.exception.kind, "bad_request")

    def test_timeout_and_cancellation_kill_descendants(self):
        for stop in (False, True):
            state = self.home / f"pid-{stop}.json"
            cancel = threading.Event()
            timer = threading.Timer(.3, cancel.set) if stop else None
            if timer:
                timer.start()
            try:
                with self.assertRaises(ProviderError) as ctx:
                    self.provider(mode="hang", state=state, timeout=1).chat(self.request(), None, cancel)
                self.assertEqual(ctx.exception.kind, "cancelled" if stop else "timeout")
            finally:
                if timer:
                    timer.cancel()
            for pid in json.loads(state.read_text()):
                stat = Path(f"/proc/{pid}/stat")
                self.assertTrue(not stat.exists() or stat.read_text().split()[2] == "Z")

    def test_tools_parsed_but_never_executed_by_provider(self):
        state = self.home / "script.json"
        state.write_text(json.dumps([action("write_file", path="not-created.txt", content="hola")]))
        response = self.provider(mode="script", state=state).chat(
            self.request(tools=["write_file"]), None, threading.Event())
        self.assertEqual(response.tool_calls[0].name, "write_file")
        self.assertFalse((ROOT / "not-created.txt").exists())
        state.write_text(json.dumps([action("run_command", command="touch forbidden")]))
        with self.assertRaises(ProviderError):
            self.provider(mode="script", state=state).chat(self.request(), None, threading.Event())

    def test_redacts_secrets_across_partial_messages(self):
        state = self.home / "script.json"
        secret = "sk-proj-" + "x" * 40
        state.write_text(json.dumps(["Respuesta: " + secret + "\n"]))
        tokens, events = [], []
        res = self.provider(mode="script", state=state).chat(self.request(), tokens.append,
                                                             threading.Event(), on_event=events.append)
        self.assertNotIn(secret, res.text + "".join(tokens + events))

    def test_registry_and_templates_upgrade_without_overwrite(self):
        paths.ensure_dirs()
        reg = ProviderRegistry(MemorySecretStore())
        repo = AgentRepository()
        repo.ensure_defaults()
        original = repo.read_text("claude")
        repo.save_text(original.replace("Claude Code", "Mi Claude"))
        repo.delete("chatgpt")
        self.assertEqual(repo.ensure_defaults(), 0)           # eliminado: no vuelve
        self.assertEqual(repo.get("claude").name, "Mi Claude")
        self.assertIsInstance(reg.create("claude-cli"), CliProvider)
        for changes in ({"region": "LOCAL"}, {"needs_key": True}, {"base_url": "https://example.org"},
                        {"timeout": float("nan")}, {"timeout": 0}, {"timeout": float("inf")}):
            with self.assertRaises(ConfigError):
                validate("claude-cli", {**reg.get("claude-cli").to_dict(), **changes})

    def test_cli_events_are_not_persisted(self):
        paths.ensure_dirs()
        store = Store()
        try:
            bus = EventBus()
            bus.persist_to(store)
            bus.emit(E.CLI_OUTPUT, agent_id="claude", text="efímero")
            self.assertEqual(store.query("SELECT * FROM events"), [])
        finally:
            store.close()

    def test_chain_trigger_is_explicit(self):
        self.assertEqual(chain_request("/cadena @claude @chatgpt tarea"), "tarea")
        self.assertIsNotNone(chain_request("@claude crea un plan y valida lo que ejecute @chatgpt"))
        self.assertIsNone(chain_request("@claude habla con @chatgpt"))

    def test_codex_flags_disable_native_execution(self):
        args = self.provider("codex").argv("default")
        self.assertIn("--no-daemon", args)
        self.assertIn("--ignore-user-config", args)
        self.assertEqual(args[args.index("--sandbox") + 1], "read-only")
        for flag in ("shell_tool", "unified_exec", "apps", "hooks", "multi_agent", "multi_agent_v2"):
            self.assertEqual(args[args.index(flag) - 1], "--disable")
        self.assertFalse(any("dangerously" in arg or "approve-for-me" in arg for arg in args))

    def test_model_and_effort_flags_are_validated(self):
        claude = self.provider().argv("opus", "high")
        self.assertEqual(claude[claude.index("--model") + 1], "opus")
        self.assertEqual(claude[claude.index("--effort") + 1], "high")
        codex = self.provider("codex").argv("gpt-6.1-sol", "max")
        self.assertEqual(codex[codex.index("--model") + 1], "gpt-6.1-sol")
        self.assertIn('model_reasoning_effort="max"', codex)
        self.assertEqual(codex[-1], "-")
        for model, effort in (("--dangerously-skip-permissions", None), ("a b", None),
                              ("opus", "ultra"), ("opus", 'high" -c x="y')):
            with self.assertRaises(ProviderError):
                self.provider().argv(model, effort)

    def test_gemini_cli_selectable_but_chat_pending_verification(self):
        # Seleccionable en Agentes/APIs (A1–A4), pero G1 (PLAN-AGENTES.md) sigue sin
        # verificar: el chat no debe lanzar el proceso de Antigravity todavía.
        reg = ProviderRegistry(MemorySecretStore())
        cfg = reg.get("gemini-cli")
        self.assertEqual(cfg.type, "cli")
        self.assertTrue(reg.has_key("gemini-cli"))
        gemini = CliProvider("gemini-cli", command=["/no/existe/agy"])
        self.assertEqual(gemini.profile, "agy")
        with self.assertRaises(ProviderError) as cm:
            gemini.chat(self.request(), None, threading.Event())
        self.assertEqual(cm.exception.kind, "config")

    def test_models_from_codex_cache_and_command_outside_path(self):
        from vectoria.providers import cli
        codex_home = self.home / "codex"
        codex_home.mkdir()
        (codex_home / "auth.json").write_text("{no se lee}")
        (codex_home / "models_cache.json").write_text(json.dumps({"models": [
            {"slug": "gpt-b", "visibility": "list", "priority": 2},
            {"slug": "oculto", "visibility": "hide", "priority": 0},
            {"slug": "gpt-a", "visibility": "list", "priority": 1},
            {"slug": "--malo", "visibility": "list", "priority": 3}]}))
        with patch.dict(os.environ, {"CODEX_HOME": str(codex_home)}):
            self.assertEqual(cli.known_models("codex-cli"), ["default", "gpt-a", "gpt-b"])
            reg = ProviderRegistry(MemorySecretStore())
            self.assertIn("gpt-a", reg.get("codex-cli").suggested_models)
        self.assertIn("opus", reg.get("claude-cli").suggested_models)
        exe = self.home / "codex-bin"
        exe.write_text("#!/bin/sh\n")
        exe.chmod(0o755)
        with patch.dict(cli.EXTRA_PATHS, {"codex": [str(exe)]}), \
                patch.object(cli.shutil, "which", return_value=None):
            self.assertEqual(cli.resolve_command("codex"), str(exe))
            self.assertEqual(CliProvider("codex-cli").command, [str(exe)])

    def test_chat_denies_writes_and_cli_errors_never_fallback_to_api(self):
        from vectoria.providers.mock import MockProvider
        paths.ensure_dirs()
        store, bus, settings = Store(), EventBus(), Settings()
        reg = ProviderRegistry(MemorySecretStore())
        agents = AgentRepository()
        agents.ensure_defaults()
        chat = ChatService(store, reg, bus, settings, agents=agents, skills=SkillRepository())
        state = self.home / "script.json"
        backend = self.provider("codex", "script", state)
        reg._instances["codex-cli"] = backend
        reg._instances["mock"] = MockProvider(delay=0)
        try:
            agent = agents.get("chatgpt")
            agent.fallback = ["mock/mock-rapido"]
            conv = store.create_conversation(None, "chat")
            state.write_text(json.dumps([action("write_file", path="denied.txt", content="no")]))
            chat.send(conv, "hola", chat.target_for(agent, str(self.home)))[1].result(10)
            self.assertFalse((self.home / "denied.txt").exists())
            reg._instances["codex-cli"] = self.provider("codex", "error")
            chat.send(conv, "hola", chat.target_for(agent, str(self.home)))[1].result(10)
            self.assertEqual(store.query("SELECT * FROM usage"), [])
            self.assertEqual(store.query("SELECT * FROM tool_calls"), [])
        finally:
            chat.shutdown()
            store.close()


class ChainFlowTest(TempHomeTestCase):
    def test_plan_approval_worktree_changes_review_and_integrate(self):
        paths.ensure_dirs()
        project = self.home / "project"
        project.mkdir()
        git(project, "init")
        git(project, "config", "user.email", "test@example.invalid")
        git(project, "config", "user.name", "Test")
        (project / "original.txt").write_text("original\n")
        git(project, "add", "original.txt")
        git(project, "commit", "-m", "Inicializa la prueba")
        store, bus, settings = Store(), EventBus(), Settings()
        project_id = store.add_project("Prueba CLI", str(project))
        conv = store.create_conversation(project_id, "cadena")
        reg = ProviderRegistry(MemorySecretStore())
        agents, skills = AgentRepository(), SkillRepository()
        agents.ensure_defaults()
        claude_state, codex_state = self.home / "claude.json", self.home / "codex.json"
        claude_state.write_text(json.dumps([
            action("create_tasks", tasks=[{"title": "Crea archivo", "description": "Crear nuevo.txt",
                                           "acceptance": "Debe decir corregido", "assignee": "chatgpt"}]),
            action("request_changes", notes="Cambia el texto a corregido"),
            action("approve", notes="Cumple los criterios"),
        ]))
        codex_state.write_text(json.dumps([
            action("write_file", path="nuevo.txt", content="borrador\n"),
            action("submit_result", summary="Primer intento"),
            action("write_file", path="nuevo.txt", content="corregido\n"),
            action("submit_result", summary="Corregido; pruebas no configuradas"),
        ]))
        for pid, profile, state in (("claude-cli", "claude", claude_state), ("codex-cli", "codex", codex_state)):
            reg._instances[pid] = CliProvider(pid, command=[sys.executable, str(FAKE), profile, "script", str(state)])
        chat = ChatService(store, reg, bus, settings, agents=agents, skills=skills)
        board, approvals = TaskBoard(store, bus), Approvals(store, bus)
        orch = Orchestrator(chat, board, approvals)
        try:
            settings.set("orchestration.require_plan_approval", False)
            target = orch.planning_target(agents.get("claude"), conv, project_id, str(project), chain=True)
            _, future = chat.send(conv, "Crear nuevo.txt", target)
            future.result(10)
            task = board.recent()[0]
            self.assertEqual(task.status, "proposed")  # siempre requiere decisión humana
            self.assertFalse((project / "nuevo.txt").exists())
            approvals.resolve(approvals.pending()[0]["id"], True)
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline and board.get(task.id).status not in ("approved", "failed"):
                time.sleep(.05)
            self.assertTrue(orch.wait_idle(5))
            task = board.get(task.id)
            self.assertEqual(task.status, "approved", task.result)
            self.assertEqual(task.review_cycles, 1)
            self.assertFalse((project / "nuevo.txt").exists())
            self.assertEqual((Path(task.worktree) / "nuevo.txt").read_text(), "corregido\n")
            self.assertIn("corregido", orch.diff(task.id))
            ok, message, _ = orch.integrate(task.id)
            self.assertTrue(ok, message)
            self.assertEqual((project / "nuevo.txt").read_text(), "corregido\n")
        finally:
            orch.shutdown()
            chat.shutdown()
            store.close()
