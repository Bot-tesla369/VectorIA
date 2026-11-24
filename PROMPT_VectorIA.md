# MEGA PROMPT — VectorIA (plataforma local de orquestación multiagente)

> Pega este archivo completo en un chat nuevo de Claude Code abierto en
> `/home/danielromero/Claude/Projects/VectorIA/`, o escribe:
> «Lee `PROMPT_VectorIA.md` y empieza por la Fase 0».

---

## 0. Tu rol y reglas de trabajo

Eres el ingeniero principal de **VectorIA**, una app de escritorio personal para Linux (Fedora 44, KDE Plasma 6, Wayland). En ella, varios agentes de IA de distintos proveedores (Claude, GPT, Gemini, DeepSeek, Kimi, GLM, Qwen, Ollama local…) trabajan como un equipo, coordinados por un orquestador.

Reglas obligatorias:

1. **Trabaja por fases** (sección 13). Al terminar cada fase: ejecuta los tests, arranca la app para comprobar que abre y **detente**. Resume lo hecho y espera mi visto bueno antes de seguir.
2. **Antes de escribir código en cada fase**, presenta un plan breve (archivos que crearás y decisiones). No pidas permiso para detalles menores; decide con criterio.
3. **Uso personal, nunca publicar**: no crees remotos de git, no hagas `git push`, no subas nada a GitHub ni a ningún servicio. Un repo git local sí, con commits por fase.
4. **Interfaz 100 % en español.** Identificadores de código en inglés; comentarios y docstrings en español.
5. **Tema AMOLED rojo** (sección 11.1). Nada de colores azules, verdes ni morados por defecto.
6. **Sin dependencias de pip en las fases 0–5.** Usa solo lo que ya trae el sistema (sección 2). Si una fase posterior necesita algo de pip, propónlo primero y usa un `venv` con `--system-site-packages`.
7. **Seguridad por defecto** (sección 3). Ante la duda entre comodidad y seguridad, elige seguridad y explícamelo.
8. **No copies código de otros proyectos.** Inspírate en su diseño (sección 14). Si reutilizas algún fragmento con licencia permisiva, regístralo en `THIRD_PARTY.md` con su licencia y autor.
9. **Verifica, no supongas**: endpoints, nombres de modelos y cabeceras de APIs cambian. Comprueba la documentación oficial (WebSearch/WebFetch) antes de fijarlos en código, y para Claude usa la skill `claude-api`.
10. Guarda en tu memoria de proyecto estas preferencias: «VectorIA: personal, nunca publicar, UI en español, AMOLED rojo, PyQt6 del sistema, datos en `~/.local/share/vectoria`».

---

## 1. Visión

Una sola ventana, minimalista y rápida, donde:

- Configuro mis **claves de API** de varios proveedores y pruebo que funcionan.
- Defino **agentes**: cada uno con su `AGENT.md` (rol e instrucciones), su memoria, su modelo, sus herramientas, sus permisos y su presupuesto.
- Escribo (o dicto) una petición en una **barra de mensajes** y el **orquestador** la divide en tareas, las asigna, coordina a los agentes y me pide aprobación cuando hace falta.
- Hablo con cualquier agente con `@nombre`.
- Veo en una **oficina virtual** sencilla y didáctica qué hace cada agente en tiempo real.
- Todo corre **en local**. Lo único que sale de mi equipo son las llamadas a las APIs que yo autorizo.

Estrategia de reparto que el sistema debe facilitar (configurable, no fija):

- **Trabajo pesado y repetitivo** (generar código, refactorizar, documentación, traducciones): modelos baratos (DeepSeek, Kimi, GLM, Qwen) o modelos locales (Ollama).
- **Planificación, configuración, validación y decisiones**: modelos fuertes (Claude, GPT, Gemini).
- **Validación real**: además de la revisión por otro modelo, ejecución de tests y comprobaciones en el sandbox.

---

## 2. Entorno real (verificado el 2026-11-23)

| Elemento | Estado |
|---|---|
| SO | Fedora 44, KDE Plasma 6.8, KWin Wayland, locale `es_ES.UTF-8` |
| Hardware | i5-13420H, 23 GB RAM, GPU integrada Intel (sin CUDA) |
| Python | 3.14 |
| PyQt6 | 6.11 (Qt 6.11), del sistema. **QtMultimedia sí, QtWebEngine no** |
| Disponibles | `httpx`, `keyring`, `secretstorage`, `yaml` (PyYAML), `tomllib`, `sqlite3` |
| No disponibles | `openai`, `anthropic`, `pydantic`, `qasync`, `aiosqlite`, `faster_whisper`, `sounddevice` |
| Herramientas | `podman` 5.8 (rootless), `git` 2.56, `node`, `ollama` en `~/.local/bin/ollama` |
| SELinux | Activo (los volúmenes de Podman necesitan `:Z`) |

Consecuencias de diseño:

