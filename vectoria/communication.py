"""Comunicación centralizada entre agentes (API y terminales CLI).

VectorIA actúa como servidor central de mensajería: recibe envíos de agentes
API (``send_message`` / ``delegate_task``) o de sesiones CLI en terminal
(``<vectoria_send>`` / ``<vectoria_delegate>``), los reenvía a los
destinatarios en sus propias sesiones y devuelve las respuestas reales al
remitente.
"""
from __future__ import annotations

import copy
import re
import threading
import uuid
from dataclasses import asdict, dataclass, replace
from typing import TYPE_CHECKING, Any

from . import events as E
from .agents.base_prompt import wrap_untrusted
from .agents.context import terminal_context
from .agents.definition import AgentDef
from .agents.memory import AgentMemory
from .agents.scope import disabled
from .providers.base import ChatMessage, ProviderError
from .providers.registry import ConfigError
from .security.redact import redact_with_findings
from .tools.memory_tools import truncate_result
from .tools.registry import CHAT_READ_TOOLS
from .tools.workspace import Workspace

if TYPE_CHECKING:
    from .chat import ChatService, ChatTarget

MAX_TERMINAL_ROUNDS = 16
_FENCE_RE = re.compile(r"^(`{3,}|~{3,})")
_OPEN_DIRECTIVE_RE = re.compile(
    r'^\s*<vectoria_(send|delegate)\s+to=(?:"([^"]+)"|\'([^\']+)\'|([^\s>]+))\s*>(.*)$',
    re.I,
)


class Exchange:
    """Presupuesto compartido y seguro entre hilos para consultas de una petición."""

    def __init__(self, remaining: int):
        self._lock = threading.Lock()
        self._remaining = remaining

    @property
    def remaining(self) -> int:
        with self._lock:
            return self._remaining

    @remaining.setter
    def remaining(self, value: int) -> None:
        with self._lock:
            self._remaining = value

    def try_consume(self) -> bool:
        with self._lock:
            if self._remaining <= 0:
                return False
            self._remaining -= 1
            return True


@dataclass(frozen=True)
class TerminalDirective:
    """Envío o delegación solicitada por un agente en su sesión de terminal."""

    kind: str  # "send" | "delegate"
    to: str
    text: str


def parse_terminal_directives(text: str) -> tuple[str, list[TerminalDirective]]:
    """Extrae bloques ``<vectoria_send>`` y ``<vectoria_delegate>`` fuera de fences."""
    visible: list[str] = []
    directives: list[TerminalDirective] = []
    fence_char = ""
    fence_len = 0
    active_kind = ""
    active_to = ""
    active_body: list[str] = []
    active_raw: list[str] = []

    for line in text.splitlines():
        if active_kind:
            active_raw.append(line)
            close_m = re.match(rf"^(.*?)</vectoria_{active_kind}>\s*$", line, re.I)
            if close_m:
                before = close_m.group(1)
                if before:
                    active_body.append(before)
                directives.append(
                    TerminalDirective(active_kind, active_to, "\n".join(active_body).strip())
                )
                active_kind = active_to = ""
                active_body.clear()
                active_raw.clear()
            else:
                active_body.append(line)
            continue

        stripped = line.lstrip()
        if not fence_char:
            fm = _FENCE_RE.match(stripped)
            if fm:
                fence_char = fm.group(1)[0]
                fence_len = len(fm.group(1))
                visible.append(line)
                continue
        else:
            if re.match(rf"^{re.escape(fence_char)}{{{fence_len},}}\s*$", stripped):
                fence_char = ""
                fence_len = 0
            visible.append(line)
            continue

        open_m = _OPEN_DIRECTIVE_RE.match(line)
        if not open_m:
            visible.append(line)
            continue

        kind = open_m.group(1).lower()
        to = (open_m.group(2) or open_m.group(3) or open_m.group(4) or "").strip().lstrip("@").lower()
        rest = open_m.group(5)
        close_m = re.match(rf"^(.*?)</vectoria_{kind}>\s*$", rest, re.I)
        if close_m:
            directives.append(TerminalDirective(kind, to, close_m.group(1).strip()))
            continue

        active_kind = kind
        active_to = to
        active_raw = [line]
        active_body = [rest] if rest else []

    if active_kind:
        visible.extend(active_raw)
    return "\n".join(visible).strip(), directives


def _active_project_agents(chat: ChatService, project_path: str | None) -> list[AgentDef]:
    off = disabled(project_path)
    return [a for a in chat.agents.for_project(project_path).list() if a.id not in off]


