"""Orquestador: plan → aprobación → ejecución en paralelo → revisión → listo para integrar.

Flujo:
1. El agente orquestador recibe la petición (chat) y llama a ``create_tasks``.
2. Si los ajustes lo piden, el plan queda «propuesto» hasta que el usuario lo aprueba.
3. El scheduler lanza en paralelo las tareas sin dependencias pendientes (máx. N).
4. Cada trabajador termina con ``submit_result``; un revisor responde ``approve`` o
   ``request_changes`` (máx. 2 ciclos; después se escala al usuario).
5. Cuando todas las tareas del plan terminan, el orquestador escribe un resumen.
"""
from __future__ import annotations

import logging
import threading
from pathlib import Path
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from typing import Any, Callable

from .. import events as E
from ..agents.base_prompt import wrap_untrusted
from ..agents.definition import AgentDef
from ..chat import BudgetExceeded, ChatService, ChatTarget
from ..providers.base import ChatMessage, ProviderError
from ..providers.registry import ConfigError
from ..security.policy import PRIVATE, load_project_config
from ..tools.git import GitError, Worktrees
from ..tools.sandbox import Sandbox
from ..tools.workspace import Workspace
from .approvals import Approvals
from .taskboard import STATUS_NAMES, TERMINAL, Task, TaskBoard, TaskError

log = logging.getLogger("vectoria.orchestrator")

DEMO_PROVIDER = ("mock", "mock-rapido")
PLANNING_TOOLS = ("create_tasks", "ask_user")
WORKER_TERMINAL = ("submit_result",)
REVIEW_TERMINAL = ("approve", "request_changes")

ORCHESTRATOR_GUIDE = """\
## Cómo trabajas como orquestador
- Si la petición es ambigua, usa `ask_user(question)` y termina tu turno.
- Si no, divide la petición en 2–6 tareas pequeñas y verificables y llama UNA vez a
  `create_tasks(tasks)`. Cada tarea: `title`, `description`, `acceptance` (criterios de
  aceptación comprobables), `assignee` (id de un agente del equipo, nunca tú mismo) y
  `depends_on` (lista de números 1..N de tareas de este mismo plan; vacía si no depende).
- Las tareas sin dependencias se ejecutan en paralelo. Asigna el trabajo pesado y repetitivo
  a modelos baratos o locales; la revisión la hace el revisor.
- Si la petición es trivial (un saludo, una pregunta corta), responde tú directamente.
"""


def _roster(agents: list[AgentDef], ready: Callable[[AgentDef], str]) -> str:
    lines = ["## Equipo disponible"]
    for a in agents:
        if a.role == "orchestrator":
            continue
        lines.append(f"- @{a.id} — {a.name} ({a.role}) · {a.provider}/{a.model or 'sin modelo'}"
                     f" · {ready(a)}")
    return "\n".join(lines)