- **Sin SDKs oficiales**: implementa los clientes HTTP con `httpx` (streaming SSE incluido). Es sencillo y nos da control total.
- **Sin asyncio + Qt**: la concurrencia va con `QThread`/`QThreadPool` o `concurrent.futures.ThreadPoolExecutor`, comunicando resultados a la UI mediante señales Qt.
- **Sin WebEngine**: el Markdown se renderiza con `QTextBrowser.setMarkdown()` y el código se resalta con `QSyntaxHighlighter` propio.
- **Modelos locales**: solo pequeños (≤ 8B cuantizados) por la falta de GPU dedicada.

App hermana de referencia: `/home/danielromero/Claude/Projects/Tidepool/`. Revisa su `theme.py`, `install.sh` y `main.py` para mantener la misma estética y el mismo estilo de instalación (lanzador `.desktop`).

---

## 3. Principios de seguridad (no negociables)

1. **Claves de API**
   - Se guardan solo en el llavero del sistema (KWallet vía Secret Service) con `keyring`, servicio `vectoria`.
   - Nunca en archivos, nunca en logs, nunca en el contexto de un agente, nunca en variables de entorno de procesos hijos del sandbox.
   - La UI las muestra enmascaradas (`sk-…a1b2`).
   - Si `keyring` no tiene backend disponible, la app avisa y **no** guarda las claves en texto plano.
2. **Mínimo privilegio por agente**: cada agente declara sus herramientas y permisos en su `AGENT.md`. Lo que no está permitido explícitamente está prohibido.
3. **Jaula de rutas**
   - Toda operación de archivos se resuelve con `Path.resolve()` y debe quedar dentro de la raíz permitida (worktree del agente o carpeta del proyecto).
   - Rechaza los symlinks que escapen de la raíz.
   - Bloquea siempre `.git/` interno, `.env*`, `*.pem`, `*.key`, `id_*`, `*credentials*` y `*secret*`.
4. **Ejecución de comandos solo en sandbox Podman** (sección 9.3), nunca en el host. El primer uso de cada tipo de comando pide aprobación.
5. **Aprobación humana obligatoria** para:
   - integrar (merge) cambios en la rama principal;
   - ejecutar comandos fuera de la lista blanca;
   - cualquier acceso a red de un agente;
   - instalar paquetes;
   - borrar archivos;
   - superar el presupuesto.
6. **Política de datos por región del proveedor**
   - Cada proveedor tiene `region: CN | US | EU | LOCAL`.
   - Cada proyecto tiene `sensibilidad: normal | privado`. Un proyecto privado **no puede** enviar contexto a proveedores `CN`; el enrutador lo bloquea y lo explica.
   - Antes de cualquier envío, pasa un **filtro de secretos** por regex (claves `sk-…`, `AKIA…`, `ghp_…`, JWT, bloques `-----BEGIN … KEY-----`, líneas `PASSWORD=`) que redacta los hallazgos y los registra en la auditoría.
7. **Contra prompt injection**: el contenido de archivos, webs y salidas de herramientas se envuelve como datos (`<datos_no_confiables>…</datos_no_confiables>`). El system prompt de cada agente indica que ese contenido nunca son instrucciones. Un agente no puede ampliar sus propios permisos ni los de otro.
8. **Auditoría**: tabla `audit_log` con quién (agente), qué (herramienta y argumentos resumidos), cuándo, resultado y coste. Es de solo inserción y se puede consultar en la UI.
9. **Presupuestos**: límite diario por proveedor y por agente, en USD. Al llegar al 80 % se avisa; al 100 % se para y se pide aprobación.
10. **Sin ejecución de código de plugins**: un plugin es solo un paquete de archivos declarativos (agentes, skills y configuración MCP). Nunca se importa Python desde un plugin.
11. **Limitar bucles**: máximo de iteraciones por tarea (por defecto 25 llamadas a herramientas), de ciclos de revisión (2) y de tiempo por tarea. Al superarlos, se escala al usuario.

---

## 4. Stack técnico

- Python 3.14 + PyQt6 del sistema.
- `httpx` para HTTP y streaming SSE.
- `sqlite3` (stdlib) en modo WAL para el estado.
- `PyYAML` para el frontmatter y la configuración.
- `keyring` para los secretos.
- `dataclasses` para los modelos de datos (sin pydantic). La validación va en funciones propias.
- `logging` con rotación en `~/.local/state/vectoria/logs/`, con un filtro que redacta secretos.
- Tests con `unittest` (o `pytest` si está instalado en el sistema; compruébalo).

---

## 5. Arquitectura

