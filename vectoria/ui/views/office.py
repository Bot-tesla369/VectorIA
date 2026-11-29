"""Oficina virtual: vista cenital 2D, didáctica y ligera, de lo que hace cada agente.

- Cada agente es un escritorio: avatar con iniciales, anillo de estado, nombre, modelo y
  un bocadillo con su última acción.
- El orquestador ocupa la mesa central; el resto se reparte en semicírculo.
- Cuando un agente pasa trabajo o un mensaje, una línea punteada se anima entre escritorios.
- La tarjeta de una tarea en revisión viaja a la «Sala de revisión».
- Rendimiento: un único QTimer a 30 FPS que solo corre mientras hay animaciones.
"""
from __future__ import annotations

import math
import time
from collections import deque
from typing import Any, Callable

from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QBrush, QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import (QFrame, QGraphicsItem, QGraphicsObject, QGraphicsPathItem,
                             QGraphicsScene, QGraphicsView, QHBoxLayout, QLabel, QListWidget,
                             QVBoxLayout, QWidget)

from ... import events as E
from ...events import Event
from .. import theme as T
from ..widgets.common import button, label

FPS = 30
SCENE_W, SCENE_H = 1240, 800
DESK_W, DESK_H = 210, 104
BUBBLE_MAX = 40
ACTIVE = {"thinking", "tool", "waiting_approval"}

TOOL_VERBS = {
    "read_file": "Leyendo", "list_dir": "Mirando", "search_text": "Buscando",
    "write_file": "Editando", "apply_patch": "Parcheando", "run_command": "Ejecutando",
    "git_diff": "Revisando el diff", "git_status": "Mirando git", "git_commit": "Commit",
    "remember": "Recordando", "recall": "Consultando memoria", "use_skill": "Cargando skill",
    "create_tasks": "Planificando", "send_message": "Escribiendo a", "submit_result": "Entregando",
    "approve": "Aprobando", "request_changes": "Pidiendo cambios", "ask_user": "Preguntándote",
}


def initials(name: str) -> str:
    parts = [p for p in name.replace("-", " ").split() if p]
    return ("".join(p[0] for p in parts[:2]) or "?").upper()


def elide(text: str, n: int = BUBBLE_MAX) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[: n - 1] + "…"


def ease_out(t: float) -> float:
    return 1 - (1 - t) ** 3


class Animator:
    """Único temporizador de la oficina. Se detiene solo cuando no queda nada que animar."""

    def __init__(self, parent: QWidget):
        self.timer = QTimer(parent)
        self.timer.setInterval(int(1000 / FPS))
        self.timer.timeout.connect(self._tick)
        self.steps: list[Callable[[float], bool]] = []

    def add(self, step: Callable[[float], bool]) -> None:
        self.steps.append(step)
        if not self.timer.isActive():
            self.timer.start()

    def _tick(self) -> None:
        now = time.monotonic()
        self.steps = [s for s in self.steps if s(now)]
        if not self.steps:
            self.timer.stop()

    @property
    def active(self) -> bool:
        return self.timer.isActive()


