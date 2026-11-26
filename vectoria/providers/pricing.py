"""Cálculo de coste a partir del ``usage`` real. Sin precio conocido, no se inventa: ``None``."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .base import Usage

PER_MILLION = 1_000_000


@dataclass(frozen=True)
class Price:
    input: float                 # USD por millón de tokens de entrada
    output: float                # USD por millón de tokens de salida
    cache_read: float | None = None
    cache_write: float | None = None


def parse_price(value: Any) -> Price | None:
    """Valida una entrada de precio de ``providers.yaml``."""
    if not isinstance(value, dict):
        return None
    try:
        inp = float(value["input"])
        out = float(value["output"])
    except (KeyError, TypeError, ValueError):
        return None
    if inp < 0 or out < 0:
        return None

    def opt(k: str) -> float | None:
        v = value.get(k)
        try:
            return float(v) if v is not None and float(v) >= 0 else None
        except (TypeError, ValueError):
            return None
    return Price(inp, out, opt("cache_read"), opt("cache_write"))


def cost_usd(price: Price | None, usage: Usage, cache_in_input: bool) -> float | None:
    """Coste en USD de una respuesta.

    ``cache_in_input``: en las APIs tipo OpenAI los tokens de caché ya están
    incluidos en ``input_tokens``; en Anthropic van aparte.
    """
    if price is None:
        return None
    cache_read_price = price.cache_read if price.cache_read is not None else price.input
    cache_write_price = price.cache_write if price.cache_write is not None else price.input
    uncached = usage.input_tokens
    if cache_in_input:
        uncached = max(0, usage.input_tokens - usage.cache_read_tokens)
    total = (uncached * price.input
             + usage.cache_read_tokens * cache_read_price
             + (0 if cache_in_input else usage.cache_write_tokens * cache_write_price)
             + usage.output_tokens * price.output)
    return total / PER_MILLION


def format_cost(value: float | None, unpriced: int = 0) -> str:
    """``unpriced``: llamadas sin tarifa que ``value`` no incluye (el importe es un mínimo)."""
    if value is None:
        return "sin precio"
    text = f"${value:.4f}" if value < 0.01 else f"${value:.2f}"
    return f"≥ {text} (parcial)" if unpriced else text


def format_total(known: float, unpriced: int, digits: int = 2) -> str:
    """Acumulado de un periodo; con llamadas sin tarifa es solo un mínimo."""
    text = f"${known:.{digits}f}"
    return f"≥ {text}" if unpriced else text


def unpriced_note(unpriced: int) -> str:
    what = "llamada sin tarifa no incluida" if unpriced == 1 else \
        "llamadas sin tarifa no incluidas"
    return f"{unpriced} {what}"
