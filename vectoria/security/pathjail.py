"""Jaula de rutas: toda operación de archivos debe quedar dentro de una raíz permitida.

- Las rutas se resuelven con ``Path.resolve()`` (sigue enlaces simbólicos), así que un
  enlace que apunta fuera de la raíz se rechaza.
- Siempre se bloquean ``.git``, ``.env*``, ``*.pem``, ``*.key``, ``id_*``,
  ``*credentials*`` y ``*secret*``.
"""
from __future__ import annotations

import fnmatch
import os
from pathlib import Path, PurePosixPath

PROTECTED_PATTERNS = (".env*", "*.pem", "*.key", "id_*", "*credentials*", "*secret*")
PROTECTED_DIRS = (".git",)
# Carpetas internas que tampoco se exponen a los agentes.
HIDDEN_DIRS = (".vectoria",)


class JailError(PermissionError):
    """Acceso denegado. ``reason`` se usa en la auditoría."""

    def __init__(self, message: str, reason: str = "fuera"):
        super().__init__(message)
        self.reason = reason


def is_protected(rel: PurePosixPath | Path) -> str | None:
    """Devuelve el motivo si la ruta relativa toca algo protegido."""
    parts = [p for p in Path(rel).parts if p not in ("", ".")]
    for part in parts:
        low = part.lower()
        if low in PROTECTED_DIRS:
            return f"«{part}» es una carpeta protegida"
        if low in HIDDEN_DIRS:
            return f"«{part}» es una carpeta interna de VectorIA"
        for pat in PROTECTED_PATTERNS:
            if fnmatch.fnmatch(low, pat):
                return f"«{part}» coincide con un patrón protegido ({pat})"
    return None


class PathJail:
    def __init__(self, root: str | os.PathLike):
        self.root = Path(root).resolve()
        if not self.root.is_dir():
            raise JailError(f"La raíz {self.root} no existe.", "raiz")

    def resolve(self, path: str | os.PathLike, must_exist: bool = False) -> Path:
        """Ruta absoluta segura dentro de la raíz, o ``JailError``."""
        raw = str(path or ".").strip()
        if "\x00" in raw:
            raise JailError("Ruta con caracteres no válidos.", "caracteres")
        if os.name == "nt":
            colon_idx = raw.find(":")
            if colon_idx != -1 and not (colon_idx == 1 and raw[0].isalpha() and len(raw) > 2 and raw[2] in ("\\", "/")):
                raise JailError("Ruta con caracteres no válidos.", "caracteres")
        candidate = Path(raw)
        if not candidate.is_absolute():
            candidate = self.root / candidate
        resolved = candidate.resolve()
        try:
            rel = resolved.relative_to(self.root)
        except ValueError:
            raise JailError(f"«{raw}» está fuera de la carpeta permitida.", "fuera") from None
        # Comprobación también sobre la ruta pedida (antes de seguir enlaces).
        why = is_protected(rel) or (
            None if Path(raw).is_absolute() else is_protected(Path(os.path.normpath(raw))))
        if why:
            raise JailError(f"Acceso denegado: {why}.", "protegido")
        if must_exist and not resolved.exists():
            raise JailError(f"No existe «{raw}».", "no_existe")
        return resolved

    def rel(self, path: Path) -> str:
        rel_path = path.resolve().relative_to(self.root)
        return rel_path.as_posix() if rel_path.parts else "."
