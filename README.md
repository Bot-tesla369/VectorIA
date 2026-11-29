# VectorIA

Plataforma **local** de orquestación multiagente para Linux (KDE Plasma 6). Varios agentes de IA de
distintos proveedores (Claude, GPT, Gemini, DeepSeek, Kimi, GLM, Qwen…) trabajan como un
equipo coordinado por un orquestador. Uso personal: no se publica ni se sincroniza con nada.
Sin tarjeta gráfica no se usan modelos locales: cada agente es una API en la nube o una
sesión CLI oficial (Claude Code, Codex o, más adelante, Gemini/Antigravity).

> **Estado:** beta · agentes, APIs, MCP, plugins declarativos y clientes CLI.
> Claude Code y Codex: integración probada con procesos simulados; piloto real pendiente.

## Claude Code, Codex y Gemini (Antigravity) por terminal 🛠️

Al reiniciar VectorIA se añaden `@claude` y `@chatgpt` sin sobrescribir agentes existentes.
Los programas oficiales deben estar en `PATH` y tener sesión iniciada manualmente con tu plan.
La comprobación local del 2026-11-26 encontró Claude Code 2.1.332 con Claude Pro y
Codex 0.171.0-alpha.13.2 con sesión ChatGPT; no demuestra una respuesta real desde VectorIA.
En **APIs**, `claude-cli`, `codex-cli` y `gemini-cli` usan el modelo `default` y no necesitan
claves. **Probar conexión** solo detecta el ejecutable; cada envío comprueba además el tipo de
sesión. `gemini-cli` (Antigravity, `agy`) ya se puede elegir y configurar (modelo y esfuerzo)
en **Agentes**, pero el chat lo rechaza todavía: falta confirmar que sus herramientas nativas
se puedan desactivar en modo no interactivo (ver «G1» en
[`llm-wiki/PLAN-AGENTES.md`](llm-wiki/PLAN-AGENTES.md)). Mientras tanto, úsalo con su terminal
nativa en kitty desde **Consola**.

1. Pulsa **Hay cambios · Reiniciar** (`Ctrl+Shift+R`) o vuelve a abrir VectorIA.
2. Abre tu carpeta y escribe `@claude explica este proyecto` o `@chatgpt explica este proyecto`.
3. Mira los eventos en **Consola** (`Ctrl+4`); filtra por agente. `Ctrl+.` detiene los procesos.
4. Para colaborar: `/cadena @claude @chatgpt crea un archivo de ejemplo y comprueba su contenido`.
   También se reconoce `@claude crea un plan y valida lo que ejecute @chatgpt …`.
5. En **Aprobaciones → Ver**, revisa el plan y sus criterios y apruébalo. Codex escribe en un
   worktree, Claude revisa el diff y puede pedir cambios. Tras dos revisiones sin aprobar se
   escala a Daniel. En **Tareas**, revisa el diff y pulsa **Integrar** para hacer el merge local.

La cadena requiere un repo Git con un commit y los dos agentes con sus proveedores CLI.
Las herramientas pasan por los permisos de VectorIA: chat de solo lectura, escrituras en el
worktree y comandos en Podman. Sin imagen de sandbox puedes conversar y editar mediante
herramientas, pero los comandos y las pruebas en contenedor quedan bloqueados. No se integra
nada automáticamente. La oficina utiliza los eventos del mismo flujo.

El proceso CLI se inicia en una carpeta temporal vacía, con herramientas nativas, hooks,
plugins y MCP desactivados; recibe el contexto y pide herramientas a `AgentRuntime` mediante
líneas JSON. La conversación continúa con el historial de VectorIA, sin `--resume` ni sesiones
CLI persistentes. Esto vuelve a enviar contexto y consume cuota del plan. Se excluyen las
claves API heredadas y se rechaza una sesión autenticada por API. No hay fallback automático
tras un error CLI. Los límites del plan y la facturación de la cuenta siguen dependiendo del
proveedor; VectorIA muestra el coste como **sin precio**, no como gratis.

Límites por llamada: 300 s predeterminados (configurable entre 1 y 1800 en `providers.yaml`),
2 MiB de entrada y 1 MiB de salida total; al excederlos se detiene. `max_tokens` del agente no
fija el límite nativo del CLI. Consola conserva como máximo 1000 líneas en memoria, con
secretos redactados; los eventos `cli.output` no se guardan en SQLite. Las respuestas y la
auditoría habitual de herramientas sí siguen el almacenamiento normal de VectorIA.

