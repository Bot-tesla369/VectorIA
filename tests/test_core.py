"""Tests del core de la Fase 0: rutas, ajustes, eventos, store, redacción y logging."""
from __future__ import annotations

import logging
import os
import sqlite3
import stat
import sys
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from helpers import TempHomeTestCase  # noqa: F401  (añade la raíz a sys.path)

from vectoria import paths
from vectoria.config import DEFAULTS, Settings
from vectoria.events import AGENT_TOKEN, WILDCARD, EventBus
from vectoria.log import reset_logging, setup_logging
from vectoria.security.redact import find_secrets, mask_key, redact, redact_with_findings
from vectoria.store import MIGRATIONS, Store, StoreError


class PathsTest(TempHomeTestCase):
    def test_vectoria_home_redirects_everything(self):
        for p in (paths.config_dir(), paths.data_dir(), paths.state_dir(), paths.log_dir(),
                  paths.db_path(), paths.settings_path()):
            self.assertTrue(str(p).startswith(str(self.home.resolve())), p)

    def test_xdg_defaults_without_override(self):
        os.environ.pop("VECTORIA_HOME")
        old = os.environ.pop("XDG_DATA_HOME", None)
        try:
            with patch.object(sys, "platform", "linux"):
                self.assertEqual(paths.db_path(), Path.home() / ".local/share/vectoria/vectoria.db")
        finally:
            os.environ["VECTORIA_HOME"] = str(self.home)
            if old is not None:
                os.environ["XDG_DATA_HOME"] = old

    def test_relative_xdg_is_ignored(self):
        os.environ.pop("VECTORIA_HOME")
        old = os.environ.get("XDG_CONFIG_HOME")
        os.environ["XDG_CONFIG_HOME"] = "relativo/no/valido"
        try:
            with patch.object(sys, "platform", "linux"):
                self.assertEqual(paths.config_dir(), Path.home() / ".config/vectoria")
        finally:
            os.environ["VECTORIA_HOME"] = str(self.home)
            if old is None:
                os.environ.pop("XDG_CONFIG_HOME")
            else:
                os.environ["XDG_CONFIG_HOME"] = old

    def test_ensure_dirs_private(self):
        paths.ensure_dirs()
        for d in (paths.config_dir(), paths.data_dir(), paths.log_dir()):
            self.assertTrue(d.is_dir())
        if os.name != "nt":
            mode = stat.S_IMODE(paths.config_dir().stat().st_mode)
            self.assertEqual(mode, 0o700)


class SettingsTest(TempHomeTestCase):
    def test_defaults_when_missing(self):
        s = Settings()
        self.assertEqual(s.get("orchestration.max_parallel_agents"), 3)
        self.assertTrue(s.get("orchestration.require_plan_approval"))
        self.assertIsNone(s.get("no.existe"))

    def test_roundtrip_and_permissions(self):
        s = Settings()
        s.set("orchestration.max_parallel_agents", 5)
        s.set("ui.last_view", "tasks")
        s.save()
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(paths.settings_path().stat().st_mode), 0o600)
        s2 = Settings()
        self.assertEqual(s2.get("orchestration.max_parallel_agents"), 5)
        self.assertEqual(s2.get("ui.last_view"), "tasks")

    def test_invalid_types_fall_back(self):
        paths.settings_path().parent.mkdir(parents=True, exist_ok=True)
        paths.settings_path().write_text(
            "orchestration:\n  max_parallel_agents: muchos\n  require_plan_approval: 1\n"
            "limits: 7\nextra: {a: 1}\n", encoding="utf-8")
        with self.assertLogs("vectoria.config", level="WARNING"):
            s = Settings()
        self.assertEqual(s.get("orchestration.max_parallel_agents"), 3)
        self.assertIs(s.get("orchestration.require_plan_approval"), True)
        self.assertEqual(s.get("limits"), DEFAULTS["limits"])
        self.assertEqual(s.get("extra.a"), 1)  # claves desconocidas se conservan

    def test_corrupt_yaml(self):
        paths.settings_path().parent.mkdir(parents=True, exist_ok=True)
        paths.settings_path().write_text("::: [", encoding="utf-8")
        with self.assertLogs("vectoria.config", level="ERROR"):
            s = Settings()
        self.assertEqual(s.get("ui.last_view"), "chat")


