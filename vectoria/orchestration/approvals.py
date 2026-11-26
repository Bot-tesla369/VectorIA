"""Aprobaciones humanas: plan, presupuesto, revisión escalada (y en Fase 4: comandos, merge…)."""
from __future__ import annotations

import json
import logging
import threading
import time
from typing import Any, Callable

from .. import events as E
from ..events import EventBus
from ..store import Store

log = logging.getLogger("vectoria.approvals")

KIND_NAMES = {
    "plan": "Plan del orquestador",
    "command": "Ejecutar comando",
    "mcp": "Herramienta MCP",
    "delete": "Borrar archivos",
    "budget": "Superar presupuesto",
    "review": "Revisión manual",
    "review_escalation": "Revisión escalada",
}

Handler = Callable[[dict[str, Any], bool], None]


class Approvals:
    def __init__(self, store: Store, bus: EventBus):
        self.store = store
        self.bus = bus
        self._handlers: dict[str, Handler] = {}
        self._lock = threading.Lock()
        self._waiters: dict[int, tuple[threading.Event, list[bool]]] = {}

    def on(self, kind: str, handler: Handler) -> None:
        self._handlers[kind] = handler

    def request(self, kind: str, title: str, detail: dict[str, Any] | None = None,
                task_id: int | None = None, agent_id: str | None = None) -> int:
        data = dict(detail or {})
        data["title"] = title
        cur = self.store.execute(
            "INSERT INTO approvals(task_id, agent_id, kind, detail_json, status, created_at)"
            " VALUES (?,?,?,?, 'pending', ?)",
            (task_id, agent_id, kind, json.dumps(data, ensure_ascii=False), time.time()))
        aid = int(cur.lastrowid)
        self.store.audit(agent_id or "sistema", "approval.request", f"{kind}#{aid}", "pendiente",
                         {"title": title})
        self.bus.emit(E.APPROVAL_REQUESTED, agent_id=agent_id, task_id=task_id, approval_id=aid,
                      kind=kind, title=title)
        return aid

    def request_and_wait(self, kind: str, title: str, detail: dict[str, Any] | None,
                         cancel: threading.Event | None = None, task_id: int | None = None,
                         agent_id: str | None = None, timeout: float = 900) -> bool:
        """Pide una aprobación y bloquea el hilo del agente hasta la decisión del usuario.

        Si se cancela o pasa ``timeout``, cuenta como denegada.
        """
        aid = self.request(kind, title, detail, task_id, agent_id)
        ev, box = threading.Event(), [False]
        with self._lock:
            self._waiters[aid] = (ev, box)
            # Puede haberse resuelto ya (p. ej. desde un suscriptor del evento).
            row = self.store.query("SELECT status FROM approvals WHERE id=?", (aid,))[0]
            if row["status"] != "pending":
                box[0] = row["status"] == "approved"
                ev.set()
        deadline = time.time() + timeout
        while not ev.wait(0.2):
            if (cancel is not None and cancel.is_set()) or time.time() > deadline:
                self.resolve(aid, False, actor="sistema")
                break
        with self._lock:
            self._waiters.pop(aid, None)
        return box[0]

    def pending(self) -> list[dict[str, Any]]:
        out = []
        for r in self.store.query("SELECT * FROM approvals WHERE status='pending' ORDER BY id"):
            try:
                detail = json.loads(r["detail_json"] or "{}")
            except ValueError:
                detail = {}
            out.append({"id": r["id"], "kind": r["kind"], "task_id": r["task_id"],
                        "agent_id": r["agent_id"], "title": detail.get("title", r["kind"]),
                        "detail": detail, "kind_name": KIND_NAMES.get(r["kind"], r["kind"])})
        return out

    def resolve(self, approval_id: int, approved: bool, actor: str = "usuario") -> bool:
        """Resuelve una aprobación pendiente. Devuelve False si ya estaba resuelta."""
        with self._lock:
            rows = self.store.query("SELECT * FROM approvals WHERE id=? AND status='pending'",
                                    (approval_id,))
            if not rows:
                return False
            r = rows[0]
            status = "approved" if approved else "denied"
            self.store.execute("UPDATE approvals SET status=?, decided_at=? WHERE id=?",
                               (status, time.time(), approval_id))
        detail = json.loads(r["detail_json"] or "{}")
        detail.update({"approval_id": approval_id, "task_id": r["task_id"],
                       "agent_id": r["agent_id"], "kind": r["kind"]})
        self.store.audit(actor, "approval.resolve", f"{r['kind']}#{approval_id}", status)
        self.bus.emit(E.APPROVAL_RESOLVED, task_id=r["task_id"], approval_id=approval_id,
                      kind=r["kind"], approved=approved)
        with self._lock:
            waiter = self._waiters.get(approval_id)
        if waiter:
            waiter[1][0] = approved
            waiter[0].set()
        handler = self._handlers.get(r["kind"])
        if handler:
            try:
                handler(detail, approved)
            except Exception:
                log.exception("Error al aplicar la aprobación %s", approval_id)
        return True
