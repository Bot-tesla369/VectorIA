"""Modelos de cada proveedor API, para elegirlos de una lista.

Se piden con la clave guardada (listar no consume tokens) y se recuerdan en
``api_models.json`` para que la lista esté disponible al abrir la app.
"""
from __future__ import annotations

import json
import re
import threading

from .. import paths
from ..config import atomic_write_text
from .registry import ProviderConfig, ProviderRegistry

# El listado de algunos proveedores mezcla modelos que no sirven para conversar.
NOT_CHAT = re.compile(r"embed|tts|whisper|transcribe|dall-e|image|imagen|veo-|lyria|aqa|"
                      r"moderation|audio|realtime|speech|rerank|sora|-ocr|babbage|davinci|"
                      r"robotics|computer-use", re.I)
_lock = threading.Lock()


def _read() -> dict[str, list[str]]:
    try:
        data = json.loads((paths.config_dir() / "api_models.json").read_text(encoding="utf-8"))
        return {k: [str(m) for m in v] for k, v in data.items() if isinstance(v, list)}
    except (OSError, ValueError, AttributeError):
        return {}


def remember(pid: str, ids: list[str]) -> int:
    ids = list(dict.fromkeys(m for m in ids if m and not NOT_CHAT.search(m)))
    if ids:
        with _lock:
            data = _read()
            data[pid] = ids
            atomic_write_text(paths.config_dir() / "api_models.json", json.dumps(data, indent=1))
    return len(ids)


def choices(cfg: ProviderConfig) -> list[str]:
    """Predeterminado, listado del proveedor, sugeridos y modelos con precio."""
    return [m for m in dict.fromkeys([cfg.default_model, *_read().get(cfg.id, []),
                                      *cfg.suggested_models, *cfg.pricing]) if m]


def refresh(registry: ProviderRegistry, pid: str) -> int:
    """Pide la lista al proveedor; usa la red, así que va fuera del hilo gráfico."""
    return remember(pid, [m.id for m in registry.create(pid).list_models()])
