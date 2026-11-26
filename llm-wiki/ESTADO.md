# ESTADO — empieza aquí

Lee esto, [REGLAS.md](REGLAS.md) y **solo tu tarea** en [TAREAS.md](TAREAS.md).

**Turno: ChatGPT** · rama `consolidacion-c02` · `main` sin fusionar

## Objetivo (Daniel, 2026-11-25)
Experimentar con modelos de código abierto por API local. Solo lo básico: **agentes, APIs, MCP,
plugins de GitHub, skills y carpetas locales como proyectos**. Nada de extras.

Referencias compartidas: [repositorios, arquitectura y precios API](REFERENCIAS.md) (consulta 2026-11-25).

| Pieza | Estado |
|---|---|
| Lanzador y «Hay cambios · Reiniciar» | ✅ probado desde el menú de KDE |
| Agentes, skills, carpetas como proyectos | ✅ |
| APIs locales + «usar modelo en todos los agentes» | ✅ sin probar con un modelo real (Ollama no instalado) |
| MCP (vista, activación, permisos) | ✅ probado con servidor falso, no con uno real |
| Plugins desde GitHub o carpeta | ✅ T-032 implementada; descarga real sin verificar |
| Claude Code + Codex por terminal | Implementados C1–C4; piloto real T-039 pendiente |

## Último relevo · Claude · 2026-11-26
- Piloto con Daniel: Claude respondió; Codex falló (no estaba en PATH) y no había continuidad.
- Codex se localiza en `/usr/lib/chatgpt/resources/codex` (app ChatGPT); sesión verificada sin PATH.
- Chat compartido: cada agente recibe lo dicho por los demás como `wrap_untrusted` antes de su mensaje.
- Modelos de Claude Code (`fable/opus/sonnet/haiku`) y de Codex (de `models_cache.json`, no `auth.json`)
  en el selector; `/modelo @agente x` y `/esfuerzo @agente nivel` (→ `--model`, `--effort`).
- Suite: 230 OK, 1 omitida. Inferencia real tras el cambio: **sin probar**.
- 2.ª ronda real: continuidad OK; Codex gasta ~16 k tokens por «hola». Plan: [PLAN-AGENTES](PLAN-AGENTES.md).
- Prompt para ChatGPT (GPT-6.2 Sol, esfuerzo alto): «Lee ESTADO, REGLAS y PLAN-AGENTES; haz
  T-040 en el orden indicado, fase por fase con pruebas y commit».

## Decisiones nuevas de Daniel
- **D-028** Integrar Claude Code y Codex con los planes, sin API: [PLAN-CLI.md](PLAN-CLI.md).
- **D-025** MCP se ejecuta en el equipo; activación manual y permiso por herramienta.
- **D-026** Claude y ChatGPT programan, cada uno en su turno (sustituye a D-009).
- **D-027** Alcance: la tabla de arriba. Lo demás queda aplazado.

## Preguntas abiertas (solo Daniel)
- **P-016** ¿Filtrar secretos también en archivos y resultados que leen los agentes? (T-019)
- **P-017** ¿Separar por proyecto la memoria de los agentes globales? (T-020)
- **P-018** ¿Fusionar `consolidacion-c02` en `main`?
- **P-019** ¿Permitir una sesión interactiva del CLI en kitty con sus herramientas nativas? (K2)
- **P-020** ¿Guardar sesiones de Codex en `~/.codex` para reanudarlas (`exec resume`)? (O4)
