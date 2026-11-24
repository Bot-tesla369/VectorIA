"""Tablero de tareas: creación con dependencias, detección de ciclos y transiciones de estado."""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any, Iterable

from .. import events as E
from ..events import EventBus
from ..store import Store

STATUSES = ("proposed", "pending", "in_progress", "review", "changes_requested", "approved",
            "done", "failed", "cancelled")
STATUS_NAMES = {
    "proposed": "Propuesta", "pending": "Pendiente", "in_progress": "En curso",
    "review": "En revisión", "changes_requested": "Cambios pedidos",
    "approved": "Listo para integrar", "done": "Hecho", "failed": "Fallida",
    "cancelled": "Cancelada",
}
# Una dependencia está satisfecha cuando la tarea de la que depende está aprobada o hecha.
SATISFIED = frozenset({"approved", "done"})
TERMINAL = frozenset({"approved", "done", "failed", "cancelled"})
RUNNABLE = frozenset({"pending", "changes_requested"})
MAX_TASKS_PER_PLAN = 12


class TaskError(ValueError):
    pass


@dataclass
class Task:
    id: int
    title: str
    description: str = ""
    acceptance: str = ""
    assignee: str | None = None
    status: str = "pending"
    depends_on: list[int] = field(default_factory=list)
    plan_id: str | None = None
    conversation_id: int | None = None
    project_id: int | None = None
    result: str | None = None
    worktree: str | None = None
    review_cycles: int = 0
    review_notes: str | None = None
    cost_usd: float = 0.0
    created_at: float = 0.0
    updated_at: float = 0.0

    @classmethod
    def from_row(cls, r: Any) -> "Task":
        try:
            deps = [int(x) for x in json.loads(r["depends_on_json"] or "[]")]
        except (ValueError, TypeError):
            deps = []
        return cls(id=r["id"], title=r["title"], description=r["description"],
                   acceptance=r["acceptance"], assignee=r["assignee_agent_id"],
                   status=r["status"], depends_on=deps, plan_id=r["plan_id"],
                   conversation_id=r["conversation_id"], project_id=r["project_id"],
                   result=r["result"], worktree=r["worktree"],
                   review_cycles=r["review_cycles"],
                   review_notes=r["review_notes"], cost_usd=r["cost_usd"],
                   created_at=r["created_at"], updated_at=r["updated_at"])


def check_cycles(deps: dict[int, list[int]]) -> None:
    """Lanza ``TaskError`` si el grafo de dependencias tiene un ciclo (orden topológico)."""
    indeg = {n: 0 for n in deps}
    for n, ds in deps.items():
        for d in ds:
            if d not in deps:
                raise TaskError(f"La tarea {n} depende de una tarea inexistente ({d}).")
            indeg[n] += 1
    ready = [n for n, k in indeg.items() if k == 0]
    seen = 0
    children: dict[int, list[int]] = {n: [] for n in deps}
    for n, ds in deps.items():
        for d in ds:
            children[d].append(n)
    while ready:
        n = ready.pop()
        seen += 1
        for c in children[n]:
            indeg[c] -= 1
            if indeg[c] == 0:
                ready.append(c)
    if seen != len(deps):
        raise TaskError("Las dependencias forman un ciclo.")