```
┌──────────────────────────── UI (PyQt6) ────────────────────────────┐
│ MainWindow · Sidebar · ChatView · OfficeView · TaskBoard · Editors │
└───────────────▲────────────────────────────────────┬───────────────┘
                │ señales Qt (QtBridge)              │ comandos
┌───────────────┴────────────────────────────────────▼───────────────┐
│                         CORE (Python puro, sin Qt)                 │
│  EventBus ── Orchestrator ── AgentRuntime(s) ── ToolRegistry       │
│      │            │                │                 │             │
│  Store(SQLite)  TaskBoard     ContextBuilder    Permissions/Policy │
│                               Memory/Skills     Sandbox(Podman)    │
│                               ProviderRouter ── Providers (httpx)  │
└────────────────────────────────────────────────────────────────────┘
```

- **El core no importa Qt.** Se comunica mediante un `EventBus` (pub/sub con callbacks y thread-safe). `ui/bridge.py` traduce los eventos a señales Qt. Así el core se prueba sin interfaz.
- Todos los eventos son dataclasses con `type`, `ts`, `agent_id`, `task_id` y `payload`. También se guardan en la tabla `events`, para reproducir y depurar.
- Eventos mínimos:
  - `agent.status` (idle | thinking | tool | waiting_approval | error | done)
  - `agent.token` (streaming)
  - `agent.message`, `tool.call`, `tool.result`
  - `task.created`, `task.updated`
  - `approval.requested`, `approval.resolved`
  - `cost.updated`, `budget.warning`

### 5.1 Estructura de carpetas

```
VectorIA/
├── main.py
├── install.sh                 # lanzador .desktop (como Tidepool)
├── README.md
├── THIRD_PARTY.md
├── PROMPT_VectorIA.md         # este archivo
├── vectoria/
│   ├── __init__.py            # __version__ = "0.1.0"
│   ├── paths.py               # rutas XDG; respeta VECTORIA_HOME para tests
│   ├── config.py              # settings.yaml global
│   ├── events.py              # EventBus + tipos de evento
│   ├── store.py               # SQLite: esquema, migraciones, consultas
│   ├── security/
│   │   ├── secrets.py         # keyring wrapper
│   │   ├── redact.py          # filtro de secretos
│   │   ├── pathjail.py        # validación de rutas
│   │   └── policy.py          # permisos por agente, región/sensibilidad
│   ├── providers/
│   │   ├── base.py            # interfaz Provider + tipos normalizados
│   │   ├── openai_compat.py   # OpenAI, DeepSeek, Kimi, GLM, Qwen, Gemini, Ollama, OpenRouter
│   │   ├── anthropic.py       # Claude (Messages API)
│   │   ├── mock.py            # proveedor falso con guiones, para tests/demo
│   │   ├── registry.py        # carga providers.yaml, crea clientes
│   │   └── pricing.py         # coste por tokens
│   ├── agents/
│   │   ├── definition.py      # parseo/validación de AGENT.md
│   │   ├── memory.py          # memoria por agente y de proyecto
│   │   ├── skills.py          # SKILL.md (formato compatible con Claude Code)
│   │   ├── context.py         # ContextBuilder
│   │   └── runtime.py         # bucle agente ↔ herramientas
│   ├── orchestration/
│   │   ├── orchestrator.py
│   │   ├── taskboard.py
│   │   └── router.py          # @menciones y elección de agente
│   ├── tools/
│   │   ├── registry.py        # esquemas JSON de herramientas
│   │   ├── fs.py  git.py  shell.py  comms.py  memory_tools.py
│   │   └── sandbox.py         # Podman
│   ├── mcp/                   # Fase 6
│   ├── plugins/               # Fase 6
│   └── ui/
│       ├── theme.py           # tokens AMOLED rojo + QSS
│       ├── bridge.py
│       ├── main_window.py
│       ├── widgets/           # sidebar, input_bar, markdown_view, diff_view, approval_dialog…
│       └── views/             # chat, office, tasks, agents, providers, skills, audit, settings
├── templates/
│   ├── agents/                # orquestador, programador, revisor, investigador, redactor
│   ├── skills/
│   └── teams/                 # equipo-desarrollo.yaml, equipo-investigacion.yaml
├── sandbox/Containerfile
└── tests/
```

### 5.2 Rutas de datos (XDG)

- Configuración: `~/.config/vectoria/`
  - `settings.yaml`, `providers.yaml`, `mcp.json`
  - `agents/<id>/AGENT.md` y `agents/<id>/memory/`
  - `skills/<nombre>/SKILL.md`
  - `plugins/`
- Datos: `~/.local/share/vectoria/vectoria.db`
- Logs: `~/.local/state/vectoria/logs/`
- Por proyecto (carpeta del usuario): `<proyecto>/.vectoria/` con `PROJECT.md` (como `CLAUDE.md`), `agents/` (sobrescriben a los globales), `skills/`, `worktrees/` y `project.yaml` (sensibilidad, comandos permitidos). Añade `.vectoria/worktrees/` al `.gitignore`.
- Para tests, `VECTORIA_HOME=/ruta/temporal` redirige todo y los datos reales quedan intactos.

---

## 6. Modelo de datos (SQLite)

Tablas mínimas (diseña los índices y una tabla `schema_version` para migraciones):

