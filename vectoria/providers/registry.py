"""Registro de proveedores: carga/validación de ``providers.yaml`` y creación de clientes."""
from __future__ import annotations

import copy
import logging
import math
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

import yaml

from .. import paths
from ..config import atomic_write_text
from ..security.secrets import SecretStore
from .anthropic import AnthropicProvider
from .base import REGIONS, Provider
from .mock import MockProvider
from .cli import CliProvider, known_models
from .openai_compat import OpenAICompatProvider
from .pricing import Price, parse_price

log = logging.getLogger("vectoria.providers.registry")

TYPES = ("openai_compat", "anthropic", "mock", "cli")
ID_RE = re.compile(r"^[a-z0-9][a-z0-9_\-]{1,31}$")
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
CLI_IDS = ("claude-cli", "codex-cli", "gemini-cli")

HEADER = """\
# Proveedores de VectorIA. Editable desde la vista «APIs» o a mano.
# - Las CLAVES NO van aquí: se guardan en el llavero del sistema (KWallet).
# - Precios en USD por millón de tokens. Sin precio, el coste se muestra como «sin precio».
# - Los modelos y precios sugeridos son orientativos: VERIFÍCALOS en la web de cada proveedor.
"""

# Valores sugeridos (verificados el 2026-11-23; revisar periódicamente).
DEFAULT_PROVIDERS: dict[str, dict[str, Any]] = {
    "claude-cli": {
        "name": "Claude Code (sesión CLI)", "type": "cli", "base_url": "", "region": "US",
        "needs_key": False, "default_model": "default", "suggested_models": ["default"],
        "timeout": 300,
    },
    "codex-cli": {
        "name": "Codex (sesión ChatGPT)", "type": "cli", "base_url": "", "region": "US",
        "needs_key": False, "default_model": "default", "suggested_models": ["default"],
        "timeout": 300,
    },
    "gemini-cli": {
        "name": "Gemini (sesión Antigravity)", "type": "cli", "base_url": "", "region": "US",
        "needs_key": False, "default_model": "default", "suggested_models": ["default"],
        "timeout": 300,
    },
    "anthropic": {
        "name": "Anthropic (Claude)", "type": "anthropic",
        "base_url": "https://api.anthropic.com/v1", "region": "US",
        "default_model": "claude-opus-5-5",
        "suggested_models": ["claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"],
        "pricing": {
            "claude-opus-5-5": {"input": 4.0, "output": 20.0, "cache_read": 0.20},
            "claude-sonnet-5-5": {"input": 2.0, "output": 10.0, "cache_read": 0.10},
            "claude-haiku-5-5": {"input": 0.10, "output": 0.50},
        },
    },
    "openai": {
        "name": "OpenAI", "type": "openai_compat", "base_url": "https://api.openai.com/v1",
        "region": "US", "max_tokens_field": "max_completion_tokens",
        "supports_temperature": False,
    },
    "gemini": {
        "name": "Google Gemini", "type": "openai_compat",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai", "region": "US",
    },
    "deepseek": {
        "name": "DeepSeek", "type": "openai_compat", "base_url": "https://api.deepseek.com",
        "region": "CN", "suggested_models": ["deepseek-v4-pro", "deepseek-flash"],
        "test_model": "deepseek-flash",
    },
    "moonshot": {
        "name": "Moonshot (Kimi)", "type": "openai_compat", "base_url": "https://api.moonshot.ai/v1",
        "region": "CN", "suggested_models": ["kimi-k3.1-pro", "kimi-k3.1-pro-highspeed"],
        "test_model": "kimi-k3.1-pro", "replay_reasoning": True,
    },
    "zhipu": {
        "name": "Zhipu (GLM)", "type": "openai_compat", "base_url": "https://api.z.ai/api/paas/v4",
        "region": "CN", "suggested_models": ["glm-5.3"], "test_model": "glm-5.3",
    },
    "qwen": {
        "name": "Qwen (Alibaba Model Studio)", "type": "openai_compat",
        # Alibaba usa ahora URLs por espacio de trabajo: sustituye {WorkspaceId}.
        "base_url": "https://{WorkspaceId}.ap-southeast-1.maas.aliyuncs.com/compatible-mode/v1",
        "region": "CN", "models_api": "dashscope",
    },
    "openrouter": {
        "name": "OpenRouter", "type": "openai_compat", "base_url": "https://openrouter.ai/api/v1",
        "region": "US", "headers": {"X-OpenRouter-Title": "VectorIA"},
        # Preferencias de enrutado: no permitir que guarden datos. Para no pasar por
        # servidores en China, añade sus slugs (verifícalos en openrouter.ai) a "ignore".
        "extra_body": {"provider": {"data_collection": "deny"}},
    },
    "mock": {
        "name": "Prueba (sin red)", "type": "mock", "base_url": "", "region": "LOCAL",
        "needs_key": False, "default_model": "mock-rapido",
        "suggested_models": ["mock-rapido", "mock-pensador"],
    },
}
BUILTIN_IDS = tuple(DEFAULT_PROVIDERS)
MODELS_APIS = ("openai", "dashscope")


