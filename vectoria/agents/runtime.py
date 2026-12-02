"""Bucle agente ↔ herramientas, compartido por el chat 1:1 y las tareas del orquestador.

Llama al proveedor, ejecuta las herramientas que pida el modelo, registra uso y
coste, y publica eventos. No persiste mensajes: eso lo hace quien lo llama.
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Callable

from .. import events as E
from ..config import Settings
from ..events import EventBus
from ..providers.base import ChatMessage, ChatRequest, Provider, ProviderError, Usage
from ..providers.cli import CliProvider
from ..security.redact import redact
from ..providers.pricing import cost_usd
from ..providers.registry import ConfigError, ProviderConfig, ProviderRegistry
from ..store import Store
from ..tools.memory_tools import summarize_args

if TYPE_CHECKING:
    from ..chat import ChatTarget

log = logging.getLogger("vectoria.runtime")

# Fallos del proveedor que justifican probar el siguiente. Nunca: cancelación, política,
# presupuesto, rechazo del modelo ni una petición mal formada.
FALLBACK_KINDS = frozenset({"auth", "rate_limit", "quota", "not_found", "server", "network",
                            "timeout", "config"})


@dataclass
class RunResult:
    text: str = ""
    usage: Usage = field(default_factory=Usage)
    cost_usd: float | None = None
    iterations: int = 0
    stop_reason: str = ""
    raw: Any = None
    reasoning: str = ""
    terminal: tuple[str, dict[str, Any]] | None = None   # herramienta que cerró el turno
    provider_id: str = ""            # quién atiende la última petición (también si falla)
    model: str = ""
    segments: list[str] = field(default_factory=list)    # «proveedor/modelo» que aportaron
    unpriced: int = 0                # llamadas sin tarifa: ``cost_usd`` es solo un mínimo

    def add_segment(self) -> None:
        name = f"{self.provider_id}/{self.model}"
        if name not in self.segments:
            self.segments.append(name)


class AgentRuntime:
    def __init__(self, store: Store, registry: ProviderRegistry, bus: EventBus,
                 settings: Settings,
                 guard: Callable[["ChatTarget", ProviderConfig], None],
                 admit: Callable[["ChatTarget"], None]):
        """``guard`` se llama antes de **cada** petición y lanza si no se puede enviar.

        ``admit`` hace las comprobaciones completas (clave, política, presupuesto) antes de
        pasar a un proveedor de reserva.
        """
        self.guard = guard
        self.admit = admit
        self.store = store
        self.registry = registry
        self.bus = bus
        self.settings = settings

    def run(self, target: "ChatTarget", system: str, messages: list[ChatMessage],
            cancel: threading.Event, request_id: str, task_id: int | None = None,
            partial: list[str] | None = None, result: RunResult | None = None,
            reply_to: str | None = None) -> RunResult:
        """Ejecuta el agente hasta que responde sin herramientas o usa una herramienta final.

        Lanza ``ProviderError`` (incluida la cancelación). ``partial`` acumula el texto
        emitido, útil para guardar lo recibido si se cancela. ``result`` se rellena sobre la
        marcha: si hay excepción, quien llama sabe qué proveedor atendía.
        """
        agent = target.agent_id
        cfg = self.registry.get(target.provider_id)
        if cfg is None:
            raise ProviderError("config", f"proveedor «{target.provider_id}» desconocido")
        provider = self.registry.create(cfg.id)
        current = target                      # cambia si se pasa a un proveedor de reserva
        reserves = list(target.fallback)
        partial = partial if partial is not None else []
        max_iter = int(self.settings.get("limits.max_tool_calls_per_task", 25))
        executor = target.executor
        if executor is not None:
            for problem in executor.prepare(cancel):
                self.bus.emit(E.AGENT_MESSAGE, agent_id=agent, task_id=task_id,
                              request_id=request_id, kind="notice", title="MCP", text=problem)
        if cancel.is_set():
            raise ProviderError("cancelled")
        specs = [executor.spec(n) for n in executor.available()] if executor is not None else []
        result = result if result is not None else RunResult()
        texts: list[str] = []
        messages = list(messages)
        reasoning_seen = {"n": 0}

        def on_token(piece: str) -> None:
            partial.append(piece)
            extra = {"to": reply_to} if reply_to else {}
            self.bus.emit(E.AGENT_TOKEN, agent_id=agent, task_id=task_id,
                          request_id=request_id, text=piece, **extra)

        def on_reasoning(_piece: str) -> None:
            reasoning_seen["n"] += 1
            if reasoning_seen["n"] == 1:
                extra = {"to": reply_to} if reply_to else {}
                self.bus.emit(E.AGENT_STATUS, agent_id=agent, task_id=task_id, status="thinking",
                              request_id=request_id, detail="razonando", **extra)

        while True:
            req = ChatRequest(model=current.model, system=system, messages=list(messages),
                              tools=specs, max_tokens=target.max_tokens,
                              temperature=target.temperature,
                              effort=target.effort if cfg.type in ("cli", "anthropic") else None)
            self.guard(current, cfg)
            emitted = len(partial)
            result.provider_id, result.model = cfg.id, current.model
            try:
                if isinstance(provider, CliProvider):
                    resp = provider.chat(req, on_token, cancel, on_reasoning,
                                         on_event=lambda text: self.bus.emit(
                                             E.CLI_OUTPUT, agent_id=agent, task_id=task_id,
                                             request_id=request_id, text=text))
                else:
                    resp = provider.chat(req, on_token, cancel, on_reasoning)
            except Exception as e:
                if isinstance(provider, CliProvider) and isinstance(e, ProviderError):
                    self.bus.emit(E.CLI_OUTPUT, agent_id=agent, task_id=task_id,
                                  request_id=request_id, text=redact(e.user_message()))
                if len(partial) != emitted:
                    result.add_segment()
                if not isinstance(e, ProviderError):
                    raise
                # Con texto ya mostrado no se cambia: mezclaría dos respuestas.
                if (cfg.type == "cli" or e.kind not in FALLBACK_KINDS or
                        len(partial) != emitted or cancel.is_set()):
                    raise
                switched = self._next_reserve(current, reserves, e, request_id, task_id)
                if switched is None:
                    raise
                current, cfg, provider = switched
                continue
            result.iterations += 1
            result.add_segment()
            cost = (cost_usd(cfg.price(current.model), resp.usage, cfg.cache_in_input)
                    if cfg.type != "cli" else None)
            self.store.record_usage(cfg.id, current.model, resp.usage.input_tokens,
                                    resp.usage.output_tokens, cost, agent_id=agent,
                                    task_id=task_id)
            for k in ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens"):
                setattr(result.usage, k, getattr(result.usage, k) + getattr(resp.usage, k))
            if cost is not None:
                result.cost_usd = (result.cost_usd or 0.0) + cost
            elif cfg.type not in ("mock", "cli"):
                result.unpriced += 1
            if resp.text:
                texts.append(resp.text)
            result.stop_reason, result.raw, result.reasoning = (resp.stop_reason, resp.raw_content,
                                                                resp.reasoning)
            if not resp.tool_calls:
                break
            if result.iterations >= max_iter:
                texts.append(f"*(Se alcanzó el límite de {max_iter} llamadas a herramientas; "
                             "se detiene el agente.)*")
                break
            if cancel.is_set():
                raise ProviderError("cancelled")
            messages.append(resp.to_message(cfg.id))
            # Una delegación final cierra el turno; no despachar las delegaciones
            # adicionales del mismo lote ni ejecutar sus efectos por accidente.
            handoff = next((tc for tc in resp.tool_calls if tc.name == "delegate_task"
                            and tc.name in target.terminal_tools), None)
            calls = [handoff] if handoff else resp.tool_calls
            for tc in calls:
                if cfg.type == "cli":
                    self.bus.emit(E.CLI_OUTPUT, agent_id=agent, task_id=task_id,
                                  request_id=request_id,
                                  text=redact(f"VectorIA: {tc.name} {summarize_args(tc.arguments, 1000)}"))
                ok, msg = self._exec_tool(target, request_id, task_id, tc.name, tc.arguments)
                messages.append(ChatMessage("tool", msg, tool_call_id=tc.id, is_error=not ok))
                if ok and tc.name in target.terminal_tools and result.terminal is None:
                    result.terminal = (tc.name, dict(tc.arguments))
            if handoff and result.terminal is None:
                messages.extend(ChatMessage("tool", "No ejecutada junto con la delegación.",
                                            tool_call_id=tc.id, is_error=True)
                                for tc in resp.tool_calls if tc is not handoff)
            if result.terminal is not None:
                break  # herramienta final: no hace falta otra llamada al modelo
            if resp.text:
                on_token("\n\n")
            extra = {"to": reply_to} if reply_to else {}
            self.bus.emit(E.AGENT_STATUS, agent_id=agent, task_id=task_id, status="thinking",
                          request_id=request_id, **extra)
        result.text = "\n\n".join(texts)
        if result.iterations > 1:
            result.raw = None   # los bloques originales solo valen para un turno sin herramientas
        if not result.text and result.reasoning and result.stop_reason == "max_tokens":
            result.text = ("*(El modelo agotó el límite de tokens mientras razonaba y no llegó a "
                           "responder. Sube `max_tokens` en el agente o desactiva el "
                           "razonamiento del modelo, p. ej. `reasoning_effort: none`.)*")
        return result

    def _next_reserve(self, failed: "ChatTarget", reserves: list[str], error: ProviderError,
                      request_id: str, task_id: int | None
                      ) -> tuple["ChatTarget", ProviderConfig, Provider] | None:
        """Primera reserva utilizable. Consume las descartadas de ``reserves``."""
        while reserves:
            pid, _, model = reserves.pop(0).partition("/")
            candidate = replace(failed, provider_id=pid.strip(), model=model.strip())
            try:
                self.admit(candidate)
                cfg = self.registry.get(candidate.provider_id)
                assert cfg is not None
                provider = self.registry.create(cfg.id)
            except (ProviderError, ConfigError) as e:
                log.info("Reserva %s/%s descartada: %s", pid, model, e)
                continue
            old, new = f"{failed.provider_id}/{failed.model}", f"{cfg.id}/{candidate.model}"
            self.store.audit(failed.agent_id, "provider.fallback", f"{old} → {new}", error.kind)
            self.bus.emit(E.AGENT_MESSAGE, agent_id=failed.agent_id, task_id=task_id,
                          request_id=request_id, kind="notice", title="Proveedor de reserva",
                          text=f"@{failed.agent_id}: «{old}» ha fallado "
                               f"({error.user_message()}). Se usa «{new}».")
            return candidate, cfg, provider
        return None

    def _exec_tool(self, target: "ChatTarget", request_id: str, task_id: int | None, name: str,
                   args: dict[str, Any]) -> tuple[bool, str]:
        agent = target.agent_id
        self.bus.emit(E.AGENT_STATUS, agent_id=agent, task_id=task_id, status="tool",
                      request_id=request_id, tool=name)
        self.bus.emit(E.TOOL_CALL, agent_id=agent, task_id=task_id, request_id=request_id,
                      tool=name, args=summarize_args(args))
        t0 = time.monotonic()
        if target.executor is None:
            ok, result = False, f"No tienes herramientas disponibles («{name}» denegada)."
        else:
            ok, result = target.executor.run(name, args)
        ms = int((time.monotonic() - t0) * 1000)
        status = "ok" if ok else "error"
        self.store.execute(
            "INSERT INTO tool_calls(task_id, agent_id, tool, args_json, result_summary, status,"
            " duration_ms, created_at) VALUES (?,?,?,?,?,?,?,?)",
            (task_id, agent, name, summarize_args(args, 2000), result[:300], status, ms,
             time.time()))
        self.store.audit(agent, f"tool.{name}", summarize_args(args), status)
        self.bus.emit(E.TOOL_RESULT, agent_id=agent, task_id=task_id, request_id=request_id,
                      tool=name, ok=ok, summary=result[:200], args=summarize_args(args, 60))
        return ok, result