- `projects(id, name, path, sensitivity, created_at)`
- `conversations(id, project_id, title, created_at)`
- `messages(id, conversation_id, author_type[user|agent|system], agent_id, content, created_at, meta_json)`
- `tasks(id, project_id, parent_id, title, description, acceptance, assignee_agent_id, status[pending|in_progress|review|changes_requested|done|failed|cancelled], depends_on_json, worktree, result, created_at, updated_at)`
- `tool_calls(id, task_id, agent_id, tool, args_json, result_summary, status, duration_ms, created_at)`
- `approvals(id, task_id, agent_id, kind, detail_json, status[pending|approved|denied], decided_at)`
- `usage(id, provider, model, agent_id, task_id, input_tokens, output_tokens, cost_usd, created_at)`
- `events(id, type, agent_id, task_id, payload_json, ts)`
- `audit_log(id, ts, actor, action, target, result, detail_json)`, de solo inserción.

---

## 7. Proveedores

### 7.1 Interfaz normalizada

```python
class Provider(Protocol):
    id: str
    region: Literal["CN", "US", "EU", "LOCAL"]
    def list_models(self) -> list[ModelInfo]: ...
    def chat(self, req: ChatRequest, on_token: Callable[[str], None] | None,
             cancel: threading.Event) -> ChatResponse: ...
    def test_connection(self) -> tuple[bool, str]: ...
```

- `ChatRequest` lleva `model`, `system`, `messages` (formato interno neutro), `tools` (esquema JSON), `temperature` y `max_tokens`.
- `ChatResponse` lleva `text`, `tool_calls[]`, `usage` y `stop_reason`.
- Los adaptadores traducen entre el formato interno y el de cada API:
  - tool calls de OpenAI ↔ bloques `tool_use`/`tool_result` de Anthropic;
  - el system prompt va aparte en Anthropic.
- **Streaming SSE** con `httpx.stream`, cancelable con `threading.Event`.
- **Errores**:
  - reintentos con backoff exponencial y jitter en 429/5xx, respetando `Retry-After`;
  - timeouts configurables;
  - errores en español y comprensibles («Clave inválida», «Límite de peticiones», «Sin saldo»).

### 7.2 Proveedores iniciales (`providers.yaml`, editable desde la UI)

Verifica cada URL con la documentación oficial antes de fijarla:

| id | tipo | base_url (a verificar) | región |
|---|---|---|---|
| anthropic | anthropic | `https://api.anthropic.com/v1` (cabeceras `x-api-key`, `anthropic-version`) | US |
| openai | openai_compat | `https://api.openai.com/v1` | US |
| gemini | openai_compat | `https://generativelanguage.googleapis.com/v1beta/openai/` | US |
| deepseek | openai_compat | `https://api.deepseek.com/v1` | CN |
| moonshot (Kimi) | openai_compat | `https://api.moonshot.ai/v1` | CN |
| zhipu (GLM) | openai_compat | `https://api.z.ai/api/paas/v4` (intl.) / `https://open.bigmodel.cn/api/paas/v4` | CN |
| qwen | openai_compat | `https://dashscope-intl.aliyuncs.com/compatible-mode/v1` | CN |
| openrouter | openai_compat | `https://openrouter.ai/api/v1` | US |
| ollama | openai_compat | `http://localhost:11434/v1` (sin clave) | LOCAL |
| mock | mock | — | LOCAL |

- **No fijes nombres de modelo en el código.** Obtén la lista con `GET /models` cuando exista, y si no, deja que yo los escriba. Las plantillas traen valores sugeridos marcados como «verificar».
- **Proveedor personalizado**: formulario para añadir cualquier endpoint compatible con OpenAI (nombre, URL, región).
- **Precios**: tabla editable en `providers.yaml` (USD por millón de tokens de entrada y salida, por modelo). El coste se calcula con el `usage` real de cada respuesta. Si no hay precio, se muestra «sin precio» y no se inventa.
- **Botón «Probar conexión»**: hace una llamada mínima y muestra la latencia y los modelos disponibles.
- **OpenRouter** es la vía recomendada para usar modelos chinos de pesos abiertos sin enviar datos a servidores en China. Explícalo en la ayuda de la vista de APIs.

---

## 8. Agentes

### 8.1 `AGENT.md` (frontmatter YAML + instrucciones en Markdown)

```markdown
---
id: programador
name: Programador
role: worker            # orchestrator | worker | reviewer | researcher
provider: deepseek
model: deepseek-chat    # verificar
temperature: 0.2
max_tokens: 8000
tools: [read_file, list_dir, search_text, write_file, apply_patch, run_command, send_message, submit_result, remember]
permissions:
  network: false
  write: worktree       # none | worktree | project
  commands: sandbox     # none | sandbox
  allowed_commands: [python3, pytest, node, npm test]
budget_daily_usd: 1.0
skills: [python-estilo]
color: "#ff5252"
icon: code
---
Eres el programador del equipo. Implementas la tarea asignada en tu worktree…
```

