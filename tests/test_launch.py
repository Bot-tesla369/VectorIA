"""Lanzador, instancia única y reinicio para ver cambios."""
from __future__ import annotations

import os
import shutil
import subprocess
import unittest

from helpers import ROOT, TempHomeTestCase

from vectoria.app import socket_name
from vectoria.ui.reload import import_error, source_stamp


class ReloadTest(TempHomeTestCase):
    def copy_code(self):
        dst = self.home / "copia"
        shutil.copytree(ROOT / "vectoria", dst / "vectoria",
                        ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copyfile(ROOT / "main.py", dst / "main.py")
        return dst

    def test_stamp_changes_on_edit_and_new_file(self):
        dst = self.copy_code()
        before = source_stamp(dst)
        (dst / "vectoria" / "nuevo.py").write_text("x = 1\n")
        self.assertNotEqual(source_stamp(dst), before)

    def test_half_written_code_is_not_restarted_into(self):
        dst = self.copy_code()
        self.assertIsNone(import_error(dst))
        (dst / "vectoria" / "app.py").write_text("def roto(:\n")
        self.assertIn("Error", import_error(dst))

    def test_tests_use_their_own_instance(self):
        mine = socket_name()
        old = os.environ.pop("VECTORIA_HOME")
        try:
            self.assertEqual(socket_name(), "vectoria-single-instance")
        finally:
            os.environ["VECTORIA_HOME"] = old
        self.assertNotEqual(mine, "vectoria-single-instance")


class LauncherTest(TempHomeTestCase):
    @unittest.skipIf(os.name == "nt", "install.sh es un lanzador POSIX")
    def test_launcher_explains_a_moved_folder(self):
        app = self.home / "app"
        shutil.copytree(ROOT / "assets", app / "assets")
        shutil.copyfile(ROOT / "install.sh", app / "install.sh")
        (app / "main.py").write_text("print('hola')\n")
        fake = self.home / "usuario"
        env = {"HOME": str(fake), "PATH": os.environ["PATH"]}
        subprocess.run(["bash", str(app / "install.sh")], env=env, check=True,
                       capture_output=True, timeout=60)
        launcher = fake / ".local/bin/vectoria"
        ok = subprocess.run([str(launcher)], env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(ok.stdout.strip(), "hola")
        (app / "main.py").unlink()
        env_quiet = {"HOME": str(fake), "PATH": str(self._bash_only())}
        r = subprocess.run([str(launcher)], env=env_quiet, capture_output=True, text=True,
                           timeout=30)
        self.assertEqual(r.returncode, 1)
        self.assertIn("install.sh", r.stderr)

    def _bash_only(self):
        """PATH sin kdialog ni notify-send: la prueba no abre ventanas."""
        bin_dir = self.home / "bin"
        bin_dir.mkdir(exist_ok=True)
        link = bin_dir / "bash"
        if not link.exists():
            os.symlink(shutil.which("bash"), link)
        return bin_dir


if __name__ == "__main__":
    unittest.main()
