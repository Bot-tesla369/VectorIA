"""Vista previa de solo lectura de un archivo del proyecto."""
from __future__ import annotations

from pathlib import Path

from PyQt6.QtWidgets import QPlainTextEdit, QVBoxLayout, QWidget

from ..widgets.common import label

MAX_PREVIEW_BYTES = 512 * 1024


def read_preview(path: Path) -> tuple[str, str]:
    """Devuelve (texto, aviso). Rechaza binarios y archivos grandes."""
    try:
        size = path.stat().st_size
    except OSError as e:
        return "", f"No se puede leer: {e.strerror}"
    try:
        with path.open("rb") as fh:
            raw = fh.read(MAX_PREVIEW_BYTES)
    except OSError as e:
        return "", f"No se puede leer: {e.strerror}"
    if b"\x00" in raw[:8192]:
        return "", "Archivo binario: sin vista previa."
    text = raw.decode("utf-8", errors="replace")
    note = ""
    if size > MAX_PREVIEW_BYTES:
        note = f"Mostrando los primeros {MAX_PREVIEW_BYTES // 1024} KB de {size // 1024} KB."
    return text, note


class FilePreviewView(QWidget):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 18, 24, 18)
        lay.setSpacing(6)
        self.title = label("Vista previa", "H2")
        self.note = label("", "Dim", wrap=True)
        self.text = QPlainTextEdit()
        self.text.setObjectName("Code")
        self.text.setReadOnly(True)
        self.text.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        lay.addWidget(self.title)
        lay.addWidget(self.note)
        lay.addWidget(self.text, 1)

    def show_file(self, path: str) -> None:
        p = Path(path)
        self.title.setText(p.name)
        text, note = read_preview(p)
        self.note.setText(f"{p}  ·  solo lectura" + (f"  ·  {note}" if note else ""))
        self.text.setPlainText(text)
