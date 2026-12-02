"""Invocación explícita de skills locales con //nombre, independiente del proveedor."""
from __future__ import annotations

import json
import re
from .skills import SkillRepository, SkillError, NAME_RE
from .base_prompt import wrap_untrusted
from .. import paths
from ..config import atomic_write_text

INVOCATION = re.compile(r'(?<!\S)//([a-z0-9][a-z0-9_-]{0,63})(?=\s|$)')


def aliases() -> dict[str, str]:
    try:
        data = json.loads((paths.config_dir() / 'skill_aliases.json').read_text(encoding='utf-8'))
        return {k: v for k, v in data.items() if isinstance(k, str) and isinstance(v, str)
                and NAME_RE.fullmatch(k) and NAME_RE.fullmatch(v)}
    except (OSError, ValueError, AttributeError):
        return {}


def set_alias(name: str, skill: str, repo: SkillRepository) -> None:
    if not NAME_RE.fullmatch(name) or repo.get(skill) is None:
        raise SkillError('Acceso inválido: usa minúsculas, números, guion o guion bajo.')
    if repo.get(name) and name != skill:
        raise SkillError('Ese nombre pertenece a otra skill.')
    data = aliases()
    if name in data and data[name] != skill:
        raise SkillError('Ese acceso ya pertenece a otra skill.')
    data[name] = skill
    atomic_write_text(paths.config_dir() / 'skill_aliases.json', json.dumps(data, indent=2))


def names(repo: SkillRepository) -> list[str]:
    installed = {s.name for s in repo.list()}
    return sorted(installed | {a for a, target in aliases().items() if target in installed})


def expand(text: str, repo: SkillRepository) -> tuple[str, list[str]]:
    selected = []
    mapping = aliases()
    for match in INVOCATION.finditer(text):
        name = mapping.get(match[1], match[1])
        if repo.get(name) is None:
            raise SkillError(f'No está instalada //{match[1]}. Impórtala en Plugins o crea su acceso //.')
        if name not in selected:
            selected.append(name)
    if not selected:
        return text, []
    parts = [INVOCATION.sub('', text).strip() or 'Aplica las skills indicadas a esta petición.']
    for name in selected:
        skill = repo.get(name)
        assert skill is not None
        context = f'{skill.body()}\n\nArchivo: {skill.path / "SKILL.md"}'
        context += '\nApoyo: ' + ', '.join(skill.support_files())
        package = repo.package_root(name)
        if package:
            context += f'\nRecursos de texto del plugin: {package}'
        parts.append(f'Skill solicitada por Daniel: {name}\n' + wrap_untrusted(context, f'skill:{name}'))
    return '\n\n'.join(parts), selected