class DeskItem(QGraphicsObject):
    def __init__(self, agent: Any, central: bool = False):
        super().__init__()
        self.agent_id = agent.id
        self.name = agent.name
        self.model = f"{agent.provider}/{agent.model or '—'}"
        self.role = agent.role
        self.color = QColor(agent.color)
        self.central = central
        self.status = "idle"
        self.bubble = ""
        self.pulse = 0.0
        self.hover = False
        self.on_click: Callable[[str], None] | None = None
        self.on_double: Callable[[str], None] | None = None
        self.setAcceptHoverEvents(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(f"@{agent.id} · {self.model}\nClic: detalle · Doble clic: chat 1:1")

    def boundingRect(self) -> QRectF:  # noqa: N802
        return QRectF(-6, -52, DESK_W + 12, DESK_H + 60)

    def center(self) -> QPointF:
        return self.pos() + QPointF(DESK_W / 2, DESK_H / 2)

    def set_status(self, status: str) -> None:
        if status != self.status:
            self.status = status
            self.update()

    def set_bubble(self, text: str) -> None:
        text = elide(text)
        if text != self.bubble:
            self.bubble = text
            self.update()

    def paint(self, p: QPainter, _opt: Any, _w: Any = None) -> None:
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        status_color = QColor(T.STATUS_COLORS.get(self.status, T.DIM))
        # mesa
        border = QColor(T.ACCENT if (self.central or self.hover) else T.BORDER2)
        p.setPen(QPen(border, 2 if self.central else 1.2))
        p.setBrush(QColor("#0d0003" if self.central else T.SURFACE))
        p.drawRoundedRect(QRectF(0, 0, DESK_W, DESK_H), 14, 14)
        # avatar y anillo de estado
        c = QPointF(44, DESK_H / 2)
        if self.status in ACTIVE:
            glow = QColor(status_color)
            glow.setAlphaF(0.18 + 0.25 * self.pulse)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(glow)
            p.drawEllipse(c, 36 + 3 * self.pulse, 36 + 3 * self.pulse)
        p.setPen(QPen(status_color, 4))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(c, 30, 30)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(self.color)
        p.drawEllipse(c, 25, 25)
        f = QFont(T.FONT_UI, 12)
        f.setBold(True)
        p.setFont(f)
        p.setPen(QColor("#ffffff"))
        p.drawText(QRectF(c.x() - 25, c.y() - 25, 50, 50), Qt.AlignmentFlag.AlignCenter,
                   initials(self.name))
        # textos
        x = 84
        f = QFont(T.FONT_UI, 10)
        f.setBold(True)
        p.setFont(f)
        p.setPen(QColor(T.TEXT))
        fm = QFontMetrics(f)
        p.drawText(QPointF(x, 34), fm.elidedText(self.name, Qt.TextElideMode.ElideRight, DESK_W - x - 8))
        f2 = QFont(T.FONT_UI, 8)
        p.setFont(f2)
        fm2 = QFontMetrics(f2)
        p.setPen(QColor(T.MUTED))
        p.drawText(QPointF(x, 54), fm2.elidedText(self.model, Qt.TextElideMode.ElideMiddle, DESK_W - x - 8))
        p.setPen(status_color)
        p.drawText(QPointF(x, 74), T.STATUS_NAMES.get(self.status, self.status))
        if self.central:
            p.setPen(QColor(T.ACCENT))
            p.drawText(QPointF(x, 92), "MESA CENTRAL")
        # bocadillo
        if self.bubble:
            f3 = QFont(T.FONT_UI, 8)
            p.setFont(f3)
            w = min(DESK_W, QFontMetrics(f3).horizontalAdvance(self.bubble) + 22)
            r = QRectF((DESK_W - w) / 2, -46, w, 30)
            path = QPainterPath()
            path.addRoundedRect(r, 10, 10)
            tip = QPainterPath()
            tip.moveTo(DESK_W / 2 - 7, r.bottom() - 1)
            tip.lineTo(DESK_W / 2, r.bottom() + 8)
            tip.lineTo(DESK_W / 2 + 7, r.bottom() - 1)
            path = path.united(tip)
            p.setPen(QPen(status_color if self.status in ACTIVE else QColor(T.BORDER2), 1))
            p.setBrush(QColor(T.SURFACE2))
            p.drawPath(path)
            p.setPen(QColor(T.TEXT))
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, self.bubble)

    def hoverEnterEvent(self, e) -> None:  # noqa: N802
        self.hover = True
        self.update()

    def hoverLeaveEvent(self, e) -> None:  # noqa: N802
        self.hover = False
        self.update()

    def mousePressEvent(self, e) -> None:  # noqa: N802
        if self.on_click:
            self.on_click(self.agent_id)

    def mouseDoubleClickEvent(self, e) -> None:  # noqa: N802
        if self.on_double:
            self.on_double(self.agent_id)


class TaskCard(QGraphicsObject):
    W, H = 168, 40

    def __init__(self, task_id: int, title: str):
        super().__init__()
        self.task_id = task_id
        self.title = elide(f"#{task_id} {title}", 26)
        self.state = "review"
        self.setZValue(5)

    def boundingRect(self) -> QRectF:  # noqa: N802
        return QRectF(0, 0, self.W, self.H)

    def paint(self, p: QPainter, _o: Any, _w: Any = None) -> None:
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        color = QColor({"review": "#ff6d00", "approved": "#ff8a80",
                        "changes_requested": T.AMBER}.get(self.state, T.ACCENT))
        p.setPen(QPen(color, 1.5))
        p.setBrush(QColor(T.SURFACE2))
        p.drawRoundedRect(self.boundingRect(), 9, 9)
        p.setBrush(color)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(QRectF(0, 0, 6, self.H), 3, 3)
        f = QFont(T.FONT_UI, 8)
        f.setBold(True)
        p.setFont(f)
        p.setPen(QColor(T.TEXT))
        p.drawText(QRectF(12, 0, self.W - 16, self.H),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self.title)


