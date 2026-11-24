"""Configuración de logging con rotación y redacción de secretos."""
from __future__ import annotations

import logging
import logging.handlers
import sys

from . import paths
from .security.redact import redact

_FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"
_configured = False


class RedactingFilter(logging.Filter):
    """Redacta secretos del mensaje ya formateado (incluidas las trazas)."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
        except Exception:  # argumentos mal formados: no rompemos el log
            msg = str(record.msg)
        record.msg = redact(msg)
        record.args = None
        if record.exc_info and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = redact(record.exc_text)
        return True


def setup_logging(level: int = logging.INFO, console_level: int = logging.WARNING) -> None:
    """Registra en ``~/.local/state/vectoria/logs/vectoria.log`` (1 MB × 5)."""
    global _configured
    root = logging.getLogger("vectoria")
    if _configured:
        return
    root.setLevel(level)
    root.propagate = False
    fmt = logging.Formatter(_FORMAT)
    flt = RedactingFilter()

    log_dir = paths.log_dir()
    log_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    fh = logging.handlers.RotatingFileHandler(
        log_dir / "vectoria.log", maxBytes=1_000_000, backupCount=5, encoding="utf-8")
    fh.setLevel(level)
    fh.setFormatter(fmt)
    fh.addFilter(flt)
    root.addHandler(fh)

    ch = logging.StreamHandler(sys.stderr)
    ch.setLevel(console_level)
    ch.setFormatter(fmt)
    ch.addFilter(flt)
    root.addHandler(ch)
    _configured = True


def reset_logging() -> None:
    """Quita los handlers (para tests)."""
    global _configured
    root = logging.getLogger("vectoria")
    for h in list(root.handlers):
        root.removeHandler(h)
        h.close()
    _configured = False
