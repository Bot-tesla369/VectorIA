# Pendientes 📌

Siguientes IDs: T-055, P-027, D-031. Ejecutar solo lo solicitado; no todo este listado.

## T-054 · implementada · soporte multiplataforma (Debian, Arch, Windows 11 y macOS) 🌐
Objetivo: hacer disponible VectorIA en Debian/Ubuntu, Arch Linux, Windows 11 y macOS
conservando compatibilidad con Fedora/KDE y sin añadir dependencias externas nuevas.
Código: `platform_utils.py`, `paths.py`, `selfcheck.py`, `config.py`, `app.py`,
`security/{secrets,pathjail}.py`, `tools/{sandbox,git}.py`,
`providers/{cli,cli_models,terminal_bridge,terminal_replies}.py`, `mcp/{client,manager}.py`,
`plugins/importer.py`, `agents/{invocations,skills}.py`,
`ui/{theme,appearance,main_window,terminal_launcher}.py`, `ui/views/{providers,chat,console}.py`,
`requirements.txt`, `pyproject.toml`, `install.sh`, `install-macos.sh`, `install.ps1`,
`install.bat`, `packaging/arch/PKGBUILD`, `packaging/debian/build-deb.sh`,
`.github/workflows/ci.yml`, `README.md`, `tests/test_cross_platform.py`.
Implementado: rutas nativas por SO (`XDG`, macOS `Application Support`/`Logs`, Windows
`APPDATA`/`LOCALAPPDATA`); subprocesos y captura por hilos en Windows (`_capture_threaded`,
`_iter_pipe_chunks_threaded`, `taskkill`, `McpClient._send`); `os.devnull` y rutas POSIX en
registros; `Sandbox` condicional (`--userns=keep-id` y `:Z` solo con Linux/SELinux);
`TerminalLauncher` con fallbacks Linux (`konsole`, `alacritty`, etc.), `Terminal.app` en macOS
y Windows Terminal/PowerShell en Windows 11; fuentes/barra oscura nativa en Windows 11 y
compatibilidad Qt 6.4+ (`hasattr(ColorRole, "Accent")`); instaladores y paquetes `.deb`/`PKGBUILD`.
Validación: 325 pruebas de la suite general OK (1 omitida) en offscreen, incluidas 13
pruebas en `tests/test_cross_platform.py`, validación sintáctica Python 3.11 y `bash -n`.
Verificación física pendiente en equipos/CI de Debian, Arch, Windows 11 y macOS.

## T-053 · implementada · comunicación entre terminales CLI y revisión API 📨
Objetivo: permitir que sesiones CLI independientes en kitty se envíen tareas/consultas y reciban
respuestas usando VectorIA como servidor central (estilo WhatsApp), manteniendo cada terminal
aislada; revisar de paso el circuito API.
Código: `communication.py`, `chat.py`, `agents/runtime.py`, `agents/context.py`,
`providers/terminal_bridge.py`, `tools/registry.py`, `ui/main_window.py`, `ui/views/agents.py`,
`README.md`.
Implementado: `parse_terminal_directives` (`<vectoria_send>`/`<vectoria_delegate>`, fuera de fences),
despacho unificado `dispatch_peer_message` y relevo `run_terminal_agent` (envíos en paralelo si
los destinatarios son distintos, `Exchange` con `Lock`, redacción, ciclos, alcance de proyecto,
cancelación común y métricas CLI conservadas incluso sin texto visible); soporte mixto API ↔
Terminal en chat 1:1 (manteniendo `allow_terminal=False` en Orquestador); `cli_comm` en `AgentForm`;
enruta CLI con rol `orchestrator` al puente en chat 1:1. En API: remitente fuera de su roster y
`to` preservado en tokens/estados tras `pause_stream` o herramientas.
Validación: 312 pruebas de la suite general OK (1 omitida); 58 pruebas dirigidas
(`test_communication.py`: 26, `test_terminal_bridge.py`: 14, `test_ui_smoke.py`: 18) OK con
dobles de terminal y offscreen. Pendiente: prueba con sesiones kitty y CLIs reales en KDE.

## T-052 · diálogo y consumo CLI 📨
Plan ejecutado: ordenar envío → respuesta → revisión en Qt, ofrecer delegación que cierre
el turno del remitente, acotar el contexto del destinatario y sumar las métricas CLI que
puedan leerse por turno. Mantener las consultas como intercambios API y los USD separados.
Código: `communication.py`, vistas del chat, `providers/terminal_{bridge,replies,usage}.py`
y `store.py`. Validación dirigida: orden visual, dos llamadas al delegar en ambos sentidos,
métricas con caché y contadores por turno. Reproducción local con un turno registrado
por cada CLI (Claude Code, Codex y Antigravity). Barra API/CLI verificada en KDE tras
reiniciar el lanzador. Intercambio corregido probado con proveedor simulado, sin gastar
créditos. Las sesiones manuales de Consola/kitty no acumulan en el indicador.
Suite general: 302 casos, una omisión y tres comprobaciones que requerían actualizar
el encabezado esperado o clasificar herramientas. Segunda pasada: 53 pruebas afectadas
aprobadas, incluidos esos tres casos.

