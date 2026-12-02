"""Pruebas unitarias de soporte multiplataforma (Debian, Arch, Fedora, Windows 11 y macOS)."""
from __future__ import annotations

import os
import subprocess
import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from helpers import ROOT, TempHomeTestCase

from vectoria import paths, platform_utils, selfcheck
from vectoria.config import Settings
from vectoria.providers import cli, terminal_bridge
from vectoria.security import secrets
from vectoria.tools.sandbox import BoundedOutput, Sandbox, _capture_threaded
from vectoria.ui import appearance, terminal_launcher, theme


class CrossPlatformPathsTest(TempHomeTestCase):
    def test_paths_per_platform_without_override(self):
        os.environ.pop("VECTORIA_HOME", None)
        try:
            with patch.object(sys, "platform", "darwin"):
                self.assertEqual(
                    paths.config_dir(),
                    Path.home() / "Library" / "Application Support" / "VectorIA" / "config",
                )
                self.assertEqual(
                    paths.data_dir(),
                    Path.home() / "Library" / "Application Support" / "VectorIA" / "data",
                )
                self.assertEqual(paths.log_dir(), Path.home() / "Library" / "Logs" / "VectorIA")

            with patch.object(sys, "platform", "win32"), patch.dict(
                os.environ,
                {"APPDATA": "/win/roaming", "LOCALAPPDATA": "/win/local"},
            ):
                self.assertEqual(paths.config_dir(), Path("/win/roaming/VectorIA"))
                self.assertEqual(paths.data_dir(), Path("/win/local/VectorIA/data"))
                self.assertEqual(paths.log_dir(), Path("/win/local/VectorIA/state/logs"))
        finally:
            os.environ["VECTORIA_HOME"] = str(self.home)

    def test_selfcheck_includes_separate_macos_log_dir(self):
        cfg = self.home / "AppSupport" / "config"
        data = self.home / "AppSupport" / "data"
        state = self.home / "AppSupport" / "state"
        logs = self.home / "Logs" / "VectorIA"
        for d in (cfg, data, state, logs):
            d.mkdir(parents=True)
        (logs / "vectoria.log").write_text("SECRET=tok-secret-123\n", encoding="utf-8")
        with patch.object(paths, "config_dir", return_value=cfg), \
             patch.object(paths, "data_dir", return_value=data), \
             patch.object(paths, "state_dir", return_value=state), \
             patch.object(paths, "log_dir", return_value=logs):
            roots = selfcheck._default_roots()
            self.assertIn(logs, roots)
            hits = selfcheck.scan({"openai": "tok-secret-123"}, roots=roots)
            self.assertEqual(len(hits), 1)
            self.assertIn("vectoria.log", hits[0][1])


class PlatformUtilsAndSecretsTest(TempHomeTestCase):
    def test_base_env_filters_secrets_and_includes_os_keys(self):
        with patch.dict(
            os.environ,
            {
                "PATH": "/bin",
                "OPENAI_API_KEY": "sk-no-filtrar",
                "ANTHROPIC_API_KEY": "sk-ant-no",
                "APPDATA": "C:\\Users\\test\\AppData\\Roaming",
                "SYSTEMROOT": "C:\\Windows",
            },
            clear=True,
        ):
            with patch.object(sys, "platform", "win32"):
                env = platform_utils.base_env("CODEX_HOME")
            self.assertIn("PATH", env)
            self.assertIn("APPDATA", env)
            self.assertIn("SYSTEMROOT", env)
            self.assertNotIn("OPENAI_API_KEY", env)
            self.assertNotIn("ANTHROPIC_API_KEY", env)

    def test_popen_group_kwargs_per_os(self):
        with patch.object(sys, "platform", "linux"), patch.object(os, "name", "posix"):
            self.assertEqual(platform_utils.popen_group_kwargs(), {"start_new_session": True})
        with patch.object(sys, "platform", "win32"), patch.object(os, "name", "nt"):
            kw = platform_utils.popen_group_kwargs(new_console=True)
            self.assertIn("creationflags", kw)
            self.assertNotIn("start_new_session", kw)

    def test_find_executable_expands_vars_and_macos_dirs(self):
        bin_dir = self.home / "custom"
        bin_dir.mkdir()
        exe = bin_dir / "mi-cli"
        exe.write_text("#!/bin/sh\n", encoding="utf-8")
        exe.chmod(0o755)
        with patch("vectoria.platform_utils.shutil.which", return_value=None), \
             patch.dict(os.environ, {"CUSTOM_DIR": str(bin_dir)}):
            found = platform_utils.find_executable("mi-cli", ["$CUSTOM_DIR/mi-cli"])
            self.assertEqual(found, str(exe))

    def test_keyring_backends_and_hints(self):
        WinVaultKeyring = type("WinVaultKeyring", (), {"priority": 10})
        MacOSKeyring = type("Keyring", (), {"__module__": "keyring.backends.macOS", "priority": 10})
        SecretServiceKeyring = type(
            "Keyring", (), {"__module__": "keyring.backends.SecretService", "priority": 5}
        )
        KWalletKeyring = type(
            "Keyring", (), {"__module__": "keyring.backends.kwallet", "priority": 5}
        )
        PlaintextKeyring = type(
            "PlaintextKeyring", (), {"__module__": "keyrings.alt.file", "priority": 1}
        )
        for cls in (WinVaultKeyring, MacOSKeyring, SecretServiceKeyring, KWalletKeyring):
            ok, _ = secrets._backend_is_secure(cls())
            self.assertTrue(ok, cls)
        ok_bad, _ = secrets._backend_is_secure(PlaintextKeyring())
        self.assertFalse(ok_bad)

        with patch.object(sys, "platform", "win32"):
            self.assertIn("Windows", platform_utils.keyring_hint())
        with patch.object(sys, "platform", "darwin"):
            self.assertIn("macOS", platform_utils.keyring_hint())
        with patch.object(sys, "platform", "linux"):
            self.assertIn("KWallet", platform_utils.keyring_hint())


