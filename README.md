# VectorIA

Plataforma **local** de orquestación multiagente para **Linux** (Fedora, Debian/Ubuntu, Arch), **Windows 11** y **macOS**. Varios agentes de IA de distintos proveedores (Claude, GPT, Gemini, DeepSeek, Kimi, GLM, Qwen…) trabajan como un equipo coordinado por un orquestador. Uso personal: no se publica ni se sincroniza con nada. Sin tarjeta gráfica no se usan modelos locales: cada agente es una API en la nube o una sesión CLI oficial (Claude Code, Codex o, más adelante, Gemini/Antigravity).

> **Estado:** beta · agentes, APIs, MCP, plugins declarativos y clientes CLI.
> Claude Code: sesiones Opus y Sonnet verificadas con kitty en KDE. Codex y Antigravity:
> pruebas automatizadas y revisión de los avisos de arranque.

## Vista previa de la interfaz 🖥️

![Chat multiagente de VectorIA](docs/screenshots/chat.png)

*Vista principal de **Chat**: conversación coordinada entre `@orquestador`, `@investigador` y `@programador`, proyectos por carpeta, barra de consumo API/CLI y aprobaciones humanas.*

| Oficina virtual (`Ctrl+2`) | Tablero de tareas (`Ctrl+3`) |
|---|---|
| [![Oficina virtual](docs/screenshots/office.png)](docs/screenshots/office.png)<br>Actividad en vivo de cada agente, conexiones entre escritorios y sala de revisión. | [![Tablero de tareas](docs/screenshots/tasks.png)](docs/screenshots/tasks.png)<br>Flujo Kanban desde *Pendiente* hasta *Listo para integrar* con worktrees aislados. |
| **Almacén de agentes (CLI y APIs)** | **Proveedores y presupuestos (APIs)** |
| [![Agentes CLI y API](docs/screenshots/agents.png)](docs/screenshots/agents.png)<br>Perfiles CLI y API con modelo, esfuerzo, herramientas, permisos y memoria. | [![Proveedores API](docs/screenshots/providers.png)](docs/screenshots/providers.png)<br>Claves en el llavero del sistema, política regional `US`/`CN` y tarifas por modelo. |

<details>
<summary>Explorar todas las vistas incluidas en las capturas</summary>

- [**Chat (`docs/screenshots/chat.png`)**](docs/screenshots/chat.png): menciones `@agente`, skills `//nombre`, comandos `/` nativos y seguimiento de gasto API/CLI en tiempo real.
- [**Oficina virtual (`docs/screenshots/office.png`)**](docs/screenshots/office.png): vista cenital 2D con estados por agente, panel de actividad reciente y tarjeta en la sala de revisión.
- [**Tareas (`docs/screenshots/tasks.png`)**](docs/screenshots/tasks.png): seguimiento por columnas, coste por tarea e integración mediante merge local `--no-ff`.
- [**Agentes (`docs/screenshots/agents.png`)**](docs/screenshots/agents.png): edición en formulario o Markdown, duplicado sin memoria y alcance por proyecto.
- [**APIs (`docs/screenshots/providers.png`)**](docs/screenshots/providers.png): configuración de claves cifradas en el llavero nativo, presupuestos diarios y tabla de precios.

</details>

## Agentes CLI y API 🛠️

**Agentes** es un almacén con secciones **CLI** y **APIs**. Puedes crear perfiles de ambos tipos,
duplicarlos sin copiar memoria, elegir sus plugins y en qué proyectos aparecen.
Los perfiles API conservan selección de proveedor/modelo, herramientas y permisos.

Los perfiles CLI del chat 1:1 abren una sesión nativa de **Claude Code**, **Codex** o
**Gemini/Antigravity (`agy`)** en kitty. Usan la sesión y las herramientas del cliente oficial:
pueden realizar acciones reales en el equipo, fuera del sandbox y las aprobaciones de VectorIA
(D-030). Los ejecutables y el inicio de sesión deben estar disponibles; VectorIA no inicia
sesión por ti ni copia credenciales. La suscripción y sus límites dependen del proveedor.

