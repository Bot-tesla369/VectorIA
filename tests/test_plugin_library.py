"""Biblioteca local, ZIP y accesos universales: sin red ni cuentas reales."""
import json
import stat
import zipfile
from pathlib import Path
from unittest.mock import patch

from helpers import TempHomeTestCase
from vectoria import paths
from vectoria.agents.skills import SkillRepository, SkillError
from vectoria.agents.invocations import expand, names, set_alias
from vectoria.plugins.importer import Source, ImportError
from vectoria.plugins.importer import PluginManager
from vectoria.mcp.manager import McpManager
from vectoria.security.secrets import MemorySecretStore
from vectoria.store import Store


class InvocationTest(TempHomeTestCase):
    def test_explicit_skill_alias_and_unknown_name(self):
        paths.ensure_dirs()
        repo = SkillRepository()
        repo.create('plugin', 'Crea plugins', 'Instrucción local de ejemplo')
        set_alias('creador-plugin', 'plugin', repo)
        text, selected = expand('Usa //creador-plugin para preparar un plugin.', repo)
        self.assertEqual(selected, ['plugin'])
        self.assertIn('<datos_no_confiables', text)
        self.assertIn('Instrucción local de ejemplo', text)
        self.assertIn('creador-plugin', names(repo))
        self.assertEqual(expand('https://example.test // sin nombre', repo)[1], [])
        with self.assertRaises(SkillError):
            expand('//inexistente haz algo', repo)
        repo.create('otro', 'Otro ejemplo', 'Otra skill')
        with self.assertRaises(SkillError):
            set_alias('creador-plugin', 'otro', repo)

    def test_zip_rejects_escape_symlink_and_size(self):
        file = self.home / 'plugin.zip'
        for entry in ('../fuera.md', '/tmp/fuera.md', 'C:\\fuera.md'):
            with zipfile.ZipFile(file, 'w') as archive:
                archive.writestr(entry, 'no escribir')
            with self.assertRaises(ImportError):
                Source.archive(file)
        info = zipfile.ZipInfo('enlace')
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        with zipfile.ZipFile(file, 'w') as archive:
            archive.writestr(info, '/etc/passwd')
        with self.assertRaises(ImportError):
            Source.archive(file)
        with zipfile.ZipFile(file, 'w') as archive:
            archive.writestr('texto.txt', 'mucho texto')
        with patch('vectoria.plugins.importer.MAX_SOURCE_BYTES', 3):
            with self.assertRaises(ImportError):
                Source.archive(file)
        self.assertFalse((self.home / 'fuera.md').exists())


class LibraryTest(TempHomeTestCase):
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
        self.source = Source.folder(self.repo)

    def test_packages_are_distinct_and_zip_roundtrip_is_declarative(self):
        # Dos paquetes con su propia carpeta en un marketplace.
        source_root = self.repo
        for name in ('uno', 'dos'):
            folder = source_root / 'plugins' / name
            skill = folder / 'skills' / name
            skill.mkdir(parents=True)
            (folder / 'plugin.json').write_text(json.dumps({'name': name, 'description': 'Ejemplo'}))
            (skill / 'SKILL.md').write_text(f'---\nname: {name}\ndescription: Ejemplo\n---\nTexto.')
            (folder / 'scripts').mkdir()
            (folder / 'scripts/fallo.py').write_text('raise RuntimeError("NO EJECUTAR")')
        catalog = source_root / '.agents/plugins/marketplace.json'
        catalog.parent.mkdir(parents=True)
        catalog.write_text(json.dumps({'plugins': [
            {'name': name, 'source': {'source': 'local', 'path': './plugins/' + name}}
            for name in ('uno', 'dos')]}))
        choices, _ = self.source.inspect()
        ident = self.manager.install(self.source, [c.id for c in choices], 'mock', 'mock-rapido')
        library = self.manager.library()
        self.assertEqual({p['name'] for p in library}, {'uno', 'dos'})
        self.assertEqual({Path(p['folder']).name for p in library}, {'uno', 'dos'})
        package = next(p for p in library if p['name'] == 'uno')
        target = self.home / 'uno.zip'
        self.manager.export_package(ident, package['folder'], target)
        with zipfile.ZipFile(target) as archive:
            self.assertIn('skills/uno/SKILL.md', archive.namelist())
            self.assertFalse(any('scripts' in p for p in archive.namelist()))
        archive_source = Source.archive(target)
        try:
            cs, _ = archive_source.inspect()
            self.assertEqual([c.name for c in cs], ['uno'])
        finally:
            archive_source.close()
