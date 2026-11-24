"""Memoria por agente con el mismo esquema que Claude Code.

``memory/MEMORY.md`` es el índice (una línea por hecho) y cada hecho vive en su
propio archivo con frontmatter. Al contexto solo entra el índice; el hecho
completo se carga con ``recall``.
"""
from __future__ import annotations

import re
import threading
import unicodedata
from dataclasses import dataclass
from pathlib import Path

import yaml

from ..config import atomic_write_text
from ..security.redact import redact

INDEX = "MEMORY.md"
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9\-]{0,63}$")
MAX_FACT_CHARS = 4000
WARN_FACTS = 100
_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


class AgentMemoryError(ValueError):
    pass


def slugify(title: str) -> str:
    s = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return s[:64].strip("-") or "recuerdo"


@dataclass
class Fact:
    name: str
    title: str
    body: str


def _lock_for(path: Path) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(str(path), threading.Lock())


class AgentMemory:
    def __init__(self, directory: Path, index_max_lines: int = 200):
        self.dir = directory
        self.index_max_lines = index_max_lines

    @property
    def index_path(self) -> Path:
        return self.dir / INDEX

    def _fact_path(self, name: str) -> Path:
        if not NAME_RE.match(name or ""):
            raise AgentMemoryError(f"Nombre de recuerdo inválido: «{name}».")
        return self.dir / f"{name}.md"

    # ------------------------------------------------------------- lectura
    def list(self) -> list[Fact]:
        if not self.dir.is_dir():
            return []
        out = []
        for f in sorted(self.dir.glob("*.md")):
            if f.name == INDEX:
                continue
            fact = self._read(f)
            if fact:
                out.append(fact)
        return out

    def _read(self, path: Path) -> Fact | None:
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            return None
        title, body = path.stem, text
        if text.startswith("---"):
            parts = text.split("---", 2)
            if len(parts) == 3:
                try:
                    meta = yaml.safe_load(parts[1]) or {}
                except yaml.YAMLError:
                    meta = {}
                if isinstance(meta, dict):
                    title = str(meta.get("description") or title)
                body = parts[2].strip()
        return Fact(path.stem, title, body)

    def recall(self, name: str) -> Fact:
        path = self._fact_path(name.strip().removesuffix(".md"))
        fact = self._read(path) if path.exists() else None
        if fact is None:
            raise AgentMemoryError(f"No hay ningún recuerdo llamado «{name}».")
        return fact

    def index_text(self) -> str:
        """Índice para el contexto, truncado a ``index_max_lines`` líneas."""
        if not self.index_path.exists():
            return ""
        lines = self.index_path.read_text(encoding="utf-8").splitlines()
        if len(lines) > self.index_max_lines:
            lines = lines[:self.index_max_lines] + [
                f"… ({len(lines) - self.index_max_lines} líneas más sin mostrar)"]
        return "\n".join(lines).strip()

    # ------------------------------------------------------------ escritura
    def remember(self, title: str, fact: str) -> tuple[Fact, str | None]:
        """Crea o actualiza un recuerdo. Devuelve ``(hecho, aviso)``."""
        title = " ".join(title.split())[:120]
        fact = fact.strip()
        if not title or not fact:
            raise AgentMemoryError("El recuerdo necesita título y contenido.")
        if len(fact) > MAX_FACT_CHARS:
            raise AgentMemoryError(f"El recuerdo es demasiado largo (máx. {MAX_FACT_CHARS} caracteres).")
        # Nunca se guardan secretos en la memoria.
        title, fact = redact(title), redact(fact)
        name = slugify(title)
        path = self._fact_path(name)
        with _lock_for(self.dir):
            self.dir.mkdir(parents=True, exist_ok=True)
            meta = yaml.safe_dump({"name": name, "description": title,
                                   "metadata": {"type": "fact"}}, allow_unicode=True,
                                  sort_keys=False)
            atomic_write_text(path, f"---\n{meta}---\n\n{fact}\n")
            self._upsert_index(name, title)
            count = len(list(self.dir.glob("*.md"))) - 1
        warning = None
        if count > WARN_FACTS:
            warning = f"La memoria tiene {count} recuerdos: conviene revisarla y podarla."
        return Fact(name, title, fact), warning

    def _upsert_index(self, name: str, title: str) -> None:
        line = f"- [{title}]({name}.md)"
        lines = []
        if self.index_path.exists():
            lines = self.index_path.read_text(encoding="utf-8").splitlines()
        lines = [ln for ln in lines if f"]({name}.md)" not in ln]
        if not lines:
            lines = ["# Memoria", ""]
        lines.append(line)
        atomic_write_text(self.index_path, "\n".join(lines) + "\n")

    def delete(self, name: str) -> None:
        path = self._fact_path(name)
        with _lock_for(self.dir):
            if path.exists():
                path.unlink()
            if self.index_path.exists():
                lines = [ln for ln in self.index_path.read_text(encoding="utf-8").splitlines()
                         if f"]({name}.md)" not in ln]
                atomic_write_text(self.index_path, "\n".join(lines) + "\n")

    def update(self, name: str, title: str, body: str) -> None:
        """Edición manual desde la UI (mantiene el nombre del archivo)."""
        path = self._fact_path(name)
        if not path.exists():
            raise AgentMemoryError(f"No existe «{name}».")
        with _lock_for(self.dir):
            meta = yaml.safe_dump({"name": name, "description": title.strip(),
                                   "metadata": {"type": "fact"}}, allow_unicode=True,
                                  sort_keys=False)
            atomic_write_text(path, f"---\n{meta}---\n\n{redact(body.strip())}\n")
            self._upsert_index(name, title.strip())