**Pendiente indispensable para darlo por validado:** una pregunta breve a cada CLI desde
VectorIA y una cadena en un repo desechable, probando también `Ctrl+.` en KDE. Las pruebas
simuladas y la interfaz offscreen han pasado; no sustituyen este piloto. Detalles en
[`llm-wiki/PLAN-CLI.md`](llm-wiki/PLAN-CLI.md).

## MCP

**MCP** → pega la configuración `mcpServers` (hay un ejemplo), **Guardar** → selecciona el
servidor y **Activar** → en **Agentes**, márcalo en «Servidores MCP». Los servidores se
ejecutan en tu equipo con tus permisos: cada herramienta pide permiso la primera vez, en
proyectos privados solo se usan los que lleven `"allowInPrivate": true`, y los secretos se
escriben como `${secret:nombre}` (se guardan en el llavero). `${projectDir}` es la carpeta
del proyecto.

## Ver los cambios mientras se desarrolla

Puedes tenerla abierta: cuando cambia el código aparece **↻ Hay cambios · Reiniciar**
(`Ctrl+Shift+R`). Si mueves la carpeta, vuelve a ejecutar `./install.sh`.

## Requisitos

Todo viene del sistema (sin `pip`):

- Python 3.14, PyQt6 6.11 (`python3-pyqt6`)
- `httpx`, `keyring`, `PyYAML`
- Opcional: `podman` (sandbox, Fase 4)

## Instalación

```bash
./install.sh
```

Crea el lanzador `vectoria` en `~/.local/bin` y la entrada del menú de aplicaciones. Para quitarlo:

```bash
./install.sh --uninstall
```

También se puede arrancar directamente con `python3 main.py` (`--debug` para logs detallados).

## Dónde se guardan las cosas

| Qué | Ruta |
|---|---|
| Ajustes, proveedores, agentes, skills | `~/.config/vectoria/` |
| Base de datos (SQLite, WAL) | `~/.local/share/vectoria/vectoria.db` |
| Logs (rotados, con secretos redactados) | `~/.local/state/vectoria/logs/` |
| Claves de API | Llavero del sistema (KWallet), servicio `vectoria` — **nunca** en archivos |
| Por proyecto | `<proyecto>/.vectoria/` (`PROJECT.md`, agentes, skills, worktrees) |

Las carpetas se crean con permisos `0700` y la base de datos con `0600`.

## Proveedores (vista «APIs»)

| Proveedor | Tipo | URL base (verificada 2026-11-23) | Región |
|---|---|---|---|
| Anthropic | Messages API (`anthropic-version: 2026-10-21`) | `https://api.anthropic.com/v1` | US |
| OpenAI | compatible OpenAI | `https://api.openai.com/v1` | US |
| Gemini | compatible OpenAI | `https://generativelanguage.googleapis.com/v1beta/openai` | US |
| DeepSeek | compatible OpenAI | `https://api.deepseek.com` | CN |
| Kimi (Moonshot) | compatible OpenAI | `https://api.moonshot.ai/v1` | CN |
| GLM (Z.ai) | compatible OpenAI | `https://api.z.ai/api/paas/v4` | CN |
| Qwen (Model Studio) | compatible OpenAI | `https://{WorkspaceId}.ap-southeast-1.maas.aliyuncs.com/compatible-mode/v1` | CN |
| OpenRouter | compatible OpenAI | `https://openrouter.ai/api/v1` | US |

- Los modelos se listan con **Cargar modelos**; los sugeridos y los precios son orientativos:
  verifícalos. Sin precio, el coste se muestra como «sin precio».
- **Qwen** lista sus modelos en `/api/v1/models` del mismo host de la URL base
  (`models_api: dashscope`). Si un proveedor no ofrece listado, escribe el modelo a mano.
- **Kimi**: entre herramientas se le devuelve su `reasoning_content`
  (`replay_reasoning: true`), solo a él y sin guardarlo. Entre mensajes distintos del chat
  aún no se reenvía.
- Un proyecto **privado** nunca envía contexto a proveedores `CN`: se comprueba antes de
  cada petición (chat, plan, tareas, revisión y resumen). Es privado si lo dice **Ajustes →
  Proyecto** o `project.yaml`; si ese archivo no se puede leer o `sensitivity` no es
  `normal` ni `privado`, también. El texto que envías en el chat pasa antes por el filtro de
  secretos.
- Presupuesto diario por proveedor: aviso al 80 % y aprobación para pasar del 100 %.
- Las llamadas sin tarifa configurada **no entran** en los totales ni en el presupuesto en
  USD: esos importes se muestran como mínimos («≥ … parcial»). Las peticiones que fallan o
  se cancelan tampoco registran consumo.