def _peer_roster_lines(
    chat: ChatService,
    sender_id: str,
    sender_provider_id: str,
    agents: list[AgentDef],
    *,
    allow_terminal: bool,
) -> list[str]:
    sender_cfg = chat.registry.get(sender_provider_id)
    is_mock = sender_cfg is not None and sender_cfg.type == "mock"
    lines: list[str] = []
    for a in agents:
        if a.id == sender_id:
            continue
        cfg = chat.registry.get(a.provider)
        if cfg is None or not cfg.enabled:
            continue
        if cfg.type == "cli" and not allow_terminal:
            continue
        if cfg.type == "mock" and not is_mock:
            continue
        if is_mock and cfg.type != "mock":
            continue
        kind = "Terminal" if cfg.type == "cli" else "API"
        lines.append(f"- @{a.id}: {a.name} ({a.role} · {kind})")
    return lines


def terminal_communication_context(chat: ChatService, agent: AgentDef,
                                   project_path: str | None) -> str:
    """Instrucciones de mensajería centralizada para agentes en terminal kitty."""
    if "send_message" not in agent.tools:
        return ""
    agents = _active_project_agents(chat, project_path)
    roster_lines = _peer_roster_lines(chat, agent.id, agent.provider, agents, allow_terminal=True)
    if not roster_lines:
        return ""
    roster = "\n".join(roster_lines)
    return (
        "## Comunicación con otros agentes vía VectorIA\n"
        "VectorIA actúa como servidor central entre sesiones independientes. Escribir @id en texto "
        "normal NO envía ningún mensaje. Si necesitas consultar o repartir trabajo a otro agente, "
        "incluye en tu respuesta (fuera de bloques ``` ) uno o más bloques XML exactos:\n"
        "<vectoria_send to=\"@id_agente\">\n"
        "Tu petición autosuficiente con el contexto necesario y criterios claros.\n"
        "</vectoria_send>\n"
        "Varios bloques <vectoria_send> en la misma respuesta se envían en paralelo a sus "
        "respectivas sesiones (úsalos en turnos distintos si una tarea depende de otra o tocan los "
        "mismos archivos). VectorIA reenviará las respuestas reales a esta misma sesión.\n"
        "Si otro agente debe encargarse de toda la entrega final al usuario, usa un único bloque:\n"
        "<vectoria_delegate to=\"@id_agente\">petición</vectoria_delegate>\n"
        "Al recibir un mensaje de otro agente vía VectorIA, responde normalmente con el resultado "
        "(VectorIA lo devolverá al remitente automáticamente; no uses <vectoria_send> hacia quien "
        "te consulta).\n"
        f"Agentes disponibles en el proyecto:\n{roster}"
    )