class ConfigError(ValueError):
    pass


@dataclass
class ProviderConfig:
    id: str
    name: str
    type: str
    base_url: str
    region: str
    enabled: bool = True
    needs_key: bool = True
    default_model: str = ""
    suggested_models: list[str] = field(default_factory=list)
    pricing: dict[str, dict[str, Any]] = field(default_factory=dict)
    budget_daily_usd: float | None = None
    headers: dict[str, str] = field(default_factory=dict)
    extra_body: dict[str, Any] = field(default_factory=dict)
    max_tokens_field: str = "max_tokens"
    supports_temperature: bool = True
    stream_usage: bool = True
    timeout: float | None = None
    test_model: str = ""
    models_api: str = "openai"          # «openai» (/models) | «dashscope»
    replay_reasoning: bool = False      # devolver ``reasoning_content`` entre herramientas
    builtin: bool = False

    def price(self, model: str) -> Price | None:
        return parse_price(self.pricing.get(model))

    @property
    def cache_in_input(self) -> bool:
        return self.type != "anthropic"

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {
            "name": self.name, "type": self.type, "base_url": self.base_url,
            "region": self.region, "enabled": self.enabled, "needs_key": self.needs_key,
            "default_model": self.default_model, "suggested_models": list(self.suggested_models),
            "pricing": copy.deepcopy(self.pricing), "budget_daily_usd": self.budget_daily_usd,
        }
        for k, default in (("headers", {}), ("extra_body", {}), ("max_tokens_field", "max_tokens"),
                           ("supports_temperature", True), ("stream_usage", True),
                           ("timeout", None), ("test_model", ""), ("models_api", "openai"),
                           ("replay_reasoning", False)):
            v = getattr(self, k)
            # Si el proveedor incluido fija otro valor, hay que guardar también el «normal»
            # para que la elección del usuario sobreviva a la mezcla con los valores de fábrica.
            if v != default or k in DEFAULT_PROVIDERS.get(self.id, {}):
                d[k] = copy.deepcopy(v)
        return d


