"""Chat 1:1 con un agente: streaming, herramientas, cancelación, coste, presupuesto y política.

Core puro (sin Qt). La UI llama a ``ChatService.send`` y recibe el progreso a
través del ``EventBus``.
"""
from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import events as E
from .agents.base_prompt import BASE_SYSTEM, wrap_untrusted
from .agents.context import ContextBuilder
from .agents.definition import DEFAULT_AGENT, AgentDef, AgentRepository
from .agents.memory import AgentMemory
from .agents.runtime import AgentRuntime, RunResult
from .agents.skills import SkillRepository
from .config import Settings
from .communication import Exchange, bind_communication, run_terminal_agent
from .events import EventBus
from .providers.base import ChatMessage, ProviderError
from .providers.cli import efforts_for
from .providers.pricing import unpriced_note
from .providers.registry import ConfigError, ProviderConfig, ProviderRegistry
from .providers.terminal_bridge import TerminalBridge
from .security.policy import PRIVATE, load_project_config, strictest
from .security.redact import redact_with_findings
from .store import Store
from .tools.memory_tools import ToolExecutor

if TYPE_CHECKING:
    from .mcp.manager import McpManager

log = logging.getLogger("vectoria.chat")

DEFAULT_AGENT_ID = DEFAULT_AGENT
DEFAULT_AGENT_NAME = "Asistente"
DEFAULT_AGENT_PROMPT = (
    "Eres el asistente general del usuario. Respondes con claridad y brevedad, y propones "
    "pasos concretos cuando te piden ayuda con un proyecto.")
HISTORY_LIMIT = 40


class BudgetExceeded(ProviderError):
    def __init__(self, provider: str, spent: float, budget: float, agent: bool = False):
        what = "El agente" if agent else "El proveedor"
        super().__init__("budget", f"{what} «{provider}» lleva ${spent:.2f} de ${budget:.2f} hoy")
        self.provider = provider
        self.spent = spent
        self.budget = budget
        self.is_agent = agent


@dataclass
class ChatTarget:
    provider_id: str
    model: str
    agent_id: str = DEFAULT_AGENT_ID
    agent_name: str = DEFAULT_AGENT_NAME
    system: str = BASE_SYSTEM + "\n" + DEFAULT_AGENT_PROMPT
    max_tokens: int = 8192
    temperature: float | None = None
    tools: list[str] = field(default_factory=list)
    executor: ToolExecutor | None = None
    budget_daily_usd: float | None = None
    color: str = "#ff1744"
    project_path: str | None = None
    # Mínimo exigido por quien crea el destino; la del proyecto se suma en cada envío.
    sensitivity: str = "normal"
    fallback: list[str] = field(default_factory=list)   # «proveedor/modelo», en orden
    terminal_tools: tuple[str, ...] = ()
    effort: str | None = None                            # nivel de razonamiento, si se admite
    extra_context: list[str] = field(default_factory=list)


def check_region_policy(sensitivity: str, region: str, provider_name: str) -> None:
    """Un proyecto privado no puede enviar contexto a proveedores con región CN."""
    if sensitivity == PRIVATE and region == "CN":
        raise ProviderError(
            "policy",
            f"este proyecto es privado y «{provider_name}» procesa los datos en China. "
            "Elige un proveedor de otra región.")


