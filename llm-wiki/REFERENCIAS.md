# 📚 Referencias para experimentar con VectorIA

Fecha de consulta: **2026-11-25**. Apuntes compartidos para Claude y ChatGPT.
La consulta de documentación no demuestra funcionamiento en Fedora KDE ni integración con
VectorIA. Estas referencias no aprueban decisiones, instalaciones ni consumo de APIs.

## Repositorios y aportes útiles

| Fuente primaria | Información útil para VectorIA | Alcance de la referencia |
|---|---|---|
| [Cherry Studio — CherryHQ/cherry-studio](https://github.com/CherryHQ/cherry-studio) | Experiencia de configuración de proveedores, agentes, archivos y herramientas. | Referencia de producto; integración y compatibilidad en este equipo sin verificar. |
| [ChatDev 2.0 — OpenBMB/ChatDev](https://github.com/OpenBMB/ChatDev) | Definición de agentes y flujos de colaboración mediante configuración y consola visual. | Inspiración para especificar flujos; incorporar su framework no es una decisión aprobada. |
| [AgentOffice — harishkotra/agent-office](https://github.com/harishkotra/agent-office) | Estados y colaboración visibles en una oficina; el README declara Ollama y APIs compatibles con OpenAI. | Referencia visual, sin evaluación propia de su seguridad o rendimiento. |
| [Munder Difflin — CGuitar/munder-difflin](https://github.com/CGuitar/munder-difflin) | Coordinación visual, mensajería y memoria alrededor de agentes. | Su documentación describe procesos CLI subyacentes; una interfaz visual no elimina ese requisito. |
| [LiteLLM — BerriAI/litellm](https://github.com/BerriAI/litellm) | Normalización de proveedores y seguimiento del coste. | Referencia para contrastar contratos; VectorIA ya tiene adaptadores y no necesita añadir esta dependencia para el primer piloto. |
| [Servidores MCP de referencia — modelcontextprotocol/servers](https://github.com/modelcontextprotocol/servers) | Protocolo y servidor filesystem con controles de acceso configurables. | El README advierte que son implementaciones educativas de referencia, no soluciones listas para producción. MCP no sustituye permisos ni aislamiento. |
| [AutoGen — microsoft/autogen](https://github.com/microsoft/autogen) | Patrones históricos de colaboración entre agentes. | El repositorio advierte de su transición a archivo y remite proyectos nuevos a Microsoft Agent Framework; no se propone como dependencia nueva. |

Antes de reutilizar código o recursos, comprobar su licencia y atribuciones. No se han clonado,
instalado ni ejecutado estos proyectos para esta consulta.

## Cómo interpretar las propuestas de Gemini

La captura y el texto de Gemini son propuestas externas, no evidencia de que falten esas
piezas en VectorIA ni autorización para cambiar su arquitectura.

| Propuesta | Evidencia local consultada | Recomendación técnica, pendiente de decisión cuando implique cambios |
|---|---|---|
| Enrutador unificado | [`registry.py`](../vectoria/providers/registry.py), [`openai_compat.py`](../vectoria/providers/openai_compat.py), adaptador Anthropic. | Reutilizar la capa existente para la primera API real. |
| WebSockets/SSE entre motor e interfaz | [`events.py`](../vectoria/events.py) y [`QtBridge`](../vectoria/ui/bridge.py). | Mantener eventos y señales Qt en la app de escritorio. SSE del proveedor es un transporte diferente. |
| Archivos mediante MCP | [`manager.py`](../vectoria/mcp/manager.py) y [`catálogo de herramientas`](../vectoria/tools/registry.py). | Probar primero las herramientas existentes y los límites de acceso; MCP no garantiza seguridad por sí mismo. |
| Aprobación de operaciones | [`approvals.py`](../vectoria/orchestration/approvals.py) y orquestación. | Distinguir aprobación del plan, revisión e integración de la autorización individual de cada escritura. |

## Modelos y precios API consultados

USD por **1.000.000 de tokens**, entrada sin caché y salida. Fecha: **2026-11-25**.
Son tarifas por consumo, no recargas mínimas ni precios de suscripciones de chat.

| Modelo | Entrada | Salida | Fuente oficial |
|---|---:|---:|---|
| DeepSeek V4.1 Flash, `deepseek-flash` | $0.15 fuera de pico / $0.30 en pico | $0.60 / $1.20 | [Modelos y precios](https://api-docs.deepseek.com/quick_start/pricing/) |
| GLM-5.3-Flash | $0.15 | $0.50 | [Precios Z.AI](https://docs.z.ai/guides/overview/pricing) |
| MiniMax M3.1 Flash | $0.15 | $0.60 | [Anuncio oficial y tarifas](https://www.minimax.io/blog/minimax-m31f) |
| Kimi K3.1 Pro | $2.00 | $10.00 | [Precios Kimi](https://platform.kimi.ai/docs/pricing/chat) |
| Qwen4-Max, internacional Singapur | $1.50 | $4.50 | [Ficha y tarifas Alibaba Cloud](https://www.alibabacloud.com/help/en/model-studio/qwen4-max) |
| GLM-5.3 | $1.40 | $4.40 | [Precios Z.AI](https://docs.z.ai/guides/overview/pricing) |

Comprobar nuevamente antes de pagar: horarios, región, caché, impuestos y servicios adicionales
pueden cambiar el importe. Kimi contempla escritura de caché con facturación propia; su tabla
se consultó en el navegador porque la extracción de texto no mostraba los valores.

[Artificial Analysis, evaluación original](https://artificialanalysis.ai/leaderboards/models),
consultada el 2026-11-25: Intelligence Index de Kimi K3.1 Pro 47; Qwen4-Max 43; DeepSeek
V4.1 Flash 1017 Max y GLM-5.3 Max 32; MiniMax M3.1 Flash 29; GLM-5.3-Flash Max 28.
Es una selección, no un ranking exhaustivo de modelos chinos. El índice general no equivale
a porcentaje de éxito programando ni valida el comportamiento dentro de VectorIA.

## Pendiente concreto antes del piloto con DeepSeek

La [documentación oficial de thinking y herramientas](https://api-docs.deepseek.com/guides/thinking_mode/)
(consulta 2026-11-25) exige reenviar `reasoning_content` al continuar peticiones con herramientas
en modo thinking. En los valores predeterminados de
[`registry.py`](../vectoria/providers/registry.py), DeepSeek no activa `replay_reasoning`;
Kimi sí. El adaptador ya incorpora ese mecanismo. Es una incompatibilidad identificada por
comparación documental y de código; fallo con API real **sin reproducir**. Corregir y probar
esta continuidad antes de dar por validada la orquestación con DeepSeek.

## Piloto propuesto

Un proveedor, un modelo y una carpeta desechable sin información sensible: conexión y chat,
lectura mediante herramienta y después modificación pequeña con revisión humana. Registrar
modelo, llamadas, tokens, coste observado, errores y resultado. Usar API remota significa
inferencia en la nube aunque la interfaz sea local. Se mantiene el bloqueo de proyectos
privados a proveedores `CN` de [REGLAS.md](REGLAS.md).

Ejemplo calculado, no facturado: 100.000 tokens de entrada y 20.000 de salida cuestan $0.025
con GLM-5.3-Flash, $0.027–$0.054 con DeepSeek Flash y $0.027 con MiniMax M3.1 Flash,
según las tarifas anteriores, sin extras. Reintentos y contexto repetido incrementan consumo.
No se ejecutaron llamadas pagadas ni se aprobaron cambios de proveedor o arquitectura.

## CLI oficiales · consulta 2026-11-26

- [Claude Code programático](https://code.claude.com/docs/en/headless): JSONL, streaming,
  permisos y errores de autenticación. Contraste local: `claude --help` y `claude auth status --help`.
- [Codex no interactivo](https://learn.chatgpt.com/docs/non-interactive-mode): `exec`, JSONL y
  sandbox. Contraste local: `codex --help`, `codex exec --help`, `codex login status --help`.
- [Esquema oficial de configuración Codex](https://learn.chatgpt.com/docs/config-schema.json):
  `forced_login_method`, `features.shell_tool`, `agents.enabled` y desactivación de plugins.

Versiones y resultado de la implementación en PLAN-CLI. La ayuda y el estado de sesión no
prueban que una llamada real acepte el protocolo de herramientas, ni garantizan cuota o
facturación futura. El piloto real está pendiente; la suite no consume cuentas reales.
