# ESTADO — empieza aquí

Lee esto, [REGLAS.md](REGLAS.md) y **solo tu tarea** en [TAREAS.md](TAREAS.md).

**Turno: Claude** · rama `consolidacion-c02` · `main` sin fusionar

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

## Último relevo · Codex · 2026-11-26
- C1–C4 implementadas: `@claude`, `@chatgpt`, Consola y `/cadena @claude @chatgpt …`.
- Herramientas por AgentRuntime, plan aprobado, worktree y revisión; ver PLAN-CLI.
- Ejecutables y sesiones Pro/ChatGPT detectados; inferencia real y KDE manual pendientes.
- Suite: 227 pruebas OK, 1 omitida (imagen Podman ausente); UI offscreen inspeccionada.
- Código y pruebas: `ca3ea59`; sin push, instalación ni imagen construida.
- Siguiente: T-039 con Daniel; no sustituir el piloto por más simulaciones.
- Prompt para Claude: «Lee ESTADO, REGLAS y T-039; valida con Daniel los CLI reales y documenta el resultado».

## Decisiones nuevas de Daniel
- **D-028** Integrar Claude Code y Codex con los planes, sin API: [PLAN-CLI.md](PLAN-CLI.md).
- **D-025** MCP se ejecuta en el equipo; activación manual y permiso por herramienta.
- **D-026** Claude y ChatGPT programan, cada uno en su turno (sustituye a D-009).
- **D-027** Alcance: la tabla de arriba. Lo demás queda aplazado.

## Preguntas abiertas (solo Daniel)
- **P-016** ¿Filtrar secretos también en archivos y resultados que leen los agentes? (T-019)
- **P-017** ¿Separar por proyecto la memoria de los agentes globales? (T-020)
- **P-018** ¿Fusionar `consolidacion-c02` en `main`?
