"""Utilidades comunes de los tests."""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


class TempHomeTestCase(unittest.TestCase):
    """Redirige todas las rutas de VectorIA a una carpeta temporal."""

    def setUp(self) -> None:
        super().setUp()
        self.home = Path(tempfile.mkdtemp(prefix="vectoria-test-"))
        self._old_home = os.environ.get("VECTORIA_HOME")
        os.environ["VECTORIA_HOME"] = str(self.home)

    def tearDown(self) -> None:
        if self._old_home is None:
            os.environ.pop("VECTORIA_HOME", None)
        else:
            os.environ["VECTORIA_HOME"] = self._old_home
        shutil.rmtree(self.home, ignore_errors=True)
        super().tearDown()