### Comprobar que ninguna clave se filtra

```bash
python3 main.py --check-secrets
```

Lee las claves del llavero y busca su valor en `~/.config/vectoria`, `~/.local/share/vectoria`
y `~/.local/state/vectoria` (ajustes, base de datos y logs). Solo imprime rutas, nunca claves.

## Agentes, memoria y skills

- Cada agente es `~/.config/vectoria/agents/<id>/AGENT.md` (frontmatter YAML + instrucciones).
  En el primer arranque se instalan seis plantillas: asistente, orquestador, programador,
  revisor, investigador y redactor. Un proyecto puede sobrescribirlas en `.vectoria/agents/`.
- Edítalos en **Agentes** (pestañas *Formulario*, *Markdown* y *Memoria*). La validación es
  estricta: herramientas desconocidas o permisos incoherentes bloquean el guardado.
- Escribe `@id mensaje` para hablar con un agente concreto; sin `@` va al agente activo
  (selector de arriba del chat, que también cambia su proveedor y modelo).
- **Memoria**: `agents/<id>/memory/MEMORY.md` (índice) + un archivo por hecho. El agente usa
  `remember` y `recall`; al contexto solo entra el índice.
- Cada tarea usa los agentes, la memoria y las skills de **su** proyecto, aunque cambies
  de proyecto mientras se ejecuta.
- **Activos por proyecto**: en **Agentes**, la casilla de cada fila lo activa o desactiva en
  el proyecto abierto (se guarda en `.vectoria/agents_scope.json`). Un agente desactivado no
  aparece en el chat, la oficina ni el equipo de ese proyecto, para no tener a todos
  respondiendo (y gastando) con varios proyectos abiertos a la vez. Sin proyecto abierto, o
  si nunca tocaste la casilla, todos están activos.
- **Skills**: `skills/<nombre>/SKILL.md` (formato Claude Code). Solo texto; el agente ve el
  catálogo y carga el cuerpo con `use_skill`.
- **Herramientas**: en el chat 1:1, con un proyecto abierto, un agente puede leer
  (`read_file`, `list_dir`, `search_text`). Escribir, ejecutar comandos, git y la entrega y
  revisión solo funcionan dentro de las tareas del orquestador. `web_fetch` aún no existe.
- **Reservas**: `fallback: [proveedor/modelo, …]` en el `AGENT.md` (pestaña *Markdown*). Si
  el proveedor falla por clave, límite, saldo, modelo, servidor, red o tiempo antes de
  responder, se prueba el siguiente. Cada reserva respeta la política de datos y el
  presupuesto, y el chat avisa del cambio.

## Orquestación (Fase 3)

1. Con el **Orquestador** como agente activo, tu petición se divide en tareas
   (`create_tasks`) con criterios de aceptación, responsable y dependencias.
2. El plan aparece en **Aprobaciones** (panel derecho): *Ver*, *Aprobar* o *Denegar*.
3. Las tareas sin dependencias pendientes se ejecutan **en paralelo** (máx. configurable en
   Ajustes). Cada trabajador entrega con `submit_result`.
4. El **revisor** responde `approve` o `request_changes`; tras 2 ciclos sin aprobar, la tarea
   se escala a ti. Si no hay revisor listo, la revisión es manual.
5. Las aprobadas quedan en **Listo para integrar** (vista Tareas). Abre la tarea, revisa el
   **diff** y pulsa **Integrar**: merge local `--no-ff` en tu rama actual (nunca push).
6. Al terminar, el orquestador escribe un resumen en el chat.

`/demo` (o el botón ▶ Demo de Tareas) simula todo el flujo con el proveedor de prueba: plan,
dos tareas en paralelo, una revisión con cambios y el resumen, sin gastar tokens.
`⏹`/`Ctrl+.` detiene todo, y cada tarea se puede detener, reasignar o reintentar desde su
detalle. Límites: llamadas a herramientas por tarea, ciclos de revisión, tiempo por tarea y
presupuestos (al agotarse, se pide aprobación).

## Herramientas seguras (Fase 4)

- **Worktree por tarea**: los agentes que escriben trabajan en
  `<proyecto>/.vectoria/worktrees/<id>` (rama `vectoria/task-<id>`). El proyecto debe ser un
  repo git con al menos un commit; `.vectoria/` se excluye vía `.git/info/exclude`.
