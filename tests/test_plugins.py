"""Importación sin red, sin ejecución y con conservación de datos ajenos."""
import json
import os
from pathlib import Path
from unittest.mock import patch

from helpers import TempHomeTestCase
from vectoria import paths
from vectoria.plugins.importer import Source, PluginManager, ImportError, github_url
from vectoria.mcp.manager import McpManager
from vectoria.security.secrets import MemorySecretStore
from vectoria.store import Store
from vectoria.agents.definition import parse


class PluginTest(TempHomeTestCase):
    def setUp(self):
        super().setUp()
        paths.ensure_dirs()
        self.store = Store()
        self.addCleanup(self.store.close)
        self.mcp = McpManager(MemorySecretStore(), self.store)
        self.addCleanup(self.mcp.shutdown)
        self.manager = PluginManager(self.mcp)
        self.repo = self.home / 'fixture'
        self.repo.mkdir()
        skill = self.repo / 'skills' / 'nota'
        skill.mkdir(parents=True)
        (skill / 'SKILL.md').write_text('---\nname: nota\ndescription: prueba\n---\nSolo datos.\n')
        (skill / 'guia.txt').write_text('referencia')
        (skill / 'mal.py').write_text('raise RuntimeError("NO EJECUTAR")')
        (skill / 'exec.md').write_text('ejecutable')
        (skill / 'exec.md').chmod(0o755)
        (skill / 'enlace.md').symlink_to(self.repo / 'fuera.md')
        (self.repo / 'fuera.md').write_text('no copiar')
        (self.repo / 'agents').mkdir()
        (self.repo / 'agents' / 'lector.md').write_text('---\ntools: Bash\nmodel: peligroso\n---\nLee notas.')
        (self.repo / '.mcp.json').write_text(json.dumps({'mcpServers': {'lectura': {'command': 'no-ejecutar'}}}))
        self.source = Source.folder(self.repo)

    def test_install_preview_permissions_and_remove(self):
        choices, warnings = self.source.inspect()
        self.assertEqual({c.kind for c in choices}, {'skill', 'agent', 'mcp'})
        self.assertIn('mal.py', '\n'.join(warnings))
        with patch('subprocess.Popen', side_effect=AssertionError('no procesos al importar')):
            ident = self.manager.install(self.source, [c.id for c in choices], 'mock', 'mock-rapido')
        skill = paths.skills_dir() / 'nota'
        self.assertEqual(sorted(p.name for p in skill.iterdir()), ['SKILL.md', 'guia.txt'])
        agent, _ = parse((paths.agents_dir() / 'lector/AGENT.md').read_text())
        self.assertEqual(agent.provider, 'mock')
        self.assertIn('<datos_no_confiables', agent.instructions)
        self.assertEqual(agent.permissions.write, 'none')
        self.assertEqual(agent.permissions.commands, 'none')
        self.assertNotIn('run_command', agent.tools)
        self.assertFalse(self.mcp.is_active('lectura'))
        self.assertEqual(self.manager.installed()[0]['id'], ident)
        (paths.skills_dir() / 'ajena').mkdir()
        self.manager.remove(ident)
        self.assertFalse(skill.exists())
        self.assertFalse((paths.agents_dir() / 'lector').exists())
        self.assertTrue((paths.skills_dir() / 'ajena').exists())
        self.assertEqual(self.mcp.servers(), {})
        self.assertEqual(self.manager.installed(), [])
        self.assertTrue(list((paths.plugins_dir() / '.papelera').iterdir()))

    def test_invalid_urls_never_launch_git(self):
        with patch('subprocess.Popen', side_effect=AssertionError('no ejecutar')):
            for url in ('file:///tmp/repo', 'git@github.com:a/b', 'https://evil.test/a/b',
                        'https://github.com.evil/a/b', 'https://user@github.com/a/b',
                        'https://github.com/a/b/tree/main/../fuera'):
                with self.subTest(url=url), self.assertRaises(ImportError):
                    Source.github(url)
        self.assertEqual(github_url('https://github.com/a/b/tree/main/skills'),
                         ('https://github.com/a/b.git', 'main', 'skills'))

    def test_conflict_does_not_overwrite_or_install_other_components(self):
        folder = paths.skills_dir() / 'nota'
        folder.mkdir()
        (folder / 'personal.txt').write_text('conservar')
        choices, _ = self.source.inspect()
        with self.assertRaises(ImportError):
            self.manager.install(self.source, [c.id for c in choices], 'mock', 'm')
        self.assertEqual((folder / 'personal.txt').read_text(), 'conservar')
        self.assertFalse((paths.agents_dir() / 'lector').exists())
        self.assertEqual(self.manager.installed(), [])

    def test_modified_owned_file_is_preserved(self):
        choices, _ = self.source.inspect()
        ident = self.manager.install(self.source, [c.id for c in choices if c.kind == 'skill'], 'mock', 'm')
        p = paths.skills_dir() / 'nota/guia.txt'
        p.write_text('edición personal')
        with self.assertRaises(ImportError):
            self.manager.remove(ident)
        self.assertEqual(p.read_text(), 'edición personal')

    def test_marketplace_containment_and_local_plugins(self):
        (self.repo / '.claude-plugin').mkdir()
        market = self.repo / '.claude-plugin/marketplace.json'
        market.write_text(json.dumps({'plugins': [{'name': 'uno', 'source': './skills'}]}))
        choices, warnings = self.source.inspect()
        self.assertEqual([c.kind for c in choices], ['skill'])
        self.assertIn('Marketplace: uno', warnings)
        market.write_text(json.dumps({'plugins': [{'name': 'escape', 'source': './../otro'}]}))
        with self.assertRaises(ImportError):
            self.source.inspect()

    def test_inline_manifest_mcp_inactive_and_hooks_ignored(self):
        (self.repo / '.mcp.json').unlink()
        (self.repo / '.claude-plugin').mkdir()
        (self.repo / '.claude-plugin/plugin.json').write_text(json.dumps({
            'name': 'uno', 'mcpServers': {'inline': {'command': 'no-ejecutar'}},
            'hooks': {'Stop': [{'command': 'no-ejecutar'}]}}))
        choices, warnings = self.source.inspect()
        self.assertIn('hooks omitido', '\n'.join(warnings))
        ident = self.manager.install(self.source, [c.id for c in choices if c.kind == 'mcp'], 'mock', 'm')
        self.assertIn('inline', self.mcp.servers())
        self.assertFalse(self.mcp.is_active('inline'))
        self.manager.remove(ident)

    def test_oversized_input_rejected(self):
        with patch('vectoria.plugins.importer.MAX_BYTES', 10):
            with self.assertRaises(ImportError):
                self.source.inspect()

    def test_preview_and_install_async(self):
        import time
        from PyQt6.QtWidgets import QApplication
        from PyQt6.QtCore import Qt
        from vectoria.ui.views.plugins import PluginsView
        global _plugins_app
        _plugins_app = QApplication.instance() or QApplication([])
        app = _plugins_app
        view = PluginsView(self.manager, lambda: ('mock', 'mock-rapido'))
        view.show()
        self.addCleanup(view.close)
        view.inspect(str(self.repo), local=True)
        deadline = time.monotonic() + 5
        while not view.fetch_btn.isEnabled() and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(.01)
        self.assertEqual(view.components.count(), 3)
        for i in range(view.components.count()):
            view.components.item(i).setCheckState(Qt.CheckState.Checked)
        view.install()
        deadline = time.monotonic() + 5
        while not view.install_btn.isEnabled() and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(.01)
        self.assertEqual(view.installed.count(), 1, view.status.text())