- Las instrucciones del `AGENT.md`, la memoria y las skills del agente se envían con el primer
  mensaje de cada conversación, y de nuevo solo si cambian o tras `/clear`.
- En el perfil CLI, **Modelo** y **Esfuerzo** se eligen de las listas de cada cliente y se
  aplican en el siguiente mensaje (si cambian, se abre una terminal nueva).
- En el chat, escribe `/model` o `@chatgpt /model` para configurar el modelo en kitty. Completa
  allí el menú; no se espera una respuesta de IA por un comando de configuración.
- Si el CLI pide confirmar la confianza en una carpeta o iniciar sesión, VectorIA conserva
  abierta la terminal del agente y te avisa en el chat. Completa el aviso en kitty y reenvía
  el mensaje.
- El menú `/` sugiere comandos del proveedor activo. Claude ofrece `/model`, `/effort`,
  `/config`; Codex `/model`, `/permissions`, `/status`; Antigravity `/model`, `/settings`, `/usage`.
- `//skill` y los accesos personales creados en Plugins funcionan con agentes CLI y API;
  `@agente //skill petición` permite elegir el destinatario. Se carga solo la skill solicitada.
- Los ajustes nativos se completan en el CLI. VectorIA no afirma conocer el modelo elegido
  en un menú ni sincroniza ese cambio con el campo de modelo de su perfil guardado.

El **orquestador** y `/cadena @claude @chatgpt petición` conservan el protocolo CLI aislado
(D-028): herramientas nativas desactivadas, acciones mediante `AgentRuntime`, comandos en
Podman y escritura en worktree. El plan requiere aprobación; la integración es un merge local
manual. Sin imagen de sandbox los comandos permanecen bloqueados. Cada proceso aislado usa
historial de VectorIA, con límites de entrada/salida y tiempo; no tiene sesión CLI persistente.
`Ctrl+.` detiene la espera de los agentes y tareas; las terminales nativas siguen abiertas.

Las pruebas automáticas usan procesos falsos y Qt offscreen. El estado de las comprobaciones
reales por proveedor está en [llm-wiki/ESTADO.md](llm-wiki/ESTADO.md).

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

- Python **3.11 o superior**
- `PyQt6`, `httpx`, `keyring`, `PyYAML`
- Opcional: `podman` (sandbox, Fase 4; en Windows 11 y macOS requiere `podman machine start`), `kitty` (puente interactivo en chat 1:1 en Linux/macOS), `git` (worktrees y plugins desde GitHub)

## Instalación

### Linux (Fedora, Debian/Ubuntu, Arch)

```bash
./install.sh          # Usa los paquetes Python del sistema
./install.sh --venv   # Alternativa: crea .venv e instala desde requirements.txt
```

Dependencias nativas si prefieres paquetes del sistema:

- **Fedora**: `sudo dnf install python3-pyqt6 python3-httpx python3-keyring python3-pyyaml`
- **Debian / Ubuntu**: `sudo apt update && sudo apt install -y python3-pyqt6 python3-httpx python3-keyring python3-yaml` (en escritorios sin KDE añade `gnome-keyring`) · también puedes generar un `.deb` con `./packaging/debian/build-deb.sh`
- **Arch Linux**: `sudo pacman -S --needed python-pyqt6 python-httpx python-keyring python-yaml` (asegúrate de tener `kwallet` o `gnome-keyring`) · hay `PKGBUILD` en `packaging/arch/PKGBUILD`

Crea el lanzador `vectoria` en `~/.local/bin` y la entrada del menú de aplicaciones. Para quitarlo: `./install.sh --uninstall`.

### macOS

```bash
./install-macos.sh
```