class OfficeView(QWidget):
    open_chat = pyqtSignal(str)
    demo_requested = pyqtSignal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.desks: dict[str, DeskItem] = {}
        self.cards: dict[int, TaskCard] = {}
        self.activity: dict[str, deque[str]] = {}
        self.agents: dict[str, Any] = {}
        self.selected: str | None = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 20, 24, 12)
        head = QHBoxLayout()
        col = QVBoxLayout()
        col.addWidget(label("Oficina", "H1"))
        col.addWidget(label("Qué hace cada agente en tiempo real. Clic en un escritorio: detalle; "
                            "doble clic: chat 1:1.", "Muted"))
        head.addLayout(col, 1)
        demo = button("▶ Demo", "Ghost", tip="Equipo simulado sin gastar tokens")
        demo.clicked.connect(self.demo_requested.emit)
        head.addWidget(demo)
        lay.addLayout(head)
        body = QHBoxLayout()
        self.scene = QGraphicsScene(0, 0, SCENE_W, SCENE_H, self)
        self.scene.setBackgroundBrush(QBrush(QColor(0, 0, 0, 0)))
        self.view = QGraphicsView(self.scene)
        self.view.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.view.setFrameShape(QFrame.Shape.NoFrame)
        self.view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.view.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.view.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.MinimalViewportUpdate)
        body.addWidget(self.view, 1)
        # panel de detalle
        self.detail = QFrame()
        self.detail.setObjectName("Card")
        self.detail.setFixedWidth(260)
        dl = QVBoxLayout(self.detail)
        dl.setContentsMargins(14, 12, 14, 12)
        self.d_name = label("", "H2", wrap=True)
        self.d_info = label("", "Muted", wrap=True)
        self.d_list = QListWidget()
        dl.addWidget(self.d_name)
        dl.addWidget(self.d_info)
        dl.addWidget(label("ACTIVIDAD RECIENTE", "Section"))
        dl.addWidget(self.d_list, 1)
        chat = button("Abrir chat 1:1", "Primary")
        chat.clicked.connect(lambda: self.selected and self.open_chat.emit(self.selected))
        dl.addWidget(chat)
        self.detail.setVisible(False)
        body.addWidget(self.detail)
        lay.addLayout(body, 1)
        self.anim = Animator(self)
        self._draw_room()

    # --------------------------------------------------------------- escena
    def _draw_room(self) -> None:
        self.room = QRectF(SCENE_W / 2 - 330, 560, 660, 128)
        pen = QPen(QColor(T.BORDER2), 1.5, Qt.PenStyle.DashLine)
        r = self.scene.addRect(self.room, pen, QBrush(QColor("#070707")))
        r.setZValue(-2)
        t = self.scene.addText("SALA DE REVISIÓN", QFont(T.FONT_UI, 8, QFont.Weight.Bold))
        t.setDefaultTextColor(QColor(T.DIM))
        t.setPos(self.room.left() + 14, self.room.top() + 6)
        t.setZValue(-1)

    def set_agents(self, agents: list[Any]) -> None:
        for d in self.desks.values():
            self._remove(d)
        self.desks.clear()
        self.agents = {a.id: a for a in agents}
        central = next((a for a in agents if a.role == "orchestrator"), None)
        others = [a for a in agents if a is not central]
        cx, cy = SCENE_W / 2, 430
        if central is not None:
            self._add_desk(central, cx, cy, True)
        n = len(others)
        rx, ry = 470, 280
        for i, a in enumerate(others):
            ang = math.pi * (n - i) / (n + 1)        # semicírculo de izquierda a derecha
            self._add_desk(a, cx + rx * math.cos(ang), cy - ry * math.sin(ang), False)

    def _add_desk(self, agent: Any, cx: float, cy: float, central: bool) -> None:
        d = DeskItem(agent, central)
        d.setPos(cx - DESK_W / 2, cy - DESK_H / 2)
        d.on_click = self.show_detail
        d.on_double = self.open_chat.emit
        self.scene.addItem(d)
        self.desks[agent.id] = d
        self.activity.setdefault(agent.id, deque(maxlen=12))

    def _fit(self) -> None:
        """Encaja la vista al contenido (escritorios + sala), no a toda la escena."""
        rect = QRectF(self.room)
        for d in self.desks.values():
            rect = rect.united(d.sceneBoundingRect())
        self.view.fitInView(rect.adjusted(-30, -20, 30, 20), Qt.AspectRatioMode.KeepAspectRatio)

    def resizeEvent(self, e) -> None:  # noqa: N802
        super().resizeEvent(e)
        self._fit()

    def showEvent(self, e) -> None:  # noqa: N802
        super().showEvent(e)
        self._fit()

    # -------------------------------------------------------------- detalle
    def show_detail(self, agent_id: str) -> None:
        a = self.agents.get(agent_id)
        desk = self.desks.get(agent_id)
        if a is None or desk is None:
            return
        self.selected = agent_id
        self.d_name.setText(a.name)
        self.d_name.setStyleSheet(f"color: {a.color};")
        self.d_info.setText(f"@{a.id} · {a.role}\n{a.provider}/{a.model or '—'}\n"
                            f"Estado: {T.STATUS_NAMES.get(desk.status, desk.status)}")
        self.d_list.clear()
        self.d_list.addItems(list(reversed(self.activity.get(agent_id, []))) or ["(sin actividad)"])
        if not self.detail.isVisible():
            self.detail.setVisible(True)
            QTimer.singleShot(0, self._fit)

    def _log(self, agent_id: str, text: str) -> None:
        q = self.activity.setdefault(agent_id, deque(maxlen=12))
        q.append(f"{time.strftime('%H:%M:%S')}  {text}")
        if self.selected == agent_id and self.detail.isVisible():
            self.show_detail(agent_id)

    # ------------------------------------------------------------ animaciones
    def _pulse(self, desk: DeskItem) -> None:
        if getattr(desk, "_pulsing", False):
            return
        desk._pulsing = True  # type: ignore[attr-defined]

        def step(now: float) -> bool:
            if desk.status not in ACTIVE or desk.scene() is None:
                desk._pulsing = False  # type: ignore[attr-defined]
                desk.pulse = 0.0
                desk.update()
                return False
            desk.pulse = 0.5 + 0.5 * math.sin(now * 5)
            desk.update()
            return True
        self.anim.add(step)

    def link(self, src: str, dst: str, color: str = T.ACCENT, duration: float = 1.6) -> None:
        a, b = self.desks.get(src), self.desks.get(dst)
        if a is None or b is None or a is b:
            return
        path = QPainterPath(a.center())
        mid = (a.center() + b.center()) / 2 + QPointF(0, -40)
        path.quadTo(mid, b.center())
        pen = QPen(QColor(color), 3, Qt.PenStyle.CustomDashLine)
        pen.setDashPattern([4, 4])
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        item = QGraphicsPathItem(path)
        item.setPen(pen)
        item.setZValue(-0.5)
        self.scene.addItem(item)
        start = time.monotonic()

        def step(now: float) -> bool:
            t = (now - start) / duration
            if t >= 1:
                self._remove(item)
                return False
            p = item.pen()
            p.setDashOffset(-t * 60)
            c = QColor(color)
            c.setAlphaF(1.0 if t < 0.7 else max(0.0, (1 - t) / 0.3))
            p.setColor(c)
            item.setPen(p)
            return True
        self.anim.add(step)

    def move_card(self, card: TaskCard, target: QPointF, duration: float = 0.8,
                  remove_after: bool = False) -> None:
        origin = card.pos()
        start = time.monotonic()
        card._move_token = start  # type: ignore[attr-defined]  # el último movimiento manda

        def step(now: float) -> bool:
            if getattr(card, "_move_token", None) != start or card.scene() is None:
                return False  # otro movimiento más reciente lo sustituye
            t = min(1.0, (now - start) / duration)
            k = ease_out(t)
            card.setPos(origin + (target - origin) * k)
            if t >= 1:
                if remove_after:
                    card.setOpacity(max(0.0, card.opacity() - 0.08))
                    if card.opacity() <= 0:
                        self._remove(card)
                        if self.cards.get(card.task_id) is card:
                            self.cards.pop(card.task_id, None)
                        return False
                    return True
                return False
            return True
        self.anim.add(step)

    def _remove(self, item: QGraphicsItem) -> None:
        if item.scene() is self.scene:
            self.scene.removeItem(item)

    def _room_slot(self, task_id: int) -> QPointF:
        others = [c for tid, c in self.cards.items() if tid != task_id and c.state == "review"]
        i = len(others)
        col, row = i % 3, i // 3
        return QPointF(self.room.left() + 40 + col * (TaskCard.W + 30),
                       self.room.top() + 34 + (row % 2) * (TaskCard.H + 8))

    # --------------------------------------------------------------- eventos
    def on_event(self, ev: Event) -> None:
        p = ev.payload
        aid = ev.agent_id or ""
        desk = self.desks.get(aid)
        if ev.type == E.AGENT_STATUS and desk is not None:
            status = p.get("status", "idle")
            desk.set_status(status)
            if status == "thinking":
                desk.set_bubble("Razonando…" if p.get("detail") == "razonando" else "Pensando…")
            elif status == "done":
                desk.set_bubble("Listo ✓")
            elif status == "error":
                desk.set_bubble("Error")
            elif status == "idle":
                desk.set_bubble("")
            if status in ACTIVE:
                self._pulse(desk)
        elif ev.type == E.TOOL_CALL and desk is not None:
            tool = p.get("tool", "")
            args = str(p.get("args", ""))
            target = ""
            for key in ('"path": "', '"command": "', '"to": "', '"name": "'):
                if key in args:
                    target = args.split(key, 1)[1].split('"', 1)[0]
                    break
            text = f"{TOOL_VERBS.get(tool, tool)} {target}".strip()
            desk.set_bubble(text + ("…" if not target else ""))
            self._log(aid, f"🔧 {tool} {target}")
        elif ev.type == E.TOOL_RESULT and desk is not None and not p.get("ok"):
            self._log(aid, f"✗ {p.get('tool')}: {elide(p.get('summary', ''), 50)}")
        elif ev.type == E.AGENT_MESSAGE:
            kind = p.get("kind")
            if kind == "coordination" and p.get("to"):
                self.link(aid, p["to"])
                self._log(aid, f"→ @{p['to']}: {elide(p.get('text', ''), 40)}")
            elif kind in ("final", "summary") and desk is not None:
                self._log(aid, f"💬 {elide(p.get('text', ''), 50)}")
        elif ev.type in (E.TASK_CREATED, E.TASK_UPDATED):
            self._on_task(ev)

    def _orchestrator(self) -> str | None:
        return next((a.id for a in self.agents.values() if a.role == "orchestrator"), None)

    def _reviewer(self) -> str | None:
        return next((a.id for a in self.agents.values() if a.role == "reviewer"), None)

    def _on_task(self, ev: Event) -> None:
        p = ev.payload
        tid = ev.task_id
        status = p.get("status")
        assignee = ev.agent_id or ""
        orch = self._orchestrator()
        if tid is None:
            return
        if ev.type == E.TASK_CREATED or status == "pending" and tid not in self.cards:
            if orch and status != "proposed":
                self.link(orch, assignee)           # el orquestador asigna trabajo
            if assignee in self.desks:
                self._log(assignee, f"📋 Tarea #{tid}: {elide(p.get('title', ''), 34)}")
            return
        if status == "in_progress" and assignee in self.desks:
            self.desks[assignee].set_bubble(f"Trabajando en #{tid}")
        elif status == "review":
            card = self.cards.get(tid)
            if card is not None and card.scene() is None:
                card = None
            if card is None:
                card = TaskCard(tid, p.get("title", ""))
                desk = self.desks.get(assignee)
                card.setPos(desk.center() - QPointF(TaskCard.W / 2, TaskCard.H / 2)
                            if desk else QPointF(SCENE_W / 2, SCENE_H / 2))
                self.scene.addItem(card)
                self.cards[tid] = card
            card.state = "review"
            card.update()
            self.move_card(card, self._room_slot(tid))
            rev = self._reviewer()
            if rev:
                self.link(assignee, rev)
        elif status in ("approved", "changes_requested", "failed", "cancelled", "done"):
            card = self.cards.get(tid)
            rev = self._reviewer()
            if status == "changes_requested" and rev:
                self.link(rev, assignee, T.AMBER)
            elif status == "approved" and rev and orch:
                self.link(rev, orch, "#ff8a80")
            if card is not None:
                card.state = status
                card.update()
                dest = self.desks.get(assignee if status == "changes_requested" else (orch or ""))
                target = (dest.center() - QPointF(TaskCard.W / 2, TaskCard.H / 2)
                          if dest else card.pos())
                self.move_card(card, target, 0.9, remove_after=True)
