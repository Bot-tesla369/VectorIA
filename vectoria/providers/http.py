"""Utilidades HTTP compartidas: SSE, reintentos, mapeo de errores y cancelación."""
from __future__ import annotations

import json
import logging
import random
import threading
import time
from contextlib import contextmanager
from email.utils import parsedate_to_datetime
from typing import Any, Callable, Iterator, TypeVar

import httpx

from ..security.redact import redact
from .base import ProviderError

log = logging.getLogger("vectoria.providers")

T = TypeVar("T")

DEFAULT_TIMEOUT = httpx.Timeout(connect=10.0, read=120.0, write=30.0, pool=10.0)
USER_AGENT = "VectorIA"


def make_client(timeout: float | None = None, transport: httpx.BaseTransport | None = None
                ) -> httpx.Client:
    t = httpx.Timeout(connect=10.0, read=timeout, write=30.0, pool=10.0) if timeout else DEFAULT_TIMEOUT
    # trust_env=False: no heredamos proxies/credenciales de variables de entorno.
    return httpx.Client(timeout=t, transport=transport, trust_env=False, follow_redirects=False,
                        headers={"User-Agent": USER_AGENT})


def parse_retry_after(value: str | None) -> float | None:
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        return max(0.0, parsedate_to_datetime(value).timestamp() - time.time())
    except (TypeError, ValueError):
        return None


def _error_text(body: bytes | str) -> str:
    """Extrae un mensaje legible del cuerpo de error (JSON o texto), redactado y corto."""
    text = body.decode("utf-8", "replace") if isinstance(body, bytes) else body
    msg = text
    try:
        data = json.loads(text)
        err = data.get("error", data) if isinstance(data, dict) else data
        if isinstance(err, dict):
            msg = str(err.get("message") or err.get("msg") or err.get("type") or text)
        elif isinstance(err, str):
            msg = err
    except (ValueError, AttributeError):
        pass
    return redact(msg.strip())[:300]


def error_from_status(status: int, body: bytes | str, headers: httpx.Headers | None = None
                      ) -> ProviderError:
    detail = _error_text(body)
    low = detail.lower()
    retry_after = parse_retry_after(headers.get("retry-after")) if headers else None
    if status in (401, 403):
        kind = "auth"
    elif status == 402 or any(w in low for w in ("insufficient", "balance", "quota", "credit",
                                                 "billing", "saldo")):
        kind = "quota"
    elif status == 429:
        kind = "rate_limit"
    elif status == 404:
        kind = "not_found"
    elif status in (408,):
        kind = "timeout"
    elif status >= 500 or status == 529:
        kind = "server"
    else:
        kind = "bad_request"
    return ProviderError(kind, detail, status=status, retry_after=retry_after)


def with_retries(fn: Callable[[], T], cancel: threading.Event, max_retries: int = 3,
                 base_delay: float = 1.0, max_delay: float = 30.0,
                 sleep: Callable[[float], None] | None = None) -> T:
    """Ejecuta ``fn`` reintentando errores transitorios con backoff exponencial y jitter.

    Solo se reintenta si todavía no se ha emitido ningún token (lo controla quien
    llama lanzando errores no reintentables una vez empezado el streaming).
    """
    attempt = 0
    while True:
        if cancel.is_set():
            raise ProviderError("cancelled")
        try:
            return fn()
        except ProviderError as e:
            if not e.retryable or attempt >= max_retries or cancel.is_set():
                raise
            delay = e.retry_after if e.retry_after is not None else \
                min(max_delay, base_delay * (2 ** attempt)) + random.uniform(0, base_delay)
            delay = min(delay, 120.0)
            log.info("Reintento %d/%d en %.1fs (%s)", attempt + 1, max_retries, delay, e.kind)
            if sleep is not None:
                sleep(delay)
            elif cancel.wait(delay):
                raise ProviderError("cancelled") from None
            attempt += 1


@contextmanager
def cancellable(response: httpx.Response, cancel: threading.Event) -> Iterator[None]:
    """Cierra la respuesta si se cancela, desbloqueando una lectura en curso."""
    done = threading.Event()

    def watch() -> None:
        while not done.is_set():
            if cancel.wait(0.2):
                try:
                    response.close()
                except Exception:
                    pass
                return

    th = threading.Thread(target=watch, name="vectoria-cancel", daemon=True)
    th.start()
    try:
        yield
    finally:
        done.set()


def iter_sse(lines: Iterator[str], cancel: threading.Event) -> Iterator[tuple[str, str]]:
    """Convierte líneas SSE en pares ``(evento, datos)``."""
    event = ""
    data: list[str] = []
    for line in lines:
        if cancel.is_set():
            raise ProviderError("cancelled")
        if line == "":
            if data:
                yield event or "message", "\n".join(data)
            event, data = "", []
            continue
        if line.startswith(":"):
            continue  # comentario / keep-alive
        name, _, value = line.partition(":")
        if value.startswith(" "):
            value = value[1:]
        if name == "event":
            event = value
        elif name == "data":
            data.append(value)
    if data:
        yield event or "message", "\n".join(data)


def stream_post(client: httpx.Client, url: str, headers: dict[str, str], body: dict[str, Any],
                cancel: threading.Event, handle: Callable[[Iterator[tuple[str, str]]], T]) -> T:
    """POST en streaming. Lanza ``ProviderError`` con el estado HTTP si falla."""
    try:
        with client.stream("POST", url, headers=headers, json=body) as resp:
            if resp.status_code >= 400:
                raise error_from_status(resp.status_code, resp.read(), resp.headers)
            with cancellable(resp, cancel):
                try:
                    return handle(iter_sse(resp.iter_lines(), cancel))
                except (httpx.StreamClosed, httpx.ReadError):
                    if cancel.is_set():
                        raise ProviderError("cancelled") from None
                    raise
    except ProviderError:
        raise
    except httpx.TimeoutException:
        raise ProviderError("timeout") from None
    except (httpx.ConnectError, httpx.RemoteProtocolError, httpx.ReadError, httpx.NetworkError) as e:
        if cancel.is_set():
            raise ProviderError("cancelled") from None
        raise ProviderError("network", type(e).__name__) from None
    except httpx.HTTPError as e:
        raise ProviderError("network", type(e).__name__) from None


def get_json(client: httpx.Client, url: str, headers: dict[str, str]) -> Any:
    try:
        resp = client.get(url, headers=headers)
    except httpx.TimeoutException:
        raise ProviderError("timeout") from None
    except httpx.HTTPError as e:
        raise ProviderError("network", type(e).__name__) from None
    if resp.status_code >= 400:
        raise error_from_status(resp.status_code, resp.content, resp.headers)
    try:
        return resp.json()
    except ValueError:
        raise ProviderError("bad_request", "respuesta no es JSON") from None
