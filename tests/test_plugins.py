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
        self.has_exec_bit = bool((skill / 'exec.md').stat().st_mode & 0o111)
        try:
            (skill / 'enlace.md').symlink_to(self.repo / 'fuera.md')
            self.has_symlinks = True
        except OSError:
            self.has_symlinks = False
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
        expected = ['SKILL.md', 'guia.txt'] if self.has_exec_bit else ['SKILL.md', 'exec.md', 'guia.txt']
        self.assertEqual(sorted(p.name for p in skill.iterdir()), expected)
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
        with patch('vectoria.plugins.importer.MAX_SOURCE_BYTES', 10):
            with self.assertRaises(ImportError):
                self.source.inspect()

    def install_skill(self, shared=True):
        choices, _ = self.source.inspect()
        return self.manager.install(self.source, [c.id for c in choices if c.kind == 'skill'],
                                    'mock', 'mock-rapido', shared=shared)

    def test_git_url_and_shorthand(self):
        for url in ('https://github.com/a/b.git', 'a/b.git', 'a/b'):
            self.assertEqual(github_url(url), ('https://github.com/a/b.git', None, ''))
        with self.assertRaises(ImportError):
            github_url('https://github.com/a/.git')

    def test_codex_catalog_with_local_objects_and_external_entry(self):
        catalog = self.repo / '.agents/plugins/marketplace.json'
        catalog.parent.mkdir(parents=True)
        catalog.write_text(json.dumps({'plugins': [
            {'name': 'uno', 'source': {'source': 'local', 'path': './skills'}},
            {'name': 'otro', 'source': {'source': 'url', 'url': 'https://example.test'}}]}))
        choices, warnings = self.source.inspect()
        self.assertEqual([(c.kind, c.name) for c in choices], [('skill', 'nota')])
        self.assertIn('origen externo omitido', '\n'.join(warnings))
        catalog.write_text(json.dumps({'plugins': [
            {'source': {'source': 'local', 'path': './../escape'}}]}))
        with self.assertRaises(ImportError):
            self.source.inspect()

    def test_large_unselected_resources_do_not_break_discovery(self):
        (self.repo / 'dictionary.txt').write_text('x' * (2 * 1024 * 1024))
        choices, _ = self.source.inspect()
        self.assertEqual(len(choices), 3)
        self.install_skill()

    def test_update_local_keeps_identity_and_selection(self):
        ident = self.install_skill()
        source = self.repo / 'skills/nota'
        (source / 'guia.txt').write_text('segunda versión')
        (source / 'nuevo.md').write_text('nuevo recurso')
        self.manager.update(ident)
        self.assertEqual((paths.skills_dir() / 'nota/guia.txt').read_text(), 'segunda versión')
        self.assertTrue((paths.skills_dir() / 'nota/nuevo.md').exists())
        self.assertEqual([r['id'] for r in self.manager.installed()], [ident])
        self.assertFalse((paths.agents_dir() / 'lector').exists())
        self.assertEqual(self.mcp.servers(), {})
        self.manager.remove(ident)

    def test_update_conflicts_and_missing_components_preserve_installation(self):
        ident = self.install_skill()
        dest = paths.skills_dir() / 'nota/guia.txt'
        dest.write_text('personal')
        with self.assertRaises(ImportError):
            self.manager.update(ident)
        self.assertEqual(dest.read_text(), 'personal')
        dest.write_text('referencia')
        (self.repo / 'skills/nota/SKILL.md').unlink()
        with self.assertRaises(ImportError):
            self.manager.update(ident)
        self.assertTrue((paths.skills_dir() / 'nota/SKILL.md').is_file())

    def test_update_failure_restores_files_and_record(self):
        ident = self.install_skill()
        record = paths.plugins_dir() / ident / 'record.json'
        before = record.read_bytes()
        (self.repo / 'skills/nota/guia.txt').write_text('cambio')
        from vectoria.plugins import importer
        original = importer.atomic_write_text
        failed = False
        def fail_record(path, text):
            nonlocal failed
            if path == record and not failed:
                failed = True
                raise OSError('fallo de escritura simulado')
            original(path, text)
        with patch.object(importer, 'atomic_write_text', side_effect=fail_record):
            with self.assertRaises(OSError):
                self.manager.update(ident)
        self.assertEqual(record.read_bytes(), before)
        self.assertEqual((paths.skills_dir() / 'nota/guia.txt').read_text(), 'referencia')

    def test_shared_catalog_and_support_are_available_without_agent_edits(self):
        from vectoria.agents.skills import SkillRepository, SkillError
        from vectoria.agents.memory import AgentMemory
        from vectoria.agents.context import ContextBuilder
        from vectoria.agents.definition import AgentDef
        from vectoria.tools.memory_tools import ToolExecutor
        ident = self.install_skill()
        repo = SkillRepository()
        agent = AgentDef(id='lector', name='Lector', tools=['use_skill'])
        memory = AgentMemory(paths.agents_dir() / 'lector')
        self.assertIn('nota', repo.catalog([]))
        self.assertIn('nota', ContextBuilder(repo).system_prompt(agent, memory))
        executor = ToolExecutor(agent, memory, repo)
        ok, text = executor.run('use_skill', {'name': 'nota', 'path': 'guia.txt'})
        self.assertTrue(ok, text)
        self.assertIn('referencia', text)
        self.assertIn('<datos_no_confiables', text)
        for path in ('../fuera.md', '/etc/passwd', 'plugin/../record.json'):
            self.assertFalse(executor.run('use_skill', {'name': 'nota', 'path': path})[0])
        with self.assertRaises(SkillError):
            repo.read_support(repo.get('nota'), 'mal.py')
        self.assertIn('SKILL.md', repo.native_catalog([]))
        self.manager.remove(ident)
        self.assertEqual(repo.shared_names(), set())

    def test_not_shared_stays_assigned_only(self):
        from vectoria.agents.skills import SkillRepository
        self.install_skill(shared=False)
        repo = SkillRepository()
        self.assertEqual(repo.catalog([]), '')
        self.assertIn('nota', repo.catalog(['nota']))

    def test_package_resource_search_and_symlink_denial(self):
        from vectoria.agents.skills import SkillRepository, SkillError
        dictionaries = self.repo / 'dictionaries'
        dictionaries.mkdir()
        (dictionaries / 'lookup.txt').write_text('bank: banco\nreview: revisar\n')
        self.install_skill()
        repo = SkillRepository()
        skill = repo.get('nota')
        self.assertIn('2: review: revisar', repo.read_support(skill, 'plugin/dictionaries/lookup.txt', 'review'))
        target = repo.package_root('nota') / 'escape.md'
        try:
            target.symlink_to(self.repo / 'fuera.md')
        except OSError:
            return
        with self.assertRaises(SkillError):
            repo.read_support(skill, 'plugin/escape.md')

    def test_update_remote_preserves_branch_and_subdirectory(self):
        self.source.origin = 'https://github.com/a/b.git'
        self.source.locator = 'https://github.com/a/b/tree/dev/subdir'
        self.source.commit = 'primero'
        ident = self.install_skill()
        with patch.object(Source, 'github', return_value=self.source) as fetch:
            self.manager.update(ident)
        fetch.assert_called_once_with('https://github.com/a/b/tree/dev/subdir')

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
        (self.repo / 'skills/nota/guia.txt').write_text('actualización por botón')
        view.installed.setCurrentRow(0)
        view.update_btn.click()
        deadline = time.monotonic() + 5
        while not view.update_btn.isEnabled() and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(.01)
        self.assertIn('Actualizado', view.status.text())
        self.assertEqual((paths.skills_dir() / 'nota/guia.txt').read_text(), 'actualización por botón')
        view.update_all_btn.click()
        deadline = time.monotonic() + 5
        while not view.update_all_btn.isEnabled() and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(.01)
        self.assertIn('1 instalaciones actualizadas', view.status.text())