def validate(pid: str, raw: dict[str, Any], builtin: bool = False) -> ProviderConfig:
    """Valida un proveedor. Lanza ``ConfigError`` con un mensaje en español."""
    if not ID_RE.match(pid or ""):
        raise ConfigError(f"Id «{pid}» inválido: usa minúsculas, números, '-' o '_' (2–32).")
    if not isinstance(raw, dict):
        raise ConfigError(f"«{pid}»: debe ser un mapa.")
    ptype = raw.get("type", "openai_compat")
    if pid in CLI_IDS and ptype != "cli":
        raise ConfigError("Los proveedores oficiales CLI no pueden convertirse en proveedores API.")
    if ptype not in TYPES:
        raise ConfigError(f"«{pid}»: tipo «{ptype}» desconocido ({', '.join(TYPES)}).")
    region = str(raw.get("region", "US")).upper()
    if region not in REGIONS:
        raise ConfigError(f"«{pid}»: región «{region}» inválida ({', '.join(REGIONS)}).")
    needs_key = bool(raw.get("needs_key", True))
    base_url = str(raw.get("base_url", "")).strip()
    if ptype == "cli":
        if pid not in CLI_IDS or region != "US" or needs_key:
            raise ConfigError("Los CLI oficiales requieren su id original, región US y ninguna clave API.")
        if base_url or raw.get("pricing") or raw.get("headers") or raw.get("extra_body"):
            raise ConfigError("Los CLI usan la sesión oficial, sin URL, precios API ni cabeceras.")
        timeout_cli = raw.get("timeout", 300)
        if (not isinstance(timeout_cli, (int, float)) or isinstance(timeout_cli, bool) or
                not math.isfinite(timeout_cli) or not 1 <= timeout_cli <= 1800):
            raise ConfigError("El tiempo máximo CLI debe estar entre 1 y 1800 segundos.")
    if ptype not in ("mock", "cli"):
        u = urlparse(base_url)
        if u.scheme not in ("http", "https") or not u.netloc:
            raise ConfigError(f"«{pid}»: la URL base debe empezar por https://")
        host = (u.hostname or "").lower()
        if u.scheme == "http" and host not in LOCAL_HOSTS:
            raise ConfigError(f"«{pid}»: solo se permite http:// para servidores locales; "
                              "usa https:// para no enviar datos sin cifrar.")
        if u.username or u.password:
            raise ConfigError(f"«{pid}»: no pongas credenciales en la URL; usa el llavero.")
    pricing = raw.get("pricing") or {}
    if not isinstance(pricing, dict):
        raise ConfigError(f"«{pid}»: «pricing» debe ser un mapa modelo → precios.")
    for model, p in pricing.items():
        if parse_price(p) is None:
            raise ConfigError(f"«{pid}»: precio de «{model}» inválido (input/output ≥ 0).")
    budget = raw.get("budget_daily_usd")
    if budget is not None:
        try:
            budget = float(budget)
        except (TypeError, ValueError):
            raise ConfigError(f"«{pid}»: presupuesto diario inválido.") from None
        if budget < 0:
            raise ConfigError(f"«{pid}»: el presupuesto no puede ser negativo.")
    headers = raw.get("headers") or {}
    if not isinstance(headers, dict) or not all(isinstance(v, str) for v in headers.values()):
        raise ConfigError(f"«{pid}»: «headers» debe ser un mapa de textos.")
    for h in headers:
        if h.lower() in ("authorization", "x-api-key", "api-key"):
            raise ConfigError(f"«{pid}»: la cabecera «{h}» no puede ir en el archivo; la clave "
                              "va en el llavero.")
    extra_body = raw.get("extra_body") or {}
    if not isinstance(extra_body, dict):
        raise ConfigError(f"«{pid}»: «extra_body» debe ser un mapa.")
    models_api = str(raw.get("models_api", "openai"))
    if models_api not in MODELS_APIS:
        raise ConfigError(f"«{pid}»: «models_api» debe ser {' o '.join(MODELS_APIS)}.")
    timeout = raw.get("timeout")
    suggested = raw.get("suggested_models") or []
    if not isinstance(suggested, list):
        raise ConfigError(f"«{pid}»: «suggested_models» debe ser una lista.")
    if ptype == "cli":
        # Los modelos del plan se descubren en cada carga; los añadidos a mano se conservan.
        suggested = list(dict.fromkeys([*known_models(pid), *map(str, suggested)]))
    return ProviderConfig(
        id=pid, name=str(raw.get("name") or pid), type=ptype, base_url=base_url, region=region,
        enabled=bool(raw.get("enabled", True)), needs_key=needs_key,
        default_model=str(raw.get("default_model") or ""),
        suggested_models=[str(m) for m in suggested],
        pricing={str(k): dict(v) for k, v in pricing.items()},
        budget_daily_usd=budget, headers=dict(headers), extra_body=dict(extra_body),
        max_tokens_field=str(raw.get("max_tokens_field", "max_tokens")),
        supports_temperature=bool(raw.get("supports_temperature", True)),
        stream_usage=bool(raw.get("stream_usage", True)),
        timeout=float(timeout) if isinstance(timeout, (int, float)) else None,
        test_model=str(raw.get("test_model") or ""), models_api=models_api,
        replay_reasoning=bool(raw.get("replay_reasoning", False)), builtin=builtin)


