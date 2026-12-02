"""Consola acotada, efímera y de texto plano de los agentes CLI."""
from collections import deque
from typing import Any, Callable

from PyQt6.QtWidgets import (QComboBox, QFrame, QHBoxLayout, QPlainTextEdit,
                             QVBoxLayout, QWidget)

from ... import events as E
from ...events import Event
from ...security.redact import redact
from ..terminal_launcher import PROFILES, PROVIDER_BY_PROFILE, KittyTerminalManager
from ..widgets.common import button, label


class TerminalRow(QFrame):
    """Una fila por modelo CLI: abrir una sesión nativa en kitty y ver las abiertas."""

    def __init__(self, manager: KittyTerminalManager, profile: str, cmd: str, title: str,
                 project_path: Callable[[], str | None],
                 agent_for_provider: Callable[[str], Any | None] | None = None):
        super().__init__()
        self.manager, self.profile, self.cmd, self.title = manager, profile, cmd, title
        self.project_path = project_path
        self.agent_for_provider = agent_for_provider or (lambda _provider: None)
        self.setObjectName("Card")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 10, 14, 10)
        outer.setSpacing(6)
        head = QHBoxLayout()
        head.addWidget(label(title, "H3"))
        head.addStretch(1)
        self.open_btn = button("Abrir terminal", "Primary")
        self.open_btn.clicked.connect(self.open_terminal)
        head.addWidget(self.open_btn)
        outer.addLayout(head)
        self.status = label("", "Muted", wrap=True)
        outer.addWidget(self.status)
        self.list_layout = QVBoxLayout()
        self.list_layout.setSpacing(4)
        outer.addLayout(self.list_layout)
        self.refresh()

    def _agent(self) -> Any | None:
        provider = PROVIDER_BY_PROFILE.get(self.profile, "")
        return self.agent_for_provider(provider) if provider else None

    def _hint(self) -> str:
        agent = self._agent()
        if not agent:
            return ""
        bits = [agent.model] if agent.model and agent.model != "default" else []
        if agent.extra.get("effort"):
            bits.append(f"esfuerzo {agent.extra['effort']}")
        return (f"Usará de @{agent.id}: {', '.join(bits)}."
                if bits else "")

    def open_terminal(self) -> None:
        agent = self._agent()
        model = (agent.model if agent else "") or ""
        effort = (agent.extra.get("effort") if agent else "") or ""
        try:
            self.manager.open(self.profile, self.cmd, self.title, cwd=self.project_path(),
                              model=model, effort=effort)
        except RuntimeError as exc:
            self.status.setText(str(exc))
        self.refresh()

    def refresh(self) -> None:
        if not self.manager.terminal_available():
            self.status.setText("No hay una terminal compatible instalada (kitty, Windows Terminal o Terminal.app).")
            self.open_btn.setEnabled(False)
        elif not self.manager.command_available(self.cmd):
            self.status.setText(f"No se encontró «{self.cmd}» en el PATH.")
            self.open_btn.setEnabled(False)
        else:
            self.status.setText(self._hint())
            self.open_btn.setEnabled(True)
        while self.list_layout.count():
            item = self.list_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        for handle in self.manager.running(self.profile):
            row = QHBoxLayout()
            row.addWidget(label(handle.title, "Dim"))
            row.addStretch(1)
            close_btn = button("Cerrar", "Danger")
            close_btn.clicked.connect(lambda _, h=handle: self._close(h))
            row.addWidget(close_btn)
            wrap = QWidget()
            wrap.setLayout(row)
            self.list_layout.addWidget(wrap)

    def _close(self, handle) -> None:
        handle.close()
        self.refresh()


class ConsoleView(QWidget):
    MAX_LINES = 1000

    def __init__(self, project_path: Callable[[], str | None] | None = None,
                 agent_for_provider: Callable[[str], Any | None] | None = None):
        super().__init__()
        self.lines = deque(maxlen=self.MAX_LINES)
        self.terminals = KittyTerminalManager()
        layout = QVBoxLayout(self)
        layout.addWidget(label("Terminales CLI", "H2"))
        layout.addWidget(label("Sesión nativa e independiente en terminal por modelo; "
                               "cada una se controla con sus propias herramientas y, si el "
                               "agente de Agentes tiene modelo o esfuerzo, con esos.", "Muted", wrap=True))
        self.rows: list[TerminalRow] = []
        for profile, title, cmd in PROFILES:
            row = TerminalRow(self.terminals, profile, cmd, title,
                              project_path or (lambda: None), agent_for_provider)
            self.rows.append(row)
            layout.addWidget(row)
        self.agents = QComboBox()
        self.agents.addItem("Todos los agentes", "")
        layout.addWidget(self.agents)
        self.output = QPlainTextEdit()
        self.output.setReadOnly(True)
        self.output.document().setMaximumBlockCount(self.MAX_LINES)
        layout.addWidget(self.output)
        self.agents.currentIndexChanged.connect(self.refresh)

    def refresh_rows(self) -> None:
        """Al cambiar de agente/proyecto, para que el aviso de modelo/esfuerzo quede al día."""
        for row in self.rows:
            row.refresh()

    def on_event(self, ev: Event) -> None:
        if ev.type != E.CLI_OUTPUT:
            return
        agent = ev.agent_id or "CLI"
        if self.agents.findData(agent) < 0:
            self.agents.addItem(f"@{agent}", agent)
        for line in redact(str(ev.payload.get("text", ""))).splitlines():
            self.lines.append((agent, f"@{agent} · {line[:4000]}"))
        self.refresh()

    def refresh(self) -> None:
        agent = self.agents.currentData()
        self.output.setPlainText("\n".join(text for who, text in self.lines if not agent or who == agent))
        bar = self.output.verticalScrollBar()
        bar.setValue(bar.maximum())