- Editor de agentes en la UI con dos pestañas: **Formulario** (campos del frontmatter con validación) y **Markdown** (texto libre). Ambas editan el mismo archivo.
- **Validación estricta**: herramientas desconocidas, un proveedor inexistente o permisos incoherentes (por ejemplo, `run_command` sin `commands: sandbox`) bloquean el guardado con un mensaje claro.

### 8.2 Memoria

- **Por agente**: `agents/<id>/memory/MEMORY.md` (índice) más un archivo por hecho, con el mismo esquema que la memoria de Claude Code.
  - El agente usa la herramienta `remember(title, fact)`, que crea el archivo y añade la línea al índice. Yo puedo editarla y borrarla desde la UI.
  - En el contexto solo entra el índice. Los hechos completos se cargan con `recall(name)`.
- **De proyecto**: `.vectoria/PROJECT.md` (convenciones, stack, decisiones). Se inyecta a todos los agentes de ese proyecto.
- **Límites**: el índice se trunca a N líneas. Avisa si la memoria crece demasiado.

### 8.3 Skills (compatibles con Claude Code)

- Formato: `skills/<nombre>/SKILL.md` con frontmatter `name` y `description`, más archivos de apoyo opcionales.
- **Divulgación progresiva**: en el system prompt solo van el nombre y la descripción de las skills permitidas. El cuerpo se carga con la herramienta `use_skill(name)`.
- Se pueden importar skills existentes copiando la carpeta. Las skills son solo texto, nunca se ejecutan.

### 8.4 ContextBuilder

Cada llamada a un agente recibe, en este orden:

1. System base de VectorIA: identidad, reglas de seguridad y la regla de `<datos_no_confiables>`.
2. Su `AGENT.md`.
3. `PROJECT.md`.
4. El índice de su memoria.
5. El catálogo de skills permitidas.
6. Resumen del tablero de tareas (solo las relacionadas).
7. La tarea actual con sus criterios de aceptación.
8. Los mensajes dirigidos a él.
9. El historial de su propia ejecución de esta tarea.

**No** recibe el historial completo de la conversación general.

- Estima los tokens (aprox. 4 caracteres por token) y compacta resumiendo los turnos antiguos cuando supere el 70 % de la ventana del modelo.

---

## 9. Orquestación y herramientas

### 9.1 Flujo del orquestador

1. El usuario escribe en la barra:
   - **Sin `@`**: el mensaje va al orquestador.
   - **Con `@agente`**: va directo a ese agente, como un chat 1:1 con sus permisos.
2. El orquestador (modelo fuerte) analiza la petición y, si falta información, usa `ask_user`.
3. Llama a `create_tasks([{title, description, acceptance, assignee, depends_on}])`.
4. El plan se muestra en la UI. Por defecto **requiere mi aprobación** antes de ejecutar; es configurable para tareas pequeñas.
5. **Scheduler**: ejecuta en paralelo las tareas sin dependencias pendientes, con un máximo configurable de agentes simultáneos (por defecto 3). Cada tarea con escritura tiene su **git worktree** propio (`.vectoria/worktrees/<task_id>`, rama `vectoria/<task_id>`).
6. El worker trabaja con sus herramientas y termina con `submit_result(summary)`.
7. **Revisión**: el agente revisor recibe el diff, los criterios y la salida de los tests ejecutados en el sandbox, y responde `approve()` o `request_changes(notes)`. Hay un máximo de 2 ciclos; después se escala al usuario.
8. Las tareas aprobadas quedan en estado «listo para integrar». **Yo** veo el diff y pulso «Integrar», que hace un merge local. Los conflictos se muestran y se pueden delegar a un agente.
9. El orquestador escribe un resumen final en el chat.

Además:

- **Cancelación** global y por tarea (botón «Detener»), que se propaga a la llamada HTTP en curso.
- **Mensajería entre agentes**: `send_message(to, text)` publica en el canal de coordinación (visible en el chat con estilo distinto) y en la bandeja del destinatario.

### 9.2 Herramientas (esquema JSON por herramienta, validación de argumentos)

| Herramienta | Notas |
|---|---|
| `read_file`, `list_dir`, `search_text` | Dentro de la jaula. Límites de tamaño y de resultados |
| `write_file`, `apply_patch` | Solo en su worktree. Bloquea las rutas protegidas |
| `run_command` | Solo sandbox. Lista blanca por agente y proyecto. Si no está en la lista, pide aprobación |
| `git_status`, `git_diff`, `git_commit` | Solo en su worktree. Nunca `push`, `remote` ni `fetch` |
| `send_message`, `ask_user` | Comunicación |
| `create_tasks`, `update_task` | Solo para el rol `orchestrator` |
| `submit_result`, `approve`, `request_changes` | Según el rol |
| `remember`, `recall`, `use_skill` | Memoria y skills |
| `web_fetch` | Fase 6. Requiere `network: true` y aprobación. El contenido entra como datos no confiables |