Crea `.venv`, instala las dependencias, añade `~/.local/bin/vectoria` y genera `~/Applications/VectorIA.app`. Para quitarlo: `./install-macos.sh --uninstall`.

### Windows 11

```powershell
.\install.ps1
```

(O haz doble clic en `install.bat`; añade `-DesktopShortcut` si quieres icono en el Escritorio). Crea `.venv`, registra el acceso directo en el Menú Inicio y añade `vectoria` al `PATH` del usuario. Para quitarlo: `.\install.ps1 -Uninstall`.

También se puede arrancar directamente con `python3 main.py` (o `python main.py` en Windows; `--debug` para logs detallados).

## Dónde se guardan las cosas

| Qué | Linux | macOS | Windows 11 |
|---|---|---|---|
| Ajustes, proveedores, agentes, skills | `~/.config/vectoria/` | `~/Library/Application Support/VectorIA/config/` | `%APPDATA%\VectorIA\` |
| Base de datos (SQLite, WAL) | `~/.local/share/vectoria/vectoria.db` | `~/Library/Application Support/VectorIA/data/vectoria.db` | `%LOCALAPPDATA%\VectorIA\data\vectoria.db` |
| Logs (rotados, redactados) | `~/.local/state/vectoria/logs/` | `~/Library/Logs/VectorIA/` | `%LOCALAPPDATA%\VectorIA\state\logs\` |
| Claves de API | KWallet / Secret Service | Acceso a Llaveros (Keychain) | Administrador de credenciales |
| Por proyecto | `<proyecto>/.vectoria/` | `<proyecto>/.vectoria/` | `<proyecto>\.vectoria\` |

En POSIX las carpetas se crean con permisos `0700` y la base de datos con `0600`. Las claves **nunca** se guardan en archivos.

### Capacidades por plataforma

- **Chat 1:1 Terminal (`TerminalBridge`)**: requiere `kitty` con control remoto (disponible en **Linux** y **macOS**). En **Windows 11** usa agentes API, el Orquestador o la pestaña **Consola** (Windows Terminal / PowerShell).
- **Consola interactiva**: usa `kitty` en Linux/macOS (con fallbacks a `konsole`, `alacritty`, `wezterm`, `gnome-terminal`, `xfce4-terminal`, `foot` en Linux y `Terminal.app` en macOS) y **Windows Terminal** (`wt`) o **PowerShell** en Windows 11.
- **Sandbox (`run_command`)**: usa Podman rootless (`--userns=keep-id` y `:Z` solo en Linux con SELinux; en Windows 11 y macOS usa la máquina virtual de Podman).
- **Apariencia**: fondo translúcido al 72 % en Linux y macOS; fondo sólido con barra de título oscura nativa en Windows 11.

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

- El modelo de cada agente se elige de una lista: se pide al proveedor al abrir el agente si
  hay clave guardada (o con **Cargar modelos**). Sugeridos y precios son orientativos. Sin
  precio, el coste se muestra como «sin precio».
- **Qwen** lista sus modelos en `/api/v1/models` del mismo host de la URL base
  (`models_api: dashscope`). Solo se escribe el modelo si el proveedor no ofrece ninguno.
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
  revisor, investigador y redactor. Puedes eliminar cualquiera (va a la papelera y no vuelve).
  Un proyecto puede sobrescribirlas en `.vectoria/agents/`.
- Edítalos en **Agentes** (pestañas *Formulario*, *Markdown* y *Memoria*). La validación es
  estricta: herramientas desconocidas o permisos incoherentes bloquean el guardado.
- Escribe `@id mensaje` para hablar con un agente concreto; sin `@` va al agente activo
  (selector de arriba del chat, que también cambia su proveedor y modelo).
- **Memoria**: `agents/<id>/memory/MEMORY.md` (índice) + un archivo por hecho. El agente usa
  `remember` y `recall`; al contexto solo entra el índice.
- Cada tarea usa los agentes, la memoria y las skills de **su** proyecto, aunque cambies
  de proyecto mientras se ejecuta.
- **Proyectos**: en el perfil de cada agente, marca dónde aparece y pulsa **Guardar** (se
  guarda en `.vectoria/agents_scope.json` de cada proyecto). Por defecto aparece en todos.
- **Skills**: `skills/<nombre>/SKILL.md` (formato Claude Code). Solo texto; el agente ve el
  catálogo y carga el cuerpo con `use_skill`.
- **Herramientas**: en el chat 1:1, con un proyecto abierto, un agente puede leer
  (`read_file`, `list_dir`, `search_text`). Escribir, ejecutar comandos, git y la entrega y
  revisión solo funcionan dentro de las tareas del orquestador. `web_fetch` aún no existe.
- **Reservas**: `fallback: [proveedor/modelo, …]` en el `AGENT.md` (pestaña *Markdown*). Si
  el proveedor falla por clave, límite, saldo, modelo, servidor, red o tiempo antes de
  responder, se prueba el siguiente. Cada reserva respeta la política de datos y el
  presupuesto, y el chat avisa del cambio.

## Comunicación entre agentes 📨

Los agentes nuevos del editor y las plantillas iniciales llevan `send_message` activado
(en los perfiles CLI se controla con «Permitir comunicación con otros agentes»).
En los perfiles existentes se respeta la selección que ya guardaste.
VectorIA actúa como servidor central: el envío, las entregas y cualquier revisión se muestran
en el orden en que ocurrieron.

- **Agentes API (`send_message` / `delegate_task`)**: «`@asistente` pregúntale a Prueba1 cuánto
  es 2+2 y confirma si es correcto» usa `send_message` (normalmente 3 llamadas: envío,
  respuesta y revisión). El destinatario solo recibe el encargo y hasta seis intervenciones
  previas entre ambos. `delegate_task` entrega la respuesta del destinatario y cierra el turno
  del remitente. En el chat 1:1 también pueden consultar a agentes de Terminal.
- **Agentes de Terminal (`<vectoria_send>` / `<vectoria_delegate>`)**: cada agente CLI
  mantiene su propia sesión independiente en kitty. Cuando un agente de Terminal emite
  bloques `<vectoria_send to="id">...</vectoria_send>`, VectorIA los reenvía a las sesiones
  de los destinatarios (en paralelo si son agentes distintos) y devuelve sus respuestas reales
  al remitente como contexto en su misma terminal. `<vectoria_delegate to="id">` delega la
  entrega final y cierra su turno. También funciona entre terminales y APIs en el chat 1:1.

Las consultas API entre herramientas son secuenciales; para dividir tareas de trabajo **en
paralelo** con worktree y revisión automática usa el Orquestador o múltiples
`<vectoria_send>` en Terminal. En tareas del Orquestador y `/cadena` los destinatarios siguen
limitados a agentes API por aislamiento (D-028). Se respetan proyecto, agentes desactivados,
política regional y presupuesto.

`communication.max_exchanges` en `settings.yaml`: 4 consultas por petición de chat o ejecución
de un trabajador, con máximo de 16. Cada consulta incluye petición y respuesta. Se bloquean
ciclos hacia agentes que ya esperan respuesta; `Ctrl+.` cancela toda la cadena. El tiempo total
comparte `limits.task_timeout_s`. Un fallo no se anuncia como entrega exitosa.

## Consumo de API y CLI 📊

La barra superior separa **API** (USD de hoy según las tarifas configuradas) de **CLI**
(tokens de entrada y salida registrados hoy). Pasa el puntero por encima o escribe
`/coste` para ver el desglose. En el chat Terminal, el pie de cada respuesta muestra
el consumo del turno y, si se informa, qué parte de la entrada se leyó de caché.

VectorIA obtiene los contadores de los registros locales de Claude Code, Codex y
Antigravity. Solo cuenta los turnos que registra, con las métricas que facilita cada CLI.
Los mensajes sin contadores indican «tokens no disponibles». La entrada ya incluye la
caché; el desglose no se suma otra vez al total. El indicador no mide la cuota restante
de una suscripción ni incluye las sesiones abiertas por fuera del chat, por ejemplo en
kitty o mediante la Consola. No se importan sesiones anteriores.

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
  platform_utils.py  abstracciones Linux / macOS / Windows 11 (sin Qt)
  paths.py config.py events.py store.py log.py app.py
  chat.py     chat 1:1 (core sin Qt): streaming, cancelación, coste, presupuesto, política
  providers/  clientes httpx (OpenAI-compatible, Anthropic, mock), SSE, reintentos, precios
  security/   llavero nativo (KWallet/Secret Service/Keychain/WinVault), redacción de secretos
  ui/         tema, puente Qt, ventana principal, widgets y vistas
  agents/     AGENT.md, memoria, skills y ContextBuilder
  orchestration/  tablero de tareas, orquestador (scheduler, revisión), aprobaciones, @menciones
  tools/      catálogo, workspace (archivos/git/comandos), worktrees git y sandbox Podman
templates/  sandbox/  packaging/  tests/  docs/adr/
```

