"""Importación declarativa de carpetas y repos públicos; nunca carga código del plugin."""
from __future__ import annotations

import hashlib
import json
import os
import re
import signal
import shutil
import subprocess
import tempfile
import time
import threading
import uuid
import zipfile
import stat
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote, urlsplit

import yaml

from .. import paths
from ..platform_utils import base_env, popen_group_kwargs, terminate_process_tree
from ..agents.definition import render, parse
from ..agents.base_prompt import wrap_untrusted
from ..agents.skills import _parse as parse_skill
from ..config import atomic_write_text
from ..mcp.manager import McpManager, parse_config
from ..security.redact import redact_with_findings

TEXT = {'.md', '.txt', '.json', '.yaml', '.yml'}
MAX_BYTES = 20 * 1024 * 1024
MAX_FILE = 1024 * 1024
MAX_FILES = 1000
MAX_SOURCE_BYTES = 128 * 1024 * 1024
MAX_RESOURCE_FILE = 32 * 1024 * 1024


class ImportError(ValueError):
    pass


def github_url(url: str) -> tuple[str, str | None, str]:
    url = url.strip()
    if re.fullmatch(r'[\w.-]+/[\w.-]+', url):
        url = 'https://github.com/' + url
    u = urlsplit(url)
    if u.scheme != 'https' or u.netloc != 'github.com' or u.query or u.fragment:
        raise ImportError('Solo se admite https://github.com/dueño/repo[/tree/rama/carpeta].')
    parts = unquote(u.path).strip('/').split('/')
    if len(parts) < 2 or any(not re.fullmatch(r'[\w.-]+', p) or p in ('.', '..') for p in parts):
        raise ImportError('Ruta de GitHub inválida.')
    if not parts[1].removesuffix('.git') or parts[1].removesuffix('.git') in ('.', '..'):
        raise ImportError('Nombre de repositorio inválido.')
    branch, sub = None, ''
    if len(parts) > 2:
        if len(parts) < 4 or parts[2] != 'tree':
            raise ImportError('Usa la URL del repositorio o /tree/rama/carpeta.')
        branch, sub = parts[3], '/'.join(parts[4:])
    return f'https://github.com/{parts[0]}/{parts[1].removesuffix(".git")}.git', branch, sub


def _inventory(root: Path, limit=None) -> list[Path]:
    limit = MAX_BYTES if limit is None else limit
    files, total, entries = [], 0, 0
    for base, dirs, names in os.walk(root, followlinks=False):
        entries += len(dirs) + len(names)
        if entries > MAX_FILES:
            raise ImportError('Demasiadas entradas en la carpeta.')
        dirs[:] = [d for d in dirs if d != '.git' and not (Path(base) / d).is_symlink()]
        for name in names:
            p = Path(base) / name
            if p.is_symlink() or not p.is_file():
                continue
            total += p.stat().st_size
            files.append(p)
            if total > limit or len(files) > MAX_FILES:
                raise ImportError('La carpeta supera el límite de 20 MiB o 1000 archivos.')
    return files


def _inside(root: Path, relative: str) -> Path:
    p = root / relative
    if Path(relative).is_absolute() or '..' in Path(relative).parts:
        raise ImportError('Ruta de componente fuera del repositorio.')
    if any(x.is_symlink() for x in [p, *p.parents] if x != root.parent):
        raise ImportError('No se admiten enlaces simbólicos.')
    if not p.resolve().is_relative_to(root.resolve()):
        raise ImportError('Ruta fuera del repositorio.')
    return p


@dataclass
class Component:
    id: str
    kind: str
    name: str
    source: Path
    value: dict = field(default_factory=dict)
    package: Path | None = None