- **Jaula de rutas**: nada fuera del worktree/proyecto; enlaces que escapan, `.git`, `.env*`,
  `*.pem`, `*.key`, `id_*`, `*secret*` y `*credentials*` siempre bloqueados. Cada intento queda
  en **Auditoría** (`jail.block.*`).
- **Sandbox**: `run_command` solo dentro de `podman run --network=none --cap-drop=ALL …` sin
  tus variables de entorno. Construye la imagen en **Ajustes → Sandbox** (necesita red una vez).
  Sin imagen, los comandos quedan desactivados (nunca se ejecutan en tu equipo).
- **Aprobaciones**: comandos fuera de la lista blanca, primer uso de cada tipo de comando,
  red y borrado de archivos esperan tu decisión en el panel derecho.
- **`.vectoria/project.yaml`** (Ajustes → Proyecto): `sensitivity`, `allowed_commands` y
  `test_command`, que se ejecuta en el sandbox antes de cada revisión; el revisor recibe el
  diff y la salida de los tests.
- **Límites del sandbox**: la salida se acota mientras se captura (se conservan el principio
  y el final, `sandbox.max_output_kb`); al agotarse el tiempo o detener la tarea se elimina
  el contenedor.

## Oficina virtual (Fase 5)

Vista **Oficina** (`Ctrl+2`): cada agente es un escritorio con avatar, anillo de estado y un
bocadillo con su última acción («Editando app.py», «Ejecutando pytest…»). El orquestador está
en la mesa central; las asignaciones, mensajes y entregas se animan como líneas punteadas, y
las tareas en revisión viajan a la **Sala de revisión**. Clic en un escritorio: detalle y
actividad reciente; doble clic: chat 1:1. **▶ Demo** muestra un equipo simulado sin gastar
tokens. Un único temporizador a 30 FPS funciona solo mientras hay animaciones: en reposo la
oficina no consume CPU (medido: ~0,4 % con la vista abierta).

## Atajos

| Atajo | Acción |
|---|---|
| `Enter` / `Shift+Enter` | Enviar / nueva línea |
| `Ctrl+1` · `Ctrl+2` · `Ctrl+3` · `Ctrl+4` | Chat · Oficina · Tareas · Consola |
| `Ctrl+K` | Paleta de comandos |
| `Ctrl+.` | Detener todo |
| `Ctrl+N` | Nueva conversación |
| `Ctrl+B` · `Ctrl+J` | Plegar barra lateral · panel del equipo |
| `Ctrl+L` | Ir a la barra de mensajes |

Comandos en la barra: `/cadena @claude @chatgpt <petición>`, `/plan`, `/detener`, `/equipo`, `/coste`, `/limpiar`.

## Seguridad (resumen)

- Claves solo en el llavero; enmascaradas en la UI; redactadas en logs, auditoría y eventos.
- Auditoría de **solo inserción** (la base de datos rechaza `UPDATE`/`DELETE` sobre `audit_log`).
- Los comandos de los agentes solo se ejecutarán en un contenedor Podman sin red (Fase 4).
- El Markdown de los agentes se renderiza sin HTML crudo.

Las decisiones de arquitectura están en [`docs/adr/`](docs/adr/).

## Desarrollo

```bash
python3 -m unittest discover -s tests -v
```

Los tests usan `VECTORIA_HOME` temporal (nunca tocan tus datos ni tu llavero) y la UI se prueba con
`QT_QPA_PLATFORM=offscreen`.

### Estructura

```
vectoria/
  paths.py config.py events.py store.py log.py app.py
  chat.py     chat 1:1 (core sin Qt): streaming, cancelación, coste, presupuesto, política
  providers/  clientes httpx (OpenAI-compatible, Anthropic, mock), SSE, reintentos, precios
  security/   llavero (KWallet), redacción de secretos
  ui/         tema, puente Qt, ventana principal, widgets y vistas
  agents/     AGENT.md, memoria, skills y ContextBuilder
  orchestration/  tablero de tareas, orquestador (scheduler, revisión), aprobaciones, @menciones
  tools/      catálogo, workspace (archivos/git/comandos), worktrees git y sandbox Podman
templates/  sandbox/  tests/  docs/adr/
```

### Fases

0. Fundaciones ✅ · 1. Proveedores y chat ✅ · 2. Agentes, memoria y skills ✅ · 3. Orquestación ✅ ·
4. Herramientas seguras y sandbox ✅ · 5. Oficina virtual ✅ · 6. Extras (dictado, MCP, plugins…)


## Plugins y skills desde GitHub o una carpeta 🧩

