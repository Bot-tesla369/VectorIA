"""Puente chat↔terminal real (K2): sin abrir procesos ni sockets reales."""
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from helpers import ROOT  # noqa: F401

from vectoria.providers.terminal_bridge import BridgeSession, TerminalBridge
from vectoria.providers.terminal_replies import Reply, ReplyReader


def fake_popen(alive=True):
    proc = MagicMock()
    proc.poll.return_value = None if alive else 0
    return proc


class TerminalBridgeTest(unittest.TestCase):
    @patch("vectoria.providers.terminal_bridge.is_windows", return_value=False)
    @patch("vectoria.providers.terminal_bridge.resolve_command", return_value="/usr/bin/claude")
    @patch("vectoria.providers.terminal_bridge.shutil.which", return_value="/usr/bin/kitty")
    @patch("vectoria.providers.terminal_bridge.subprocess.Popen")
    def test_ensure_open_builds_minimized_remote_controlled_kitty(self, popen, _which, _resolve, _win):
        popen.return_value = fake_popen()
        bridge = TerminalBridge()
        session = bridge.ensure_open("claude", "claude-cli", "Claude Code", cwd="/tmp",
                                     model="opus", effort="high")
        args, kwargs = popen.call_args
        argv = args[0]
        self.assertEqual(argv[:2], ["kitty", "--start-as=minimized"])
        self.assertIn("-o", argv)
        self.assertEqual(argv[argv.index("-o") + 1], "allow_remote_control=yes")
        self.assertIn("--listen-on", argv)
        self.assertTrue(argv[argv.index("--listen-on") + 1].startswith("unix:"))
        self.assertEqual(argv[-5:], ["/usr/bin/claude", "--model", "opus", "--effort", "high"])
        self.assertEqual(kwargs["cwd"], "/tmp" if os.path.isdir("/tmp") else os.path.expanduser("~"))
        self.assertEqual(session.agent_id, "claude")
        self.assertEqual(session.profile, "claude")
        # Reutiliza la sesión viva en vez de abrir otra kitty.
        self.assertIs(bridge.ensure_open("claude", "claude-cli", "Claude Code", cwd="/tmp",
                                         model="opus", effort="high"), session)
        self.assertEqual(popen.call_count, 1)

    @patch("vectoria.providers.terminal_bridge._kitty_remote")
    def test_trust_prompt_keeps_the_session_open_without_typing(self, remote):
        bridge = TerminalBridge(poll_interval=0.001, ready_idle=0.001)
        session = BridgeSession("creativo", "claude", "/x", fake_popen())
        remote.return_value = ("Accessing workspace:\n ❯ No, exit\n   Yes, I trust\n"
                               "this folder\n Enter to confirm · Esc to cancel")
        with patch.object(bridge, "send") as send, patch.object(
            bridge, "wait_for_reply", return_value=(Reply("Hola"), False)
        ):
            with self.assertRaisesRegex(RuntimeError, "confirmar la confianza"):
                bridge.ask(session, "hola", threading.Event())
            send.assert_not_called()
            self.assertTrue(session.is_running())
            self.assertFalse(session.ready)
            remote.return_value = "Claude Code · ❯"
            self.assertEqual(bridge.ask(session, "hola", threading.Event()),
                             (Reply("Hola"), False))
            send.assert_called_once_with(session, "hola")

    @patch("vectoria.providers.terminal_bridge._kitty_remote")
    def test_codex_and_antigravity_dialogs_block_pasting(self, remote):
        cases = (
            ("codex", "Folder access\nTrust this folder?\n› 1. Trust and continue",
             "confirmar la confianza"),
            ("agy", "Trust this folder?\nYes, I trust this folder", "confirmar la confianza"),
            ("agy", "Welcome to the Antigravity CLI. You are currently\nnot signed in.\n"
                    "Select login method:\n > 1. Google OAuth", "iniciar sesión"),
        )
        bridge = TerminalBridge()
        for profile, screen, error in cases:
            with self.subTest(profile=profile):
                remote.return_value = screen
                session = BridgeSession(profile, profile, "/x", fake_popen())
                with patch.object(bridge, "send") as send:
                    with self.assertRaisesRegex(RuntimeError, error):
                        bridge.ask(session, "hola", threading.Event())
                    send.assert_not_called()
                    self.assertFalse(session.ready)

    @patch("vectoria.providers.terminal_bridge._kitty_remote", return_value=None)
    def test_startup_timeout_does_not_type_into_an_unready_terminal(self, _remote):
        bridge = TerminalBridge(poll_interval=0.001, ready_timeout=0.01)
        session = BridgeSession("creativo", "claude", "/x", fake_popen())
        with patch.object(bridge, "send") as send:
            with self.assertRaisesRegex(RuntimeError, "no quedó lista"):
                bridge.ask(session, "hola", threading.Event())
            send.assert_not_called()
            self.assertFalse(session.ready)

    @patch("vectoria.providers.terminal_bridge.resolve_command", return_value=None)
    def test_ensure_open_rejects_missing_command(self, _resolve):
        bridge = TerminalBridge()
        with self.assertRaises(RuntimeError):
            bridge.ensure_open("chatgpt", "codex-cli", "Codex")

    @patch("vectoria.providers.terminal_bridge.is_windows", return_value=False)
    @patch("vectoria.providers.terminal_bridge.resolve_command", return_value="/usr/bin/claude")
    @patch("vectoria.providers.terminal_bridge.shutil.which", return_value="/usr/bin/kitty")
    @patch("vectoria.providers.terminal_bridge.subprocess.Popen")
    def test_each_project_folder_gets_its_own_terminal(self, popen, _which, _resolve, _win):
        popen.return_value = fake_popen()
        bridge = TerminalBridge()
        first = bridge.ensure_open("claude", "claude-cli", "Claude Code", cwd=str(Path.home()))
        second = bridge.ensure_open("claude", "claude-cli", "Claude Code", cwd=os.path.abspath(os.sep))
        self.assertIsNot(first, second)
        self.assertEqual(popen.call_args.kwargs["cwd"], os.path.abspath(os.sep))

    @patch("vectoria.providers.terminal_bridge.is_windows", return_value=False)
    @patch("vectoria.providers.terminal_bridge._kill_group")
    @patch("vectoria.providers.terminal_bridge.resolve_command", return_value="/usr/bin/claude")
    @patch("vectoria.providers.terminal_bridge.shutil.which", return_value="/usr/bin/kitty")
    @patch("vectoria.providers.terminal_bridge.subprocess.Popen")
    def test_new_model_reopens_the_terminal_unless_busy(self, popen, _which, _resolve, kill, _win):
        popen.return_value = fake_popen()
        bridge = TerminalBridge()
        first = bridge.ensure_open("claude", "claude-cli", "Claude Code", model="opus")
        with first.lock:                                    # respondiendo: no se toca
            self.assertIs(bridge.ensure_open("claude", "claude-cli", "Claude Code",
                                             model="sonnet"), first)
        second = bridge.ensure_open("claude", "claude-cli", "Claude Code", model="sonnet")
        self.assertIsNot(second, first)
        kill.assert_called_once()

    @patch("vectoria.providers.terminal_bridge.SUBMIT_DELAY", 0)
    @patch("vectoria.providers.terminal_bridge._kitty_remote", return_value="")
    def test_send_pastes_the_literal_text_then_presses_enter(self, remote):
        session = MagicMock(socket_path="/no/existe.sock")
        TerminalBridge().send(session, "ruta C:\\n\nsegunda línea")
        paste, enter = remote.call_args_list
        self.assertIn("--stdin", paste.args)
        self.assertEqual(paste.kwargs["data"], "\x1b[200~ruta C:\\n\nsegunda línea\x1b[201~")
        self.assertEqual(enter.args[-1], "\\r")

    @patch("vectoria.providers.terminal_bridge._kitty_remote", return_value=None)
    def test_send_reports_a_kitty_failure(self, _remote):
        with self.assertRaises(RuntimeError):
            TerminalBridge().send(MagicMock(socket_path="/x"), "hola")

    def test_wait_for_reply_returns_the_final_answer(self):
        bridge = TerminalBridge(poll_interval=0.01, max_wait=2)
        reader = MagicMock()
        reader.poll.side_effect = [None, Reply("Hola")]
        self.assertEqual(bridge.wait_for_reply(MagicMock(), reader, threading.Event()),
                         (Reply("Hola"), False))

    def test_wait_for_reply_fails_if_the_cli_never_logs_the_message(self):
        bridge = TerminalBridge(poll_interval=0.01, match_timeout=0.03, max_wait=2)
        reader = MagicMock(matched=False)
        reader.poll.return_value = None
        with self.assertRaisesRegex(RuntimeError, "no registró"):
            bridge.wait_for_reply(MagicMock(), reader, threading.Event())

    def test_wait_for_reply_honours_cancellation(self):
        bridge = TerminalBridge(poll_interval=0.01, max_wait=2)
        cancel = threading.Event()
        cancel.set()
        self.assertEqual(bridge.wait_for_reply(MagicMock(), MagicMock(), cancel), (Reply(), True))

    @patch("vectoria.providers.terminal_bridge.is_windows", return_value=False)
    @patch("vectoria.providers.terminal_bridge._kill_group")
    @patch("vectoria.providers.terminal_bridge.resolve_command", return_value="/usr/bin/claude")
    @patch("vectoria.providers.terminal_bridge.shutil.which", return_value="/usr/bin/kitty")
    @patch("vectoria.providers.terminal_bridge.subprocess.Popen")
    def test_close_kills_the_session(self, popen, _which, _resolve, kill_group, _win):
        popen.return_value = fake_popen()
        bridge = TerminalBridge()
        bridge.ensure_open("claude", "claude-cli", "Claude Code")
        bridge.close("claude")
        kill_group.assert_called_once()
        self.assertFalse(bridge.is_open("claude"))


