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
        handler = self._handlers.get(r["kind"])
        if handler:
            try:
                handler(detail, approved)
            except Exception:
                log.exception("Error al aplicar la aprobación %s", approval_id)
        return True
