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
| «usar modelo en todos los agentes» | ✅; sin modelos locales desde D-029 (sin GPU) |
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

## Cambio directo con Daniel · Claude · 2026-11-29 (no toca el turno de ChatGPT)
Daniel pidió en vivo terminales kitty nativas por modelo CLI desde Consola (**T-041**) y luego,
en la misma sesión, más cambios de UI (**T-042**): quitó Ollama (D-029, sin GPU); añadió
`gemini-cli` (Antigravity) como proveedor Terminal seleccionable en Agentes con modelo y
esfuerzo, pero el chat lo rechaza hasta verificar G1; agentes activos por proyecto (casilla en
Agentes, `.vectoria/agents_scope.json`); la barra de mensajes pasó a la columna central (ya no
invade las barras laterales); y el separador del placeholder pasó de «·» a «*». **Esto cubre
buena parte de A1/A4 de T-040** (tipo API/Terminal, proveedor filtrado por tipo, modelo y
esfuerzo en el formulario): ChatGPT no necesita rehacerlo, solo lo que falta de A1–A4 (ver T-040).

Commit local `f27fb21` en `consolidacion-c02` (pedido por Daniel), junto con los cambios ajenos
de otra sesión que ya estaban en el árbol (cristal/paneles responsivos en `main_window.py`,
`theme.py`, `office.py`) y que no se tocaron más allá de lo que T-041/T-042 necesitaban.
240 pruebas OK, 1 omitida; app offscreen sin errores. Sin probar con Daniel en KDE real: abrir
una ventana de kitty real con un CLI real, filtrar proveedor por tipo y las casillas por
proyecto quedan pendientes de ese piloto.

## Decisiones nuevas de Daniel
- **D-029** Sin modelos locales: sin tarjeta gráfica, serán lentos. Se quita Ollama; todo
  agente usa una API en la nube o una sesión CLI oficial (Claude Code, Codex, Gemini/Antigravity).
- **D-028** Integrar Claude Code y Codex con los planes, sin API: [PLAN-CLI.md](PLAN-CLI.md).
- **D-025** MCP se ejecuta en el equipo; activación manual y permiso por herramienta.
- **D-026** Claude y ChatGPT programan, cada uno en su turno (sustituye a D-009).
- **D-027** Alcance: la tabla de arriba. Lo demás queda aplazado.

## Preguntas abiertas (solo Daniel)
- **P-016** ¿Filtrar secretos también en archivos y resultados que leen los agentes? (T-019)
- **P-017** ¿Separar por proyecto la memoria de los agentes globales? (T-020)
- **P-018** ¿Fusionar `consolidacion-c02` en `main`?
- **P-019** Resuelta 2026-11-29: Daniel pidió en directo terminales kitty nativas desde
  Consola (ver T-041 y K0 en [PLAN-AGENTES](PLAN-AGENTES.md)). El puente de chat/oficina
  virtual sigue abierto en K2.
- **P-020** ¿Guardar sesiones de Codex en `~/.codex` para reanudarlas (`exec resume`)? (O4)

## Último relevo · ChatGPT · 2026-11-29 · T-045 🧩
- Corregidos catálogo Codex/ChatGPT y rechazo por diccionarios grandes de Plugins-for-IA.
- Vincular `.git` o `dueño/repo`, actualizar uno/todos; preserva selección y ediciones locales.
- Ocho skills instaladas y compartidas; referencias y diccionarios de texto bajo demanda.
- 262 pruebas ejecutadas, OK, una omitida; descarga/instalación/actualización real aisladas OK.
- Lanzador ya apunta al checkout. Pendiente `Ctrl+Shift+R` en la sesión KDE abierta y uso real.
- Se conservaron los cambios previos T-043/T-044; el catálogo para el puente está en ese árbol.
- Turno siguiente: Claude. Prompt: «Lee T-045; con Daniel valida reinicio, Plugins y lectura de una skill».
