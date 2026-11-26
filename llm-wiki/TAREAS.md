# Tareas

Siguientes ID libres: T-040, P-027, D-029.

## ChatGPT — ahora

### T-032 · Hecha — importación declarativa y smoke, commit `3843f7d` (2026-11-25)
**Resultado:** en la vista **Plugins**, pego `https://github.com/dueño/repo` (o elijo una carpeta),
veo qué trae, marco lo que quiero, instalo y puedo quitarlo.

- **Formato:** plugins y repos de skills de Claude Code: `SKILL.md` en cualquier carpeta,
  `agents/*.md`, `.mcp.json` o `mcpServers` en `.claude-plugin/plugin.json`; si hay
  `.claude-plugin/marketplace.json`, listar sus plugins. Confirma el formato en la documentación
  oficial.
- **Archivos:** núcleo sin Qt en `vectoria/plugins/`; `ui/views/plugins.py` sustituye el
  placeholder de `ui/main_window.py` (`PLACEHOLDERS`). Reutiliza `agents/skills.py`,
  `agents/definition.py`, `McpManager.save_config`, `paths.plugins_dir()`.
- **Descarga:** solo `https://github.com/…` (con `/tree/rama/carpeta` opcional); `git clone
  --depth 1` sin submódulos ni hooks, `GIT_TERMINAL_PROMPT=0`, tiempo y tamaño acotados, en un
  hilo (`ui/worker.run_async`), a una carpeta temporal.
- **Instalar:** skills → copiar solo texto (`.md .txt .json .yaml .yml`), sin enlaces ni
  ejecutables, con límites; agentes → convertir a `AGENT.md` con herramientas de solo lectura y
  memoria, sin permisos, con el proveedor/modelo del agente de chat; MCP → añadir a `mcp.json`
  **sin activar**. Ignorar y listar hooks, comandos y scripts. Nunca sobrescribir: avisar.
- **Quitar:** registro por plugin (origen, commit, qué instaló); mover a papelera.
- **Hecho cuando:** pruebas con una carpeta de ejemplo (instala, rechaza URL no GitHub / `file://`
  / ssh, no copia enlaces ni scripts, no ejecuta nada, conflicto no sobrescribe, quitar deja todo
  como antes) y smoke de la vista. Sin red en las pruebas; la clonación real queda «sin verificar».

### T-033 · Hecha — permisos/privacidad/cancelación/UI y regresiones, commit `ecd6d3e` (2026-11-25)
`vectoria/mcp/`, `tools/memory_tools.py`, `chat.target_for`, `ui/views/mcp.py`. Intenta: ejecutar
sin activar, saltarte el permiso o el bloqueo en privado, filtrar entorno o secretos, dejar
procesos vivos, bloquear la UI. Cada fallo: prueba + arreglo.

## Extensión Claude Code + Codex · ver [PLAN-CLI.md](PLAN-CLI.md)

Código y pruebas: `ca3ea59` (Codex, 2026-11-26). Suite final: 227 pruebas OK, 1 omitida por imagen Podman ausente.
| ID | Fase | Estado |
|---|---|---|
| T-035 | C1 `@claude` en solo lectura | Implementada por Codex; prueba real pendiente |
| T-036 | C2 panel Consola | Implementada; filtro/límite/navegación offscreen comprobados |
| T-037 | C3 `@chatgpt` (Codex) | Implementada; ejecutable y sesión ChatGPT detectados |
| T-038 | C4 cadena plan → ejecuta → valida | Flujo completo con cambios y merge simulado probado |
| T-040 | [PLAN-AGENTES](PLAN-AGENTES.md): agentes API/Terminal, menos tokens, kitty | ChatGPT; P1 |
| T-039 | Piloto CLI real y revisión de la integración | ChatGPT con Daniel; P1 · 1.ª ronda hecha |

T-039: seguir «Comprobaciones y pasos indispensables» de PLAN-CLI. Una pregunta por agente,
cadena en repo desechable, interrupción en KDE y permisos efectivos de los CLI reales.
Sin instalación ni inferencia automatizada por iniciativa propia; no declarar producción
validada solo por los fixtures. Verificar también el límite del plan y cualquier error de
protocolo JSON. No restaurar las credenciales ni habilitar herramientas nativas para resolverlo.
1.ª ronda (Claude): Codex fuera de PATH, sin continuidad entre agentes y sin elegir modelo →
corregido; falta repetir la prueba real.

## Claude — después
| ID | Tarea | Prio |
|---|---|---|
| T-034 | Revisar T-032; probar chat y un plan con Ollama real y ajustar lo que falle con modelos pequeños | P1 (requiere Ollama) |
| T-019 | Filtro de secretos en todo lo que sale hacia un proveedor externo | P1 · espera P-016 |
| T-020 | Memoria global separada por proyecto | P1 · espera P-017 |
| T-021 | Confianza en `.vectoria/` de carpetas ajenas (`PROJECT.md`, agentes) | P2 |

## Daniel
Instalar Ollama (README → «Empezar con modelos locales»), probar el chat y activar un MCP real.

## Aplazadas (no tocar si Daniel no lo pide)
T-002 equipos · T-003 escribir desde el chat · T-004 resumir contexto · T-008 revisión de
seguridad · T-011 imagen del sandbox (sin ella los agentes no ejecutan comandos) · T-012 más
pruebas de UI · T-022 Ctrl+C · T-023 salida de git · T-027 política de gasto · T-028/T-029 Kimi ·
T-031 herramientas OpenAI GPT-6.2 · voz, `web_fetch`, historial, exportar equipos.

## Hechas
T-001, T-005, T-009, T-017, T-018 (`ff218b0…2ced90b`) · T-024–T-027 parcial, T-030
(`89dafab…2369e54`) · lanzador, MCP, modelo local (`e0b90b9…2aa88ae`).
