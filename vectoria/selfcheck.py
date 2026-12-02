"""Comprobación de que ninguna clave del llavero aparece en archivos de VectorIA.

Uso: ``python3 main.py --check-secrets``. Nunca imprime las claves: solo rutas.
"""
from __future__ import annotations

from pathlib import Path

from . import paths


def _default_roots() -> list[Path]:
    """Raíces de datos de la aplicación evitando duplicados (p. ej. log_dir en macOS)."""
    candidates = [paths.config_dir(), paths.data_dir(), paths.state_dir(), paths.log_dir()]
    roots: list[Path] = []
    for candidate in candidates:
        resolved = candidate.resolve()
        if any(resolved == r.resolve() or resolved.is_relative_to(r.resolve()) for r in roots):
            continue
        roots.append(candidate)
    return roots


def scan(secrets: dict[str, str], roots: list[Path] | None = None) -> list[tuple[str, str]]:
    """Devuelve ``(proveedor, ruta)`` por cada archivo que contiene una clave."""
    roots = roots or _default_roots()
    needles = {pid: k.encode() for pid, k in secrets.items() if k}
    hits: list[tuple[str, str]] = []
    for root in roots:
        if not root.exists():
            continue
        for p in root.rglob("*"):
            if not p.is_file() or p.is_symlink():
                continue
            try:
                data = p.read_bytes()
            except OSError:
                continue
            for pid, needle in needles.items():
                if needle in data:
                    hits.append((pid, str(p)))
    return hits


def run_cli() -> int:
    from .providers.registry import ProviderRegistry
    from .security.secrets import KeyringSecretStore

    store = KeyringSecretStore()
    ok, msg = store.available()
    print(f"Llavero: {'disponible' if ok else 'NO disponible'} ({msg})")
    if not ok:
        return 2
    registry = ProviderRegistry(store)
    found = {c.id: store.get(c.id) for c in registry.all() if c.needs_key}
    from .mcp.manager import McpManager
    found |= {f"mcp:{n}": store.get(f"mcp:{n}")
              for n in McpManager(store, None).secret_names()}
    found = {k: v for k, v in found.items() if v}
    print(f"Claves en el llavero: {', '.join(sorted(found)) or 'ninguna'}")
    hits = scan(found)
    roots = _default_roots()
    print("Carpetas revisadas: " + ", ".join(str(r) for r in roots))
    if hits:
        for pid, path in hits:
            print(f"✗ La clave de «{pid}» aparece en: {path}")
        return 1
    print("✓ Ninguna clave aparece en archivos, base de datos ni logs.")
    return 0
