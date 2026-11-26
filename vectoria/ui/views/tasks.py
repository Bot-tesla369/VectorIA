"""Vista «Tareas»: kanban (Pendiente · En curso · Revisión · Listo para integrar · Hecho)."""
from __future__ import annotations

import time
from typing import Any, Callable

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (QComboBox, QDialog, QFrame, QHBoxLayout, QLabel, QScrollArea,
                             QTableWidget, QTableWidgetItem, QTextBrowser, QVBoxLayout, QWidget,
                             QHeaderView, QAbstractItemView)

from ...orchestration.taskboard import STATUS_NAMES, Task, TaskBoard
from ...providers.pricing import format_cost
from ...store import Store
from .. import theme as T
from ..widgets.common import button, clear_layout, dot_pixmap, label
from ..widgets.diff_view import DiffView
from .chat import markdown_to_html

COLUMNS = [
    ("Pendiente", ("proposed", "pending", "changes_requested")),
    ("En curso", ("in_progress",)),
    ("Revisión", ("review",)),
    ("Listo para integrar", ("approved",)),
    ("Hecho", ("done", "failed", "cancelled")),
]
STATUS_COLORS = {
    "proposed": T.DIM, "pending": T.MUTED, "changes_requested": T.AMBER,
    "in_progress": T.ACCENT, "review": "#ff6d00", "approved": "#ff8a80", "done": "#ff8a80",
    "failed": "#d50000", "cancelled": T.DIM,
}


class TaskCard(QFrame):
    clicked = pyqtSignal(int)

    def __init__(self, task: Task, agent_color: str, unpriced: int = 0,
                 parent: QWidget | None = None):
        super().__init__(parent)
        self.task_id = task.id
        self.setObjectName("Card")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(4)
        lay.addWidget(label(f"#{task.id} · {task.title}", "H3", wrap=True))
        row = QHBoxLayout()
        dot = QLabel()
        dot.setPixmap(dot_pixmap(agent_color, 9))
        row.addWidget(dot)
        row.addWidget(label(f"@{task.assignee}", "Muted"))
        row.addStretch()
        lay.addLayout(row)
        # La columna ya indica el estado; solo se marcan los estados especiales.
        if task.status in ("proposed", "changes_requested", "failed", "cancelled"):
            chip = label(STATUS_NAMES[task.status], "Dim")
            chip.setStyleSheet(f"color: {STATUS_COLORS.get(task.status, T.MUTED)}; "
                               "font-weight: 700;")
            lay.addWidget(chip)
        extras = []
        if task.depends_on:
            extras.append("depende de " + ", ".join(f"#{d}" for d in task.depends_on))
        if task.review_cycles:
            extras.append(f"{task.review_cycles} revisión(es)")
        if task.cost_usd or unpriced:
            extras.append(format_cost(task.cost_usd or None, unpriced))
        if extras:
            lay.addWidget(label(" · ".join(extras), "Dim", wrap=True))

    def mousePressEvent(self, e) -> None:  # noqa: N802
        self.clicked.emit(self.task_id)
        super().mousePressEvent(e)