def dispatch_peer_message(
    chat: ChatService,
    sender_id: str,
    sender_name: str,
    sender_provider_id: str,
    conversation_id: int,
    project_path: str | None,
    sensitivity: str,
    to: str,
    raw_text: str,
    cancel: threading.Event,
    exchange: Exchange,
    path: tuple[str, ...],
    *,
    request_id: str = "",
    allow_terminal: bool = True,
    pending_usage_box: list[dict[str, Any]] | None = None,
    usage_lock: threading.Lock | None = None,
) -> tuple[bool, str]:
    """Valida, registra y despacha un mensaje entre agentes (API o Terminal)."""
    if cancel.is_set():
        raise ProviderError("cancelled")
    to = str(to).strip().lstrip("@").lower()
    text, kinds = redact_with_findings(str(raw_text).strip())
    if not text:
        return False, "No enviado: el mensaje está vacío."

    agents = _active_project_agents(chat, project_path)
    recipient = next((a for a in agents if a.id == to), None)
    if recipient is None:
        return False, f"No enviado: @{to} no existe en este proyecto."
    if to in path:
        return False, (
            f"No enviado: @{to} ya está esperando en este intercambio. "
            "Responde normalmente para devolverle el resultado; evita ciclos."
        )
    if exchange.remaining <= 0:
        return False, "No enviado: se alcanzó el límite de consultas entre agentes."

    cfg = chat.registry.get(recipient.provider)
    if cfg is None:
        return False, f"No enviado: proveedor «{recipient.provider}» desconocido."
    if not cfg.enabled:
        return False, f"No enviado: «{cfg.name}» está desactivado."
    if cfg.type == "cli" and not allow_terminal:
        return False, "No enviado: esta comunicación requiere un destinatario API."

    parent_cfg = chat.registry.get(sender_provider_id)
    if parent_cfg is not None and parent_cfg.type == "mock" and cfg.type != "mock":
        return False, "No enviado: una simulación no puede llamar a un proveedor real."

    eff_sensitivity = chat.effective_sensitivity_for(project_path, sensitivity)
    child: ChatTarget | None = None
    if cfg.type == "cli":
        try:
            chat.enforce_policy(chat.target_for(recipient, project_path), cfg, eff_sensitivity)
        except (ProviderError, ConfigError) as error:
            safe, _ = redact_with_findings(str(error))
            return False, f"No enviado a @{to}: {safe}"
    else:
        handlers = {}
        if project_path:
            workspace = Workspace(
                project_path, None, audit=lambda a, t, r: chat.store.audit(to, a, t, r)
            )
            handlers = workspace.handlers([t for t in recipient.tools if t in CHAT_READ_TOOLS])
        child = chat.target_for(recipient, project_path, handlers)
        child.sensitivity = eff_sensitivity
        try:
            chat.preflight(child)
        except (ProviderError, ConfigError) as error:
            safe, _ = redact_with_findings(str(error))
            return False, f"No enviado a @{to}: {safe}"

    if not exchange.try_consume():
        return False, "No enviado: se alcanzó el límite de consultas entre agentes."

    child_id = "exchange-" + uuid.uuid4().hex[:12]
    msg_meta: dict[str, Any] = {
        "to": to,
        "coordination": True,
        "request_id": child_id,
        "redacted": sorted(set(kinds)),
    }
    if pending_usage_box:
        extra_meta: dict[str, Any] | None = None
        if usage_lock is not None:
            with usage_lock:
                if pending_usage_box:
                    extra_meta = pending_usage_box.pop(0)
        elif pending_usage_box:
            extra_meta = pending_usage_box.pop(0)
        if extra_meta:
            msg_meta.update(extra_meta)

    message_id = chat.store.add_message(
        conversation_id, "agent", text, agent_id=sender_id, meta=msg_meta
    )
    chat.bus.emit(
        E.AGENT_MESSAGE,
        agent_id=sender_id,
        kind="coordination",
        to=to,
        text=text,
        request_id=child_id,
        parent_request_id=request_id,
    )
    chat.store.audit(
        sender_id, "message.dispatch", to, "iniciado",
        {"request_id": child_id, "message_id": message_id},
    )

    if cfg.type == "cli":
        prompt = (
            f"Mensaje de {sender_name} (@{sender_id}) para ti (@{to}) vía VectorIA:\n"
            + wrap_untrusted(text, f"mensaje de @{sender_id}")
            + "\n\nResponde normalmente con el resultado; VectorIA entregará tu respuesta "
            f"automáticamente a @{sender_id}."
        )
        reply_text = run_terminal_agent(
            chat,
            child_id,
            conversation_id,
            recipient,
            prompt,
            project_path,
            cancel,
            exchange=exchange,
            path=(*path, to),
            sensitivity=eff_sensitivity,
            reply_to=sender_id,
            in_reply_to=message_id,
            allow_handoff=False,
            heading="",
        )
    else:
        assert child is not None
        prompt = (
            f"Consulta de @{sender_id} para ti (@{to}). "
            "Devuelve el resultado respondiendo normalmente; VectorIA lo entregará "
            "al remitente automáticamente.\n\n" + text
        )
        # Solo contexto previo entre este par. El mensaje del usuario al remitente y
        # las conversaciones de otros agentes quedan fuera de esta llamada.
        rows = chat.store.query(
            "SELECT agent_id, content FROM messages WHERE conversation_id=? AND "
            "json_valid(meta_json) AND (json_extract(meta_json, '$.coordination')=1 "
            "OR json_extract(meta_json, '$.in_reply_to') IS NOT NULL) AND "
            "json_extract(meta_json, '$.error') IS NULL AND "
            "COALESCE(json_extract(meta_json, '$.cancelled'), 0)=0 AND "
            "((agent_id=? AND json_extract(meta_json, '$.to')=?) OR "
            "(agent_id=? AND json_extract(meta_json, '$.to')=?)) ORDER BY id DESC LIMIT 6",
            (conversation_id, sender_id, to, to, sender_id),
        )
        if rows:
            prior = "\n".join(f"@{r['agent_id']}: {r['content'][:1000]}" for r in reversed(rows))
            prompt = wrap_untrusted(prior, "intercambios anteriores") + "\n\n" + prompt
        result = chat._run(
            child_id,
            conversation_id,
            message_id,
            [ChatMessage("user", prompt)],
            child,
            cancel,
            exchange,
            (*path, to),
            allow_terminal=allow_terminal,
        )
        reply_text = result.text if result is not None else ""

    if cancel.is_set():
        raise ProviderError("cancelled")
    if not reply_text or not reply_text.strip():
        chat.store.audit(sender_id, "message.dispatch", to, "error", {"request_id": child_id})
        return False, f"@{to} no completó la consulta. Revisa el error mostrado; no hay entrega."
    chat.store.audit(sender_id, "message.dispatch", to, "respondido", {"request_id": child_id})
    return True, (
        f"Respuesta real de @{to}:\n" + wrap_untrusted(reply_text, f"respuesta de @{to}")
    )


