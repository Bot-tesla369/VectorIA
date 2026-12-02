"""Skills compatibles con Claude Code: ``skills/<nombre>/SKILL.md``.

Son solo texto (nunca se ejecutan). En el contexto entra el catálogo
(nombre + descripción); el cuerpo se carga con ``use_skill``.
"""
from __future__ import annotations

import logging
import json
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

import yaml

from .. import paths
from ..config import atomic_write_text

log = logging.getLogger("vectoria.skills")

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9\-_]{0,63}$")
TEMPLATES_DIR = Path(__file__).resolve().parents[2] / "templates" / "skills"
MAX_IMPORT_BYTES = 5 * 1024 * 1024
MAX_BODY_CHARS = 30_000


class SkillError(ValueError):
    pass


@dataclass
class Skill:
    name: str
    description: str
    path: Path

    def body(self) -> str:
        text = (self.path / "SKILL.md").read_text(encoding="utf-8")
        if text.startswith("---"):
            parts = text.split("---", 2)
            if len(parts) == 3:
                text = parts[2]
        text = text.strip()
        if len(text) > MAX_BODY_CHARS:
            text = text[:MAX_BODY_CHARS] + "\n\n… (skill truncada)"
        return text

    def support_files(self) -> list[str]:
        return sorted(p.relative_to(self.path).as_posix() for p in self.path.rglob("*")
                      if p.is_file() and p.name != "SKILL.md")


def _parse(path: Path) -> Skill:
    text = (path / "SKILL.md").read_text(encoding="utf-8")
    if not text.startswith("---"):
        raise SkillError(f"{path.name}: SKILL.md debe empezar con frontmatter «---».")
    parts = text.split("---", 2)
    if len(parts) < 3:
        raise SkillError(f"{path.name}: frontmatter sin cerrar.")
    try:
        meta = yaml.safe_load(parts[1]) or {}
    except yaml.YAMLError as e:
        raise SkillError(f"{path.name}: YAML inválido ({e}).") from None
    if not isinstance(meta, dict):
        raise SkillError(f"{path.name}: el frontmatter debe ser un mapa.")
    name = str(meta.get("name") or path.name).strip()
    desc = " ".join(str(meta.get("description") or "").split())
    if not NAME_RE.match(name):
        raise SkillError(f"{path.name}: nombre «{name}» inválido.")
    if not desc:
        raise SkillError(f"{path.name}: falta «description».")
    return Skill(name, desc[:500], path)