class Source:
    """Conserva el temporal hasta cerrar la vista previa."""
    def __init__(self, root: Path, origin: str, commit: str = '', temporary=None, locator: str = ''):
        self.root, self.origin, self.commit = root, origin, commit
        self.temporary = temporary
        self.locator = locator or origin

    def close(self):
        if self.temporary:
            self.temporary.cleanup()

    @classmethod
    def folder(cls, folder: Path):
        if folder.is_symlink() or not folder.is_dir():
            raise ImportError('Elige una carpeta normal, sin enlaces.')
        return cls(folder.resolve(), str(folder.resolve()))

    @classmethod
    def local(cls, path: Path):
        return cls.archive(path) if path.suffix.lower() == '.zip' else cls.folder(path)

    @classmethod
    def archive(cls, path: Path):
        """Descomprime datos acotados sin enlaces, rutas externas ni permisos ejecutables."""
        temp = tempfile.TemporaryDirectory(prefix='vectoria-zip-')
        root = Path(temp.name)
        try:
            with zipfile.ZipFile(path) as archive:
                entries = archive.infolist()
                if len(entries) > MAX_FILES:
                    raise ImportError('ZIP con demasiadas entradas.')
                total = 0
                seen = set()
                for entry in entries:
                    name = entry.filename
                    if '\\' in name or ':' in name or stat.S_ISLNK(entry.external_attr >> 16):
                        raise ImportError('Ruta o enlace no admitido en ZIP.')
                    target = _inside(root, name)
                    if target in seen:
                        raise ImportError('Entrada duplicada en ZIP.')
                    seen.add(target)
                    total += entry.file_size
                    if entry.file_size > MAX_RESOURCE_FILE or total > MAX_SOURCE_BYTES:
                        raise ImportError('ZIP supera los límites de tamaño descomprimido.')
                    if entry.is_dir():
                        target.mkdir(parents=True, exist_ok=True)
                        continue
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with archive.open(entry) as src, target.open('xb') as dest:
                        copied = 0
                        while chunk := src.read(65536):
                            copied += len(chunk)
                            if copied > entry.file_size or copied > MAX_RESOURCE_FILE:
                                raise ImportError('Entrada ZIP demasiado grande.')
                            dest.write(chunk)
                    mode = entry.external_attr >> 16
                    if os.name != "nt":
                        target.chmod(0o700 if mode & 0o111 else 0o600)
            children = list(root.iterdir())
            # GitHub incluye una carpeta envolvente; mantener la raíz real del catálogo.
            if len(children) == 1 and children[0].is_dir():
                root = children[0]
            return cls(root, str(path.resolve()), temporary=temp)
        except Exception:
            temp.cleanup()
            raise

    @classmethod
    def github(cls, url: str):
        remote, branch, sub = github_url(url)
        temp = tempfile.TemporaryDirectory(prefix='vectoria-plugin-')
        base = Path(temp.name)
        env = base_env()
        env.update(HOME=str(base), USERPROFILE=str(base), GIT_TERMINAL_PROMPT='0',
                   GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull,
                   GIT_CONFIG_SYSTEM=os.devnull)
        cmd = ['git', '-c', f'core.hooksPath={os.devnull}', '-c', 'core.fsmonitor=false',
               '-c', 'http.followRedirects=false', '-c', 'protocol.file.allow=never',
               'clone', '--depth', '1', '--no-recurse-submodules']
        if branch:
            cmd += ['--branch', branch]
        cmd += ['--', remote, str(base / 'repo')]
        try:
            with (base / 'clone.log').open('wb') as log:
                proc = subprocess.Popen(cmd, env=env, stdin=subprocess.DEVNULL,
                                        stdout=log, stderr=log, **popen_group_kwargs())
                try:
                    deadline = time.monotonic() + 60
                    while proc.poll() is None:
                        # Incluye .git y el log; no retener stdout ilimitado en RAM.
                        size = sum(p.stat().st_size for p in base.rglob('*')
                                   if p.is_file() and not p.is_symlink())
                        if size > 192 * 1024 * 1024 or time.monotonic() > deadline:
                            raise ImportError('Descarga detenida por tiempo o tamaño (60 s / 192 MiB).')
                        time.sleep(.1)
                    if proc.returncode:
                        raise ImportError('No se pudo descargar el repositorio público o la rama. '
                                              'Comprueba la URL, la red y que sea público; no se solicita contraseña.')
                finally:
                    if proc.poll() is None:
                        terminate_process_tree(proc)
                    proc.wait()
            commit = subprocess.run(['git', '-C', str(base / 'repo'), 'rev-parse', 'HEAD'],
                                    env=env, capture_output=True, timeout=5, check=True).stdout.decode().strip()
            root = _inside(base / 'repo', sub)
            if not root.is_dir():
                raise ImportError('La subcarpeta no existe.')
            _inventory(root, MAX_SOURCE_BYTES)
            return cls(root, remote, commit, temp, locator=(remote + f'/tree/{branch}' + (f'/{sub}' if sub else '') if branch else remote))
        except Exception:
            temp.cleanup()
            raise

    def inspect(self) -> tuple[list[Component], list[str]]:
        components, warnings = [], []
        files = _inventory(self.root, MAX_SOURCE_BYTES)
        marketplaces = [self.root / rel for rel in (
            '.agents/plugins/marketplace.json', '.claude-plugin/marketplace.json')]
        marketplace = next((p for p in marketplaces if p in files), None)
        roots = [self.root]
        if marketplace:
            data = _json(marketplace)
            roots = []
            entries = data.get('plugins', [])
            if not isinstance(entries, list):
                raise ImportError('plugins debe ser una lista.')
            for entry in entries:
                if not isinstance(entry, dict):
                    raise ImportError('Entrada de marketplace inválida.')
                name, src = str(entry.get('name', '?')), entry.get('source')
                if isinstance(src, dict) and src.get('source') == 'local':
                    src = src.get('path')
                if isinstance(src, str) and src.startswith('./'):
                    folder = _inside(self.root, src)
                    if folder.is_dir():
                        roots.append(folder)
                        warnings.append(f'Marketplace: {name}')
                    else:
                        warnings.append(f'Marketplace: {name} — carpeta inexistente: {src}')
                else:
                    warnings.append(f'Marketplace: {name} — origen externo omitido; impórtalo aparte.')
        for root in dict.fromkeys(roots):
            plugin_files = _inventory(root, MAX_SOURCE_BYTES)
            for p in plugin_files:
                if p.name == 'SKILL.md' and not p.stat().st_mode & 0o111:
                    skill = parse_skill(p.parent)
                    components.append(Component(p.relative_to(self.root).as_posix(), 'skill', skill.name, p.parent,
                                                package=root))
                elif (p.parent.name == 'agents' and p.suffix == '.md'
                      and not p.stat().st_mode & 0o111):
                    components.append(Component(p.relative_to(self.root).as_posix(), 'agent', p.stem, p))
                if p.suffix not in TEXT or p.stat().st_mode & 0o111 or any(
                        part in ('hooks', 'commands', 'scripts') for part in p.relative_to(root).parts):
                    warnings.append(f'Omitido (no se instala ni ejecuta): {p.relative_to(self.root).as_posix()}')
            configs = []
            if (root / '.mcp.json').is_file():
                configs.append(_json(_inside(root, '.mcp.json')))
            manifests = [root / rel for rel in ('plugin.json', '.codex-plugin/plugin.json',
                                                 '.claude-plugin/plugin.json')]
            manifest = next((p for p in manifests if p.is_file()), None)
            if manifest:
                meta = _json(_inside(root, str(manifest.relative_to(root))))
                raw = meta.get('mcpServers')
                if isinstance(raw, str):
                    configs.append(_json(_inside(root, raw)))
                elif isinstance(raw, dict):
                    configs.append({'mcpServers': raw})
                for key in ('hooks', 'commands', 'lspServers', 'monitors'):
                    if key in meta:
                        warnings.append(f'{root.name}: {key} omitido; no se ejecuta.')
                for key in ('agents', 'skills'):
                    if key in meta:
                        warnings.append(f'{root.name}: rutas personalizadas {key}: solo se descubren SKILL.md y agents/*.md.')
            for cfg in configs:
                servers = cfg.get('mcpServers', cfg)
                if not isinstance(servers, dict):
                    raise ImportError('mcpServers debe ser un mapa.')
                for name, value in servers.items():
                    components.append(Component(f'{root.relative_to(self.root).as_posix()}/mcp/{name}',
                                                'mcp', name, root, value))
        return components, sorted(set(warnings))