class TaskDetail(QDialog):
    def __init__(self, task: Task, store: Store, agents: list[str],
                 actions: dict[str, Callable[..., None]], parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle(f"Tarea #{task.id}")
        self.resize(760, 640)
        lay = QVBoxLayout(self)
        lay.addWidget(label(task.title, "H2", wrap=True))
        lay.addWidget(label(f"{STATUS_NAMES[task.status]} · @{task.assignee} · "
                            f"{task.review_cycles} ciclo(s) de revisión · "
                            f"{format_cost(task.cost_usd or None, store.task_unpriced(task.id))}",
                            "Muted"))
        body = QTextBrowser()
        body.setOpenLinks(False)
        md = [f"### Descripción\n{task.description or '—'}",
              f"### Criterios de aceptación\n{task.acceptance or '—'}"]
        if task.depends_on:
            md.append("### Dependencias\n" + ", ".join(f"#{d}" for d in task.depends_on))
        md.append(f"### Resultado\n{task.result or '—'}")
        if task.review_notes:
            md.append(f"### Notas del revisor\n{task.review_notes}")
        body.setHtml(markdown_to_html("\n\n".join(md)))
        diff = actions["diff"](task.id) if task.worktree else ""
        if diff:
            from PyQt6.QtWidgets import QTabWidget
            tabs = QTabWidget()
            tabs.addTab(body, "Detalle")
            tabs.addTab(DiffView(diff), "Diff (lo que se integrará)")
            if task.status == "approved":
                tabs.setCurrentIndex(1)
            lay.addWidget(tabs, 3)
        else:
            lay.addWidget(body, 2)
        lay.addWidget(label("Herramientas usadas", "H3"))
        calls = store.query("SELECT created_at, agent_id, tool, status, duration_ms, result_summary "
                            "FROM tool_calls WHERE task_id=? ORDER BY id", (task.id,))
        table = QTableWidget(len(calls), 5)
        table.setHorizontalHeaderLabels(["Hora", "Agente", "Herramienta", "Estado", "Resultado"])
        table.verticalHeader().setVisible(False)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.horizontalHeader().setStretchLastSection(True)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        for r, c in enumerate(calls):
            vals = [time.strftime("%H:%M:%S", time.localtime(c["created_at"])), c["agent_id"],
                    c["tool"], c["status"], c["result_summary"] or ""]
            for col, v in enumerate(vals):
                table.setItem(r, col, QTableWidgetItem(str(v)))
        lay.addWidget(table, 1)
        row = QHBoxLayout()
        if task.status in ("failed", "cancelled", "changes_requested", "pending"):
            self.assignee = QComboBox()
            self.assignee.addItems(agents)
            self.assignee.setCurrentText(task.assignee or "")
            row.addWidget(label("Reasignar a"))
            row.addWidget(self.assignee)
            retry = button("Reintentar", "Primary")
            retry.clicked.connect(lambda: (actions["retry"](task.id, self.assignee.currentText()),
                                           self.accept()))
            row.addWidget(retry)
        row.addStretch()
        if task.status not in ("approved", "done", "failed", "cancelled"):
            stop = button("Detener", "Danger")
            stop.clicked.connect(lambda: (actions["cancel"](task.id), self.accept()))
            row.addWidget(stop)
        if task.worktree and task.status not in ("done",):
            discard = button("Descartar cambios", "Danger")
            discard.setToolTip("Borra el worktree y la rama de esta tarea.")
            discard.clicked.connect(lambda: (actions["discard"](task.id), self.accept()))
            row.addWidget(discard)
        if task.status == "approved":
            integ = button("Integrar", "Primary")
            integ.setToolTip("Merge local (--no-ff) de la rama de la tarea en tu rama actual."
                             if task.worktree else "Tarea sin cambios de código: se marca hecha.")
            integ.clicked.connect(lambda: actions["integrate"](task.id, self))
            row.addWidget(integ)
        close = button("Cerrar")
        close.clicked.connect(self.accept)
        row.addWidget(close)
        lay.addLayout(row)


class TasksView(QWidget):
    def __init__(self, board: TaskBoard, store: Store, agent_colors: Callable[[], dict[str, str]],
                 actions: dict[str, Callable[..., None]], parent: QWidget | None = None):
        super().__init__(parent)
        self.board = board
        self.store = store
        self.agent_colors = agent_colors
        self.actions = actions
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 20, 24, 12)
        head = QHBoxLayout()
        col = QVBoxLayout()
        col.addWidget(label("Tareas", "H1"))
        self.subtitle = label("", "Muted")
        col.addWidget(self.subtitle)
        head.addLayout(col, 1)
        demo = button("▶ Demo", "Ghost", tip="Simula un equipo trabajando con el proveedor de "
                                              "prueba (sin gastar tokens)")
        demo.clicked.connect(lambda: actions["demo"]())
        head.addWidget(demo)
        lay.addLayout(head)
        lay.addSpacing(8)
        board_row = QHBoxLayout()
        board_row.setSpacing(12)
        self.columns: list[QWidget] = []
        self.counts: list[QLabel] = []
        for title, _ in COLUMNS:
            frame = QFrame()
            frame.setObjectName("Card")
            fl = QVBoxLayout(frame)
            fl.setContentsMargins(10, 10, 10, 10)
            hl = QHBoxLayout()
            hl.addWidget(label(title.upper(), "Section"))
            hl.addStretch()
            cnt = label("0", "BadgeOff")
            hl.addWidget(cnt)
            self.counts.append(cnt)
            fl.addLayout(hl)
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            inner = QWidget()
            il = QVBoxLayout(inner)
            il.setContentsMargins(0, 0, 0, 0)
            il.setSpacing(8)
            scroll.setWidget(inner)
            fl.addWidget(scroll, 1)
            self.columns.append(inner)
            board_row.addWidget(frame, 1)
        lay.addLayout(board_row, 1)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(150)
        self._timer.timeout.connect(self.refresh)

    def schedule_refresh(self) -> None:
        """Agrupa muchos eventos seguidos en un solo repintado."""
        if not self._timer.isActive():
            self._timer.start()

    def showEvent(self, e) -> None:  # noqa: N802
        super().showEvent(e)
        self.refresh()

    def refresh(self) -> None:
        tasks = self.board.recent(200)
        colors = self.agent_colors()
        for (title, statuses), inner, cnt in zip(COLUMNS, self.columns, self.counts):
            clear_layout(inner)
            items = [t for t in tasks if t.status in statuses]
            for t in reversed(items) if statuses[0] == "done" else items:
                card = TaskCard(t, colors.get(t.assignee or "", T.ACCENT),
                                self.store.task_unpriced(t.id))
                card.clicked.connect(self.open_task)
                inner.layout().addWidget(card)
            inner.layout().addStretch()
            cnt.setText(str(len(items)))
            cnt.setObjectName("Badge" if items and statuses[0] != "done" else "BadgeOff")
            cnt.style().unpolish(cnt)
            cnt.style().polish(cnt)
        running = sum(t.status == "in_progress" for t in tasks)
        proposed = sum(t.status == "proposed" for t in tasks)
        ready = sum(t.status == "approved" for t in tasks)
        parts = [f"{len(tasks)} tareas", f"{running} en curso", f"{ready} listas para integrar"]
        if proposed:
            parts.append(f"{proposed} esperando tu aprobación del plan")
        self.subtitle.setText(" · ".join(parts) if tasks else "Aún no hay tareas. Escribe al orquestador (o pulsa "
                              "▶ Demo para ver un equipo simulado).")

    def open_task(self, task_id: int) -> None:
        task = self.board.get(task_id)
        if task is None:
            return
        agents = sorted(self.agent_colors())
        TaskDetail(task, self.store, agents, self.actions, self).exec()
        self.refresh()