### Fases

0. Fundaciones ✅ · 1. Proveedores y chat ✅ · 2. Agentes, memoria y skills ✅ · 3. Orquestación ✅ ·
4. Herramientas seguras y sandbox ✅ · 5. Oficina virtual ✅ · 6. Extras (dictado, MCP, plugins…)


## Plugins y skills desde GitHub o una carpeta 🧩

En **Plugins**, la biblioteca muestra cada paquete en su propia carpeta, sus skills y su origen.
Usa **Abrir carpeta**, doble clic en una skill para insertar `//nombre`, o **Crear acceso //…**
para darle un alias personal como `//creador-plugin`.

Para añadir un origen, pega `https://github.com/dueño/repo.git` (también `dueño/repo`) y pulsa
**Vincular**, o usa **Carpeta…** para una descarga local. Se descubre el catálogo
y se marcan las skills; revisa y pulsa **Instalar selección**. En **Agentes → Plugins** eliges cuáles usa
cada agente; hasta que guardes esa elección, recibe los compartidos por defecto. Reciben el
nombre y la descripción de cada skill y cargan su contenido bajo demanda.
Los agentes Terminal del chat reciben el catálogo con rutas para leerlas mediante su CLI.
Esto no instala plugins en la configuración personal de Claude Code, Codex ni Gemini.
**ZIP…** permite importar una descarga local. **Exportar ZIP…** guarda los recursos de texto
registrados del paquete seleccionado; no exporta scripts ni binarios omitidos. Se rechazan
ZIP con rutas que escapen, enlaces, entradas duplicadas o tamaño excesivo.

Selecciona una instalación y pulsa **↻ Actualizar origen**, o **↻ Actualizar todos**.
VectorIA vuelve a descargar el origen o relee la carpeta local, conserva la selección inicial
y la rama/subcarpeta y muestra el commit instalado. Si modificaste un archivo propio o el MCP,
se detiene para preservar tu edición. Un error de descarga o validación conserva la instalación;
un error de escritura intenta restaurar sus archivos anteriores. Las actualizaciones de distintos
plugins son independientes. No hay actualización periódica ni se añaden componentes nuevos a
una selección ya instalada. **Quitar origen…** mueve sus archivos a la papelera de plugins.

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

Fondo negro al **72 % de opacidad** (28 % transparente) en Linux y macOS, siguiendo el efecto de Playloom.
El texto y los iconos conservan su opacidad y las tarjetas usan una capa clara tenue.
No aplica desenfoque ni reglas globales de escritorio. A pantalla completa (y en Windows 11, donde usa barra de título oscura nativa) el fondo es opaco.
Reabre la aplicación para cargar el cambio.