class ProviderRegistry:
    def __init__(self, secrets: SecretStore, path: Path | None = None,
                 transport_factory: Callable[[str], Any] | None = None):
        self.secrets = secrets
        self.path = path or paths.providers_path()
        self.transport_factory = transport_factory   # para tests (httpx.MockTransport)
        self._lock = threading.RLock()
        self.configs: dict[str, ProviderConfig] = {}
        self.errors: list[str] = []
        self._instances: dict[str, Provider] = {}
        self.load()

    # ------------------------------------------------------------- persistencia
    def load(self) -> None:
        raw: dict[str, Any] = {}
        exists = self.path.exists()
        if exists:
            try:
                data = yaml.safe_load(self.path.read_text(encoding="utf-8")) or {}
                raw = data.get("providers", {}) if isinstance(data, dict) else {}
                if not isinstance(raw, dict):
                    raw = {}
            except (OSError, yaml.YAMLError) as e:
                log.error("No se pudo leer %s: %s", self.path, e)
                raw = {}
        configs: dict[str, ProviderConfig] = {}
        errors: list[str] = []
        for pid, default in DEFAULT_PROVIDERS.items():
            merged = copy.deepcopy(default)
            if isinstance(raw.get(pid), dict):
                merged.update(raw[pid])
            try:
                configs[pid] = validate(pid, merged, builtin=True)
            except ConfigError as e:
                errors.append(str(e))
                configs[pid] = validate(pid, copy.deepcopy(default), builtin=True)
        for pid, val in raw.items():
            if pid in configs:
                continue
            try:
                configs[pid] = validate(str(pid), val)
            except ConfigError as e:
                errors.append(str(e))
        with self._lock:
            self.configs = configs
            self.errors = errors
            self._instances.clear()
        for e in errors:
            log.warning("providers.yaml: %s", e)
        if not exists:
            self.save()

    def save(self) -> None:
        with self._lock:
            data = {"providers": {pid: c.to_dict() for pid, c in self.configs.items()}}
            self._instances.clear()
        text = HEADER + yaml.safe_dump(data, allow_unicode=True, sort_keys=False)
        atomic_write_text(self.path, text)

    # ------------------------------------------------------------------ edición
    def get(self, pid: str) -> ProviderConfig | None:
        return self.configs.get(pid)

    def all(self) -> list[ProviderConfig]:
        return list(self.configs.values())

    def update(self, pid: str, raw: dict[str, Any]) -> ProviderConfig:
        """Sustituye la configuración de ``pid`` tras validarla y la guarda."""
        cfg = validate(pid, raw, builtin=pid in BUILTIN_IDS)
        with self._lock:
            self.configs[pid] = cfg
        self.save()
        return cfg

    def add_custom(self, pid: str, name: str, base_url: str, region: str,
                   needs_key: bool = True) -> ProviderConfig:
        if pid in self.configs:
            raise ConfigError(f"Ya existe un proveedor con id «{pid}».")
        return self.update(pid, {"name": name, "type": "openai_compat", "base_url": base_url,
                                 "region": region, "needs_key": needs_key})

    def remove(self, pid: str) -> None:
        if pid in BUILTIN_IDS:
            raise ConfigError("Los proveedores incluidos no se borran; puedes desactivarlos.")
        with self._lock:
            self.configs.pop(pid, None)
        self.save()

    # ------------------------------------------------------------------ claves
    def has_key(self, pid: str) -> bool:
        cfg = self.configs.get(pid)
        if cfg is None:
            return False
        return (not cfg.needs_key) or bool(self.secrets.get(pid))

    # ---------------------------------------------------------------- clientes
    def create(self, pid: str) -> Provider:
        with self._lock:
            if pid in self._instances:
                return self._instances[pid]
            cfg = self.configs.get(pid)
            if cfg is None:
                raise ConfigError(f"Proveedor «{pid}» desconocido.")
            if "{" in cfg.base_url:
                raise ConfigError(f"Completa la URL de «{cfg.name}» (contiene un marcador).")
            transport = self.transport_factory(pid) if self.transport_factory else None

            def key_getter(p: str = pid) -> str | None:
                return self.secrets.get(p)

            prov: Provider
            if cfg.type == "cli":
                prov = CliProvider(pid, timeout=cfg.timeout)
            elif cfg.type == "anthropic":
                prov = AnthropicProvider(pid, cfg.base_url, cfg.region, key_getter,
                                         headers=cfg.headers, timeout=cfg.timeout,
                                         transport=transport)
            elif cfg.type == "mock":
                prov = MockProvider(pid, cfg.region)
            else:
                prov = OpenAICompatProvider(
                    pid, cfg.base_url, cfg.region, key_getter, needs_key=cfg.needs_key,
                    headers=cfg.headers, extra_body=cfg.extra_body,
                    max_tokens_field=cfg.max_tokens_field, stream_usage=cfg.stream_usage,
                    supports_temperature=cfg.supports_temperature, timeout=cfg.timeout,
                    test_model=cfg.test_model or cfg.default_model, models_api=cfg.models_api,
                    replay_reasoning=cfg.replay_reasoning, transport=transport)
            self._instances[pid] = prov
            return prov
