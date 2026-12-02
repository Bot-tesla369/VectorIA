"""Lanzador de terminales kitty: sin abrir procesos reales ni red."""
import os
import sys
import unittest
from unittest.mock import MagicMock, patch

from helpers import ROOT  # noqa: F401

from vectoria.ui.terminal_launcher import PROFILES, KittyTerminalManager, native_flags


def fake_popen(pid=4242, alive=True):
    proc = MagicMock()
    proc.pid = pid
    proc.poll.return_value = None if alive else 0
    return proc


class TerminalLauncherTest(unittest.TestCase):
    def test_profiles_cover_claude_codex_and_antigravity(self):
        ids = {p for p, _, _ in PROFILES}
        self.assertEqual(ids, {"claude", "codex", "antigravity"})

    @patch.object(sys, "platform", "linux")
    @patch("vectoria.ui.terminal_launcher.resolve_command", return_value="/usr/bin/claude")
    @patch("vectoria.ui.terminal_launcher.shutil.which", return_value="/usr/bin/kitty")
    @patch("vectoria.ui.terminal_launcher.subprocess.Popen")
    def test_open_launches_kitty_with_numbered_title_and_cwd(self, popen, _which, _resolve):
        popen.return_value = fake_popen()
        manager = KittyTerminalManager()
        handle = manager.open("claude", "claude", "Claude Code", cwd="/tmp")
        self.assertEqual(handle.title, "VectorIA · Claude Code #1")
        args, kwargs = popen.call_args
        self.assertEqual(args[0], ["kitty", "--start-as=minimized", "--title",
                                   "VectorIA · Claude Code #1", "--", "/usr/bin/claude"])
        self.assertEqual(kwargs["cwd"], "/tmp" if os.path.isdir("/tmp") else os.path.expanduser("~"))
        self.assertTrue(kwargs["start_new_session"])
        second = manager.open("claude", "claude", "Claude Code")
        self.assertEqual(second.title, "VectorIA · Claude Code #2")
        self.assertEqual(len(manager.running("claude")), 2)

    def test_native_flags_pass_model_and_effort_claude_and_codex(self):
        self.assertEqual(native_flags("claude", "opus", "high"), ["--model", "opus", "--effort", "high"])
        self.assertEqual(native_flags("codex", "gpt-6.1-sol", "max"),
                         ["--model", "gpt-6.1-sol", "-c", 'model_reasoning_effort="max"'])
        self.assertEqual(native_flags("claude", "default", ""), [])
        self.assertEqual(native_flags("claude", "", "high"), ["--effort", "high"])
        # Antigravity: sin bandera verificada (G1), aunque se pida modelo/esfuerzo.
        self.assertEqual(native_flags("antigravity", "pro", "high"), [])

    @patch.object(sys, "platform", "linux")
    @patch("vectoria.ui.terminal_launcher.resolve_command", return_value="/usr/bin/claude")
    @patch("vectoria.ui.terminal_launcher.shutil.which", return_value="/usr/bin/kitty")
    @patch("vectoria.ui.terminal_launcher.subprocess.Popen")
    def test_open_forwards_model_and_effort_as_native_flags(self, popen, _which, _resolve):
        popen.return_value = fake_popen()
        manager = KittyTerminalManager()
        manager.open("claude", "claude", "Claude Code", cwd="/tmp", model="opus", effort="high")
        args, _ = popen.call_args
        self.assertEqual(args[0], ["kitty", "--start-as=minimized", "--title",
                                   "VectorIA · Claude Code #1", "--", "/usr/bin/claude",
                                   "--model", "opus", "--effort", "high"])

    @patch.object(sys, "platform", "linux")
    @patch("vectoria.ui.terminal_launcher.resolve_command", return_value="/usr/bin/claude")
    @patch("vectoria.ui.terminal_launcher.shutil.which", return_value="/usr/bin/kitty")
    @patch("vectoria.ui.terminal_launcher.subprocess.Popen")
    def test_missing_cwd_falls_back_to_home(self, popen, _which, _resolve):
        popen.return_value = fake_popen()
        manager = KittyTerminalManager()
        manager.open("claude", "claude", "Claude Code", cwd="/no/existe/esto")
        _, kwargs = popen.call_args
        self.assertNotEqual(kwargs["cwd"], "/no/existe/esto")

    @patch("vectoria.ui.terminal_launcher.resolve_command", return_value=None)
    def test_open_rejects_missing_command(self, _resolve):
        manager = KittyTerminalManager()
        with self.assertRaises(RuntimeError):
            manager.open("codex", "codex", "Codex")
        self.assertEqual(manager.handles, [])

    @patch.object(sys, "platform", "linux")
    @patch("vectoria.ui.terminal_launcher.resolve_command", return_value="/usr/bin/codex")
    @patch("vectoria.ui.terminal_launcher.shutil.which", return_value=None)
    def test_open_rejects_missing_kitty(self, _which, _resolve):
        manager = KittyTerminalManager()
        with self.assertRaises(RuntimeError):
            manager.open("codex", "codex", "Codex")

    @patch.object(sys, "platform", "linux")
    @patch("vectoria.ui.terminal_launcher.resolve_command", return_value="/usr/bin/claude")
    @patch("vectoria.ui.terminal_launcher.shutil.which", return_value="/usr/bin/kitty")
    @patch("vectoria.ui.terminal_launcher.subprocess.Popen")
    def test_running_drops_finished_handles(self, popen, _which, _resolve):
        popen.return_value = fake_popen(alive=False)
        manager = KittyTerminalManager()
        manager.open("claude", "claude", "Claude Code")
        self.assertEqual(manager.running("claude"), [])
        self.assertEqual(manager.handles, [])

    @patch.object(sys, "platform", "linux")
    @patch("vectoria.ui.terminal_launcher.resolve_command", return_value="/usr/bin/claude")
    @patch("vectoria.ui.terminal_launcher.shutil.which", return_value="/usr/bin/kitty")
    @patch("vectoria.ui.terminal_launcher.subprocess.Popen")
    @patch("vectoria.ui.terminal_launcher._kill_group")
    def test_close_all_kills_every_handle(self, kill_group, popen, _which, _resolve):
        popen.return_value = fake_popen()
        manager = KittyTerminalManager()
        manager.open("claude", "claude", "Claude Code")
        manager.open("codex", "codex", "Codex")
        manager.close_all()
        self.assertEqual(kill_group.call_count, 2)
        self.assertEqual(manager.handles, [])


if __name__ == "__main__":
    unittest.main()