class TaskBoard:
    def __init__(self, store: Store, bus: EventBus):
        self.store = store
        self.bus = bus

    # ------------------------------------------------------------------ crear
    def create_plan(self, plan_id: str, specs: list[dict[str, Any]], agents: Iterable[str],
                    conversation_id: int | None = None, project_id: int | None = None,
                    status: str = "proposed") -> list[Task]:
        """Crea las tareas de un plan. ``depends_on`` usa índices 1..N dentro de ``specs``."""
        if not isinstance(specs, list) or not specs:
            raise TaskError("El plan debe tener al menos una tarea.")
        if len(specs) > MAX_TASKS_PER_PLAN:
            raise TaskError(f"Demasiadas tareas (máx. {MAX_TASKS_PER_PLAN}).")
        agent_ids = set(agents)
        deps_by_index: dict[int, list[int]] = {}
        for i, spec in enumerate(specs, 1):
            if not isinstance(spec, dict):
                raise TaskError(f"La tarea {i} no es un objeto.")
            if not str(spec.get("title") or "").strip():
                raise TaskError(f"La tarea {i} no tiene título.")
            assignee = str(spec.get("assignee") or "").lstrip("@").strip()
            if assignee not in agent_ids:
                raise TaskError(f"La tarea {i} está asignada a «{assignee}», que no existe. "
                                f"Agentes: {', '.join(sorted(agent_ids))}.")
            deps = spec.get("depends_on") or []
            if not isinstance(deps, list) or not all(isinstance(d, int) for d in deps):
                raise TaskError(f"«depends_on» de la tarea {i} debe ser una lista de números.")
            if i in deps:
                raise TaskError(f"La tarea {i} depende de sí misma.")
            deps_by_index[i] = list(dict.fromkeys(deps))
        check_cycles(deps_by_index)
        now = time.time()
        ids: dict[int, int] = {}
        for i, spec in enumerate(specs, 1):
            cur = self.store.execute(
                "INSERT INTO tasks(project_id, plan_id, conversation_id, title, description,"
                " acceptance, assignee_agent_id, status, depends_on_json, created_at, updated_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (project_id, plan_id, conversation_id, str(spec["title"]).strip()[:200],
                 str(spec.get("description") or "").strip(),
                 str(spec.get("acceptance") or "").strip(),
                 str(spec["assignee"]).lstrip("@").strip(), status, "[]", now, now))
            ids[i] = int(cur.lastrowid)
        for i, deps in deps_by_index.items():
            if deps:
                self.store.execute("UPDATE tasks SET depends_on_json=? WHERE id=?",
                                   (json.dumps([ids[d] for d in deps]), ids[i]))
        tasks = [self.get(ids[i]) for i in sorted(ids)]
        for t in tasks:
            self.bus.emit(E.TASK_CREATED, agent_id=t.assignee, task_id=t.id, plan_id=plan_id,
                          title=t.title, status=t.status)
        return tasks  # type: ignore[return-value]

    # ----------------------------------------------------------------- leer
    def get(self, task_id: int) -> Task | None:
        rows = self.store.query("SELECT * FROM tasks WHERE id=?", (task_id,))
        return Task.from_row(rows[0]) if rows else None

    def plan(self, plan_id: str) -> list[Task]:
        return [Task.from_row(r) for r in
                self.store.query("SELECT * FROM tasks WHERE plan_id=? ORDER BY id", (plan_id,))]

    def recent(self, limit: int = 200) -> list[Task]:
        return [Task.from_row(r) for r in
                self.store.query("SELECT * FROM tasks ORDER BY id DESC LIMIT ?", (limit,))][::-1]

    def ready(self, exclude: Iterable[int] = ()) -> list[Task]:
        """Tareas ejecutables: pendientes cuyas dependencias están satisfechas."""
        skip = set(exclude)
        rows = self.store.query(
            "SELECT * FROM tasks WHERE status IN ('pending','changes_requested') ORDER BY id")
        out = []
        for r in rows:
            t = Task.from_row(r)
            if t.id in skip:
                continue
            if all((d := self.get(dep)) is not None and d.status in SATISFIED
                   for dep in t.depends_on):
                out.append(t)
        return out

    def blocked(self, exclude: Iterable[int] = ()) -> list[Task]:
        """Tareas pendientes que nunca podrán ejecutarse porque una dependencia falló."""
        skip = set(exclude)
        rows = self.store.query(
            "SELECT * FROM tasks WHERE status IN ('pending','changes_requested') ORDER BY id")
        return [t for t in map(Task.from_row, rows)
                if t.id not in skip and self.blocked_by_failure(t)]

    def blocked_by_failure(self, task: Task) -> bool:
        return any((d := self.get(dep)) is not None and d.status in {"failed", "cancelled"}
                   for dep in task.depends_on)

    # ---------------------------------------------------------- actualizar
    def update(self, task_id: int, **fields: Any) -> Task:
        allowed = {"status", "result", "review_cycles", "review_notes", "assignee_agent_id",
                   "cost_usd", "worktree"}
        bad = set(fields) - allowed
        if bad:
            raise TaskError(f"Campos no editables: {', '.join(sorted(bad))}")
        if "status" in fields and fields["status"] not in STATUSES:
            raise TaskError(f"Estado inválido: {fields['status']}")
        sets = ", ".join(f"{k}=?" for k in fields) + ", updated_at=?"
        self.store.execute(f"UPDATE tasks SET {sets} WHERE id=?",
                           (*fields.values(), time.time(), task_id))
        task = self.get(task_id)
        if task is None:
            raise TaskError(f"No existe la tarea {task_id}.")
        self.bus.emit(E.TASK_UPDATED, agent_id=task.assignee, task_id=task.id,
                      plan_id=task.plan_id, status=task.status, title=task.title)
        return task

    def summary(self, plan_id: str, include_results: bool = False) -> str:
        """Resumen en Markdown del plan (para el contexto de los agentes)."""
        lines = []
        for t in self.plan(plan_id):
            deps = f" (depende de {', '.join('#' + str(d) for d in t.depends_on)})" if t.depends_on else ""
            lines.append(f"- #{t.id} [{STATUS_NAMES[t.status]}] {t.title} → @{t.assignee}{deps}")
            if include_results and t.result:
                lines.append(f"  Resultado: {t.result[:600]}")
        return "\n".join(lines)