En **Plugins**, pega `https://github.com/dueño/repo.git` (también `dueño/repo`) y pulsa
**Vincular GitHub**, o usa **Elegir carpeta…** para una descarga local. Se descubre el catálogo
y se marcan las skills; revisa y pulsa **Instalar selección**. «Compartir skills con los agentes
de VectorIA» viene marcado: los agentes con `use_skill` reciben su nombre y descripción y
cargan instrucciones y referencias bajo demanda, sin editar sus archivos `AGENT.md`.
Los agentes Terminal del chat reciben el catálogo con rutas para leerlas mediante su CLI.
Esto no instala plugins en la configuración personal de Claude Code, Codex ni Gemini.

Selecciona una instalación y pulsa **↻ Actualizar selección**, o **↻ Actualizar todos**.
VectorIA vuelve a descargar el origen o relee la carpeta local, conserva la selección inicial
y la rama/subcarpeta y muestra el commit instalado. Si modificaste un archivo propio o el MCP,
se detiene para preservar tu edición. Un error de descarga o validación conserva la instalación;
un error de escritura intenta restaurar sus archivos anteriores. Las actualizaciones de distintos
plugins son independientes. No hay actualización periódica ni se añaden componentes nuevos a
una selección ya instalada. **Quitar selección…** mueve sus archivos a la papelera de plugins.

Se leen `.agents/plugins/marketplace.json` (Codex/ChatGPT) y `.claude-plugin/marketplace.json`,
con fuentes locales `./ruta` o `{ "source": "local", "path": "./ruta" }`, así como carpetas con
`SKILL.md`, `agents/*.md`, `.mcp.json` y manifiestos `plugin.json`, `.codex-plugin/plugin.json`
o `.claude-plugin/plugin.json`. Los orígenes externos del catálogo se señalan y se importan
aparte. Es compatibilidad con ese subconjunto declarativo; no reproduce todo el host ChatGPT.
Formato consultado: [documentación oficial](https://developers.openai.com/plugins/build/plugins).

Descarga, instalación y actualización se ejecutan fuera del hilo gráfico. Solo GitHub público
HTTPS, sin solicitar contraseña, sin submódulos ni hooks: 60 s / 192 MiB durante la descarga,
128 MiB / 1000 entradas de contenido. Se aceptan enlaces `/tree/rama/carpeta` con rama de un
segmento. Una skill admite 20 MiB y archivos de 1 MiB; los recursos de texto compartidos del
paquete admiten 32 MiB por archivo, para diccionarios. No se copian enlaces ni ejecutables.

Solo se importa texto UTF-8 (`.md .txt .json .yaml .yml`). Se conserva una copia de recursos de
texto del paquete en el registro de la instalación. `use_skill(name, path="referencia.md")`
lee apoyo de la skill; `path="plugin/dictionaries/recurso.txt", query="palabra"` busca en un
recurso compartido con números de línea y salida acotada. Scripts, PDF y comprimidos se
omiten: una skill que los necesita tiene esa funcionalidad pendiente y debe indicarlo.
Los agentes importados conservan solo lectura y memoria. MCP se añade **sin activar**, sin
permiso en privado; revísalo en **MCP**. Nunca se ejecuta código al importar o actualizar.

Prueba con `Bot-tesla369/Plugins-for-IA.git`: ocho skills y sus recursos de texto. Los resultados
y límites de la validación están en [T-045](llm-wiki/TAREAS.md).

## Ventanas en mosaico 🖥️

La ventana se puede ajustar a 900×440 píxeles lógicos, comprobado al cambiar de vista.
Los contenidos grandes se desplazan dentro de la aplicación, sin imponer su tamaño
al resto del escritorio. Así puede ocupar un cuarto de una pantalla Full HD,
descontando paneles y decoración de KDE.
En ventanas estrechas se ocultan automáticamente los paneles laterales; se recuperan
al ampliar según tus preferencias. Los botones superiores y Ctrl+B / Ctrl+J permiten
abrirlos también en tamaño reducido. El ajuste automático no cambia las preferencias guardadas.

Comprobación aislada: `PYTHONPATH=tests QT_QPA_PLATFORM=offscreen python3 -m unittest test_ui_smoke.MainWindowSmokeTest.test_quarter_screen`.

## Fondo translúcido ✨

Fondo negro al **72 % de opacidad** (28 % transparente), siguiendo el efecto de Playloom.
El texto y los iconos conservan su opacidad y las tarjetas usan una capa clara tenue.
No aplica desenfoque ni reglas globales de KDE. A pantalla completa el fondo es opaco.
Reabre la aplicación para cargar el cambio.