## T-051 · implementada · comunicación API 📨
Objetivo y plan ejecutado: activar herramienta en agentes nuevos; conectar destinatario y
respuesta real; limitar/cancelar consultas; probar circuito y recargar aplicación.
Código: `communication.py`, `chat.py`, `agents/definition.py`, `tools/registry.py`,
`orchestration/orchestrator.py`, `config.py`, plantillas. Uso: README, «Comunicación».
`send_message` consulta de forma secuencial y devuelve respuesta; hasta 4 consultas por
petición/trabajador (configurable, máximo 16), sin ciclos hacia remitentes que esperan.
Permisos existentes conservados; destinatarios API, alcance de proyecto y cancelación común.
Validación: suite general de 299 pruebas (una omitida). Tras ajustar el historial, 40
comprobaciones dirigidas superadas: 17 del circuito, agentes, orquestación y UI offscreen.
Prueba Gemini real: exactamente dos llamadas (`asistente` → `prueba1` → respuesta S/45),
datos temporales y claves manejadas por el llavero de VectorIA; sin modificar perfiles reales.
Aplicación instalada cerrada normalmente y reabierta desde su lanzador, nueva instancia en KDE.
Límite: llamadas API comprobadas desde el core; el intercambio desde la ventana real queda
para la siguiente prueba del usuario. Paralelismo de tareas: flujo existente del Orquestador.
Sin commit: los archivos afectados ya tenían cambios de otras tareas; conservarlos mezclados.

## T-050 · implementada, pendiente KDE
`providers/api_models.py`, `ui/widgets/model_list.py`, `registry.selectable()`. Validar la
lista con las claves reales. El proveedor `mock` sigue oculto para demo y pruebas.

## T-049 · implementada, pendiente KDE
`terminal_context` (`agents/context.py`) y `TerminalBridge.ask`. Un mensaje real por CLI: OK
(~4.200 caracteres de contexto). Validar desde la ventana que un segundo mensaje no lo repite.
`/clear` manual: el contexto vuelve a partir del segundo mensaje.

## T-048 · implementada, pendiente KDE
Listas de modelo/esfuerzo (`providers/cli_models.py`), `plugins:` en `AGENT.md` y casillas de
proyectos en `ui/views/agents.py`. Validar guardar, cambiar de proyecto y enviar a cada CLI.
Plugins en CLI: solo skills y recursos de texto; sin MCP, hooks ni scripts.

## T-047 · implementada, pendiente KDE
Biblioteca por carpeta, ZIP, `//skill` y alias; almacén CLI/API y comandos `/` nativos.
273 pruebas, una omitida. Validar reinicio, `//creador-plugin` y menú `/model` por CLI.

## Validar con Daniel
- T-046: un mensaje a cada CLI desde VectorIA; debe volver solo la respuesta. Cambiar y
  quitar proyectos. Código: `providers/terminal_{bridge,replies}.py`, `ui/widgets/sidebar.py`.
- T-045: reiniciar VectorIA, actualizar Plugins y cargar una skill. Núcleo y descarga real OK.
  Código: `plugins/importer.py`, `agents/skills.py`, `ui/views/plugins.py` bajo `vectoria/`.
- T-039/T-041–T-044: probar chat con kitty/CLI reales, modelo/esfuerzo y `Ctrl+.`;
  cadena en repo desechable, con aprobación, diff y revisión. Luego cerrar los cambios pendientes.
  Código: `providers/{cli,terminal_bridge}.py`, `ui/{main_window,terminal_launcher}.py`.
- Probar un MCP real; G0: confirmar sesión Pro en `agy`, manualmente, sin leer credenciales.

## T-040 · mejoras pendientes, en orden
1. O2: respuestas directas sin saludos. O1: medir entrada/salida/caché y latencia por
   proveedor/modelo/esfuerzo; diferenciar dato ausente de cero y evitar doble conteo de caché.
2. A2/A3 y resto A1/A4: presets declarativos, agente por defecto y duplicar sin memoria;
   tipo, proveedor, modelo y esfuerzo ya existen. Código: `ui/views/agents.py`, `templates/`.
3. O3: enviar solo herramientas efectivas del chat. A5: cadena por roles e IDs configurables;
   validar roles distintos, permisos y proyecto antes de lanzar proveedores o crear tareas.
4. O4: evaluar transporte persistente solo manteniendo aislamiento por proyecto/conversación/
   agente, permisos, límites, cancelación y recuperación sin repetir efectos. Cerrar por
   cambio de configuración, salida o 10 min inactivo. `exec resume` espera P-020.
5. K1: duplicar eventos redactados en kitty de solo lectura; FIFO privada `0600`, sin bloquear
   Qt, limpiar al cerrar. Código: `ui/views/console.py`, `ui/terminal_launcher.py`.
6. G1/G2: adaptador Gemini aislado solo tras verificar uso admitido del plan y desactivación de
   herramientas/MCP/configuración heredada. G2 sigue bloqueado; comprobar si D-030 lo hace innecesario.

Pruebas de estas mejoras: fixtures CLI y Qt; piloto real con Daniel. Sin bypass ni fallback a API.

## Riesgos conocidos, sin corregir
- Puente Terminal: mensajes/respuestas sin filtro de secretos; depende del formato de los
  registros de cada CLI (puede cambiar al actualizar). `providers/terminal_replies.py`.
- Puente Terminal, carpeta nueva: el Enter automático podría aceptar el diálogo de confianza
  del CLI antes de que Daniel lo lea (ya ocurría antes de T-046).
- README describe principalmente el CLI aislado; falta explicar allí la excepción D-030.

## Decisiones y aplazadas
- P-016/T-019: filtro de secretos en archivos/resultados; P-017/T-020: memoria por proyecto.
- P-018: fusionar en `main`; P-020: guardar sesiones de Codex para reanudarlas.
- T-021: confianza en `.vectoria/` ajeno.
- Resto aplazado: equipos, escritura libre desde chat, resumen de contexto, voz, `web_fetch`,
  más UI, Ctrl+C/git, gasto, Kimi y herramientas OpenAI. Recuperar detalles solo al retomarlos.
- T-034/Ollama quedó superada por D-029. No instalar Ollama.
