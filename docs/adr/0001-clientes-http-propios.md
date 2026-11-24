# ADR 0001 — Clientes HTTP propios con httpx en lugar de SDKs oficiales

- **Estado:** aceptada (2026-11-23)
- **Contexto:** queremos hablar con Anthropic, OpenAI, Gemini, DeepSeek, Kimi, GLM, Qwen,
  OpenRouter y Ollama. Los SDKs oficiales (`openai`, `anthropic`) no están en el sistema y la
  regla del proyecto prohíbe dependencias de pip en las fases 0–5.

## Decisión

Implementar dos adaptadores sobre `httpx` (ya instalado):

1. `openai_compat.py` para todos los endpoints compatibles con OpenAI (`/chat/completions`,
   `/models`), parametrizado por `base_url`, cabeceras y región.
2. `anthropic.py` para la Messages API (cabeceras `x-api-key` y `anthropic-version`, system
   aparte, bloques `tool_use`/`tool_result`).

Ambos traducen a un formato interno neutro (`ChatRequest`/`ChatResponse`) y hacen streaming SSE
con `httpx.stream`, cancelable mediante `threading.Event`.

## Consecuencias

- ✅ Sin dependencias nuevas; control total sobre reintentos, timeouts, redacción y auditoría.
- ✅ Un solo adaptador cubre ocho proveedores.
- ⚠️ Mantenemos nosotros el parseo SSE y los cambios de API: se cubren con fixtures grabadas y
  se verifican endpoints/cabeceras con la documentación oficial antes de fijarlos.
- ⚠️ Las rarezas por proveedor (p. ej. tool calls de Gemini en modo compatible) se aíslan con
  pequeñas opciones por proveedor en `providers.yaml`, no con ramas en el código.