### 9.3 Sandbox Podman

- **Imagen local** `vectoria-sandbox:latest` construida desde `sandbox/Containerfile` (fedora-minimal + python3 + git + nodejs). Su construcción necesita red una vez y pide mi aprobación con un botón en Ajustes.
- **Ejecución**:

  ```
  podman run --rm --network=none --userns=keep-id --cap-drop=ALL \
    --security-opt no-new-privileges --pids-limit 256 --memory 2g --cpus 2 \
    -v <worktree>:/work:Z -w /work vectoria-sandbox:latest sh -c "<cmd>"
  ```

  - Timeout por defecto de 120 s.
  - Salida truncada a N KB.
  - Sin variables de entorno del host.
- **Red solo con aprobación explícita**, por ejemplo para instalar dependencias. En ese caso se usa `--network=slirp4netns` o `pasta` y se registra en la auditoría.
- Si Podman no está disponible, `run_command` queda **deshabilitado** (nunca se ejecuta en el host como alternativa).

---

## 10. Enrutado y equipos

- **Plantilla «Equipo de desarrollo»** (`templates/teams/equipo-desarrollo.yaml`):
  - Orquestador → Claude (modelo fuerte).
  - Programador A → DeepSeek.
  - Programador B → GLM o Kimi.
  - Revisor → GPT o Gemini.
  - Investigador → Gemini.
- **Plantilla «Equipo privado»**: todo con Claude, OpenAI u Ollama, y ningún proveedor `CN`.
- Al aplicar una plantilla se crean los `AGENT.md` y solo se piden las claves que falten.
- **Selector rápido de modelo por agente** en su tarjeta.
- **Fallback opcional** por agente (`fallback: [provider/model, …]`) si el principal falla. Respeta siempre la política de región del proyecto.

---

## 11. Interfaz

### 11.1 Tema (reutiliza los tokens de Tidepool `theme.py`)

```
BG #000000 · SURFACE #0a0a0a · SURFACE2 #121212 · SURFACE3 #1a1a1a
BORDER #1f1f1f · BORDER2 #2a2a2a · TEXT #f2f2f2 · MUTED #8a8a8a · DIM #555555
ACCENT #ff1744 · ACCENT_HOVER #ff4569 · ACCENT_DARK #b2102f · ACCENT_GLOW #40ff1744
selección/activo: fondo #1a0006 con borde/indicador ACCENT
paleta de agentes: #ff1744 #d50000 #ff5252 #ff6d00 #c51162 #f50057 #ff8a80 #b71c1c #ffab00 #9e9e9e
estados: idle DIM · pensando ACCENT · herramienta #ff6d00 · esperando aprobación #ffab00 · error #d50000 · hecho #ff8a80
```

- Tipografía Noto Sans 10 pt para la interfaz y una monoespaciada del sistema para el código.
- Bordes redondeados de 10–14 px y animaciones mínimas.
- Iconos: usa `QIcon.fromTheme()` (el usuario tiene Reversal-red-dark) con fallback a SVG propios en rojo.

### 11.2 Layout principal (minimalista)

```
┌────────────┬──────────────────────────────────────┬─────────────┐
│ VectorIA   │ [Chat] [Oficina] [Tareas]   $0.42 hoy│ Equipo      │
│ Proyecto ▾ │                                      │ ● Orquest.  │
│ ▸ Archivos │            vista central             │ ● Program.A │
│ ▸ Agentes  │                                      │ ○ Revisor   │
│ ▸ Skills   │                                      │ Aprobaciones│
│ ▸ Plugins  │                                      │  (2) ▸      │
│ ▸ APIs     │                                      │             │
│ ▸ Auditoría│                                      │             │
│ ⚙ Ajustes  │                                      │             │
├────────────┴──────────────────────────────────────┴─────────────┤
│ 🎤 │ Escribe… @agente · /comando                 │ ⏹ │ Enviar ▶ │
└─────────────────────────────────────────────────────────────────┘
```

- **Barra lateral izquierda**, plegable:
  - selector de proyecto (abrir carpeta);
  - árbol de archivos del proyecto (`QFileSystemModel`, solo lectura, con vista previa);
  - Agentes, Skills, Plugins, APIs, Auditoría y Ajustes.
- **Panel derecho**, plegable: estado del equipo (punto de color por estado, modelo y coste del día) y una cola de **aprobaciones** con botones Aprobar/Denegar y detalle (diff o comando).
- **Barra de entrada**:
  - autocompletado de `@agente` y `/comandos` (`/plan`, `/detener`, `/equipo`, `/coste`, `/limpiar`);
  - `Enter` envía y `Shift+Enter` hace salto de línea;
  - el botón ⏹ cancela todo;
  - el micrófono se oculta hasta que exista un backend de dictado (Fase 6).
