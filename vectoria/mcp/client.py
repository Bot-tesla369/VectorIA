"""Cliente MCP mínimo por stdio: JSON-RPC 2.0, un mensaje por línea.

Solo herramientas (``initialize``, ``tools/list``, ``tools/call``). Todo está acotado:
tamaño de línea, tiempo, páginas y el rastro de ``stderr``.
"""
from __future__ import annotations

import json
import logging
import os
import signal
import select
import subprocess
import threading
import time
from collections import deque
from typing import Any

from .. import __version__
from ..platform_utils import popen_group_kwargs, terminate_process_tree

log = logging.getLogger("vectoria.mcp")

PROTOCOL = "2025-11-25"
SUPPORTED = {"2024-11-05", "2025-03-26", "2025-06-18", PROTOCOL}
MAX_LINE = 4 * 1024 * 1024
MAX_PAGES = 20
MAX_TOOLS = 200
STDERR_CHUNKS = 40


class McpError(RuntimeError):
    pass


class McpClient:
    def __init__(self, argv: list[str], env: dict[str, str], cwd: str | None = None):
        self.argv, self.env, self.cwd = argv, env, cwd
        self.proc: subprocess.Popen[bytes] | None = None
        self._lock = threading.Lock()
        self._write = threading.Lock()
        self._pending: dict[int, tuple[threading.Event, dict[str, Any]]] = {}
        self._next = 0
        self._stderr: deque[bytes] = deque(maxlen=STDERR_CHUNKS)
        self._broken = ""
        self._readers: list[threading.Thread] = []

    # ---------------------------------------------------------------- proceso
    @property
    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None and not self._broken

    def start(self, timeout: float = 120.0, cancel: threading.Event | None = None) -> None:
        try:
            self.proc = subprocess.Popen(self.argv, cwd=self.cwd, env=self.env,
                                         stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                         stderr=subprocess.PIPE, **popen_group_kwargs())
        except OSError as e:
            raise McpError(f"no se pudo ejecutar «{self.argv[0]}»: {e.strerror or e}") from None
        assert self.proc.stdin is not None
        if os.name != "nt" and hasattr(os, "set_blocking"):
            os.set_blocking(self.proc.stdin.fileno(), False)
        self._readers = [threading.Thread(target=target, daemon=True, name=name)
                         for target, name in ((self._read, "mcp-stdout"),
                                              (self._read_errors, "mcp-stderr"))]
        for thread in self._readers:
            thread.start()
        try:
            res = self.request("initialize", {
                "protocolVersion": PROTOCOL, "capabilities": {},
                "clientInfo": {"name": "VectorIA", "version": __version__}}, timeout, cancel)
            if res.get("protocolVersion") not in SUPPORTED:
                raise McpError(f"versión de protocolo no admitida: {res.get('protocolVersion')}")
            self.notify("notifications/initialized", {})
        except McpError:
            self.close()
            raise

    def close(self) -> None:
        proc = self.proc
        if proc is None:
            return
        try:
            if proc.stdin:
                proc.stdin.close()
        except OSError:
            pass
        for graceful in (None, True, False):
            if graceful is not None:
                terminate_process_tree(proc, graceful=graceful)
            try:
                proc.wait(timeout=1.5)
                break
            except subprocess.TimeoutExpired:
                continue
        terminate_process_tree(proc, graceful=False)       # hijos que hayan quedado
        self._fail("sesión cerrada")
        for thread in self._readers:
            if thread is not threading.current_thread():
                thread.join(timeout=1)
        for stream in (proc.stdout, proc.stderr):
            if stream is not None:
                stream.close()

    def stderr_tail(self) -> str:
        return b"".join(self._stderr).decode("utf-8", "replace").strip()[-600:]

    # ----------------------------------------------------------------- lectura
    def _fail(self, reason: str) -> None:
        with self._lock:
            self._broken = self._broken or reason
            pending = list(self._pending.values())
        for event, _ in pending:
            event.set()

    def _read(self) -> None:
        assert self.proc is not None and self.proc.stdout is not None
        out = self.proc.stdout
        try:
            while True:
                line = out.readline(MAX_LINE + 1)
                if not line:
                    break
                if len(line) > MAX_LINE:
                    self._fail("el servidor envió un mensaje demasiado grande")
                    self.close()
                    return
                try:
                    msg = json.loads(line)
                except ValueError:
                    log.debug("Línea no JSON del servidor MCP ignorada")
                    continue
                if isinstance(msg, dict):
                    self._dispatch(msg)
        except (OSError, ValueError):
            pass
        self._fail("el servidor terminó")

    def _read_errors(self) -> None:
        assert self.proc is not None and self.proc.stderr is not None
        try:
            while chunk := self.proc.stderr.read1(2048):
                self._stderr.append(chunk)
        except (OSError, ValueError):
            pass

    def _dispatch(self, msg: dict[str, Any]) -> None:
        if "method" in msg:
            if "id" in msg:                      # petición del servidor
                reply: dict[str, Any] = {"jsonrpc": "2.0", "id": msg["id"]}
                if msg["method"] == "ping":
                    reply["result"] = {}
                else:
                    reply["error"] = {"code": -32601, "message": "no admitido"}
                try:
                    self._send(reply)
                except McpError:
                    pass
            return                               # notificaciones: se ignoran
        with self._lock:
            slot = self._pending.get(msg.get("id"))  # type: ignore[arg-type]
        if slot:
            slot[1].update(msg)
            slot[0].set()

    # ----------------------------------------------------------------- envío
    def _send(self, msg: dict[str, Any]) -> None:
        data = (json.dumps(msg, ensure_ascii=False) + "\n").encode()
        try:
            with self._write:
                assert self.proc is not None and self.proc.stdin is not None
                if len(data) > MAX_LINE:
                    raise McpError("petición demasiado grande")
                if os.name == "nt":
                    if self._broken:
                        raise McpError("el servidor no lee las peticiones")
                    self.proc.stdin.write(data)
                    self.proc.stdin.flush()
                    return
                fd = self.proc.stdin.fileno()
                deadline = time.monotonic() + 2
                remaining = memoryview(data)
                while remaining:
                    if self._broken or time.monotonic() > deadline:
                        raise McpError("el servidor no lee las peticiones")
                    if select.select([], [fd], [], .1)[1]:
                        try:
                            written = os.write(fd, remaining)
                            remaining = remaining[written:]
                        except BlockingIOError:
                            continue
        except (OSError, ValueError, AssertionError):
            raise McpError("no se pudo escribir al servidor") from None

    def notify(self, method: str, params: dict[str, Any]) -> None:
        self._send({"jsonrpc": "2.0", "method": method, "params": params})

    def request(self, method: str, params: dict[str, Any], timeout: float = 60.0,
                cancel: threading.Event | None = None) -> dict[str, Any]:
        event, box = threading.Event(), {}
        with self._lock:
            if self._broken:
                raise McpError(self._broken)
            self._next += 1
            rid = self._next
            self._pending[rid] = (event, box)
        try:
            self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
            deadline = time.monotonic() + timeout
            while not event.wait(0.1):
                cancelled = cancel is not None and cancel.is_set()
                if cancelled or time.monotonic() > deadline:
                    try:
                        self.notify("notifications/cancelled", {"requestId": rid})
                    except McpError:
                        pass
                    self.close()
                    raise McpError("cancelado" if cancelled else
                                   f"sin respuesta a {method} en {timeout:.0f} s")
        finally:
            with self._lock:
                self._pending.pop(rid, None)
        if not box:
            tail = self.stderr_tail()
            raise McpError(self._broken + (f": {tail}" if tail else ""))
        if "error" in box:
            err = box["error"]
            text = err.get("message") if isinstance(err, dict) else err
            raise McpError(str(text)[:500])
        result = box.get("result")
        return result if isinstance(result, dict) else {}

    # ------------------------------------------------------------- herramientas
    def list_tools(self, timeout: float = 30.0,
                   cancel: threading.Event | None = None) -> list[dict[str, Any]]:
        tools: list[dict[str, Any]] = []
        cursor = None
        for _ in range(MAX_PAGES):
            res = self.request("tools/list", {"cursor": cursor} if cursor else {}, timeout, cancel)
            tools += [t for t in res.get("tools") or [] if isinstance(t, dict) and t.get("name")]
            cursor = res.get("nextCursor")
            if not cursor or len(tools) >= MAX_TOOLS:
                break
        return tools[:MAX_TOOLS]

    def call_tool(self, name: str, arguments: dict[str, Any], timeout: float = 120.0,
                  cancel: threading.Event | None = None) -> tuple[bool, str]:
        res = self.request("tools/call", {"name": name, "arguments": arguments}, timeout, cancel)
        parts = []
        for item in res.get("content") or []:
            if not isinstance(item, dict):
                continue
            if item.get("type") == "text":
                parts.append(str(item.get("text", "")))
            else:
                parts.append(f"[contenido «{item.get('type')}» omitido]")
        if not parts and res.get("structuredContent") is not None:
            parts.append(json.dumps(res["structuredContent"], ensure_ascii=False))
        return not res.get("isError"), "\n".join(parts) or "(sin contenido)"