def claude_rows(sent):
    def answer(stop, **block):
        return {"type": "assistant", "message": {"stop_reason": stop, "content": [block]}}
    return [{"type": "user", "message": {"content": sent}},
            answer("tool_use", type="thinking", thinking="pienso"),
            answer("tool_use", type="text", text="Voy a mirar"),
            answer("tool_use", type="tool_use", name="Bash"),
            {"type": "user", "message": {"content": [{"type": "tool_result", "content": "x"}]}},
            answer("end_turn", type="text", text="Respuesta")]


def codex_rows(sent):
    def row(kind, **payload):
        return {"type": kind, "payload": payload}
    return [row("response_item", type="message", role="user",
                content=[{"type": "input_text", "text": sent}]),
            row("response_item", type="reasoning"),
            row("response_item", type="message", role="assistant", phase="commentary",
                content=[{"type": "output_text", "text": "Voy a mirar"}]),
            row("event_msg", type="task_complete", last_agent_message="Respuesta")]


def agy_rows(sent):
    return [{"type": "USER_INPUT", "content": f"<USER_REQUEST>\n{sent}\n</USER_REQUEST>\n<X/>"},
            {"type": "PLANNER_RESPONSE", "thinking": "pienso", "content": "Voy a mirar",
             "tool_calls": [{"name": "ls"}]},
            {"type": "GENERIC", "content": "salida"},
            {"type": "PLANNER_RESPONSE", "thinking": "pienso", "content": "Respuesta"}]