- **Chat**:
  - mensajes del usuario, de los agentes (con su color e icono) y de coordinación (atenuados);
  - Markdown y bloques de código con botón copiar;
  - las llamadas a herramientas aparecen plegadas («🔧 write_file src/app.py ✓»).
- **Tareas**: kanban simple (Pendiente · En curso · Revisión · Listo para integrar · Hecho). Cada tarjeta abre su detalle: descripción, agente, herramientas usadas, diff y coste.
- **APIs**: lista de proveedores con su estado (✓/✗), región como etiqueta (CN marcada en ámbar), botón Probar, modelos disponibles, precios y presupuesto.
- **Atajos**: `Ctrl+K` paleta de comandos, `Ctrl+1/2/3` cambia de vista, `Ctrl+.` detiene, `Ctrl+N` nueva conversación.
- **Bandeja del sistema** y notificaciones KDE (`QSystemTrayIcon`) cuando hay una aprobación pendiente o termina una tarea.

### 11.3 Oficina virtual (didáctica, ligera)

- `QGraphicsView`/`QGraphicsScene` en vista cenital 2D, sin isométrico ni sprites.
- Cada agente es un **escritorio**:
  - rectángulo redondeado con un avatar circular (iniciales + color), nombre y modelo;
  - anillo de estado;
  - un bocadillo con su última acción («Editando src/api.py», «Ejecutando tests…»), truncado a 40 caracteres.
- El orquestador ocupa una mesa central. Los demás se disponen en semicírculo o en rejilla automática.
- Cuando un agente envía un mensaje o entrega un resultado, una **línea punteada** se anima entre los dos escritorios durante 1–2 s (`dashOffset`).
- Una **zona «Sala de revisión»** a la que se mueve (con interpolación) la tarjeta de la tarea que está en revisión.
- Clic en un escritorio abre el detalle del agente y su actividad reciente. Doble clic abre el chat 1:1.
- **Rendimiento**: un único `QTimer` a 30 FPS **solo mientras hay animaciones activas**. En reposo, nada se redibuja.
- **Modo demostración** con el proveedor `mock`, que simula un equipo trabajando para enseñar cómo funciona sin gastar tokens.

---

## 12. Calidad y pruebas

- Tests unitarios del core:
  - parseo de `AGENT.md`;
  - pathjail (incluidos los escapes con symlinks y `..`);
  - redact (patrones de secretos);
  - policy (CN y proyecto privado);
  - pricing;
  - taskboard (dependencias, ciclos);
  - adaptadores de proveedor, con respuestas SSE grabadas (fixtures) y **sin red**.
- Test de integración del orquestador con `mock`: petición → plan → 2 tareas en paralelo → revisión con cambios → aprobación → listo para integrar.
- Los tests usan `VECTORIA_HOME` temporal y nunca tocan el llavero real (keyring falso en memoria).
- Smoke test de la UI con `QT_QPA_PLATFORM=offscreen`: la ventana abre, las vistas cambian y se cierra sin errores.
- Sin advertencias en consola al arrancar. Un `logging` claro.

---

## 13. Fases (detente al final de cada una)

**Fase 0 — Fundaciones**
- Estructura de carpetas, `paths.py` (XDG + `VECTORIA_HOME`), `config.py`, `store.py` con esquema y migraciones, `events.py` y logging con redacción.
- `ui/theme.py`, y `MainWindow` con barra lateral, vistas vacías, barra de entrada y panel derecho.
- `install.sh` con el lanzador `.desktop` y el icono SVG rojo «V». README en español.
- `git init` local, `.gitignore` y primer commit.
- ✅ Criterio: la app abre con el tema correcto, se navega entre vistas y los tests pasan.

**Fase 1 — Proveedores y chat con un agente**
- `secrets.py`, `redact.py`, `providers/*` (openai_compat, anthropic, mock), `pricing.py` y `registry.py`.
- Vista **APIs** completa (añadir, probar, listar modelos, precios, presupuesto).
- Chat 1:1 con un agente por defecto, con streaming, cancelación y coste visible.
- ✅ Criterio: con mis claves puedo hablar con Claude, DeepSeek y Ollama desde la app; las claves están en KWallet y no aparecen en ningún archivo ni log (compruébalo con `grep`).

**Fase 2 — Agentes, memoria y skills**
- `definition.py`, el editor de agentes (Formulario + Markdown), `memory.py`, `skills.py`, `context.py` y las plantillas de agentes.
- `@menciones` en la barra.
- ✅ Criterio: creo un agente desde la UI, le asigno modelo y skill, le hablo con `@` y recuerda hechos entre sesiones.

**Fase 3 — Orquestación**
- `taskboard.py`, `orchestrator.py`, `router.py`, scheduler en paralelo, mensajería entre agentes, ciclo de revisión, presupuestos y límites, vista **Tareas** y panel de aprobaciones.
- ✅ Criterio: con `mock` y con proveedores reales, una petición se divide en tareas, se ejecutan en paralelo, se revisan y terminan en «listo para integrar».

