# Tareas

Siguientes ID libres: T-043, P-027, D-030.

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
| T-040 | [PLAN-AGENTES](PLAN-AGENTES.md): agentes API/Terminal, menos tokens, kitty | ChatGPT; P1 · A1/A4 parcial en T-042 |
| T-039 | Piloto CLI real y revisión de la integración | ChatGPT con Daniel; P1 · 1.ª ronda hecha |

T-039: seguir «Comprobaciones y pasos indispensables» de PLAN-CLI. Una pregunta por agente,
cadena en repo desechable, interrupción en KDE y permisos efectivos de los CLI reales.
Sin instalación ni inferencia automatizada por iniciativa propia; no declarar producción
validada solo por los fixtures. Verificar también el límite del plan y cualquier error de
protocolo JSON. No restaurar las credenciales ni habilitar herramientas nativas para resolverlo.
1.ª ronda (Claude): Codex fuera de PATH, sin continuidad entre agentes y sin elegir modelo →
corregido; falta repetir la prueba real.

## Claude — directo con Daniel (fuera de turno, no toca T-040/ChatGPT)

### T-041 · Hecha — terminales CLI nativas en kitty desde Consola, commit `f27fb21` (2026-11-29)
Daniel pidió, en directo, abrir varias terminales kitty independientes desde la vista
**Consola**, una por modelo CLI (Claude Code, Codex, Gemini/Antigravity), con sus
herramientas nativas y accesibles de forma sencilla. Esto decide **P-019** a favor,
para esta vía: sesión interactiva nativa en kitty, **al margen de `AgentRuntime` y de
`CliProvider`** (D-028 sigue intacto para la integración de chat). La comunicación
dinámica entre terminales (oficina virtual) queda fuera de esta entrega, pendiente de
que Daniel la concrete.

- **Archivos:** `ui/terminal_launcher.py` (nuevo; `KittyTerminalManager`, `TerminalHandle`,
  `PROFILES`), `ui/views/console.py` (`TerminalRow` + fila por perfil en Consola),
  `ui/main_window.py` (pasa `_project_path` a `ConsoleView`), `providers/cli.py`
  (`EXTRA_PATHS["agy"]` para Antigravity).
- **Diseño:** cada fila resuelve el ejecutable con `resolve_command` (el mismo de
  `CliProvider`) y comprueba `kitty` en PATH; «Abrir terminal» lanza
  `kitty --title "VectorIA · <modelo> #N" -- <ejecutable>` en el proyecto activo (o en
  `$HOME` si no hay uno), con `start_new_session=True` y sin pasar por el entorno ni los
  argumentos restringidos del CLI headless. Cada ventana es independiente: no se cierra
  sola al salir de VectorIA ni al cambiar de proyecto; la fila solo lista y permite
  «Cerrar» (mata el grupo del proceso) las que siguen vivas.
- **Hecho cuando:** `tests/test_terminal_launcher.py` (perfiles, título numerado, cwd con
  fallback a `$HOME`, rechazo sin `kitty`/sin ejecutable, poda de ventanas cerradas,
  `close_all`) y `tests/test_ui_smoke.py` siguen en verde con la fila nueva en Consola.
  238 pruebas OK, 1 omitida (igual que antes). Sin kitty real ni cuenta de ningún CLI
  disponibles aquí: abrir una ventana real queda sin probar con Daniel.
- **Commit:** `f27fb21` en `consolidacion-c02` (pedido por Daniel), junto con los cambios ajenos
  de cristal/paneles en `main_window.py`/`theme.py`/`office.py` de otra sesión, no tocados aquí.

### T-042 · Hecha — sin Ollama, gemini-cli, agentes por proyecto, barra central, commit `f27fb21` (2026-11-29)
Daniel pidió en directo, en la misma sesión que T-041:

- **Sin modelos locales (D-029).** Se quita `ollama` de `providers/registry.py` (sin GPU, serán
  lentos). `templates/agents/redactor.md` pasa de `ollama` a `openai`. README sin la sección
  «Empezar con modelos locales» ni las menciones a Ollama.
- **`gemini-cli` (Antigravity) seleccionable (A1/A4 parcial de T-040).** Nuevo proveedor Terminal
  en `providers/registry.py` (`CLI_IDS`) y `providers/cli.py` (`PROFILE_BY_PID`, perfil `agy`,
  `GEMINI_MODELS`). El formulario de **Agentes** (`ui/views/agents.py`) gana «Tipo» (API/Terminal,
  filtra «Proveedor» por `cfg.type`) y «Esfuerzo» (`EFFORTS`, se guarda como `effort` en el
  frontmatter, igual que ya hacía `/esfuerzo`). `CliProvider.chat()` rechaza el perfil `agy` con
  un error claro («falta verificar G1»): seleccionable y configurable, pero no ejecuta nada hasta
  que G1 se confirme; Consola → terminal kitty sigue siendo la vía real (T-041/K0).
  **Pendiente de A1/A4:** presets de herramientas (A2), «usar por defecto» (A3) y «Duplicar».
