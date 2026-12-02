"""Almacén de claves de API.

Las claves viven **solo** en el llavero del sistema (KWallet/Secret Service) a
través de ``keyring``, servicio ``vectoria``. Nunca en archivos, logs, eventos
ni variables de entorno. Si no hay un backend seguro, no se guarda nada.
"""
from __future__ import annotations

import logging
import threading
from typing import Protocol

from ..platform_utils import keyring_hint
from .redact import forget_secret, register_secret

log = logging.getLogger("vectoria.secrets")

SERVICE = "vectoria"

# Backends que no son seguros o no guardan nada.
_INSECURE_MARKERS = ("plaintext", "null", "fail", "keyrings.alt", "chainer.chainerbackend")


class SecretStoreError(RuntimeError):
    pass


class SecretStore(Protocol):
    def available(self) -> tuple[bool, str]: ...
    def get(self, provider_id: str) -> str | None: ...
    def set(self, provider_id: str, key: str) -> None: ...
    def delete(self, provider_id: str) -> None: ...


def _backend_is_secure(backend: object) -> tuple[bool, str]:
    """Comprueba que el backend activo cifra las claves (KWallet, Secret Service…)."""
    name = f"{type(backend).__module__}.{type(backend).__name__}"
    backends = getattr(backend, "backends", None)
    if backends is not None:  # ChainerBackend: vale si alguno de sus hijos es seguro
        if not backends:
            return False, "No hay ningún llavero disponible."
        for child in backends:
            ok, _ = _backend_is_secure(child)
            if ok:
                return True, f"{type(child).__name__} (vía keyring)"
        return False, f"Ningún backend seguro en {name}."
    low = name.lower()
    if any(m in low for m in _INSECURE_MARKERS):
        return False, f"El backend {name} no es seguro (texto plano o vacío)."
    try:
        priority = float(getattr(backend, "priority", 0))
    except Exception:
        priority = 0
    if priority <= 0:
        return False, f"El backend {name} no está operativo."
    return True, type(backend).__name__


class KeyringSecretStore:
    """Claves en el llavero del sistema, con caché en memoria del proceso."""

    def __init__(self, service: str = SERVICE):
        self.service = service
        self._cache: dict[str, str | None] = {}
        self._lock = threading.Lock()
        self._status: tuple[bool, str] | None = None

    def available(self) -> tuple[bool, str]:
        if self._status is None:
            try:
                import keyring
                self._status = _backend_is_secure(keyring.get_keyring())
            except Exception as e:  # keyring roto o sin D-Bus
                self._status = (False, f"keyring no disponible: {type(e).__name__}")
        return self._status

    def _require(self) -> None:
        ok, msg = self.available()
        if not ok:
            raise SecretStoreError(
                f"No hay un llavero seguro disponible ({msg}). Por seguridad, VectorIA no "
                f"guarda claves en texto plano. Comprueba que {keyring_hint()} esté activo y "
                "vuelve a intentarlo.")

    def get(self, provider_id: str) -> str | None:
        with self._lock:
            if provider_id in self._cache:
                return self._cache[provider_id]
        ok, _ = self.available()
        if not ok:
            return None
        import keyring
        try:
            value = keyring.get_password(self.service, provider_id)
        except Exception as e:
            log.warning("No se pudo leer la clave de %s del llavero: %s", provider_id,
                        type(e).__name__)
            return None
        register_secret(value)
        with self._lock:
            self._cache[provider_id] = value
        return value

    def set(self, provider_id: str, key: str) -> None:
        key = (key or "").strip()
        if not key:
            raise SecretStoreError("La clave está vacía.")
        self._require()
        import keyring
        try:
            keyring.set_password(self.service, provider_id, key)
        except Exception as e:
            raise SecretStoreError(f"El llavero rechazó la clave ({type(e).__name__}).") from None
        register_secret(key)
        with self._lock:
            self._cache[provider_id] = key
        log.info("Clave de %s guardada en el llavero", provider_id)

    def delete(self, provider_id: str) -> None:
        self._require()
        import keyring
        try:
            keyring.delete_password(self.service, provider_id)
        except Exception:
            pass  # no existía
        with self._lock:
            forget_secret(self._cache.get(provider_id))
            self._cache[provider_id] = None
        log.info("Clave de %s borrada del llavero", provider_id)


class MemorySecretStore:
    """Llavero falso en memoria (tests y modo demo)."""

    def __init__(self, initial: dict[str, str] | None = None, ok: bool = True):
        self._data = dict(initial or {})
        self._ok = ok
        for v in self._data.values():
            register_secret(v)

    def available(self) -> tuple[bool, str]:
        return (True, "memoria") if self._ok else (False, "sin llavero")

    def get(self, provider_id: str) -> str | None:
        return self._data.get(provider_id)

    def keys(self) -> list[str]:
        return list(self._data)

    def set(self, provider_id: str, key: str) -> None:
        if not self._ok:
            raise SecretStoreError("No hay un llavero seguro disponible.")
        if not key.strip():
            raise SecretStoreError("La clave está vacía.")
        self._data[provider_id] = key.strip()
        register_secret(key)

    def delete(self, provider_id: str) -> None:
        self._data.pop(provider_id, None)