class EventBusTest(unittest.TestCase):
    def test_subscribe_publish_unsubscribe(self):
        bus = EventBus()
        got, all_ = [], []
        unsub = bus.subscribe("a", got.append)
        bus.subscribe(WILDCARD, all_.append)
        bus.emit("a", agent_id="x", n=1)
        bus.emit("b")
        unsub()
        bus.emit("a")
        self.assertEqual([e.payload for e in got], [{"n": 1}])
        self.assertEqual(got[0].agent_id, "x")
        self.assertEqual([e.type for e in all_], ["a", "b", "a"])

    def test_failing_subscriber_does_not_break(self):
        bus = EventBus()
        got = []
        bus.subscribe("a", lambda e: 1 / 0)
        bus.subscribe("a", got.append)
        with self.assertLogs("vectoria.events", level="ERROR"):
            bus.emit("a")
        self.assertEqual(len(got), 1)

    def test_thread_safety(self):
        bus = EventBus()
        count = []
        lock = threading.Lock()

        def cb(_e):
            with lock:
                count.append(1)
        bus.subscribe("t", cb)
        threads = [threading.Thread(target=lambda: [bus.emit("t") for _ in range(200)])
                   for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(len(count), 1600)


class StoreTest(TempHomeTestCase):
    def setUp(self):
        super().setUp()
        self.store = Store()

    def tearDown(self):
        self.store.close()
        super().tearDown()

    def test_schema_and_wal(self):
        self.assertEqual(self.store.schema_version(), len(MIGRATIONS))
        mode = self.store.query("PRAGMA journal_mode")[0][0]
        self.assertEqual(mode.lower(), "wal")
        tables = {r["name"] for r in self.store.query("SELECT name FROM sqlite_master WHERE type='table'")}
        for t in ("projects", "conversations", "messages", "tasks", "tool_calls", "approvals",
                  "usage", "events", "audit_log", "schema_version"):
            self.assertIn(t, tables)
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(paths.db_path().stat().st_mode), 0o600)

    def test_migrate_is_idempotent(self):
        self.store.close()
        self.store = Store()
        self.assertEqual(self.store.schema_version(), len(MIGRATIONS))
        n = self.store.query("SELECT COUNT(*) AS n FROM schema_version")[0]["n"]
        self.assertEqual(n, len(MIGRATIONS))

    def test_newer_db_is_rejected(self):
        self.store.execute("INSERT INTO schema_version(version) VALUES (999)")
        self.store.close()
        with self.assertRaises(StoreError):
            Store()
        self.store = Store.__new__(Store)  # para que tearDown no falle
        self.store.close = lambda: None

    def test_audit_is_append_only(self):
        aid = self.store.audit("agente", "write_file", "src/a.py", "ok", {"bytes": 10})
        with self.assertRaises(sqlite3.DatabaseError):
            self.store.execute("UPDATE audit_log SET result='x' WHERE id=?", (aid,))
        with self.assertRaises(sqlite3.DatabaseError):
            self.store.execute("DELETE FROM audit_log WHERE id=?", (aid,))
        self.assertEqual(len(self.store.list_audit()), 1)

    def test_audit_redacts_secrets(self):
        self.store.audit("agente", "run_command", "echo sk-ant-api03-AAAAAAAAAAAAAAAAAAAAAAAAAAAA",
                         "ok", {"env": "PASSWORD=hunter22"})
        row = self.store.list_audit()[0]
        self.assertNotIn("sk-ant-api03", row["target"])
        self.assertNotIn("hunter22", row["detail_json"])

    def test_projects_conversations_messages(self):
        pid = self.store.add_project("demo", str(self.home))
        self.assertEqual(self.store.add_project("demo", str(self.home)), pid)  # sin duplicados
        cid = self.store.create_conversation(pid, "t")
        self.store.add_message(cid, "user", "hola")
        self.store.add_message(cid, "agent", "¡hola!", agent_id="programador", meta={"k": 1})
        msgs = self.store.list_messages(cid)
        self.assertEqual([m["author_type"] for m in msgs], ["user", "agent"])
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.add_message(cid, "otro", "x")

    def test_cost_today(self):
        self.store.record_usage("deepseek", "m", 100, 50, 0.25, agent_id="a")
        self.store.record_usage("openai", "m", 100, 50, 0.5, agent_id="b")
        self.store.record_usage("ollama", "m", 100, 50, None, agent_id="b")  # sin precio
        self.assertAlmostEqual(self.store.cost_today(), 0.75)
        self.assertAlmostEqual(self.store.cost_today(agent_id="b"), 0.5)
        self.assertAlmostEqual(self.store.cost_today(provider="deepseek"), 0.25)

    def test_event_persistence_skips_tokens(self):
        bus = EventBus()
        bus.persist_to(self.store)
        bus.emit("agent.status", agent_id="a", status="thinking")
        bus.emit(AGENT_TOKEN, agent_id="a", text="ho")
        bus.emit("tool.call", agent_id="a", args="TOKEN=abcdef123456")
        rows = self.store.query("SELECT type, payload_json FROM events ORDER BY id")
        self.assertEqual([r["type"] for r in rows], ["agent.status", "tool.call"])
        self.assertNotIn("abcdef123456", rows[1]["payload_json"])

    def test_concurrent_writes(self):
        def work():
            for _ in range(50):
                self.store.audit("hilo", "x")
        threads = [threading.Thread(target=work) for _ in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(len(self.store.list_audit(limit=1000)), 300)


class RedactTest(unittest.TestCase):
    CASES = {
        "anthropic": "sk-ant-api03-" + "a1B2" * 10,
        "openai": "sk-proj-" + "Zx9_" * 8,
        "openrouter": "sk-or-v1-" + "f" * 64,
        "aws": "AKIAIOSFODNN7EXAMPLE",
        "github": "ghp_" + "A" * 36,
        "google": "AIza" + "B" * 35,
        "jwt": "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U",
    }

    def test_known_patterns(self):
        for kind, secret in self.CASES.items():
            out = redact(f"la clave es {secret} y ya")
            self.assertNotIn(secret, out, kind)
            self.assertIn(f"[REDACTADO:{kind}]", out, kind)

    def test_private_key_block(self):
        pem = "-----BEGIN OPENSSH PRIVATE KEY-----\nb3BlbnNzaC1rZXk\nAAAA\n-----END OPENSSH PRIVATE KEY-----"
        out = redact(f"antes\n{pem}\ndespués")
        self.assertNotIn("b3BlbnNzaC1rZXk", out)
        self.assertIn("antes", out)
        self.assertIn("después", out)

    def test_assignments(self):
        text = 'PASSWORD=hunter22\napi_key: "abcd1234"\nDB_SECRET = s3cr3tvalue\nusuario=pepe'
        out, kinds = redact_with_findings(text)
        for s in ("hunter22", "abcd1234", "s3cr3tvalue"):
            self.assertNotIn(s, out)
        self.assertIn("usuario=pepe", out)
        self.assertIn("PASSWORD=", out)
        self.assertEqual(kinds.count("asignacion"), 3)

    def test_idempotent_and_clean_text(self):
        text = "Nada secreto aquí: sk es un prefijo y AKIA también."
        self.assertEqual(redact(text), text)
        once = redact("PASSWORD=hunter22")
        self.assertEqual(redact(once), once)
        self.assertEqual(find_secrets(text), [])

    def test_mask_key(self):
        self.assertEqual(mask_key("sk-abcdefghijklmna1b2"), "sk-…a1b2")
        self.assertEqual(mask_key("AIzaSyXXXXXXXXXXXXc3d4"), "AI…c3d4")
        self.assertEqual(mask_key(""), "")
        self.assertNotIn("abcdefgh", mask_key("sk-abcdefghijklmna1b2"))


class LoggingTest(TempHomeTestCase):
    def tearDown(self):
        reset_logging()
        super().tearDown()

    def test_log_file_redacts(self):
        reset_logging()
        setup_logging(logging.INFO, console_level=logging.CRITICAL)
        lg = logging.getLogger("vectoria.test")
        secret = "sk-ant-api03-" + "Q" * 40
        lg.info("clave %s", secret)
        try:
            raise ValueError(f"fallo con {secret}")
        except ValueError:
            lg.exception("error")
        for h in logging.getLogger("vectoria").handlers:
            h.flush()
        content = (paths.log_dir() / "vectoria.log").read_text(encoding="utf-8")
        self.assertIn("[REDACTADO:anthropic]", content)
        self.assertNotIn(secret, content)


if __name__ == "__main__":
    unittest.main()
