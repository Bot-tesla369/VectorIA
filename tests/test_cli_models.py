"""Catálogos de modelos y esfuerzo de los CLI, sin abrir binarios ni usar datos reales."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from helpers import ROOT  # noqa: F401

from vectoria.providers import cli_models
from vectoria.providers.cli import native_flags

AGY = """Fetching available models...
gemini-4-neon-high\tGemini 4 Neon (High)
gemini-4-neon-low\tGemini 4 Neon (Low)
gemini-pro-orchestrator\tOrchestrator (Carbon)
"""


class CliModelsTest(unittest.TestCase):
    def test_agy_groups_effort_variants_and_builds_the_model_flag(self):
        neon, orchestrator = cli_models.parse_agy(AGY)
        self.assertEqual((neon.id, neon.label, neon.efforts),
                         ("gemini-4-neon", "Gemini 4 Neon", ("low", "high")))
        self.assertEqual((orchestrator.label, orchestrator.efforts),
                         ("Orchestrator (Carbon)", ()))
        with patch.object(cli_models, "_agy", return_value=[neon, orchestrator]):
            self.assertEqual(native_flags("agy", "gemini-4-neon", "high"),
                             ["--model", "gemini-4-neon-high"])
            self.assertEqual(native_flags("agy", "gemini-pro-orchestrator", "high"),
                             ["--model", "gemini-pro-orchestrator"])
        with patch.object(cli_models, "_agy", return_value=[]):
            self.assertEqual(native_flags("agy", "gemini-4-neon", "low"),
                             ["--model", "gemini-4-neon-low"])
            self.assertEqual(native_flags("agy", "gemini-4-neon-low", "high"),
                             ["--model", "gemini-4-neon-low"])
        self.assertEqual(native_flags("agy", "default", ""), [])
        self.assertEqual(native_flags("agy", "mock-rapido", "low"), [])

    def test_claude_and_codex_read_their_public_caches(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp) / "cache" / "model-catalog"
            cache.mkdir(parents=True)
            (cache / "x-cc.json").write_text(json.dumps({"catalog": {"config": {"models": [
                {"id": "claude-a", "name": "A", "thinking": {"effort_options": [{"id": "low"}]}},
                {"id": "claude-b", "name": "B", "thinking": {"type": "none"}}]}}}))
            (Path(tmp) / "models_cache.json").write_text(json.dumps({"models": [
                {"slug": "gpt-a", "display_name": "GPT A", "visibility": "list",
                 "supported_reasoning_levels": [{"effort": "ultra"}]}]}))
            with patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": tmp, "CODEX_HOME": tmp}):
                claude = cli_models.catalog("claude-cli")
                codex = cli_models.catalog("codex-cli")
        self.assertEqual([(m.id, m.efforts) for m in claude[1:]],
                         [("claude-a", ("low",)), ("claude-b", ())])
        self.assertEqual([(m.label, m.efforts) for m in codex[1:]], [("GPT A", ("ultra",))])


if __name__ == "__main__":
    unittest.main()
