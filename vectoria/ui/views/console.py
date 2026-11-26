"""Consola acotada, efímera y de texto plano de los agentes CLI."""
from collections import deque

from PyQt6.QtWidgets import QComboBox, QPlainTextEdit, QVBoxLayout, QWidget

from ... import events as E
from ...events import Event
from ...security.redact import redact


class ConsoleView(QWidget):
    MAX_LINES = 1000

    def __init__(self):
        super().__init__()
        self.lines = deque(maxlen=self.MAX_LINES)
        layout = QVBoxLayout(self)
        self.agents = QComboBox()
        self.agents.addItem("Todos los agentes", "")
        layout.addWidget(self.agents)
        self.output = QPlainTextEdit()
        self.output.setReadOnly(True)
        self.output.document().setMaximumBlockCount(self.MAX_LINES)
        layout.addWidget(self.output)
        self.agents.currentIndexChanged.connect(self.refresh)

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