class ContextOnceTest(unittest.TestCase):
    def test_context_is_resent_only_when_it_changes_or_the_conversation_does(self):
        bridge = TerminalBridge()
        session = MagicMock(ready=True, context={}, log="", lock=threading.Lock())
        sent: list[str] = []
        log = ["a"]

        def reader(_profile, text):
            sent.append(text)
            return MagicMock(matched=True, path=log[0])

        def ask(context):
            bridge.ask(session, "hola", threading.Event(), context)

        with patch("vectoria.providers.terminal_bridge.ReplyReader", side_effect=reader), \
             patch.object(bridge, "send"), \
             patch.object(bridge, "wait_for_reply", return_value=(Reply("ok"), False)):
            ask({"agent": "rol", "memory": "m1"})
            ask({"agent": "rol", "memory": "m1"})
            ask({"agent": "rol", "memory": "m2"})
            log[0] = "b"                                     # /new en la terminal
            ask({"agent": "rol", "memory": "m2"})
            ask({"agent": "rol", "memory": "m2"})
        self.assertEqual(sent[0], "rol\n\nm1\n\nPetición de Daniel:\nhola")
        self.assertEqual(sent[1], "hola")
        self.assertEqual(sent[2], "m2\n\nPetición de Daniel:\nhola")
        self.assertEqual(sent[3], "hola")
        self.assertEqual(sent[4], "rol\n\nm2\n\nPetición de Daniel:\nhola")

    def test_ask_supports_empty_heading_and_strips_escape_before_matching(self):
        bridge = TerminalBridge()
        session = MagicMock(ready=True, context={}, log="", lock=threading.Lock())
        matched: list[str] = []
        sent_to_kitty: list[str] = []

        def reader(_profile, text):
            matched.append(text)
            return MagicMock(matched=True, path="a")

        with patch("vectoria.providers.terminal_bridge.ReplyReader", side_effect=reader), \
             patch.object(bridge, "send", side_effect=lambda _s, t: sent_to_kitty.append(t)), \
             patch.object(bridge, "wait_for_reply", return_value=(Reply("ok"), False)):
            bridge.ask(session, "Mensaje \x1b[31mrojo", threading.Event(), {"agent": "rol"},
                       heading="")
        self.assertEqual(matched, ["rol\n\nMensaje [31mrojo"])
        self.assertEqual(sent_to_kitty, ["rol\n\nMensaje [31mrojo"])