class Orchestrator:
    def __init__(self, chat: ChatService, board: TaskBoard, approvals: Approvals,
                 sandbox: Sandbox | None = None):
        self.chat = chat
        self.sandbox = sandbox
        self.board = board
        self.approvals = approvals
        self.store = chat.store
        self.bus = chat.bus
        self.settings = chat.settings
        self._lock = threading.RLock()
        self._running: dict[int, threading.Event] = {}
        self._demo_plans: set[str] = set()
        self._summarized: set[str] = set()
        self._paused = False
        self.pool = ThreadPoolExecutor(
            max_workers=max(1, int(self.settings.get("orchestration.max_parallel_agents", 3))),
            thread_name_prefix="vectoria-task")
        approvals.on("plan", self._on_plan_decision)
        approvals.on("budget", self._on_budget_decision)
        approvals.on("review_escalation", self._on_review_decision)
        approvals.on("review", self._on_review_decision)
        self._unsub = self.bus.subscribe(E.STOP_ALL, lambda _e: self.stop_all())

    # -------------------------------------------------------------- utilidades
    @property
    def max_parallel(self) -> int:
        return max(1, int(self.settings.get("orchestration.max_parallel_agents", 3)))

    def agents(self, project_path: str | None) -> list[AgentDef]:
        """Agentes de ese proyecto (más los globales), sin depender del abierto en la UI."""
        return self.chat.agents.for_project(project_path).list()

    def agent(self, agent_id: str, project_path: str | None) -> AgentDef | None:
        return next((a for a in self.agents(project_path) if a.id == agent_id), None)

    def _readiness(self, a: AgentDef) -> str:
        cfg = self.chat.registry.get(a.provider)
        if cfg is None:
            return "proveedor inexistente"
        if not a.model:
            return "sin modelo"
        if cfg.needs_key and not self.chat.registry.has_key(cfg.id):
            return "sin clave"
        return "listo"

    def _maybe_demo(self, agent: AgentDef, demo: bool) -> AgentDef:
        if not demo:
            return agent
        # Sin reservas: la demo nunca puede acabar en un proveedor real.
        return replace(agent, provider=DEMO_PROVIDER[0], model=DEMO_PROVIDER[1], fallback=[])

    def is_demo(self, plan_id: str | None) -> bool:
        return bool(plan_id) and plan_id in self._demo_plans  # type: ignore[operator]

    def shutdown(self) -> None:
        self.stop_all()
        self._unsub()
        self.pool.shutdown(wait=True, cancel_futures=True)

    # ------------------------------------------------------------- planificar
    def planning_target(self, agent: AgentDef, conversation_id: int, project_id: int | None,
                        project_path: str | None, demo: bool = False,
                        chain: bool = False) -> ChatTarget:
        """Destino de chat para el orquestador, con ``create_tasks`` y ``ask_user`` conectados."""
        plan_id = ("chain-" if chain else "demo-" if demo else "plan-") + uuid.uuid4().hex[:8]
        if chain:
            claude, codex = self.agent("claude", project_path), self.agent("chatgpt", project_path)
            if (not project_path or claude is None or codex is None or
                    claude.provider != "claude-cli" or codex.provider != "codex-cli" or
                    getattr(self.chat.registry.get(claude.provider), "type", "") != "cli" or
                    getattr(self.chat.registry.get(codex.provider), "type", "") != "cli"):
                raise ProviderError("config", "La cadena necesita un proyecto y los agentes @claude "
                                    "(claude-cli) y @chatgpt (codex-cli).")
            if codex.permissions.write != "worktree":
                raise ProviderError("config", "@chatgpt necesita permiso de escritura worktree para la cadena.")
            self.chat.preflight(self.chat.target_for(claude, project_path))
            self.chat.preflight(self.chat.target_for(codex, project_path))
            agent = replace(claude, role="orchestrator", tools=["read_file", "list_dir", "search_text"])
        agent = self._maybe_demo(agent, demo)
        if demo:
            self._demo_plans.add(plan_id)

        def create_tasks(args: dict[str, Any]) -> tuple[bool, str]:
            if self.board.plan(plan_id):
                return False, "Ya has creado el plan de esta petición."
            try:
                ids = [a.id for a in self.agents(project_path) if a.role != "orchestrator"]
                specs = args.get("tasks")
                if chain:
                    if (not isinstance(specs, list) or len(specs) != 1 or
                            not isinstance(specs[0], dict) or
                            specs[0].get("assignee") != "chatgpt" or specs[0].get("depends_on")):
                        return False, "La cadena requiere UNA tarea asignada a chatgpt, sin dependencias."
                need = chain or bool(self.settings.get("orchestration.require_plan_approval", True))
                tasks = self.board.create_plan(plan_id, specs, ids, conversation_id,
                                               project_id, "proposed" if need else "pending")
            except TaskError as e:
                return False, f"Plan rechazado: {e} Corrígelo y vuelve a llamar a create_tasks."
            self.store.audit(agent.id, "plan.create", plan_id, "ok", {"tareas": len(tasks)})
            if need:
                self.approvals.request(
                    "plan", f"Plan de {len(tasks)} tareas", {
                        "plan_id": plan_id,
                        "tasks": [{"id": t.id, "title": t.title, "assignee": t.assignee,
                                   "depends_on": t.depends_on, "description": t.description,
                                   "acceptance": t.acceptance} for t in tasks]},
                    agent_id=agent.id)
                return True, (f"Plan {plan_id} creado con {len(tasks)} tareas; espera la "
                              "aprobación del usuario. Termina tu turno con un resumen breve.")
            self.kick()
            return True, f"Plan {plan_id} creado con {len(tasks)} tareas y en ejecución."

        def ask_user(args: dict[str, Any]) -> tuple[bool, str]:
            q = str(args.get("question", "")).strip()
            self.store.add_message(conversation_id, "agent", q, agent_id=agent.id,
                                   meta={"question": True, "plan_id": plan_id})
            self.bus.emit(E.AGENT_MESSAGE, agent_id=agent.id, kind="question", text=q,
                          request_id=f"ask-{uuid.uuid4().hex[:6]}")
            return True, "Pregunta mostrada al usuario. Termina tu turno y espera su respuesta."

        handlers = {"create_tasks": create_tasks, "ask_user": ask_user}
        handlers.update(self._message_handler(agent.id, conversation_id, None, project_path))
        tools = list(dict.fromkeys([*agent.tools, *PLANNING_TOOLS]))
        if agent.role != "orchestrator":
            tools = [t for t in tools if t not in ("create_tasks", "update_task")]
        agent = replace(agent, tools=tools)
        roster = _roster(self.agents(project_path), self._readiness)
        target = self.chat.target_for(agent, project_path, handlers, terminal=PLANNING_TOOLS,
                                      extra_context=[ORCHESTRATOR_GUIDE, roster] + ([
                                          "## Cadena Claude → Codex → Claude\nCrea UNA tarea para "
                                          "chatgpt, sin dependencias: incluye el plan completo en "
                                          "description y los criterios verificables en acceptance. "
                                          "Daniel debe aprobarla antes de ejecutar. Claude revisará "
                                          "después el diff y la salida de las pruebas."
                                      ] if chain else []))
        target.sensitivity = self._sensitivity_floor(project_id)
        return target

    def _message_handler(self, sender: str, conversation_id: int | None,
                         task_id: int | None, project_path: str | None) -> dict[str, Any]:
        def send_message(args: dict[str, Any]) -> tuple[bool, str]:
            to = str(args.get("to", "")).lstrip("@").strip()
            text = str(args.get("text", "")).strip()
            if self.agent(to, project_path) is None:
                return False, f"No existe el agente «{to}»."
            if conversation_id is not None:
                self.store.add_message(conversation_id, "agent", text, agent_id=sender,
                                       meta={"to": to, "coordination": True, "task_id": task_id})
            self.bus.emit(E.AGENT_MESSAGE, agent_id=sender, task_id=task_id, kind="coordination",
                          to=to, text=text, request_id=f"msg-{uuid.uuid4().hex[:6]}")
            return True, f"Mensaje entregado a @{to}."
        return {"send_message": send_message}

    def _inbox(self, agent_id: str, conversation_id: int | None) -> str:
        if conversation_id is None:
            return ""
        rows = self.store.query(
            "SELECT agent_id, content FROM messages WHERE conversation_id=? AND "
            "json_extract(meta_json,'$.coordination')=1 AND json_extract(meta_json,'$.to')=? "
            "ORDER BY id DESC LIMIT 10", (conversation_id, agent_id))
        return "\n".join(f"- de @{r['agent_id']}: {r['content']}" for r in reversed(rows))

    # -------------------------------------------------------------- decisiones
    def _on_plan_decision(self, detail: dict[str, Any], approved: bool) -> None:
        plan_id = detail.get("plan_id", "")
        for t in self.board.plan(plan_id):
            if t.status == "proposed":
                self.board.update(t.id, status="pending" if approved else "cancelled")
        if approved:
            self.kick()

    def _on_budget_decision(self, detail: dict[str, Any], approved: bool) -> None:
        task_id = detail.get("task_id")
        if approved:
            self.chat.approve_budget_override(detail.get("budget_key", ""))
            if task_id:
                self.board.update(task_id, status="pending")
            self.kick()
        elif task_id:
            self.board.update(task_id, status="failed",
                              result="Cancelada: no se aprobó superar el presupuesto.")
            self._after_task(task_id)

    def _on_review_decision(self, detail: dict[str, Any], approved: bool) -> None:
        task_id = detail.get("task_id")
        if not task_id:
            return
        if approved:
            self.board.update(task_id, status="approved")
        else:
            self.board.update(task_id, status="failed")
        self._after_task(task_id)

    # --------------------------------------------------------------- scheduler
    def kick(self) -> None:
        """Lanza las tareas listas hasta llenar los huecos de paralelismo."""
        with self._lock:
            if self._paused:
                return
            # Primero, cancelar en cascada lo que depende de tareas fallidas o canceladas.
            for task in self.board.blocked(exclude=self._running):
                self.board.update(task.id, status="cancelled",
                                  result="Cancelada: una tarea de la que depende falló.")
                self._after_task(task.id)
            for task in self.board.ready(exclude=self._running):
                if len(self._running) >= self.max_parallel:
                    break
                cancel = threading.Event()
                self._running[task.id] = cancel
                self.pool.submit(self._run_task, task.id, cancel)

    def running(self) -> list[int]:
        with self._lock:
            return list(self._running)

    def stop_all(self) -> None:
        with self._lock:
            evs = list(self._running.values())
        for ev in evs:
            ev.set()

    def cancel_task(self, task_id: int) -> None:
        with self._lock:
            ev = self._running.get(task_id)
        if ev:
            ev.set()
        else:
            t = self.board.get(task_id)
            if t and t.status not in TERMINAL:
                self.board.update(task_id, status="cancelled")
                self._after_task(task_id)

    def retry_task(self, task_id: int, assignee: str | None = None) -> None:
        fields: dict[str, Any] = {"status": "pending"}
        if assignee:
            fields["assignee_agent_id"] = assignee
        self.board.update(task_id, **fields)
        self.kick()

    # ------------------------------------------------------------ worktrees
    def _project_path(self, task: Task) -> str | None:
        row = self.store.get_project(task.project_id) if task.project_id else None
        return row["path"] if row is not None else None

    def _sensitivity_floor(self, project_id: int | None) -> str:
        """Si la tarea es de un proyecto que ya no se encuentra, se trata como privada."""
        if project_id is not None and self.store.get_project(project_id) is None:
            return PRIVATE
        return "normal"

    def worktrees_for(self, task: Task) -> Worktrees | None:
        path = self._project_path(task)
        return Worktrees(path) if path else None

    def diff(self, task_id: int) -> str:
        t = self.board.get(task_id)
        if t is None or not t.worktree:
            return ""
        try:
            wts = self.worktrees_for(t)
            return wts.diff(task_id) if wts else ""
        except GitError as e:
            return f"(no se pudo obtener el diff: {e})"

    def integrate(self, task_id: int) -> tuple[bool, str, list[str]]:
        """Integra (merge local) una tarea aprobada. Es la aprobación humana del merge."""
        t = self.board.get(task_id)
        if t is None or t.status != "approved":
            return False, "Solo se integran tareas en «Listo para integrar».", []
        if not t.worktree:
            self.board.update(task_id, status="done")
            self.store.audit("usuario", "task.integrate", f"#{task_id}", "ok (sin cambios)")
            return True, "Tarea sin cambios de código: marcada como hecha.", []
        try:
            wts = self.worktrees_for(t)
            assert wts is not None
            res = wts.merge(task_id, t.title)
        except (GitError, AssertionError) as e:
            return False, f"No se pudo integrar: {e}", []
        self.store.audit("usuario", "task.integrate", f"#{task_id}",
                         "ok" if res.ok else "conflicto", {"conflictos": res.conflicts})
        if not res.ok:
            return False, res.message, res.conflicts
        wts.remove(task_id)
        self.board.update(task_id, status="done", worktree=None)
        return True, res.message, []

    def discard(self, task_id: int) -> None:
        """Descarta los cambios de una tarea (borra su worktree y su rama)."""
        t = self.board.get(task_id)
        if t is None:
            return
        self.cancel_task(task_id)
        if t.worktree:
            try:
                wts = self.worktrees_for(t)
                if wts:
                    wts.remove(task_id)
            except GitError:
                pass
        self.board.update(task_id, status="cancelled", worktree=None)
        self.store.audit("usuario", "task.discard", f"#{task_id}", "ok")

    def mark_integrated(self, task_id: int) -> None:
        """Compatibilidad: equivale a integrar."""
        self.integrate(task_id)

    # ----------------------------------------------------------------- ejecución
    def _workspace(self, agent: AgentDef, task: Task, cancel: threading.Event,
                   write: bool) -> Workspace:
        """Herramientas de archivos/git/comandos del agente para esta tarea."""
        project = self._project_path(task)
        wt_path = None
        wts = None
        if project and task.worktree:
            wts = self.worktrees_for(task)
            wt_path = task.worktree
        pcfg = load_project_config(project)

        def ask(kind: str, title: str, detail: dict[str, Any]) -> bool:
            return self.approvals.request_and_wait(kind, f"@{agent.id} · #{task.id}: {title}",
                                                   detail, cancel, task.id, agent.id)

        def audit(action: str, target: str, result: str) -> None:
            self.store.audit(agent.id, action, f"#{task.id} {target}", result)

        return Workspace(
            wt_path or project, wt_path if write else None, worktrees=wts, task_id=task.id,
            sandbox=self.sandbox if write else None,
            allowed_commands=[*agent.permissions.allowed_commands, *pcfg.allowed_commands],
            network_allowed=agent.permissions.network, ask=ask, audit=audit,
            project_key=project or "", cancel=cancel)

    def _target(self, agent: AgentDef, task: Task, handlers: dict[str, Any],
                terminal: tuple[str, ...], workspace: Workspace | None = None) -> ChatTarget:
        agent = self._maybe_demo(agent, self.is_demo(task.plan_id))
        project = self._project_path(task)
        handlers = {**handlers, **self._message_handler(agent.id, task.conversation_id, task.id,
                                                        project)}
        if workspace is not None:
            handlers = {**workspace.handlers(agent.tools), **handlers}
        target = self.chat.target_for(agent, self._project_path(task), handlers, terminal)
        target.sensitivity = self._sensitivity_floor(task.project_id)
        return target

    def _run_agent(self, target: ChatTarget, prompt: str, task: Task, cancel: threading.Event,
                   kind: str) -> tuple[str, tuple[str, dict[str, Any]] | None]:
        self.chat.preflight(target)
        built = self.chat.context.build(target.executor.agent, target.executor.memory,  # type: ignore[union-attr]
                                        [ChatMessage("user", prompt)], target.project_path,
                                        ["## Plan actual\n" + wrap_untrusted(
                                            self.board.summary(task.plan_id or ""), "plan")],
                                        target.executor.skills)  # type: ignore[union-attr]
        timeout = float(self.settings.get("limits.task_timeout_s", 1800))
        timer = threading.Timer(timeout, cancel.set)
        timer.daemon = True
        timer.start()
        try:
            res = self.chat.runtime.run(target, built.system, built.messages, cancel,
                                        f"task-{task.id}-{kind}", task_id=task.id)
        finally:
            timer.cancel()
        self.bus.emit(E.AGENT_STATUS, agent_id=target.agent_id, task_id=task.id, status="done",
                      request_id=f"task-{task.id}-{kind}")
        return res.text, res.terminal

    def _worker_prompt(self, task: Task) -> str:
        parts = [f"# Tarea #{task.id}: {task.title}", task.description or "(sin descripción)",
                 f"## Criterios de aceptación\n{task.acceptance or '(no especificados)'}"]
        deps = []
        for d in task.depends_on:
            dt = self.board.get(d)
            if dt and dt.result:
                deps.append(f"### #{dt.id} {dt.title}\n{dt.result}")
        if deps:
            parts.append("## Resultados de las tareas de las que dependes\n"
                         + wrap_untrusted("\n\n".join(deps), "tareas previas"))
        if task.review_notes and task.review_cycles > 0:
            parts.append(f"## El revisor pidió cambios (ciclo {task.review_cycles})\n"
                         + wrap_untrusted(task.review_notes, "revisor")
                         + "\n\n### Tu entrega anterior\n" + wrap_untrusted(task.result or "", "entrega"))
        inbox = self._inbox(task.assignee or "", task.conversation_id)
        if inbox:
            parts.append("## Mensajes para ti\n" + wrap_untrusted(inbox, "equipo"))
        parts.append("Cuando termines, llama a `submit_result(summary)` con tu entrega completa "
                     "(si no tienes esa herramienta, responde con la entrega).")
        return "\n\n".join(parts)

    def _reviewer(self, task: Task) -> AgentDef | None:
        if (task.plan_id or "").startswith("chain-"):
            claude = self.agent("claude", self._project_path(task))
            if claude and claude.provider == "claude-cli" and self._readiness(claude) == "listo":
                return replace(claude, role="reviewer",
                               tools=["read_file", "list_dir", "search_text", "git_diff"])
            return None
        demo = self.is_demo(task.plan_id)
        for a in self.agents(self._project_path(task)):
            # Los nuevos CLI se usan por petición explícita; no sustituyen al revisor API.
            if a.provider in ("claude-cli", "codex-cli"):
                continue
            if a.role == "reviewer" and a.id != task.assignee and \
                    (demo or self._readiness(a) == "listo"):
                return a
        return None

    def _run_task(self, task_id: int, cancel: threading.Event) -> None:
        try:
            self._execute(task_id, cancel)
        except Exception:
            log.exception("Error inesperado en la tarea %s", task_id)
            try:
                self.board.update(task_id, status="failed", result="Error interno (ver logs).")
            except Exception:
                pass
        finally:
            with self._lock:
                self._running.pop(task_id, None)
            self._after_task(task_id)

    def _execute(self, task_id: int, cancel: threading.Event) -> None:
        task = self.board.get(task_id)
        if task is None:
            return
        agent = self.agent(task.assignee or "", self._project_path(task))
        if agent is None:
            self.board.update(task_id, status="failed",
                              result=f"El agente «{task.assignee}» ya no existe.")
            return
        if (task.plan_id or "").startswith("chain-") and (
                agent.provider != "codex-cli" or agent.permissions.write != "worktree" or
                agent.fallback or getattr(self.chat.registry.get(agent.provider), "type", "") != "cli"):
            self.board.update(task_id, status="failed",
                              result="La configuración de @chatgpt cambió; la cadena requiere "
                              "codex-cli, escritura worktree y ninguna reserva API.")
            return
        task = self.board.update(task_id, status="in_progress")

        # --- worktree (solo agentes que escriben o ejecutan comandos, con proyecto git)
        needs_wt = agent.permissions.write != "none" or agent.permissions.commands == "sandbox"
        wts: Worktrees | None = None
        # La demo nunca toca el proyecto del usuario.
        if needs_wt and self._project_path(task) and not self.is_demo(task.plan_id):
            try:
                wts = self.worktrees_for(task)
                assert wts is not None
                path = wts.create(task_id)
                task = self.board.update(task_id, worktree=str(path))
            except GitError as e:
                self.board.update(task_id, status="failed", result=f"Worktree: {e}")
                return

        # --- trabajo
        submitted: dict[str, str] = {}

        def submit_result(args: dict[str, Any]) -> tuple[bool, str]:
            submitted["summary"] = str(args.get("summary", ""))
            return True, "Entrega registrada. Pasa a revisión."

        # submit_result es el canal de entrega de toda tarea; el resto, solo lo declarado.
        tools = list(dict.fromkeys([*agent.tools, "submit_result"]))
        worker = self._target(replace(agent, tools=tools), task,
                              {"submit_result": submit_result}, WORKER_TERMINAL,
                              self._workspace(agent, task, cancel, write=wts is not None))
        try:
            text, _ = self._run_agent(worker, self._worker_prompt(task), task, cancel, "work")
        except ProviderError as e:
            self._handle_error(task, worker, e)
            return
        except ConfigError as e:
            self.board.update(task_id, status="failed", result=f"Configuración: {e}")
            return
        result = submitted.get("summary") or text or "(sin entrega)"
        diff, tests = "", ""
        if wts is not None:
            try:
                wts.commit_all(task_id, f"VectorIA: tarea #{task_id} — {task.title}"[:200])
                diff = wts.diff(task_id)
            except GitError as e:
                diff = f"(no se pudo preparar el diff: {e})"
            tests = self._run_tests(task, cancel)
            if tests:
                result += f"\n\n### Tests en el sandbox\n```\n{tests[-3000:]}\n```"
        task = self.board.update(task_id, status="review", result=result,
                                 cost_usd=self.store.task_cost(task_id))
        if cancel.is_set():
            self.board.update(task_id, status="cancelled")
            return

        # --- revisión
        reviewer = self._reviewer(task)
        if reviewer is None:
            self.approvals.request(
                "review", f"Revisar a mano: #{task.id} {task.title}",
                {"task_id": task.id, "result": result[:4000],
                 "motivo": "No hay ningún revisor configurado y listo."},
                task_id=task.id, agent_id=task.assignee)
            return
        verdict: dict[str, Any] = {}

        def approve(args: dict[str, Any]) -> tuple[bool, str]:
            verdict.update(ok=True, notes=str(args.get("notes", "")))
            return True, "Tarea aprobada."

        def request_changes(args: dict[str, Any]) -> tuple[bool, str]:
            verdict.update(ok=False, notes=str(args.get("notes", "")))
            return True, "Cambios solicitados."

        max_cycles = (2 if (task.plan_id or "").startswith("chain-") else
                      int(self.settings.get("limits.max_review_cycles", 2)))
        rtools = list(dict.fromkeys([*reviewer.tools, "approve", "request_changes"]))
        rtarget = self._target(replace(reviewer, tools=rtools), task,
                               {"approve": approve, "request_changes": request_changes},
                               REVIEW_TERMINAL,
                               self._workspace(reviewer, task, cancel, write=False))
        prompt = (f"# Revisión de la tarea #{task.id}: {task.title}\n\n{task.description}\n\n"
                  f"## Criterios de aceptación\n{task.acceptance or '(no especificados)'}\n\n"
                  f"## Entrega de @{task.assignee}\n" + wrap_untrusted(result, "entrega") +
                  (f"\n\n## Diff (lo que se integraría)\n" + wrap_untrusted(diff or "(sin cambios)",
                                                                             "diff")
                   if wts is not None else "") +
                  f"\n\nCiclo de revisión: {task.review_cycles + 1} de {max_cycles}.\n"
                  "Responde llamando a `approve(notes)` si cumple los criterios, o a "
                  "`request_changes(notes)` con cambios concretos y priorizados.")
        try:
            text, _ = self._run_agent(rtarget, prompt, task, cancel, "review")
        except ProviderError as e:
            self._handle_error(task, rtarget, e, phase="revisión")
            return
        except ConfigError as e:
            self.board.update(task_id, status="failed", result=f"Configuración: {e}")
            return
        if not verdict:
            verdict = {"ok": False, "notes": text or "El revisor no emitió veredicto."}
        cost = self.store.task_cost(task_id)
        if verdict["ok"]:
            self.board.update(task_id, status="approved", review_notes=verdict["notes"] or None,
                              cost_usd=cost)
            return
        cycles = task.review_cycles + 1
        if cycles >= max_cycles:
            self.board.update(task_id, status="review", review_cycles=cycles,
                              review_notes=verdict["notes"], cost_usd=cost)
            self.approvals.request(
                "review_escalation", f"#{task.id} {task.title}: {cycles} ciclos sin aprobar",
                {"task_id": task.id, "notes": verdict["notes"][:2000], "result": result[:4000]},
                task_id=task.id, agent_id=reviewer.id)
            return
        self.board.update(task_id, status="changes_requested", review_cycles=cycles,
                          review_notes=verdict["notes"], cost_usd=cost)

    def _run_tests(self, task: Task, cancel: threading.Event) -> str:
        """Ejecuta ``test_command`` del proyecto en el sandbox sin red (si está configurado)."""
        project = self._project_path(task)
        cmd = load_project_config(project).test_command
        if not cmd or not task.worktree or cancel.is_set():
            return ""
        if self.sandbox is None:
            return "(tests no ejecutados: sandbox no configurado)"
        ok, msg = self.sandbox.status()
        if not ok:
            return f"(tests no ejecutados: {msg})"
        try:
            res = self.sandbox.run(cmd, Path(task.worktree), cancel=cancel)
        except RuntimeError as e:
            return f"(tests no ejecutados: {e})"
        self.store.audit("sandbox", "tests.run", f"#{task.id} {cmd}", f"exit {res.exit_code}")
        return f"$ {cmd}\n{res.summary()}"

    def _handle_error(self, task: Task, target: ChatTarget, e: ProviderError,
                      phase: str = "trabajo") -> None:
        if e.kind == "cancelled":
            self.board.update(task.id, status="cancelled", result=task.result)
        elif isinstance(e, BudgetExceeded):
            key = f"agent:{target.agent_id}" if e.is_agent else target.provider_id
            self.board.update(task.id, status="failed", result=f"En pausa: {e.user_message()}")
            self.approvals.request("budget", f"#{task.id}: {e.user_message()}",
                                   {"task_id": task.id, "budget_key": key},
                                   task_id=task.id, agent_id=target.agent_id)
        else:
            self.board.update(task.id, status="failed",
                              result=f"Error en {phase} (@{target.agent_id}): {e.user_message()}")
        self.store.audit(target.agent_id, f"task.{phase}", f"#{task.id}", f"error:{e.kind}")

    # ------------------------------------------------------------------ cierre
    def _after_task(self, task_id: int) -> None:
        self.kick()
        task = self.board.get(task_id)
        if task is None or not task.plan_id:
            return
        tasks = self.board.plan(task.plan_id)
        if not tasks or any(t.status not in TERMINAL for t in tasks):
            return
        with self._lock:
            if task.plan_id in self._summarized:
                return
            self._summarized.add(task.plan_id)
        try:
            self.pool.submit(self._summarize, task.plan_id, tasks)
        except RuntimeError:  # cerrando la app
            pass

    def _summarize(self, plan_id: str, tasks: list[Task]) -> None:
        conv = tasks[0].conversation_id
        project = self._project_path(tasks[0])
        orch = next((a for a in self.agents(project) if a.role == "orchestrator"), None)
        ok = sum(t.status in {"approved", "done"} for t in tasks)
        fallback = (f"**Plan terminado:** {ok} de {len(tasks)} tareas listas para integrar.\n\n"
                    + "\n".join(f"- #{t.id} {t.title} — {STATUS_NAMES[t.status]}" for t in tasks))
        text = fallback
        if orch is not None and not plan_id.startswith("chain-"):
            # El resumen lleva resultados del proyecto: mismas reglas que las tareas.
            target = self.chat.target_for(
                replace(self._maybe_demo(orch, self.is_demo(plan_id)), tools=[]),
                project)
            target.sensitivity = self._sensitivity_floor(tasks[0].project_id)
            prompt = ("# Resumen del plan\nEscribe para el usuario un resumen breve (máx. 8 "
                      "líneas) de lo conseguido y lo que falta.\n\n"
                      + wrap_untrusted(self.board.summary(plan_id, include_results=True), "plan"))
            try:
                self.chat.preflight(target)
                res = self.chat.runtime.run(target, self.chat.context.system_prompt(
                    target.executor.agent, target.executor.memory),  # type: ignore[union-attr]
                    [ChatMessage("user", prompt)], threading.Event(), f"summary-{plan_id}")
                if res.text.strip():
                    text = res.text.strip() + "\n\n" + fallback
            except (ProviderError, ConfigError) as e:
                log.info("Resumen del plan sin modelo: %s", e)
        agent_id = orch.id if orch else "orquestador"
        if conv is not None:
            self.store.add_message(conv, "agent", text, agent_id=agent_id,
                                   meta={"plan_id": plan_id, "summary": True})
        self.bus.emit(E.AGENT_MESSAGE, agent_id=agent_id, kind="summary", text=text,
                      plan_id=plan_id, request_id=f"summary-{plan_id}")
        self.store.audit(agent_id, "plan.done", plan_id, "ok", {"listas": ok, "total": len(tasks)})

    def wait_idle(self, timeout: float = 30.0) -> bool:
        """Para tests: espera a que no quede ninguna tarea en ejecución."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            with self._lock:
                if not self._running:
                    return True
            time.sleep(0.02)
        return False
