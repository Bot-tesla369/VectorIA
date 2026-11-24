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
from dataclasses import asdict, dataclass, field
from typing import Any

from . import events as E
from .agents.base_prompt import BASE_SYSTEM
from .agents.context import ContextBuilder
from .agents.definition import DEFAULT_AGENT, AgentDef, AgentRepository
from .agents.memory import AgentMemory
from .agents.skills import SkillRepository
from .config import Settings
from .events import EventBus
from .providers.base import ChatMessage, ChatRequest, ProviderError, Usage
from .providers.pricing import cost_usd
from .providers.registry import ConfigError, ProviderRegistry
from .security.redact import redact_with_findings
from .store import Store
from .tools.memory_tools import ToolExecutor, summarize_args
from .tools.registry import available_specs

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


def check_region_policy(sensitivity: str, region: str, provider_name: str) -> None:
    """Un proyecto privado no puede enviar contexto a proveedores con región CN."""
    if sensitivity == "privado" and region == "CN":
        raise ProviderError(
            "policy",
            f"este proyecto es privado y «{provider_name}» procesa los datos en China. "
            "Elige un proveedor US/EU/LOCAL, o usa sus modelos a través de OpenRouter con "
            "las preferencias de enrutado adecuadas.")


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
        self.context = ContextBuilder(
            self.skills, window_tokens=int(settings.get("context.window_tokens", 128_000) or 128_000),
            compact_ratio=float(settings.get("context.compact_ratio", 0.7)),
            chars_per_token=int(settings.get("context.chars_per_token", 4)))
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
        return AgentMemory(self.agents.memory_dir(agent_id),
                           int(self.settings.get("memory.index_max_lines", 200)))

    def target_for(self, agent: AgentDef, project_path: str | None = None) -> ChatTarget:
        """Construye el destino de chat a partir de un ``AGENT.md``."""
        memory = self.memory_for(agent.id)
        return ChatTarget(
            provider_id=agent.provider, model=agent.model, agent_id=agent.id,
            agent_name=agent.name, system="", max_tokens=agent.max_tokens,
            temperature=agent.temperature, tools=list(agent.tools),
            executor=ToolExecutor(agent, memory, self.skills),
            budget_daily_usd=agent.budget_daily_usd, color=agent.color,
            project_path=project_path)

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
        try:
            check_region_policy(sensitivity, cfg.region, cfg.name)
        except ProviderError:
            self.store.audit("router", "policy.block", f"{cfg.id}/{target.model}", "bloqueado",
                             {"region": cfg.region, "sensitivity": sensitivity,
                              "agent": target.agent_id})
            raise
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
        clean, kinds = redact_with_findings(text)
        if kinds:
            self.store.audit("filtro_secretos", "redact", f"{target.provider_id}/{target.model}",
                             "redactado", {"tipos": sorted(set(kinds)), "n": len(kinds)})
        history = self._history(conversation_id, target.agent_id, target.provider_id)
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
        history.append(ChatMessage("user", clean))
        fut = self.pool.submit(self._run, request_id, conversation_id, user_id, history, target,
                               cancel)
        return request_id, fut

    def _history(self, conversation_id: int, agent_id: str, provider_id: str) -> list[ChatMessage]:
        """Solo los mensajes dirigidos a este agente y sus propias respuestas."""
        rows = self.store.query(
            "SELECT * FROM (SELECT * FROM messages WHERE conversation_id=? AND ("
            " (author_type='user' AND COALESCE(json_extract(meta_json,'$.to'), ?)=?)"
            " OR (author_type='agent' AND agent_id=?)) ORDER BY id DESC LIMIT ?) ORDER BY id",
            (conversation_id, DEFAULT_AGENT_ID, agent_id, agent_id, HISTORY_LIMIT))
        out: list[ChatMessage] = []
        for r in rows:
            try:
                meta = json.loads(r["meta_json"] or "{}")
            except ValueError:
                meta = {}
            if meta.get("error") or (meta.get("cancelled") and not r["content"]):
                continue
            if r["author_type"] == "user":
                out.append(ChatMessage("user", r["content"]))
            else:
                raw = meta.get("raw") if meta.get("provider") == provider_id else None
                out.append(ChatMessage("assistant", r["content"], raw=raw,
                                       raw_provider=meta.get("provider")))
        while out and out[0].role != "user":
            out.pop(0)
        return out

    def _run(self, request_id: str, conversation_id: int, user_msg_id: int,
             history: list[ChatMessage], target: ChatTarget, cancel: threading.Event) -> None:
        agent = target.agent_id
        cfg = self.registry.get(target.provider_id)
        assert cfg is not None
        meta_base = {"provider": cfg.id, "model": target.model, "request_id": request_id}
        self.bus.emit(E.AGENT_STATUS, agent_id=agent, status="thinking", request_id=request_id)
        partial: list[str] = []
        t0 = time.monotonic()
        total = Usage()
        total_cost: float | None = None
        texts: list[str] = []
        iterations = 0
        max_iter = int(self.settings.get("limits.max_tool_calls_per_task", 25))

        def on_token(piece: str) -> None:
            partial.append(piece)
            self.bus.emit(E.AGENT_TOKEN, agent_id=agent, request_id=request_id, text=piece)

        reasoning_seen = {"n": 0}

        def on_reasoning(_piece: str) -> None:
            reasoning_seen["n"] += 1
            if reasoning_seen["n"] == 1:
                self.bus.emit(E.AGENT_STATUS, agent_id=agent, status="thinking",
                              request_id=request_id, detail="razonando")

        try:
            provider = self.registry.create(cfg.id)
            messages = list(history)
            system = target.system
            if target.executor is not None:
                built = self.context.build(target.executor.agent, target.executor.memory,
                                           messages, target.project_path)
                system, messages = built.system, built.messages
            specs = available_specs(target.tools)
            while True:
                iterations += 1
                req = ChatRequest(model=target.model, system=system, messages=messages,
                                  tools=specs, max_tokens=target.max_tokens,
                                  temperature=target.temperature)
                resp = provider.chat(req, on_token, cancel, on_reasoning)
                cost = cost_usd(cfg.price(target.model), resp.usage, cfg.cache_in_input)
                self.store.record_usage(cfg.id, target.model, resp.usage.input_tokens,
                                        resp.usage.output_tokens, cost, agent_id=agent)
                for k in ("input_tokens", "output_tokens", "cache_read_tokens",
                          "cache_write_tokens"):
                    setattr(total, k, getattr(total, k) + getattr(resp.usage, k))
                if cost is not None:
                    total_cost = (total_cost or 0.0) + cost
                if resp.text:
                    texts.append(resp.text)
                if not resp.tool_calls:
                    break
                if iterations >= max_iter:
                    texts.append(f"*(Se alcanzó el límite de {max_iter} llamadas a herramientas; "
                                 "se detiene el agente.)*")
                    break
                if cancel.is_set():
                    raise ProviderError("cancelled")
                messages.append(resp.to_message(cfg.id))
                for tc in resp.tool_calls:
                    messages.append(self._exec_tool(target, request_id, tc.id, tc.name,
                                                    tc.arguments))
                if resp.text:
                    on_token("\n\n")
                self.bus.emit(E.AGENT_STATUS, agent_id=agent, status="thinking",
                              request_id=request_id)
        except (ProviderError, ConfigError) as e:
            err = e if isinstance(e, ProviderError) else ProviderError("config", str(e))
            text = "".join(partial)
            cancelled = err.kind == "cancelled"
            meta = dict(meta_base, error=None if cancelled else err.kind, cancelled=cancelled)
            if text or not cancelled:
                self.store.add_message(conversation_id, "agent", text, agent_id=agent, meta=meta)
            self.store.audit(agent, "chat", f"{cfg.id}/{target.model}",
                             "cancelado" if cancelled else f"error:{err.kind}",
                             {"ms": int((time.monotonic() - t0) * 1000)})
            self.bus.emit(E.AGENT_MESSAGE, agent_id=agent, request_id=request_id,
                          kind="cancelled" if cancelled else "error", text=text,
                          error=err.user_message(), provider=cfg.id, model=target.model)
            self.bus.emit(E.AGENT_STATUS, agent_id=agent,
                          status="idle" if cancelled else "error", request_id=request_id)
            return
        except Exception:  # error inesperado: se registra sin tumbar la app
            log.exception("Error inesperado en el chat")
            self.bus.emit(E.AGENT_MESSAGE, agent_id=agent, request_id=request_id, kind="error",
                          text="".join(partial), error="Error interno (ver logs)",
                          provider=cfg.id, model=target.model)
            self.bus.emit(E.AGENT_STATUS, agent_id=agent, status="error", request_id=request_id)
            return
        finally:
            with self._lock:
                self._cancels.pop(request_id, None)

        final_text = "\n\n".join(texts)
        if not final_text and resp.reasoning and resp.stop_reason == "max_tokens":
            final_text = ("*(El modelo agotó el límite de tokens mientras razonaba y no llegó a "
                          "responder. Sube `max_tokens` en el agente o desactiva el razonamiento "
                          "del modelo, p. ej. `reasoning_effort: none` en su `extra_body`.)*")
        # Los bloques originales solo se guardan si no hubo herramientas de por medio.
        raw = resp.raw_content if iterations == 1 else None
        meta = dict(meta_base, usage=asdict(total), cost_usd=total_cost,
                    stop_reason=resp.stop_reason, raw=raw, iterations=iterations)
        msg_id = self.store.add_message(conversation_id, "agent", final_text, agent_id=agent,
                                        meta=meta)
        self.store.audit(agent, "chat", f"{cfg.id}/{target.model}", "ok",
                         {"in": total.input_tokens, "out": total.output_tokens,
                          "cost": total_cost, "iter": iterations,
                          "ms": int((time.monotonic() - t0) * 1000)})
        self.bus.emit(E.AGENT_MESSAGE, agent_id=agent, request_id=request_id, kind="final",
                      text=final_text, message_id=msg_id, provider=cfg.id, model=target.model,
                      usage=asdict(total), cost_usd=total_cost, stop_reason=resp.stop_reason)
        self.bus.emit(E.COST_UPDATED, agent_id=agent, provider=cfg.id, cost_usd=total_cost)
        self.bus.emit(E.AGENT_STATUS, agent_id=agent, status="idle", request_id=request_id)
        self._check_budget_warning(cfg.id, cfg.name, cfg.budget_daily_usd)

    def _exec_tool(self, target: ChatTarget, request_id: str, call_id: str, name: str,
                   args: dict[str, Any]) -> ChatMessage:
        agent = target.agent_id
        self.bus.emit(E.AGENT_STATUS, agent_id=agent, status="tool", request_id=request_id,
                      tool=name)
        self.bus.emit(E.TOOL_CALL, agent_id=agent, request_id=request_id, tool=name,
                      args=summarize_args(args))
        t0 = time.monotonic()
        if target.executor is None:
            ok, result = False, f"No tienes herramientas disponibles («{name}» denegada)."
        else:
            ok, result = target.executor.run(name, args)
        ms = int((time.monotonic() - t0) * 1000)
        status = "ok" if ok else "error"
        self.store.execute(
            "INSERT INTO tool_calls(task_id, agent_id, tool, args_json, result_summary, status,"
            " duration_ms, created_at) VALUES (NULL,?,?,?,?,?,?,?)",
            (agent, name, summarize_args(args, 2000), result[:300], status, ms, time.time()))
        self.store.audit(agent, f"tool.{name}", summarize_args(args), status)
        self.bus.emit(E.TOOL_RESULT, agent_id=agent, request_id=request_id, tool=name, ok=ok,
                      summary=result[:200], args=summarize_args(args, 60))
        return ChatMessage("tool", result, tool_call_id=call_id, is_error=not ok)

    def _check_budget_warning(self, pid: str, name: str, budget: float | None) -> None:
        if not budget:
            return
        spent = self.store.cost_today(provider=pid)
        ratio = float(self.settings.get("budget.warn_ratio", 0.8))
        if spent >= budget * ratio:
            self.bus.emit(E.BUDGET_WARNING, provider=pid, spent=spent, budget=budget,
                          text=f"«{name}» ha gastado ${spent:.2f} de ${budget:.2f} hoy "
                               f"({spent / budget:.0%}).")