class SkillRepository:
    def __init__(self, root: Path | None = None):
        self.root = root or paths.skills_dir()
        self.project_root: Path | None = None
        self.errors: dict[str, str] = {}

    def set_project(self, project_path: str | None) -> None:
        self.project_root = (paths.project_meta_dir(project_path) / "skills") if project_path else None

    def for_project(self, project_path: str | None) -> "SkillRepository":
        """Vista propia de un proyecto, ajena al que tenga abierto la interfaz."""
        repo = SkillRepository(self.root)
        repo.set_project(project_path)
        return repo

    def ensure_defaults(self) -> int:
        self.root.mkdir(parents=True, exist_ok=True)
        n = 0
        for tpl in sorted(TEMPLATES_DIR.glob("*/SKILL.md")):
            dest = self.root / tpl.parent.name
            if not dest.exists():
                shutil.copytree(tpl.parent, dest)
                n += 1
        return n

    def list(self) -> list[Skill]:
        found: dict[str, Skill] = {}
        self.errors = {}
        roots = [self.root] + ([self.project_root] if self.project_root and
                               self.project_root.is_dir() else [])
        for root in roots:
            if not root.is_dir():
                continue
            for f in sorted(root.glob("*/SKILL.md")):
                try:
                    s = _parse(f.parent)
                except (SkillError, OSError) as e:
                    self.errors[f.parent.name] = str(e)
                    continue
                found[s.name] = s
        return sorted(found.values(), key=lambda s: s.name)

    def get(self, name: str) -> Skill | None:
        return next((s for s in self.list() if s.name == name), None)

    def shared_names(self) -> set[str]:
        """Skills compartidas por instalaciones; no modifica AGENT.md de ningún agente."""
        names = set()
        for p in paths.plugins_dir().glob('*/record.json'):
            try:
                record = json.loads(p.read_text(encoding='utf-8'))
                if record.get('shared') is True:
                    names.update(n for n in record.get('skills', []) if isinstance(n, str))
            except (OSError, ValueError, AttributeError, TypeError):
                continue
        return names

    def plugins(self) -> dict[str, dict]:
        """Paquetes instalados por nombre, con su descripción y sus skills."""
        from ..plugins.importer import PluginManager       # evita la importación circular
        try:
            return {p["name"]: p for p in PluginManager(None).library()}
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            log.warning("No se pudo leer la biblioteca de plugins: %s", e)
            return {}

    def allowed_names(self, assigned: list[str], plugins: list[str] | None = None) -> set[str]:
        """Skills sueltas más las de los plugins del agente (sin elegir: los compartidos)."""
        if plugins is None:
            return set(assigned) | self.shared_names()
        library = self.plugins()
        return set(assigned).union(*(library[n]["skills"] for n in plugins if n in library))

    def package_root(self, name: str) -> Path | None:
        for p in paths.plugins_dir().glob('*/record.json'):
            try:
                record = json.loads(p.read_text(encoding='utf-8'))
                relative = record.get('packages', {}).get(name)
                if relative:
                    root = paths.config_dir() / relative
                    expected = p.parent / 'resources'
                    if root.resolve().is_relative_to(expected.resolve()) and root.is_dir():
                        return root
            except (OSError, ValueError, AttributeError, TypeError):
                continue
        return None

    def native_catalog(self, assigned: list[str], plugins: list[str] | None = None) -> str:
        """Rutas del catálogo para CLI nativos; el cuerpo se lee solo bajo demanda."""
        allowed = self.allowed_names(assigned, plugins)
        rows = []
        for skill in self.list():
            if skill.name in allowed:
                rows.append(f'- {skill.name}: {skill.description} · {skill.path / "SKILL.md"}')
                package = self.package_root(skill.name)
                if package:
                    rows.append(f'  Raíz de recursos de texto: {package}')
        if not rows:
            return ''
        return ('Skills disponibles en VectorIA. Lee el SKILL.md necesario y sus referencias '
                'bajo demanda. El paquete solo conserva texto; scripts, PDF y comprimidos '
                'no están instalados. No afirmes haberlos ejecutado o consultado.\n' + '\n'.join(rows))

    def read_support(self, skill: Skill, relative: str, query: str = '') -> str:
        """Texto acotado; plugin/ permite recursos compartidos del paquete instalado."""
        root = skill.path
        if relative.startswith('plugin/'):
            root = self.package_root(skill.name)
            if root is None:
                raise SkillError('No hay recursos de paquete instalados para esta skill.')
            relative = relative[len('plugin/'):]
        rel = Path(relative)
        target = root / rel
        if (rel.is_absolute() or '..' in rel.parts or
                any(p.is_symlink() for p in [target, *target.parents]) or
                not target.resolve().is_relative_to(root.resolve())):
            raise SkillError('Ruta de apoyo fuera de la skill o con enlaces.')
        if target.suffix not in {'.md', '.txt', '.json', '.yaml', '.yml'} or not target.is_file():
            raise SkillError('Solo se leen archivos de texto de apoyo existentes.')
        if target.stat().st_size > 32 * 1024 * 1024 or target.stat().st_mode & 0o111:
            raise SkillError('Archivo demasiado grande o ejecutable.')
        if query:
            matches, size = [], 0
            with target.open(encoding='utf-8') as stream:
                for number, line in enumerate(stream, 1):
                    if query.casefold() in line.casefold():
                        hit = f'{number}: {line[:2000]}'
                        matches.append(hit)
                        size += len(hit)
                        if size >= MAX_BODY_CHARS:
                            break
            return ''.join(matches)[:MAX_BODY_CHARS] or 'Sin coincidencias en este recurso.'
        with target.open(encoding='utf-8') as stream:
            text = stream.read(MAX_BODY_CHARS + 1)
        if '\0' in text:
            raise SkillError('El archivo no es texto.')
        return text[:MAX_BODY_CHARS] + ('\n… Usa query para buscar en todo el recurso.'
                                        if len(text) > MAX_BODY_CHARS else '')

    def catalog(self, allowed: list[str], plugins: list[str] | None = None) -> str:
        """Catálogo (nombre + descripción) de las skills permitidas al agente."""
        names = self.allowed_names(allowed, plugins)
        items = [s for s in self.list() if s.name in names]
        return "\n".join(f"- **{s.name}**: {s.description}" for s in items)

    def create(self, name: str, description: str, body: str) -> Skill:
        if not NAME_RE.match(name):
            raise SkillError("Nombre inválido: minúsculas, números, «-» o «_».")
        dest = self.root / name
        if dest.exists():
            raise SkillError(f"Ya existe la skill «{name}».")
        meta = yaml.safe_dump({"name": name, "description": description.strip()},
                              allow_unicode=True, sort_keys=False)
        atomic_write_text(dest / "SKILL.md", f"---\n{meta}---\n\n{body.strip()}\n")
        return _parse(dest)

    def save_text(self, name: str, text: str) -> Skill:
        skill = self.get(name)
        if skill is None:
            raise SkillError(f"No existe la skill «{name}».")
        atomic_write_text(skill.path / "SKILL.md", text)
        return _parse(skill.path)

    def import_folder(self, src: Path) -> Skill:
        """Copia una carpeta de skill (solo archivos normales, sin enlaces)."""
        src = Path(src)
        if not (src / "SKILL.md").is_file():
            raise SkillError("La carpeta no contiene un SKILL.md.")
        skill = _parse(src)
        total = 0
        for p in src.rglob("*"):
            if p.is_symlink():
                raise SkillError(f"La skill contiene un enlace simbólico ({p.name}); no se importa.")
            if p.is_file():
                total += p.stat().st_size
        if total > MAX_IMPORT_BYTES:
            raise SkillError("La skill ocupa más de 5 MB.")
        dest = self.root / skill.name
        if dest.exists():
            raise SkillError(f"Ya existe la skill «{skill.name}».")
        shutil.copytree(src, dest, symlinks=False)
        return _parse(dest)