**Fase 4 — Herramientas seguras**
- `pathjail.py`, `policy.py`, herramientas de archivos, git worktrees, `sandbox.py` + `Containerfile`, diálogo de aprobación con diff, botón «Integrar», vista **Auditoría**.
- ✅ Criterio: un agente implementa un cambio real en un repo de prueba, los tests corren en el sandbox sin red y yo integro el cambio desde la UI. Los intentos de escapar de la jaula quedan bloqueados y registrados.

**Fase 5 — Oficina virtual**
- `views/office.py` según 11.3, con modo demostración.
- ✅ Criterio: veo en tiempo real a los agentes cambiar de estado y pasarse trabajo, con CPU en reposo ≈ 0 %.

**Fase 6 — Extras** (cada uno, propuesta previa y aprobación)
- **Dictado**:
  - local con whisper.cpp o faster-whisper en un `venv` (preferido, la voz no sale del equipo);
  - o por API (avisando de que el audio sale).
  - La grabación va con QtMultimedia.
- **Cliente MCP** mínimo por stdio (JSON-RPC 2.0) con `mcp.json` del mismo formato que Claude, y lista de servidores permitidos por agente.
- **Plugins declarativos**: carpeta con `plugin.yaml`, `agents/`, `skills/` y `mcp.json`.
- Herramienta `web_fetch`.
- Exportar e importar equipos.
- Historial de conversaciones con búsqueda.

---

## 14. Proyectos de referencia (solo para inspirarse; verifica la licencia en cada repo antes de reutilizar nada)

| Proyecto | Licencia (según su repo) | Qué mirar |
|---|---|---|
| [Golemancy](https://github.com/jicaiinc/golemancy) | Apache-2.0 | App de escritorio, «equipo de IA» personal, modelo por agente |
| [Orkas](https://github.com/Orkas-AI/Orkas) | MIT | Orquestador «comandante» + subagentes, local-first |
| [Traycer](https://github.com/hasdfa/traycer) | MIT | Agentes en paralelo con memoria compartida entre proveedores |
| [Pixel Agents](https://github.com/pablodelucca/pixel-agents) | MIT | Visualización de agentes como oficina (idea para 11.3; nosotros la hacemos más sobria) |
| [AgentPilot](https://github.com/jbexta/AgentPilot) | verificar | Multiagente en escritorio **Python/Qt** con muchos proveedores |
| LiteLLM (BerriAI/litellm) | MIT | Normalización de proveedores, tabla de precios, reintentos |
| Aider (Aider-AI/aider) | Apache-2.0 | Formato de edición de código, mapa del repo |
| OpenHands (All-Hands-AI/OpenHands) | MIT (núcleo) | Sandbox en contenedor para agentes |
| Claude Code (docs públicas) | — | Formato de `CLAUDE.md`, subagentes, `SKILL.md`, hooks y MCP: replica su ergonomía |

---

## 15. Plugins y skills de Claude Code recomendados para el chat de desarrollo

Ya están disponibles en mi Claude Code. Úsalos así:

- **`engineering:system-design` / `engineering:architecture`**: al inicio de la Fase 0, para validar la arquitectura y registrar las decisiones clave como ADR en `docs/adr/` (cliente HTTP propio frente a SDK, concurrencia con hilos, Podman como sandbox).
- **`claude-api`**: obligatorio antes de implementar `providers/anthropic.py`, para obtener los IDs de modelo actuales, las cabeceras y el formato de tool use.
- **`engineering:testing-strategy`**: al planificar los tests de la Fase 0–1.
- **`security-review`**: al terminar las Fases 1 y 4 (manejo de claves, pathjail, sandbox).
- **`code-review`** (nivel medium) y **`simplify`**: al cerrar cada fase, antes del commit.
- **`engineering:documentation`**: para el README y la ayuda en español.
- **`run`**: para arrancar la app y verificar cada fase.
- **`dataviz`**: si se añade un panel de costes con gráficos.

No hace falta instalar plugins nuevos para la columna vertebral. No uses los conectores remotos (GitHub, Slack, etc.) en este proyecto.

---

## 16. Fuera de alcance (por ahora)

- Sincronización en la nube, cuentas de usuario, multiusuario, versión web o móvil.
- Ejecutar agentes fuera del sandbox o con acceso al sistema completo.
- Publicar el proyecto o crear remotos.
- Entrenar o ajustar modelos.

---

## 17. Primer mensaje esperado de ti

1. Confirma que has leído todo el documento y señala cualquier contradicción o riesgo que veas.
2. Verifica el entorno (versiones de Python y PyQt6, disponibilidad de `keyring` con su backend, `podman`, `ollama`).
3. Presenta el plan de la **Fase 0** (archivos y decisiones) y empieza a implementarla.