def _json(path: Path) -> dict:
    if path.stat().st_size > MAX_FILE:
        raise ImportError('Manifiesto demasiado grande.')
    value = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(value, dict):
        raise ImportError('Se esperaba un objeto JSON.')
    return value


class PluginManager:
    def __init__(self, mcp: McpManager):
        self.mcp = mcp
        self._lock = threading.RLock()

    def installed(self) -> list[dict]:
        records = []
        for p in sorted(paths.plugins_dir().glob('*/record.json')):
            try:
                record = _json(p)
            except (OSError, ValueError, UnicodeError):
                continue
            if (isinstance(record.get('id'), str) and record['id'] == p.parent.name
                    and isinstance(record.get('origin'), str)):
                records.append(record)
        return records

    def _prepare(self, source: Source, selected: list[str], provider: str, model: str,
                 previous: dict | None = None, ident: str = ""):
        choices, _ = source.inspect()
        wanted = set(selected)
        if not wanted or not wanted <= {c.id for c in choices}:
            raise ImportError('Selecciona componentes válidos.')
        servers = json.loads(self.mcp.config_text() or '{"mcpServers":{}}')
        previous = previous or {'files': {}, 'mcp': {}}
        for name in previous['mcp']:
            servers['mcpServers'].pop(name, None)
        additions, copies, packages = {}, {}, {}
        choices_packages = {}
        for c in choices:
            if c.id not in wanted:
                continue
            if c.kind == 'skill':
                if c.package is not None:
                    relative = str(c.package.relative_to(source.root))
                    folder = c.package.name if c.package != source.root else 'plugin'
                    key = re.sub(r'[^a-zA-Z0-9_-]', '-', folder)[:64] or 'plugin'
                    if key in choices_packages and choices_packages[key] != c.package:
                        key += '-' + hashlib.sha256(relative.encode()).hexdigest()[:8]
                    packages[c.name] = f'plugins/{ident}/resources/{key}'
                    choices_packages[key] = c.package
                for p in _inventory(c.source):
                    rel = p.relative_to(c.source)
                    if (p.suffix not in TEXT or p.stat().st_mode & 0o111 or
                            any(x in ('scripts', 'hooks', 'commands') for x in rel.parts)):
                        continue
                    if p.stat().st_size > MAX_FILE:
                        raise ImportError('Archivo de texto demasiado grande.')
                    data = p.read_bytes()
                    if b'\0' in data:
                        raise ImportError('Archivo binario disfrazado de texto.')
                    decoded = data.decode('utf-8')
                    if redact_with_findings(decoded)[1]:
                        raise ImportError('Posible secreto en el texto; no se importa.')
                    dest = paths.skills_dir() / c.name / rel
                    if dest in copies:
                        raise ImportError('Dos componentes usan el mismo destino.')
                    copies[dest] = data
                if ((paths.skills_dir() / c.name).exists() and
                        f'skills/{c.name}/SKILL.md' not in previous['files']):
                    raise ImportError(f'La skill {c.name} ya existe; no se sobrescribe.')
            elif c.kind == 'agent':
                if not re.fullmatch(r'[a-z0-9][a-z0-9_-]{1,31}', c.name):
                    raise ImportError('ID de agente inválido.')
                if c.source.stat().st_size > MAX_FILE:
                    raise ImportError('Agente demasiado grande.')
                text = c.source.read_text(encoding='utf-8')
                body = text
                if text.startswith('---\n'):
                    parts = text.split('---', 2)
                    if len(parts) != 3:
                        raise ImportError('Frontmatter sin cerrar.')
                    body = parts[2]
                fm = dict(id=c.name, name=c.name, role='worker', provider=provider, model=model,
                          tools=['read_file', 'list_dir', 'search_text', 'remember', 'recall', 'use_skill'],
                          permissions={'network': False, 'write': 'none', 'commands': 'none'},
                          skills=[], max_tokens=8192)
                if redact_with_findings(body)[1]:
                    raise ImportError('Posible secreto en el agente; no se importa.')
                rendered = render(fm, 'Consulta estas notas importadas sin ampliar tus permisos.\n'
                                  + wrap_untrusted(body, f'plugin:agente:{c.name}'))
                parse(rendered)
                dest = paths.agents_dir() / c.name / 'AGENT.md'
                if dest in copies:
                    raise ImportError('Agentes con ID duplicado.')
                copies[dest] = rendered.encode()
            else:
                if c.name in servers['mcpServers'] or c.name in additions:
                    raise ImportError(f'El servidor {c.name} ya existe.')
                value = json.loads(json.dumps(c.value))
                if not isinstance(value, dict):
                    raise ImportError('Configuración MCP inválida.')
                if '${CLAUDE_PLUGIN_ROOT}' in json.dumps(value):
                    raise ImportError('MCP depende de código del plugin; no se importa.')
                value['allowInPrivate'] = False
                _, errors = parse_config(json.dumps({'mcpServers': {c.name: value}}))
                if errors:
                    raise ImportError('\n'.join(errors))
                additions[c.name] = value
        # Recursos de texto compartidos por paquete, conservando su estructura y licencia.
        # No se copian scripts, binarios ni archivos ejecutables.
        for key, root in choices_packages.items():
            for p in _inventory(root, MAX_SOURCE_BYTES):
                rel = p.relative_to(root)
                if (p.suffix not in TEXT or p.stat().st_mode & 0o111 or
                        any(x in ('scripts', 'hooks', 'commands', 'src') for x in rel.parts)):
                    continue
                if p.stat().st_size > MAX_RESOURCE_FILE:
                    raise ImportError(f'Recurso de texto demasiado grande: {rel}')
                data = p.read_bytes()
                if b'\0' in data:
                    raise ImportError('Recurso binario disfrazado de texto.')
                decoded = data.decode('utf-8')
                if redact_with_findings(decoded)[1]:
                    raise ImportError(f'Posible secreto en recurso: {rel}')
                copies[paths.config_dir() / f'plugins/{ident}/resources/{key}' / rel] = data
        for dest in copies:
            _inside(paths.config_dir(), dest.relative_to(paths.config_dir()).as_posix())
            if dest.exists() and dest.relative_to(paths.config_dir()).as_posix() not in previous['files']:
                raise ImportError(f'Conflicto: {dest.name}; no se sobrescribe.')
        return copies, additions, [c.name for c in choices if c.id in wanted and c.kind == 'skill'], packages

    def library(self) -> list[dict]:
        """Un elemento visible por paquete, aunque varios procedan del mismo repositorio."""
        result = []
        for record in self.installed():
            groups = {}
            for name, rel in record.get('packages', {}).items():
                folder = _inside(paths.config_dir(), rel)
                groups.setdefault(folder, []).append(name)
            if not groups:
                groups[paths.plugins_dir() / record['id']] = record.get('skills', [])
            for folder, skills in groups.items():
                title = folder.name
                description = ''
                for manifest in ('plugin.json', '.codex-plugin/plugin.json', '.claude-plugin/plugin.json'):
                    path = folder / manifest
                    if path.is_file():
                        meta = _json(_inside(folder, manifest))
                        title = str(meta.get('name') or title)
                        description = str(meta.get('description') or '')
                        break
                result.append(dict(id=record['id'], name=title, folder=str(folder),
                                   skills=sorted(skills), shared=record.get('shared', False),
                                   origin=record['origin'], commit=record.get('commit', ''),
                                   description=description))
        return result

    def export_package(self, ident: str, folder: str, target: Path) -> None:
        """ZIP de los archivos de texto registrados de un paquete, sin secretos ni extras."""
        _, record = self._record(ident)
        root = Path(folder)
        registered = set(record.get('packages', {}).values())
        if root.relative_to(paths.config_dir()).as_posix() not in registered:
            raise ImportError('Carpeta no registrada como paquete del plugin.')
        self._check_owned(record)
        entries = [(_inside(paths.config_dir(), rel), digest) for rel, digest in record['files'].items()
                   if (paths.config_dir() / rel).is_relative_to(root)]
        if any(p == target for p, _ in entries):
            raise ImportError('El ZIP debe guardarse fuera del paquete.')
        fd, temporary = tempfile.mkstemp(prefix='.plugin-', suffix='.zip', dir=target.parent)
        os.close(fd)
        try:
            with zipfile.ZipFile(temporary, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
                for p, _ in entries:
                    archive.write(p, p.relative_to(root))
            os.replace(temporary, target)
        finally:
            Path(temporary).unlink(missing_ok=True)

    def _record(self, ident: str) -> tuple[Path, dict]:
        if not re.fullmatch('[a-f0-9]{32}', ident):
            raise ImportError('Registro de plugin inválido.')
        path = _inside(paths.plugins_dir(), f'{ident}/record.json')
        return path, _json(path)

    def _check_owned(self, data: dict):
        for rel, digest in data['files'].items():
            p = _inside(paths.config_dir(), rel)
            if not p.is_file() or hashlib.sha256(p.read_bytes()).hexdigest() != digest:
                raise ImportError(f'Archivo modificado o ausente: {rel}; se conserva la instalación.')
        config = json.loads(self.mcp.config_text() or '{"mcpServers":{}}')
        for name, cfg in data['mcp'].items():
            if config['mcpServers'].get(name) != cfg:
                raise ImportError('La configuración MCP cambió; se conserva la instalación.')

    def install(self, source: Source, selected: list[str], provider: str, model: str,
                shared: bool = True) -> str:
        with self._lock:
            ident = uuid.uuid4().hex
            copies, additions, skills, packages = self._prepare(source, selected, provider, model, ident=ident)
            self._apply(ident, source, selected, provider, model, shared, copies, additions, skills, packages)
            return ident

    def update(self, ident: str) -> str:
        """Descarga de nuevo y sustituye solo la selección propia, tras validar todo."""
        with self._lock:
            _, previous = self._record(ident)
            locator = previous.get('locator', previous['origin'])
            source = Source.github(locator) if locator.startswith('https://') else Source.local(Path(locator))
            try:
                selected = previous.get('selected')
                if not selected:
                    # Migración de instalaciones anteriores: no añadir componentes nuevos.
                    choices, _ = source.inspect()
                    selected = [c.id for c in choices if
                        (c.kind == 'skill' and f'skills/{c.name}/SKILL.md' in previous['files']) or
                        (c.kind == 'agent' and f'agents/{c.name}/AGENT.md' in previous['files']) or
                        (c.kind == 'mcp' and c.name in previous['mcp'])]
                provider, model = previous.get('provider', 'mock'), previous.get('model', 'default')
                self._check_owned(previous)
                copies, additions, skills, packages = self._prepare(source, selected, provider, model, previous, ident)
                self._apply(ident, source, selected, provider, model, previous.get('shared', True),
                            copies, additions, skills, packages, previous)
                return source.commit
            finally:
                source.close()

    def _apply(self, ident, source, selected, provider, model, shared, copies, additions, skills, packages,
               previous=None):
        previous = previous or {'files': {}, 'mcp': {}}
        record = paths.plugins_dir() / ident / 'record.json'
        original = self.mcp.config_text() or '{"mcpServers":{}}'
        servers = json.loads(original)
        for name in previous['mcp']:
            servers['mcpServers'].pop(name, None)
        servers['mcpServers'].update(additions)
        owned = {_inside(paths.config_dir(), rel) for rel in previous['files']}
        targets = owned | set(copies)
        backup = {p: p.read_bytes() if p.exists() else None for p in targets}
        old_record = record.read_text(encoding='utf-8') if record.exists() else None
        missing_dirs = {parent for p in targets for parent in p.parents
                        if parent.is_relative_to(paths.config_dir()) and not parent.exists()}
        try:
            for dest, data in copies.items():
                atomic_write_text(dest, data.decode('utf-8'))
            for dest in owned - set(copies):
                dest.unlink()
            if additions or previous['mcp']:
                errors = self.mcp.save_config(json.dumps(servers, indent=2))
                if errors:
                    raise ImportError('\n'.join(errors))
                for name in set(additions) | set(previous['mcp']):
                    self.mcp.deactivate(name)
            atomic_write_text(record, json.dumps(dict(id=ident, origin=source.origin,
                locator=source.locator, commit=source.commit, selected=selected,
                provider=provider, model=model, shared=shared, skills=skills, packages=packages,
                files={p.relative_to(paths.config_dir()).as_posix(): hashlib.sha256(data).hexdigest()
                       for p, data in copies.items()}, mcp=additions), indent=2))
            for removed in owned - set(copies):
                folder = removed.parent
                while folder not in (paths.config_dir(), paths.plugins_dir(), paths.skills_dir(), paths.agents_dir()):
                    try:
                        folder.rmdir()
                    except OSError:
                        break
                    folder = folder.parent
        except Exception:
            for p, data in backup.items():
                if data is None:
                    p.unlink(missing_ok=True)
                else:
                    atomic_write_text(p, data.decode('utf-8'))
            if additions or previous['mcp']:
                self.mcp.save_config(original)
            if old_record is not None:
                atomic_write_text(record, old_record)
            for folder in sorted(missing_dirs, key=lambda p: len(p.parts), reverse=True):
                try:
                    folder.rmdir()
                except OSError:
                    pass
            raise

    def remove(self, ident: str) -> None:
        if not re.fullmatch('[a-f0-9]{32}', ident):
            raise ImportError('Registro de plugin inválido.')
        record = paths.plugins_dir() / ident / 'record.json'
        data = _json(record)
        owned = [_inside(paths.config_dir(), rel) for rel in data['files']]
        for p, digest in zip(owned, data['files'].values()):
            if p.is_file() and hashlib.sha256(p.read_bytes()).hexdigest() != digest:
                raise ImportError('Hay archivos modificados; no se quitan sin resolver el conflicto.')
        config = json.loads(self.mcp.config_text() or '{"mcpServers":{}}')
        for name, cfg in data['mcp'].items():
            current = config['mcpServers'].get(name)
            if current is not None and current != cfg:
                raise ImportError('La configuración MCP cambió; no se sobrescribe.')
        trash = paths.plugins_dir() / '.papelera' / f'{ident}-{uuid.uuid4().hex}'
        trash.mkdir(parents=True)
        for p in owned:
            if p.exists():
                dest = trash / p.relative_to(paths.config_dir())
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(p, dest)
            # Quitar solo carpetas vacías creadas por la instalación.
            folder = p.parent
            while folder not in (paths.skills_dir(), paths.agents_dir(), paths.plugins_dir(), paths.config_dir()):
                try:
                    folder.rmdir()
                except OSError:
                    break
                folder = folder.parent
        for name in data['mcp']:
            config['mcpServers'].pop(name, None)
            self.mcp.deactivate(name)
        if data['mcp']:
            self.mcp.save_config(json.dumps(config, indent=2))
        shutil.move(record.parent, trash / 'registro')
