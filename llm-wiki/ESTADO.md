# VectorIA · estado 🧭

Aplicación local para agentes por API o CLI, MCP, plugins, skills y proyectos de carpetas
(Linux: Fedora, Debian/Ubuntu, Arch; Windows 11; macOS).
Sin modelos locales (D-029). Rama: `main`. Última intervención: arranque de sesiones CLI (T-055).

Lee este archivo y [REGLAS.md](REGLAS.md); busca solo tu tarea en [TAREAS.md](TAREAS.md).
Para uso e instalación: [README](../README.md). Después, ve al código afectado.

## Último resultado · 2026-12-02
- T-055: el puente de kitty reconoce los diálogos de confianza e inicio de sesión y
  conserva la terminal para resolverlos antes de reenviar. Las sesiones nuevas también
  esperan a que el CLI esté listo. El chat CLI difiere la consulta de claves de API.
  En kitty real se reprodujo el cierre de Claude y se verificaron dos sesiones separadas
  de Opus 5.5 y Sonnet 5.5. En Flashpile se comprobó el encargo de Creativo a Programador
  desde el chat. Se observó el aviso de confianza de Codex y el de ingreso de
  Antigravity. El aviso de confianza de Antigravity se validó con texto de su CLI en pruebas.
  Suite Qt offscreen: 328 pruebas superadas y una omitida.

## Cambios anteriores · 2026-12-01
- T-054: soporte multiplataforma para Debian, Arch, Windows 11 y macOS sin nuevas dependencias
  (`platform_utils.py`, `paths.py`, `selfcheck.py`, `config.py`, `security/{secrets,pathjail}.py`,
  `tools/{sandbox,git}.py`, `providers/{cli,cli_models,terminal_bridge,terminal_replies}.py`,
  `mcp/{client,manager}.py`, `plugins/importer.py`, `agents/{invocations,skills}.py`,
  `ui/{theme,appearance,main_window,terminal_launcher}.py`, `app.py`, `views/{providers,chat,console}.py`).
  Añadidos `requirements.txt`, `pyproject.toml`, `install.sh` (Fedora/Debian/Arch + `--venv`),
  `install-macos.sh`, `install.ps1`, `install.bat`, `packaging/{arch/PKGBUILD,debian/build-deb.sh}`
  y `.github/workflows/ci.yml`. Suite completa: 325 pruebas OK (1 omitida); 13 pruebas nuevas
  en `tests/test_cross_platform.py`, sintaxis Python 3.11 y `bash -n` OK. Añadidas 5 capturas
  de la interfaz en `docs/screenshots/` e integradas en `README.md`.
- T-053: comunicación centralizada entre terminales CLI (kitty) y mixta API ↔ Terminal en chat 1:1
  (`communication.py`, `chat.py`, `runtime.py`, `terminal_bridge.py`, `agents/context.py`,
  `main_window.py`, `views/agents.py`). Cada agente CLI conserva su sesión kitty y VectorIA
  reenvía `<vectoria_send>`/`<vectoria_delegate>` (en paralelo si van a agentes distintos) y
  devuelve respuestas reales sin repetir contexto ni encabezado de usuario. Corregidos en API:
  remitente fuera de su propio roster y `to` preservado tras `pause_stream`/herramientas.
  Suite completa: 312 pruebas OK (1 omitida); 58 pruebas dirigidas (`test_communication`,
  `test_terminal_bridge`, `test_ui_smoke`) OK en offscreen.
- T-052: diálogo en orden de ejecución, delegación sin segunda llamada al remitente y tokens CLI
  por turno y proveedor, separados de los USD de API. Ventana instalada recargada en KDE.
- T-051: comunicación API ejecutable, `send_message` por defecto en agentes nuevos,
  respuesta devuelta al remitente, límites y cancelación. Gemini real: dos llamadas,
  identidades `asistente` y `prueba1`, resultado S/45. Aplicación recargada en KDE.
- T-051: suite general de 299 pruebas (una omitida); 40 comprobaciones dirigidas
  superadas tras el ajuste final del historial, incluidas 17 del circuito y una de UI.
- T-050: modelos API en lista, sin OpenRouter/Ollama/proveedor de prueba en la interfaz,
  y cualquier agente se puede eliminar sin reaparecer. 282 pruebas, una omitida.
- T-046–T-049 implementadas; puente probado con un mensaje real en los tres CLI.
- T-050 sin probar: listados de modelos con claves reales y sus controles en KDE.
- T-043/T-044, T-046–T-053 y catálogo del puente sin commit; conservar cambios mezclados.

## Límites vigentes
- D-030: chat 1:1 Terminal → kitty real, herramientas nativas y acciones en el equipo,
  sin sandbox/aprobaciones de VectorIA. Una terminal por agente y proyecto; en chat 1:1
  participan en la mensajería central (`<vectoria_send>`/`<vectoria_delegate>` y mixta con API).
- Orquestador y `/cadena` conservan CLI aislado y controles de `AgentRuntime` (D-028); sus
  consultas `send_message` siguen limitadas a destinatarios API.
- Consultas API secuenciales; paralelismo mediante Orquestador o múltiples `<vectoria_send>`
  en Terminal. No se migran permisos de agentes existentes.
- MCP real y piloto completo CLI/KDE pendientes (incluye probar relevo multi-terminal con
  kitty real); las pruebas offscreen no los sustituyen.
- Verificación física pendiente en instalaciones reales de Debian, Arch, Windows 11 y macOS
  (validado en Fedora Linux con Qt offscreen y mocks de cada plataforma + CI configurada).
- Plugins: texto y MCP inactivo; ZIP importa/exporta texto, no scripts ni recursos binarios.

## Relevo
Siguiente paso: probar en KDE con sesiones kitty reales un flujo multi-agente Terminal
(p. ej. Gemini → Claude + Codex) y una respuesta Terminal normal desde la ventana instalada.
Cada agente usa solo `AGENT.md` y memoria (sin `USER.md` ni perfiles).
La wiki anterior está en `archivo/wiki-antes-de-compactar-2026-11-29.tar.gz`;
consultarla solo si hace falta un detalle histórico. No es lectura de arranque.