class ChatService:
    def __init__(self, store: Store, registry: ProviderRegistry, bus: EventBus,
                 settings: Settings, max_workers: int = 3,
                 agents: AgentRepository | None = None, skills: SkillRepository | None = None):
        self.store = store
        self.registry = registry
        self.bus = bus
        self.settings = settings
        self.agents = agents or AgentRepository()
        self.skills = skills or SkillRepository()
        self.mcp: "McpManager | None" = None          # lo conecta la app
        self.context = ContextBuilder(
            self.skills, window_tokens=int(settings.get("context.window_tokens", 128_000) or 128_000),
            compact_ratio=float(settings.get("context.compact_ratio", 0.7)),
            chars_per_token=int(settings.get("context.chars_per_token", 4)))
        self.runtime = AgentRuntime(store, registry, bus, settings, self.enforce_policy,
                                    self.preflight)
        self.terminal_bridge = TerminalBridge()
        self.pool = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="vectoria-chat")
        self._cancels: dict[str, threading.Event] = {}
        self._lock = threading.Lock()
        self._budget_overrides: set[tuple[str, str]] = set()   # (proveedor|agente, día)
        self._unsub = bus.subscribe(E.STOP_ALL, lambda _e: self.cancel_all())

    # ---------------------------------------------------------------- control
    def cancel_all(self) -> int:
        with self._lock:
            evs = list(self._cancels.values())
        for ev in evs:
            ev.set()
        return len(evs)

    def cancel(self, request_id: str) -> None:
        with self._lock:
            ev = self._cancels.get(request_id)
        if ev:
            ev.set()

    def busy(self) -> bool:
        with self._lock:
            return bool(self._cancels)

    def shutdown(self) -> None:
        self.cancel_all()
        self._unsub()
        self.pool.shutdown(wait=True, cancel_futures=True)

    def approve_budget_override(self, key: str) -> None:
        """El usuario aprueba superar el presupuesto de hoy de un proveedor o agente."""
        self._budget_overrides.add((key, time.strftime("%Y-%m-%d")))
        self.store.audit("usuario", "budget.override", key, "aprobado")

    def _overridden(self, key: str) -> bool:
        return (key, time.strftime("%Y-%m-%d")) in self._budget_overrides

    # ---------------------------------------------------------------- agentes
    def memory_for(self, agent_id: str) -> AgentMemory:
        """Memoria del agente según el proyecto abierto en la interfaz."""
        return self._memory(self.agents.memory_dir(agent_id))

    def _memory(self, folder: Path) -> AgentMemory:
        return AgentMemory(folder, int(self.settings.get("memory.index_max_lines", 200)))

    def target_for(self, agent: AgentDef, project_path: str | None = None,
                   handlers: dict[str, Any] | None = None, terminal: tuple[str, ...] = (),
                   extra_context: list[str] | None = None) -> ChatTarget:
        """Construye el destino de chat a partir de un ``AGENT.md``.

        Memoria y skills salen del agente y del proyecto recibidos, no del que esté abierto
        en la interfaz.
        """
        memory = self._memory(self.agents.memory_dir_of(agent))
        skills = self.skills.for_project(project_path)
        target = ChatTarget(
            provider_id=agent.provider, model=agent.model, agent_id=agent.id,
            agent_name=agent.name, system="", max_tokens=agent.max_tokens,
            temperature=agent.temperature, tools=list(agent.tools),
            executor=ToolExecutor(agent, memory, skills, handlers),
            budget_daily_usd=agent.budget_daily_usd, color=agent.color,
            project_path=project_path, terminal_tools=terminal,
            extra_context=list(extra_context or []), fallback=list(agent.fallback),
            effort=agent.extra.get("effort")
            if agent.extra.get("effort") in efforts_for(agent.provider) else None)
        manager = self.mcp
        if manager is not None and agent.mcp:
            assert target.executor is not None

            def is_private() -> bool:                 # se consulta en cada uso
                return self.effective_sensitivity(target) == PRIVATE
            target.executor.loaders.append(lambda cancel: manager.tools_for(
                agent.mcp, agent.id, project_path, is_private, cancel))
        return target

    # ---------------------------------------------------------------- política
    def effective_sensitivity_for(self, project_path: str | None, declared: str = "normal",
                                  target_sensitivity: str = "normal") -> str:
        """La más restrictiva entre lo declarado, la base de datos y ``project.yaml``.

        Se consulta en el momento: un proyecto que pasa a privado corta el siguiente envío.
        """
        values: list[str | None] = [declared, target_sensitivity]
        if project_path:
            values.append(self.store.project_sensitivity(project_path))
            values.append(load_project_config(project_path).sensitivity)
        return strictest(*values)

    def effective_sensitivity(self, target: ChatTarget, declared: str = "normal") -> str:
        """La más restrictiva entre lo declarado, la base de datos y ``project.yaml``."""
        return self.effective_sensitivity_for(target.project_path, declared, target.sensitivity)

    def enforce_policy(self, target: ChatTarget, cfg: ProviderConfig,
                       declared: str = "normal") -> None:
        """Bloquea (y audita) un envío que la política de región no permite."""
        sensitivity = self.effective_sensitivity(target, declared)
        try:
            check_region_policy(sensitivity, cfg.region, cfg.name)
        except ProviderError:
            self.store.audit("router", "policy.block", f"{cfg.id}/{target.model}", "bloqueado",
                             {"region": cfg.region, "sensitivity": sensitivity,
                              "agent": target.agent_id})
            raise

    # ------------------------------------------------------------------ envío
    def preflight(self, target: ChatTarget, sensitivity: str = "normal") -> None:
        """Comprobaciones síncronas antes de enviar. Lanza ``ProviderError``."""
        cfg = self.registry.get(target.provider_id)
        if cfg is None:
            raise ProviderError("config", f"proveedor «{target.provider_id}» desconocido")
        if not cfg.enabled:
            raise ProviderError("config", f"«{cfg.name}» está desactivado")
        if not target.model:
            raise ProviderError("config", f"elige un modelo para «{cfg.name}»")
        if cfg.needs_key and not self.registry.has_key(cfg.id):
            raise ProviderError("config", f"falta la clave de «{cfg.name}» (vista APIs)")
        self.enforce_policy(target, cfg, sensitivity)
        if cfg.budget_daily_usd is not None:
            spent = self.store.cost_today(provider=cfg.id)
            if spent >= cfg.budget_daily_usd and not self._overridden(cfg.id):
                raise BudgetExceeded(cfg.name, spent, cfg.budget_daily_usd)
        if target.budget_daily_usd is not None:
            spent = self.store.cost_today(agent_id=target.agent_id)
            key = f"agent:{target.agent_id}"
            if spent >= target.budget_daily_usd and not self._overridden(key):
                raise BudgetExceeded(target.agent_name, spent, target.budget_daily_usd, agent=True)

    def send(self, conversation_id: int, text: str, target: ChatTarget,
             sensitivity: str = "normal") -> tuple[str, "Future[Any]"]:
        """Envía ``text`` y devuelve ``(request_id, future)``. Lanza errores de preflight."""
        self.preflight(target, sensitivity)
        # Lo declarado acompaña al destino para que el bucle del agente también lo aplique.
        target = replace(target, sensitivity=strictest(target.sensitivity, sensitivity))
        clean, kinds = redact_with_findings(text)
        if kinds:
            self.store.audit("filtro_secretos", "redact", f"{target.provider_id}/{target.model}",
                             "redactado", {"tipos": sorted(set(kinds)), "n": len(kinds)})
        history = self._history(conversation_id, target.agent_id, target.provider_id, clean)
        meta: dict[str, Any] = {"to": target.agent_id}
        if kinds:
            meta["redacted"] = sorted(set(kinds))
        user_id = self.store.add_message(conversation_id, "user", clean, meta=meta)
        request_id = uuid.uuid4().hex[:12]
        cancel = threading.Event()
        with self._lock:
            self._cancels[request_id] = cancel
        if kinds:
            self.bus.emit(E.AGENT_MESSAGE, agent_id="sistema", request_id=request_id,
                          kind="notice", text="He ocultado posibles secretos de tu mensaje "
                          f"antes de enviarlo ({', '.join(sorted(set(kinds)))}).")
        fut = self.pool.submit(self._run, request_id, conversation_id, user_id, history, target,
                               cancel)
        return request_id, fut

    def send_terminal(self, conversation_id: int, text: str, agent: AgentDef,
                      project_path: str | None = None,
                      sensitivity: str = "normal") -> tuple[str, "Future[Any]"]:
        """Envía ``text`` a un agente Terminal en su sesión kitty con relevo central."""
        cfg = self.registry.get(agent.provider)
        if cfg is None:
            raise ProviderError("config", f"proveedor «{agent.provider}» desconocido")
        if not cfg.enabled:
            raise ProviderError("config", f"«{cfg.name}» está desactivado")
        eff_sensitivity = self.effective_sensitivity_for(project_path, sensitivity)
        self.enforce_policy(self.target_for(agent, project_path), cfg, eff_sensitivity)
        clean, kinds = redact_with_findings(text)
        if kinds:
            self.store.audit("filtro_secretos", "redact", f"{agent.provider}/{agent.model}",
                             "redactado", {"tipos": sorted(set(kinds)), "n": len(kinds)})
        meta: dict[str, Any] = {"to": agent.id}
        if kinds:
            meta["redacted"] = sorted(set(kinds))
        self.store.add_message(conversation_id, "user", clean, meta=meta)
        self.store.audit(agent.id, "terminal_bridge.send", agent.provider, "ok")
        request_id = uuid.uuid4().hex[:12]
        cancel = threading.Event()
        with self._lock:
            self._cancels[request_id] = cancel
        if kinds:
            self.bus.emit(E.AGENT_MESSAGE, agent_id="sistema", request_id=request_id,
                          kind="notice", text="He ocultado posibles secretos de tu mensaje "
                          f"antes de enviarlo ({', '.join(sorted(set(kinds)))}).")
        fut = self.pool.submit(self._run_terminal, request_id, conversation_id, agent, clean,
                               project_path, eff_sensitivity, cancel)
        return request_id, fut

    def _run_terminal(self, request_id: str, conversation_id: int, agent: AgentDef, text: str,
                      project_path: str | None, sensitivity: str,
                      cancel: threading.Event) -> str | None:
        try:
            return run_terminal_agent(
                self, request_id, conversation_id, agent, text, project_path, cancel,
                sensitivity=sensitivity, allow_handoff=True)
        except Exception:
            log.exception("Error inesperado en el puente de terminal")
            self.bus.emit(E.AGENT_MESSAGE, agent_id=agent.id, request_id=request_id, kind="error",
                          text="", error="Error interno (ver logs)",
                          provider=agent.provider, model=agent.model)
            self.bus.emit(E.AGENT_STATUS, agent_id=agent.id, status="error", request_id=request_id)
            return None
        finally:
            with self._lock:
                self._cancels.pop(request_id, None)

    def _history(self, conversation_id: int, agent_id: str, provider_id: str,
                 new_text: str) -> list[ChatMessage]:
        """Conversación compartida: lo propio con sus roles, lo de otros agentes como contexto.

        Los mensajes entre el usuario y otros agentes se agrupan, marcados como datos no
        confiables, delante del siguiente mensaje dirigido a este agente. Así todos saben qué
        se ha dicho sin romper la alternancia usuario/asistente que exigen los proveedores.
        """
        rows = self.store.query(
            "SELECT * FROM (SELECT * FROM messages WHERE conversation_id=? AND "
            "author_type IN ('user','agent') ORDER BY id DESC LIMIT ?) ORDER BY id",
            (conversation_id, HISTORY_LIMIT))
        out: list[ChatMessage] = []
        others: list[str] = []

        def name(aid: str) -> str:
            agent = self.agents.get(aid)
            return agent.name if agent else aid

        def with_context(text: str) -> str:
            if not others:
                return text
            block = wrap_untrusted("\n\n".join(others), "conversación con otros agentes")
            others.clear()
            return ("Contexto: mensajes del chat compartido entre el usuario y otros agentes "
                    "desde tu última intervención.\n" + block + "\n\nMensaje para ti:\n" + text)

        for r in rows:
            try:
                meta = json.loads(r["meta_json"] or "{}")
            except ValueError:
                meta = {}
            if meta.get("error") or (meta.get("cancelled") and not r["content"]):
                continue
            if r["author_type"] == "user":
                to = meta.get("to") or DEFAULT_AGENT_ID
                if to == agent_id:
                    out.append(ChatMessage("user", with_context(r["content"])))
                else:
                    others.append(f"Usuario → @{to}: {r['content']}")
            elif meta.get("coordination") and meta.get("to") == agent_id:
                out.append(ChatMessage("user", with_context(
                    f"Mensaje de @{r['agent_id']}:\n" + wrap_untrusted(
                        r["content"], f"mensaje de @{r['agent_id']}"))))
            elif r["agent_id"] == agent_id and not meta.get("coordination"):
                raw = meta.get("raw") if meta.get("provider") == provider_id else None
                out.append(ChatMessage("assistant", r["content"], raw=raw,
                                       raw_provider=meta.get("provider")))
            else:
                others.append(f"{name(r['agent_id'])} (@{r['agent_id']}): {r['content']}")
        while out and out[0].role != "user":
            out.pop(0)
        out.append(ChatMessage("user", with_context(new_text)))
        return out

    def _run(self, request_id: str, conversation_id: int, user_msg_id: int,
             history: list[ChatMessage], target: ChatTarget, cancel: threading.Event,
             exchange: Exchange | None = None, path: tuple[str, ...] = (),
             allow_terminal: bool = True) -> RunResult | None:
        agent = target.agent_id
        cfg = self.registry.get(target.provider_id)
        assert cfg is not None
        meta_base = {"provider": cfg.id, "model": target.model, "request_id": request_id}
        if len(path) > 1:
            meta_base.update(to=path[-2], in_reply_to=user_msg_id)
        self.bus.emit(E.AGENT_STATUS, agent_id=agent, status="thinking", request_id=request_id,
                      to=meta_base.get("to"))
        partial: list[str] = []
        progress = RunResult()
        t0 = time.monotonic()
        timer = None
        if exchange is None:
            exchange = Exchange(max(0, min(16, int(self.settings.get(
                "communication.max_exchanges", 4)))))
            path = (agent,)
            timer = threading.Timer(float(self.settings.get("limits.task_timeout_s", 1800)),
                                    cancel.set)
            timer.daemon = True
            timer.start()

        def effective() -> tuple[ProviderConfig, str, dict[str, Any]]:
            """Quién atendía de verdad (puede ser una reserva) y los metadatos del mensaje."""
            used = self.registry.get(progress.provider_id) or cfg
            model = progress.model or target.model
            meta = dict(meta_base, provider=used.id, model=model)
            if len(progress.segments) > 1:
                meta["segments"] = list(progress.segments)
            return used, model, meta
        try:
            target = bind_communication(
                self, target, conversation_id, cancel, exchange, path, request_id=request_id,
                allow_handoff=len(path) == 1 and cfg.type != "cli" and not target.terminal_tools,
                allow_terminal=allow_terminal)
            messages = list(history)
            system = target.system
            if target.executor is not None:
                built = self.context.build(target.executor.agent, target.executor.memory,
                                           messages, target.project_path, target.extra_context,
                                           target.executor.skills)
                system, messages = built.system, built.messages
            res = self.runtime.run(target, system, messages, cancel, request_id, partial=partial,
                                   result=progress, reply_to=meta_base.get("to"))
        except (ProviderError, ConfigError) as e:
            err = e if isinstance(e, ProviderError) else ProviderError("config", str(e))
            text = "".join(partial)
            cancelled = err.kind == "cancelled"
            used, model, meta = effective()
            meta.update(error=None if cancelled else err.kind, cancelled=cancelled)
            if text or not cancelled:
                self.store.add_message(conversation_id, "agent", text, agent_id=agent, meta=meta)
            self.store.audit(agent, "chat", f"{used.id}/{model}",
                             "cancelado" if cancelled else f"error:{err.kind}",
                             {"ms": int((time.monotonic() - t0) * 1000)})
            self.bus.emit(E.AGENT_MESSAGE, agent_id=agent, request_id=request_id,
                          kind="cancelled" if cancelled else "error", text=text,
                          error=err.user_message(), provider=used.id, model=model)
            self.bus.emit(E.AGENT_STATUS, agent_id=agent,
                          status="idle" if cancelled else "error", request_id=request_id)
            return
        except Exception:  # error inesperado: se registra sin tumbar la app
            log.exception("Error inesperado en el chat")
            used, model, _ = effective()
            self.bus.emit(E.AGENT_MESSAGE, agent_id=agent, request_id=request_id, kind="error",
                          text="".join(partial), error="Error interno (ver logs)",
                          provider=used.id, model=model)
            self.bus.emit(E.AGENT_STATUS, agent_id=agent, status="error", request_id=request_id)
            return
        finally:
            if timer is not None:
                timer.cancel()
            with self._lock:
                self._cancels.pop(request_id, None)

        total, total_cost, final_text = res.usage, res.cost_usd, res.text
        cfg, model, meta = effective()
        meta.update(usage=asdict(total), cost_usd=total_cost, unpriced=res.unpriced,
                    stop_reason=res.stop_reason, raw=res.raw, iterations=res.iterations)
        delegated = bool(res.terminal and res.terminal[0] == "delegate_task")
        msg_id = self.store.add_message(conversation_id, "agent", final_text, agent_id=agent,
                                        meta=meta) if final_text or not delegated else None
        self.store.audit(agent, "chat", f"{cfg.id}/{model}", "ok",
                         {"in": total.input_tokens, "out": total.output_tokens,
                          "cost": total_cost, "iter": res.iterations,
                          "ms": int((time.monotonic() - t0) * 1000)})
        self.bus.emit(E.AGENT_MESSAGE, agent_id=agent, request_id=request_id,
                      kind="delegated" if delegated else "final", to=meta.get("to"),
                      text=final_text, message_id=msg_id, provider=cfg.id, model=model,
                      usage=asdict(total), cost_usd=total_cost, unpriced=res.unpriced,
                      stop_reason=res.stop_reason)
        self.bus.emit(E.COST_UPDATED, agent_id=agent, provider=cfg.id, cost_usd=total_cost)
        self.bus.emit(E.AGENT_STATUS, agent_id=agent, status="idle", request_id=request_id)
        self._check_budget_warning(cfg.id, cfg.name, cfg.budget_daily_usd)
        return res

    def _check_budget_warning(self, pid: str, name: str, budget: float | None) -> None:
        if not budget:
            return
        spent = self.store.cost_today(provider=pid)
        ratio = float(self.settings.get("budget.warn_ratio", 0.8))
        if spent >= budget * ratio:
            missing = self.store.unpriced_today(provider=pid)
            least = "al menos " if missing else ""
            note = f" Hay {unpriced_note(missing)}." if missing else ""
            self.bus.emit(E.BUDGET_WARNING, provider=pid, spent=spent, budget=budget,
                          text=f"«{name}» ha gastado {least}${spent:.2f} de ${budget:.2f} hoy "
                               f"({least}{spent / budget:.0%}).{note}")