def _execute_terminal_batch(
    chat: ChatService,
    agent: AgentDef,
    conversation_id: int,
    project_path: str | None,
    sensitivity: str,
    batch: list[TerminalDirective],
    cancel: threading.Event,
    exchange: Exchange,
    path: tuple[str, ...],
    current_rid: str,
    pending_usage_box: list[dict[str, Any]],
) -> list[tuple[TerminalDirective, bool, str]]:
    """Ejecuta en paralelo envíos a destinatarios distintos y en serie los demás."""
    targets = [d.to for d in batch]
    parallel = len(batch) > 1 and len(set(targets)) == len(targets)
    usage_lock = threading.Lock()
    results: list[tuple[TerminalDirective, bool, str] | None] = [None] * len(batch)

    def run_one(idx: int, d: TerminalDirective) -> None:
        try:
            ok, msg = dispatch_peer_message(
                chat,
                agent.id,
                agent.name,
                agent.provider,
                conversation_id,
                project_path,
                sensitivity,
                d.to,
                d.text,
                cancel,
                exchange,
                path,
                request_id=current_rid,
                allow_terminal=True,
                pending_usage_box=pending_usage_box,
                usage_lock=usage_lock,
            )
        except ProviderError as e:
            if e.kind == "cancelled" or cancel.is_set():
                ok, msg = False, "Consulta cancelada."
            else:
                ok, msg = False, e.user_message()
        results[idx] = (d, ok, msg)

    if parallel:
        threads = [
            threading.Thread(target=run_one, args=(i, d), daemon=True)
            for i, d in enumerate(batch)
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    else:
        for i, d in enumerate(batch):
            if cancel.is_set():
                break
            run_one(i, d)

    return [r for r in results if r is not None]


def run_terminal_agent(
    chat: ChatService,
    request_id: str,
    conversation_id: int,
    agent: AgentDef,
    text: str,
    project_path: str | None,
    cancel: threading.Event,
    *,
    exchange: Exchange | None = None,
    path: tuple[str, ...] = (),
    sensitivity: str = "normal",
    reply_to: str | None = None,
    in_reply_to: int | None = None,
    allow_handoff: bool = True,
    heading: str = "Petición de Daniel:",
) -> str | None:
    """Ejecuta un agente Terminal en kitty con relevo central de directivas."""
    timer: threading.Timer | None = None
    if exchange is None:
        exchange = Exchange(
            max(0, min(16, int(chat.settings.get("communication.max_exchanges", 4))))
        )
        path = (agent.id,)
        timer = threading.Timer(
            float(chat.settings.get("limits.task_timeout_s", 1800)), cancel.set
        )
        timer.daemon = True
        timer.start()

    def base_meta(usage: dict[str, Any] | None) -> dict[str, Any]:
        meta: dict[str, Any] = {
            "provider": agent.provider,
            "model": agent.model,
            "terminal_bridge": True,
            "usage": usage,
        }
        if reply_to is not None:
            meta["to"] = reply_to
        if in_reply_to is not None:
            meta["in_reply_to"] = in_reply_to
        return meta

    current_text = text
    current_heading = heading
    current_rid = request_id
    can_send = "send_message" in agent.tools
    try:
        for turn in range(1, MAX_TERMINAL_ROUNDS + 1):
            chat.bus.emit(
                E.AGENT_STATUS,
                agent_id=agent.id,
                status="thinking",
                request_id=current_rid,
                to=reply_to,
            )
            try:
                session = chat.terminal_bridge.ensure_open(
                    agent.id,
                    agent.provider,
                    agent.name,
                    cwd=project_path,
                    model=agent.model,
                    effort=agent.extra.get("effort", ""),
                )
                skills = chat.skills.for_project(project_path)
                memory = AgentMemory(
                    chat.agents.memory_dir_of(agent),
                    chat.settings.get("memory.index_max_lines", 200),
                )
                context = terminal_context(
                    agent,
                    memory,
                    skills.native_catalog(agent.skills, agent.plugins),
                    terminal_communication_context(chat, agent, project_path),
                )
                reply, cancelled = chat.terminal_bridge.ask(
                    session, current_text, cancel, context, heading=current_heading
                )
            except RuntimeError as e:
                chat.store.audit(
                    agent.id, "terminal_bridge.send", agent.provider, "error", {"detail": str(e)}
                )
                chat.bus.emit(
                    E.AGENT_MESSAGE,
                    agent_id=agent.id,
                    request_id=current_rid,
                    kind="error",
                    to=reply_to,
                    text="",
                    error=str(e),
                    provider=agent.provider,
                    model=agent.model,
                )
                chat.bus.emit(
                    E.AGENT_STATUS, agent_id=agent.id, status="error", request_id=current_rid
                )
                return None

            raw_reply = reply.text.strip()
            usage = asdict(reply.usage) if reply.usage is not None else None
            if cancelled or cancel.is_set():
                chat.bus.emit(
                    E.AGENT_MESSAGE,
                    agent_id=agent.id,
                    request_id=current_rid,
                    kind="cancelled",
                    to=reply_to,
                    text=raw_reply,
                    provider=agent.provider,
                    model=agent.model,
                )
                chat.bus.emit(
                    E.AGENT_STATUS, agent_id=agent.id, status="idle", request_id=current_rid
                )
                return None

            if can_send:
                visible_text, directives = parse_terminal_directives(raw_reply)
            else:
                visible_text, directives = raw_reply, []

            if not directives:
                meta = base_meta(usage)
                msg_id = chat.store.add_message(
                    conversation_id, "agent", visible_text, agent_id=agent.id, meta=meta
                )
                chat.store.audit(
                    agent.id, "terminal_bridge.recv", agent.provider, "ok",
                    {"chars": len(visible_text)},
                )
                chat.bus.emit(
                    E.AGENT_MESSAGE,
                    agent_id=agent.id,
                    request_id=current_rid,
                    kind="final",
                    to=reply_to,
                    text=visible_text,
                    message_id=msg_id,
                    provider=agent.provider,
                    model=agent.model,
                    usage=usage,
                    terminal_bridge=True,
                )
                chat.bus.emit(E.COST_UPDATED, agent_id=agent.id, provider=agent.provider)
                chat.bus.emit(
                    E.AGENT_STATUS, agent_id=agent.id, status="idle", request_id=current_rid
                )
                return visible_text

            handoff = (
                next((d for d in directives if d.kind == "delegate"), None)
                if allow_handoff else None
            )
            batch = [handoff] if handoff is not None else directives
            pending_usage_box: list[dict[str, Any]] = []
            if visible_text:
                msg_id = chat.store.add_message(
                    conversation_id, "agent", visible_text, agent_id=agent.id, meta=base_meta(usage)
                )
                chat.store.audit(
                    agent.id, "terminal_bridge.recv", agent.provider, "ok",
                    {"chars": len(visible_text)},
                )
                chat.bus.emit(
                    E.AGENT_MESSAGE,
                    agent_id=agent.id,
                    request_id=current_rid,
                    kind="final",
                    to=reply_to,
                    text=visible_text,
                    message_id=msg_id,
                    provider=agent.provider,
                    model=agent.model,
                    usage=usage,
                    terminal_bridge=True,
                )
                chat.bus.emit(E.COST_UPDATED, agent_id=agent.id, provider=agent.provider)
            else:
                pending_usage_box.append({
                    "provider": agent.provider,
                    "model": agent.model,
                    "terminal_bridge": True,
                    "usage": usage,
                })
                chat.bus.emit(
                    E.AGENT_MESSAGE,
                    agent_id=agent.id,
                    request_id=current_rid,
                    kind="delegated",
                    to=reply_to,
                    text="",
                    provider=agent.provider,
                    model=agent.model,
                    usage=usage,
                    terminal_bridge=True,
                )

            batch_results = _execute_terminal_batch(
                chat,
                agent,
                conversation_id,
                project_path,
                sensitivity,
                batch,
                cancel,
                exchange,
                path,
                current_rid,
                pending_usage_box,
            )
            if pending_usage_box:
                chat.store.add_message(
                    conversation_id,
                    "agent",
                    "",
                    agent_id=agent.id,
                    meta={**pending_usage_box.pop(0), "error": "dispatch_failed"},
                )
                chat.bus.emit(E.COST_UPDATED, agent_id=agent.id, provider=agent.provider)

            if cancel.is_set():
                chat.bus.emit(
                    E.AGENT_STATUS, agent_id=agent.id, status="idle", request_id=current_rid
                )
                return None

            if handoff is not None and len(batch_results) == 1 and batch_results[0][1]:
                chat.bus.emit(
                    E.AGENT_STATUS, agent_id=agent.id, status="idle", request_id=current_rid
                )
                return None

            blocks = []
            for d, _ok, msg in batch_results:
                blocks.append(f"[Para @{d.to}]\n{truncate_result(msg)}")
            tail = (
                f"Continúa o responde normalmente para entregar tu resultado a @{reply_to}."
                if reply_to
                else "Continúa o entrega tu respuesta final al usuario."
            )
            current_text = "Respuestas recibidas vía VectorIA:\n\n" + "\n\n".join(blocks) + "\n\n" + tail
            current_heading = ""
            current_rid = f"{request_id}-r{turn}"

        chat.bus.emit(
            E.AGENT_MESSAGE,
            agent_id=agent.id,
            request_id=current_rid,
            kind="error",
            to=reply_to,
            text="",
            error="Se alcanzó el máximo de rondas de comunicación en la terminal.",
            provider=agent.provider,
            model=agent.model,
        )
        chat.bus.emit(E.AGENT_STATUS, agent_id=agent.id, status="error", request_id=current_rid)
        return None
    finally:
        if timer is not None:
            timer.cancel()


def bind_communication(chat: ChatService, target: ChatTarget, conversation_id: int,
                       cancel: threading.Event, exchange: Exchange,
                       path: tuple[str, ...], *, request_id: str = "",
                       allow_handoff: bool = False,
                       allow_terminal: bool = False) -> ChatTarget:
    """Conecta una herramienta por ejecución; no altera el perfil ni otros turnos."""
    if target.executor is None or "send_message" not in target.executor.agent.tools:
        return target
    executor = copy.copy(target.executor)
    executor.handlers = dict(executor.handlers)
    target = replace(target, executor=executor, extra_context=list(target.extra_context))
    if allow_handoff:
        executor.agent = replace(executor.agent, tools=list(dict.fromkeys(
            [*executor.agent.tools, "delegate_task"])))
        target.terminal_tools = (*target.terminal_tools, "delegate_task")
    agents = _active_project_agents(chat, target.project_path)
    roster = "\n".join(
        _peer_roster_lines(chat, target.agent_id, target.provider_id, agents,
                           allow_terminal=allow_terminal)
    )
    target.extra_context.append(
        "## Comunicación real entre agentes\n"
        "Usa `send_message(to, text)` si necesitas consultar a otro agente y continuar tu trabajo. "
        + ("Usa `delegate_task(to, text)` si otro agente debe resolver y su respuesta basta. "
           "VectorIA mostrará su entrega y cerrará tu turno. "
           if allow_handoff else "")
        + "Llama a la herramienta directamente, sin anunciar ni resolver la tarea antes. "
        "Escribir @id en una respuesta no envía nada. La herramienta ejecuta al destinatario "
        "y devuelve su respuesta. No inventes intervenciones ni entregas. Incluye una petición "
        "autosuficiente y criterios claros. Si recibes una consulta, responde normalmente: "
        "tu respuesta vuelve automáticamente al remitente; no le envíes otra consulta para "
        "responderle. Si te piden revisar, indica el veredicto y menciona solo los errores "
        "que encuentres. Respeta el número de intercambios pedido. "
        "Para repartir tareas en paralelo usa el flujo del orquestador; las consultas son "
        f"secuenciales. Quedan como máximo {exchange.remaining} consultas en esta petición.\n"
        f"Equipo del proyecto:\n{roster}")

    def send_message(args):
        return dispatch_peer_message(
            chat,
            target.agent_id,
            target.agent_name,
            target.provider_id,
            conversation_id,
            target.project_path,
            chat.effective_sensitivity(target),
            args.get("to", ""),
            args.get("text", ""),
            cancel,
            exchange,
            path,
            request_id=request_id,
            allow_terminal=allow_terminal,
        )

    executor.handlers["send_message"] = send_message
    if allow_handoff:
        executor.handlers["delegate_task"] = send_message
    return target