- **Agentes activos por proyecto.** Nuevo `vectoria/agents/scope.py` (`disabled`/`set_enabled`,
  guarda en `<proyecto>/.vectoria/agents_scope.json`, por defecto todos activos). En **Agentes**,
  la casilla de cada fila activa/desactiva el agente en el proyecto abierto; `main_window.
  reload_agents()` filtra con eso antes de pasar la lista al chat, la oficina y el equipo, para
  no tener a todos los agentes de varios proyectos respondiendo (y gastando) a la vez.
- **Barra de mensajes en la columna central.** Antes ocupaba todo el ancho de la ventana bajo la
  barra lateral y el panel del equipo; ahora cuelga de `cl` (columna central), así que no les
  quita espacio y se achica/agranda con ellos al plegarse o compactarse (`_fit_panels`).
- **Separador del placeholder.** «@agente · /comando» → «@agente * /comando»: Daniel no
  encontraba fácil escribir «·» en su teclado. Es solo texto de la pista, no un botón ni un
  plugin; no había ningún control oculto ahí.

**Archivos:** `providers/registry.py`, `providers/cli.py`, `agents/scope.py` (nuevo),
`ui/views/agents.py`, `ui/main_window.py`, `ui/widgets/input_bar.py`, `templates/agents/
redactor.md`, `README.md`, `tests/test_cli.py`, `tests/test_providers.py`, `tests/test_ui_smoke.py`.
**Hecho cuando:** 240 pruebas OK, 1 omitida (antes 238); `python3 main.py --quit-after 3000`
offscreen sin errores. **Commit:** `f27fb21` en `consolidacion-c02`, sin tocar los cambios
ajenos de cristal/paneles ni el turno de ChatGPT. Probar con Daniel en KDE real (filtrar
proveedor al cambiar Tipo, casillas por proyecto, barra centrada) queda sin verificar aquí.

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

### T-045 · Hecha — vincular y actualizar plugins desde GitHub (2026-11-29)

**Petición de Daniel:** pegar una URL `.git`, vincular plugins y skills de forma práctica,
actualizarlos con un clic desde GitHub o carpeta local y compartirlos entre agentes.
Repo de reproducción: `https://github.com/Bot-tesla369/Plugins-for-IA.git`.

**Diagnóstico reproducido:** el repo contiene unos 57 MiB de diccionarios; el lector anterior
rechazaba todo al superar 20 MiB. Tampoco interpretaba `.agents/plugins/marketplace.json`
ni entradas `source: {source: local, path: ...}`. `.git` ya se aceptaba: no era la causa.
Faltaban actualización y acceso compartido; instalar una skill no la asignaba a los agentes.

**Implementado:** lector de marketplace Codex/ChatGPT y Claude; URL HTTPS `.git`
o `dueño/repo`; conservación de rama/subcarpeta; botones «Actualizar selección» y «Actualizar todos» en un hilo;
validación de archivos propios y reversión de escrituras ante error; skills compartidas sin
reescribir `AGENT.md`; referencias bajo demanda y búsqueda acotada en recursos de texto;
catálogo con rutas para agentes Terminal del chat 1:1. No cambia su configuración nativa.

**Verificación:** 262 pruebas ejecutadas, OK, una omitida. Las 18 pruebas de plugins cubren
catálogo Codex, `.git` y abreviatura, actualización local y por botón, actualización conjunta,
conflictos, reversión de archivos y registro ante fallo, selección conservada, skills
compartidas, recursos y rechazo de escapes/enlaces. Descarga con `Source.github` desde la URL
real, ocho skills instaladas, actualización desde GitHub y retirada aisladas: OK. Referencia
léxica y búsqueda de «revisar» en diccionario: OK. Interfaz inspeccionada a 900×520 en offscreen;
las pruebas de mosaico de la suite pasaron. No se hicieron llamadas a proveedores de IA.

**Instalación utilizable:** ocho skills compartidas en `~/.config/vectoria/skills`, con origen
GitHub y commit en el registro `d99b1e08716c4619a259214e6cb6e187`. Se conserva `python-estilo`.
El lanzador instalado apunta a este checkout; no necesita reinstalarse. Hay una sesión abierta
con el código anterior: cargar la UI nueva mediante **Hay cambios · Reiniciar** (`Ctrl+Shift+R`)
queda pendiente. AT-SPI no expone esa ventana en esta sesión; no se forzó su cierre.
Interacción real de los agentes leyendo estas skills y actualización por clic en KDE: pendientes;
el flujo por botón sí está probado con Qt offscreen y la descarga real por el core.

**Límites:** se conserva el subconjunto declarativo. Scripts, PDF y comprimidos se omiten;
las skills deben declarar esos recursos como no consultados. MCP permanece inactivo.
Fuentes: [empaquetado oficial](https://developers.openai.com/plugins/build/plugins), consultado
2026-11-29, y árbol descargado del repo en commit `a3a774d3dfc6440265bc9461aa0cc5839d98279c`.