class ReplyReaderTest(unittest.TestCase):
    CASES = [("claude", claude_rows, "s.jsonl"), ("codex", codex_rows, "rollout-1.jsonl"),
             ("agy", agy_rows, "transcript_full.jsonl")]

    def test_returns_only_the_final_answer_of_the_matching_session(self):
        for profile, rows, name in self.CASES:
            with self.subTest(profile), tempfile.TemporaryDirectory() as tmp:
                folder = Path(tmp)
                with patch("vectoria.providers.terminal_replies.log_pattern",
                           return_value=os.path.join(tmp, "*.jsonl")):
                    old = folder / f"old-{name}"           # historial previo: se ignora
                    old.write_text("".join(json.dumps(r) + "\n" for r in rows("hola\nmundo")))
                    reader = ReplyReader(profile, "hola\nmundo")
                    self.assertIsNone(reader.poll())
                    (folder / f"ajeno-{name}").write_text(
                        "".join(json.dumps(r) + "\n" for r in rows("otro mensaje")))
                    self.assertIsNone(reader.poll())
                    lines = [json.dumps(r) + "\n" for r in rows("hola\nmundo")]
                    log = folder / name
                    log.write_text("".join(lines[:-1]) + lines[-1][:10])   # línea a medias
                    self.assertIsNone(reader.poll())
                    self.assertTrue(reader.matched)
                    with log.open("a") as f:
                        f.write(lines[-1][10:])
                    reply = reader.poll()
                    if profile != "codex":
                        self.assertIsNone(reply)           # una consulta de margen
                        reply = reader.poll()
                    self.assertEqual(reply, Reply("Respuesta"))

    def test_reports_only_turn_usage_and_deduplicates_cache(self):
        from vectoria.providers.base import Usage

        claude = {"type": "assistant", "requestId": "a", "message": {"id": "a", "usage": {
            "input_tokens": 11, "output_tokens": 7,
            "cache_read_input_tokens": 25, "cache_creation_input_tokens": 13}}}
        codex = {"type": "token_usage_record", "payload": {"turn_token_usage": {
            "input_tokens": 51, "output_tokens": 12, "cached_input_tokens": 20},
            "thread_token_usage": {"input_tokens": 400, "output_tokens": 400}}}
        for profile, rows, expected in [
            ("claude", [claude, claude], Usage(49, 7, 25, 13)),
            ("codex", [codex, codex], Usage(51, 12, 20)),
            ("agy", [{"type": "PLANNER_RESPONSE", "input_tokens": 9,
                      "output_tokens": 3, "cache_read_tokens": 4}] * 2, Usage(26, 6, 8)),
        ]:
            with self.subTest(profile), tempfile.TemporaryDirectory() as tmp:
                factory = next(factory for name, factory, _ in self.CASES if name == profile)
                transcript = factory("consulta")
                transcript[-1:-1] = rows
                with patch("vectoria.providers.terminal_replies.log_pattern",
                           return_value=os.path.join(tmp, "*.jsonl")):
                    reader = ReplyReader(profile, "consulta")
                    (Path(tmp) / "turno.jsonl").write_text(
                        "".join(json.dumps(row) + "\n" for row in transcript), encoding="utf-8")
                    reply = reader.poll() or reader.poll()
                    self.assertEqual(reply.usage, expected)


if __name__ == "__main__":
    unittest.main()