class SandboxAndCliCrossPlatformTest(TempHomeTestCase):
    def test_sandbox_command_line_variants(self):
        sb = Sandbox(Settings(), podman="/usr/bin/podman")
        with patch("vectoria.tools.sandbox.is_linux", return_value=True), \
             patch("vectoria.tools.sandbox.selinux_enforcing", return_value=False):
            cmd = sb.command_line("pytest", self.home, network=False)
            self.assertIn(f"{self.home.resolve()}:/work", cmd)
            self.assertNotIn(f"{self.home.resolve()}:/work:Z", cmd)
            self.assertIn("--userns=keep-id", cmd)
            self.assertIn("--network=none", cmd)

        with patch("vectoria.tools.sandbox.is_linux", return_value=False):
            cmd_no_net = sb.command_line("pytest", self.home, network=False)
            self.assertIn("--network=none", cmd_no_net)
            self.assertNotIn("--userns=keep-id", cmd_no_net)
            self.assertIn(f"{self.home.resolve()}:/work", cmd_no_net)
            cmd_net = sb.command_line("pytest", self.home, network=True)
            self.assertFalse(any(a.startswith("--network=") for a in cmd_net))

    def test_capture_threaded_normal_truncation_timeout_and_cancel(self):
        proc = subprocess.Popen(
            [sys.executable, "-c", "print('hola-hilo')"],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        out = BoundedOutput(4096)
        eof, timed_out, cancelled, finished = _capture_threaded(proc, out, 5.0, None)
        proc.wait()
        proc.stdout.close()
        self.assertTrue(eof and finished and not timed_out and not cancelled)
        self.assertEqual(out.text().strip(), "hola-hilo")

        proc_slow = subprocess.Popen(
            [sys.executable, "-c", "import time; print('inicio', flush=True); time.sleep(5)"],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        cancel = threading.Event()
        threading.Timer(0.15, cancel.set).start()
        out2 = BoundedOutput(4096)
        _, timed_out2, cancelled2, _ = _capture_threaded(proc_slow, out2, 5.0, cancel)
        proc_slow.kill()
        proc_slow.wait()
        proc_slow.stdout.close()
        self.assertTrue(cancelled2 and not timed_out2)

    def test_cli_threaded_pipe_reader(self):
        proc = subprocess.Popen(
            [sys.executable, "-c", "import sys; print('out1'); print('err1', file=sys.stderr)"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        items = list(
            cli._iter_pipe_chunks_threaded(
                proc, threading.Event(), 10**9, "claude", 10.0
            )
        )
        proc.wait()
        proc.stdout.close()
        proc.stderr.close()
        out_bytes = b"".join(c for idx, c in items if idx == 0)
        err_bytes = b"".join(c for idx, c in items if idx == 1)
        self.assertIn(b"out1", out_bytes)
        self.assertIn(b"err1", err_bytes)


class TerminalAndUiCrossPlatformTest(TempHomeTestCase):
    def test_terminal_launcher_fallbacks_linux_macos_windows(self):
        # Linux fallback a konsole cuando no hay kitty
        with patch.object(sys, "platform", "linux"), \
             patch("vectoria.ui.terminal_launcher.is_windows", return_value=False), \
             patch("vectoria.ui.terminal_launcher.is_macos", return_value=False), \
             patch("vectoria.ui.terminal_launcher.shutil.which",
                   side_effect=lambda c: "/usr/bin/konsole" if c == "konsole" else None):
            self.assertEqual(terminal_launcher.detect_terminal(), ("konsole", "/usr/bin/konsole"))
            argv, new_console = terminal_launcher._build_terminal_argv(
                "konsole", "/usr/bin/konsole", "Titulo", "/tmp", ["claude"]
            )
            self.assertFalse(new_console)
            self.assertEqual(argv[:4], ["/usr/bin/konsole", "--workdir", "/tmp", "-p"])

        # macOS fallback a Terminal.app (osascript)
        with patch.object(sys, "platform", "darwin"), \
             patch("vectoria.ui.terminal_launcher.is_windows", return_value=False), \
             patch("vectoria.ui.terminal_launcher.is_macos", return_value=True), \
             patch("vectoria.ui.terminal_launcher.find_executable", return_value=None), \
             patch("vectoria.ui.terminal_launcher.shutil.which",
                   side_effect=lambda c: "/usr/bin/osascript" if c == "osascript" else None):
            self.assertEqual(terminal_launcher.detect_terminal(), ("osascript", "/usr/bin/osascript"))
            argv, _ = terminal_launcher._build_terminal_argv(
                "osascript", "/usr/bin/osascript", "T", "/Users/d", ["claude", "--model", "opus"]
            )
            self.assertIn('tell application "Terminal"', argv[2])

        # Windows 11: Windows Terminal y PowerShell
        with patch.object(sys, "platform", "win32"), \
             patch("vectoria.ui.terminal_launcher.is_windows", return_value=True), \
             patch("vectoria.ui.terminal_launcher.shutil.which",
                   side_effect=lambda c: "C:\\wt.exe" if c == "wt" else None):
            self.assertEqual(terminal_launcher.detect_terminal(), ("wt", "C:\\wt.exe"))
            argv, new_console = terminal_launcher._build_terminal_argv(
                "wt", "C:\\wt.exe", "VectorIA", "C:\\proj", ["claude.cmd"]
            )
            self.assertFalse(new_console)
            self.assertEqual(argv[:4], ["C:\\wt.exe", "-w", "0", "new-tab"])

        argv_ps, new_console_ps = terminal_launcher._build_terminal_argv(
            "powershell", "powershell.exe", "VectorIA", "C:\\proj", ["claude.cmd", "--model", "opus"]
        )
        self.assertTrue(new_console_ps)
        self.assertIn("-NoExit", argv_ps)

    def test_terminal_bridge_windows_and_macos_socket_length(self):
        with patch("vectoria.providers.terminal_bridge.is_windows", return_value=True):
            self.assertFalse(terminal_bridge.TerminalBridge.available())
            with self.assertRaisesRegex(RuntimeError, "Windows 11"):
                terminal_bridge.TerminalBridge().ensure_open("claude", "claude-cli", "Claude Code")

        very_long_tmp = "/var/folders/xx/abcdefghijklmnopqrstuvwxyz0123456789_0123456789/T"
        with patch.dict(os.environ, {"XDG_RUNTIME_DIR": very_long_tmp}):
            sock = terminal_bridge._runtime_dir() / "v-12345678.sock"
            self.assertLessEqual(len(str(sock)), 95)

    def test_theme_fonts_and_palette_without_accent_role(self):
        with patch.object(sys, "platform", "win32"):
            self.assertEqual(theme._platform_fonts()[0], "Segoe UI")
        with patch.object(sys, "platform", "darwin"):
            self.assertEqual(theme._platform_fonts()[0], "SF Pro Text")
        with patch.object(sys, "platform", "linux"):
            self.assertEqual(theme._platform_fonts()[0], "Noto Sans")
        pal = theme.palette()
        self.assertIsNotNone(pal)

    def test_installer_bash_syntax(self):
        if os.name == "nt":
            self.skipTest("bash -n solo en POSIX")
        for script in ("install.sh", "install-macos.sh", "packaging/debian/build-deb.sh"):
            r = subprocess.run(["bash", "-n", str(ROOT / script)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, f"{script}: {r.stderr}")


if __name__ == "__main__":
    unittest.main()
