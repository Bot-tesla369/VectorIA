"""T-018: la salida del sandbox se acota mientras se captura y el contenedor se detiene.

Se usa un «podman» falso: ``run`` lanza un proceso **en su propia sesión** (como hace conmon)
que sobrevive a la muerte del cliente; solo ``rm --force`` lo detiene. Nada usa la red.
"""
from __future__ import annotations

import os
import sys
import threading
import time
import tracemalloc
import unittest
from pathlib import Path

from helpers import TempHomeTestCase, pid_alive

from vectoria.config import Settings
from vectoria.tools.sandbox import Sandbox
from vectoria.tools.workspace import Workspace, reset_command_approvals

FAKE_PODMAN = """#!{python}
import os, pathlib, signal, subprocess, sys, time

state = pathlib.Path({state!r})
args = sys.argv[1:]
if args[0] == "image":
    sys.exit(0)
if args[0] == "rm":
    name = args[-1]
    with (state / "rm.log").open("a") as fh:
        fh.write(" ".join(args) + "\\n")
    pidfile = state / (name + ".pid")
    if pidfile.exists():
        pid = int(pidfile.read_text())
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)],
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL)
        else:
            try:
                os.killpg(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        pidfile.unlink()
    sys.exit(0)
name = args[args.index("--name") + 1] if "--name" in args else "sin-nombre"
mode = args[-1]
if args[0] == "build":
    mode = "flood-exit"
if mode.startswith("flood"):
    block = b"o" * 65536
    fd1 = sys.stdout.fileno()
    fd2 = sys.stderr.fileno()
    for i in range(1600):                      # ~100 MB repartidos entre stdout y stderr
        os.write(fd1 if i % 2 else fd2, block)
    os.write(fd1, b"FINAL-DE-LA-SALIDA")
    sys.exit(0 if mode == "flood-exit" else 3)
if mode == "hang":
    kw = {{"creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)}} if sys.platform == "win32" else {{"start_new_session": True}}
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], **kw)
    (state / (name + ".pid")).write_text(str(child.pid))
    print("arrancado", flush=True)
    child.wait()
    sys.exit(137)
if mode == "orphan":                           # deja un hijo que retiene la tubería
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    (state / "orphan.pid").write_text(str(child.pid))
    print("listo", flush=True)
    sys.exit(0)
print("salida corta")
"""


def alive(pid: int) -> bool:
    return pid_alive(pid)


class SandboxLimitsTest(TempHomeTestCase):
    def setUp(self):
        super().setUp()
        self.state = self.home / "estado"
        self.state.mkdir()
        if sys.platform == "win32":
            script = self.home / "fake_podman.py"
            script.write_text(FAKE_PODMAN.format(python=sys.executable, state=str(self.state)),
                              encoding="utf-8")
            self.fake = self.home / "podman.cmd"
            self.fake.write_text(f'@echo off\n"{sys.executable}" "{script}" %*\n', encoding="utf-8")
        else:
            self.fake = self.home / "podman"
            self.fake.write_text(FAKE_PODMAN.format(python=sys.executable, state=str(self.state)),
                                 encoding="utf-8")
            self.fake.chmod(0o755)
        self.settings = Settings()
        self.settings.set("sandbox.max_output_kb", 8)
        self.sb = Sandbox(self.settings, podman=str(self.fake))

    def tearDown(self):
        for f in self.state.glob("*.pid"):
            try:
                os.kill(int(f.read_text()), 9)
            except (ProcessLookupError, ValueError):
                pass
        super().tearDown()

    def peak(self, fn):
        tracemalloc.start()
        try:
            result = fn()
            return result, tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()

    def container_pid(self, timeout=10.0) -> int:
        deadline = time.time() + timeout
        while time.time() < deadline:
            files = list(self.state.glob("vectoria-*.pid"))
            if files and files[0].read_text():
                return int(files[0].read_text())
            time.sleep(0.02)
        self.fail("el contenedor falso no arrancó")

    def assert_stopped(self, pid: int):
        deadline = time.time() + 5
        while alive(pid) and time.time() < deadline:
            time.sleep(0.02)
        self.assertFalse(alive(pid), "queda un contenedor en marcha")
        self.assertIn("--force", (self.state / "rm.log").read_text())

    def test_huge_output_is_bounded_while_capturing(self):
        res, peak = self.peak(lambda: self.sb.run("flood", self.home, timeout=60))
        self.assertEqual(res.exit_code, 3)
        self.assertFalse(res.timed_out)
        self.assertIn("truncada", res.output)
        self.assertTrue(res.output.endswith("FINAL-DE-LA-SALIDA"))   # se conserva el final
        self.assertLess(len(res.output), 9 * 1024)
        self.assertLess(peak, 4 * 1024 * 1024, f"pico de memoria {peak} bytes")

    def test_timeout_stops_the_container(self):
        t0 = time.time()
        res = self.sb.run("hang", self.home, timeout=1.0)
        self.assertTrue(res.timed_out)
        self.assertIn("arrancado", res.output)
        self.assertLess(time.time() - t0, 10)
        pidfiles = list(self.state.glob("vectoria-*.pid"))
        self.assertEqual(pidfiles, [])
        self.assertIn("vectoria-", (self.state / "rm.log").read_text())

    def test_cancel_stops_the_container(self):
        cancel = threading.Event()
        out: list = []
        th = threading.Thread(
            target=lambda: out.append(self.sb.run("hang", self.home, timeout=60, cancel=cancel)))
        th.start()
        pid = self.container_pid()
        cancel.set()
        th.join(10)
        self.assertFalse(th.is_alive())
        self.assertTrue(out[0].cancelled)
        self.assert_stopped(pid)

    def test_orphan_holding_the_pipe_does_not_block(self):
        t0 = time.time()
        res = self.sb.run("orphan", self.home, timeout=30)
        self.assertEqual(res.exit_code, 0)
        self.assertLess(time.time() - t0, 10)
        self.assertFalse(res.timed_out)

    def test_normal_run_and_flags(self):
        res = self.sb.run("echo", self.home)
        self.assertEqual((res.exit_code, res.output.strip()), (0, "salida corta"))
        self.assertFalse((self.state / "rm.log").exists())   # --rm basta si acaba bien
        a = self.sb.command_line("x", self.home, timeout=30)
        b = self.sb.command_line("x", self.home)
        self.assertNotEqual(a[a.index("--name") + 1], b[b.index("--name") + 1])
        self.assertIn("--timeout=40", a)

    def test_build_log_is_bounded(self):
        res, peak = self.peak(lambda: self.sb.build(timeout=60))
        self.assertEqual(res.exit_code, 0)
        self.assertLessEqual(len(res.output), 8000)
        self.assertTrue(res.output.endswith("FINAL-DE-LA-SALIDA"))
        self.assertLess(peak, 4 * 1024 * 1024)

    def test_workspace_command_is_cancellable(self):
        reset_command_approvals()
        wt = self.home / "wt"
        wt.mkdir()
        cancel = threading.Event()
        ws = Workspace(wt, wt, sandbox=self.sb, allowed_commands=["hang"],
                       ask=lambda *_: True, cancel=cancel)
        out: list = []
        th = threading.Thread(target=lambda: out.append(ws.run_command("hang")))
        th.start()
        pid = self.container_pid()
        cancel.set()
        th.join(10)
        self.assertFalse(th.is_alive())
        self.assertFalse(out[0][0])
        self.assertIn("detenido", out[0][1])
        self.assert_stopped(pid)


if __name__ == "__main__":
    unittest.main()
