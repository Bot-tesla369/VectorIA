"""Chat 1:1 con un agente (Fase 1): streaming, cancelación, coste, presupuesto y política.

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
from dataclasses import asdict, dataclass
from typing import Any

from . import events as E
from .agents.base_prompt import BASE_SYSTEM
from .config import Settings
from .events import EventBus
from .providers.base import ChatMessage, ChatRequest, ProviderError, Usage
from .providers.pricing import cost_usd
from .providers.registry import ConfigError, ProviderRegistry
from .security.redact import redact_with_findings
from .store import Store

log = logging.getLogger("vectoria.chat")

DEFAULT_AGENT_ID = "asistente"
DEFAULT_AGENT_NAME = "Asistente"
DEFAULT_AGENT_PROMPT = (
    "Eres el asistente general del usuario. Respondes con claridad y brevedad, y propones "
    "pasos concretos cuando te piden ayuda con un proyecto.")
HISTORY_LIMIT = 40


class BudgetExceeded(ProviderError):
    def __init__(self, provider: str, spent: float, budget: float):
        super().__init__("budget", f"«{provider}» lleva ${spent:.2f} de ${budget:.2f} hoy")
        self.provider = provider
        self.spent = spent
        self.budget = budget


@dataclass
class ChatTarget:
    provider_id: str
    model: str
    agent_id: str = DEFAULT_AGENT_ID
    agent_name: str = DEFAULT_AGENT_NAME
    system: str = DEFAULT_AGENT_PROMPT
    max_tokens: int = 8192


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
                 settings: Settings, max_workers: int = 3):
        self.store = store
        self.registry = registry
        self.bus = bus
        self.settings = settings
        self.pool = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="vectoria-chat")
        self._cancels: dict[str, threading.Event] = {}
        self._lock = threading.Lock()
        self._budget_overrides: set[tuple[str, str]] = set()   # (proveedor, día)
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

    def approve_budget_override(self, provider_id: str) -> None:
        """El usuario aprueba superar el presupuesto de hoy para ``provider_id``."""
        self._budget_overrides.add((provider_id, time.strftime("%Y-%m-%d")))
        self.store.audit("usuario", "budget.override", provider_id, "aprobado")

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
                             {"region": cfg.region, "sensitivity": sensitivity})
            raise
        if cfg.budget_daily_usd is not None:
            spent = self.store.cost_today(provider=cfg.id)
            if spent >= cfg.budget_daily_usd and \
                    (cfg.id, time.strftime("%Y-%m-%d")) not in self._budget_overrides:
                raise BudgetExceeded(cfg.name, spent, cfg.budget_daily_usd)

    def send(self, conversation_id: int, text: str, target: ChatTarget,
             sensitivity: str = "normal") -> tuple[str, "Future[Any]"]:
        """Envía ``text`` y devuelve ``(request_id, future)``. Lanza errores de preflight."""
        self.preflight(target, sensitivity)
        clean, kinds = redact_with_findings(text)
        if kinds:
            self.store.audit("filtro_secretos", "redact", f"{target.provider_id}/{target.model}",
                             "redactado", {"tipos": sorted(set(kinds)), "n": len(kinds)})
        history = self._history(conversation_id, target.provider_id)
        user_id = self.store.add_message(conversation_id, "user", clean,
                                         meta={"redacted": sorted(set(kinds))} if kinds else None)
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

    def _history(self, conversation_id: int, provider_id: str) -> list[ChatMessage]:
        rows = self.store.query(
            "SELECT * FROM (SELECT * FROM messages WHERE conversation_id=? AND "
            "author_type IN ('user','agent') ORDER BY id DESC LIMIT ?) ORDER BY id",
            (conversation_id, HISTORY_LIMIT))
        out: list[ChatMessage] = []
        for r in rows:
            try:
                meta = json.loads(r["meta_json"] or "{}")
            except ValueError:
                meta = {}
            if meta.get("error") or meta.get("cancelled") and not r["content"]:
                continue
            if r["author_type"] == "user":
                out.append(ChatMessage("user", r["content"]))
            else:
                raw = meta.get("raw") if meta.get("provider") == provider_id else None
                out.append(ChatMessage("assistant", r["content"], raw=raw,
                                       raw_provider=meta.get("provider")))
        # La API exige empezar por un mensaje de usuario.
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

        def on_token(piece: str) -> None:
            partial.append(piece)
            self.bus.emit(E.AGENT_TOKEN, agent_id=agent, request_id=request_id, text=piece)

        reasoning_seen = {"n": 0}

        def on_reasoning(_piece: str) -> None:
            # Solo se avisa una vez: el razonamiento no se muestra como respuesta.
            reasoning_seen["n"] += 1
            if reasoning_seen["n"] == 1:
                self.bus.emit(E.AGENT_STATUS, agent_id=agent, status="thinking",
                              request_id=request_id, detail="razonando")

        try:
            provider = self.registry.create(cfg.id)
            req = ChatRequest(model=target.model, system=BASE_SYSTEM + "\n" + target.system,
                              messages=history, max_tokens=target.max_tokens)
            resp = provider.chat(req, on_token, cancel, on_reasoning)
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

        if not resp.text and resp.reasoning and resp.stop_reason == "max_tokens":
            resp.text = ("*(El modelo agotó el límite de tokens mientras razonaba y no llegó a "
                         "responder. Sube `chat.max_tokens` en los ajustes o desactiva el "
                         "razonamiento del modelo, p. ej. `reasoning_effort: none` en su "
                         "`extra_body`.)*")
        usage: Usage = resp.usage
        cost = cost_usd(cfg.price(target.model), usage, cfg.cache_in_input)
        self.store.record_usage(cfg.id, target.model, usage.input_tokens, usage.output_tokens,
                                cost, agent_id=agent)
        meta = dict(meta_base, usage=asdict(usage), cost_usd=cost, stop_reason=resp.stop_reason,
                    raw=resp.raw_content)
        msg_id = self.store.add_message(conversation_id, "agent", resp.text, agent_id=agent,
                                        meta=meta)
        self.store.audit(agent, "chat", f"{cfg.id}/{target.model}", "ok",
                         {"in": usage.input_tokens, "out": usage.output_tokens, "cost": cost,
                          "ms": int((time.monotonic() - t0) * 1000)})
        self.bus.emit(E.AGENT_MESSAGE, agent_id=agent, request_id=request_id, kind="final",
                      text=resp.text, message_id=msg_id, provider=cfg.id, model=target.model,
                      usage=asdict(usage), cost_usd=cost, stop_reason=resp.stop_reason)
        self.bus.emit(E.COST_UPDATED, agent_id=agent, provider=cfg.id, cost_usd=cost)
        self.bus.emit(E.AGENT_STATUS, agent_id=agent, status="idle", request_id=request_id)
        self._check_budget_warning(cfg.id, cfg.name, cfg.budget_daily_usd)

    def _check_budget_warning(self, pid: str, name: str, budget: float | None) -> None:
        if not budget:
            return
        spent = self.store.cost_today(provider=pid)
        ratio = float(self.settings.get("budget.warn_ratio", 0.8))
        if spent >= budget * ratio:
            self.bus.emit(E.BUDGET_WARNING, provider=pid, spent=spent, budget=budget,
                          text=f"«{name}» ha gastado ${spent:.2f} de ${budget:.2f} hoy "
                               f"({spent / budget:.0%}).")
