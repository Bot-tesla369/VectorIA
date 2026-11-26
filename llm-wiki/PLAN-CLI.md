# Plan · Claude Code y Codex dentro de VectorIA (sin API)

Decisión de Daniel (D-028, 2026-11-25). Objetivo: escribir en el chat
`@claude crea un plan y valida lo que ejecute @chatgpt` y ver la cadena completa en Chat y
Oficina, usando los planes Claude Pro y ChatGPT Plus. Sin claves de API. Consume cuota de los planes; el estado de facturación depende de la cuenta.

## Implementación · Codex · 2026-11-26

C1–C4 implementadas en `ca3ea59`; pruebas con procesos simulados y UI offscreen correctas. **Piloto real
pendiente**, por lo que aún no se declara validado para uso habitual.

| Fase | Resultado actual |
|---|---|
| C1 | `@claude`, texto incremental por líneas, errores y cancelación |
| C2 | Consola (`Ctrl+4`), filtro por agente, máximo 1000 líneas, eventos efímeros redactados |
| C3 | `@chatgpt` mediante `codex exec --json`, sesión ChatGPT y sandbox nativo de solo lectura |
| C4 | Una tarea por cadena, aprobación obligatoria, worktree, revisión de Claude y merge humano |

**Ajuste de implementación para conservar REGLAS:** un sandbox Codex de solo lectura permite
comandos de lectura en el equipo; no cumple por sí solo «comandos solo en Podman». Por eso
ambos CLI actúan como backends de texto, con sus herramientas nativas deshabilitadas. Se
inician en una carpeta temporal vacía, sin configuración ejecutable del proyecto, y solicitan
herramientas con `VECTORIA_TOOL {"name":…, "arguments":…}`. El catálogo, permisos, jaula de
rutas, aprobación y ejecución pertenecen al `AgentRuntime` existente. Los comandos solicitados
van a Podman y las escrituras al worktree. No se ha añadido un permiso para shell en el host.

La continuidad usa el historial de la conversación, **compartido** (Claude, 2026-11-26): los
turnos propios con su rol y lo hablado con otros agentes, envuelto como datos no confiables,
delante del siguiente mensaje. **Sin `--resume`** ni persistencia de sesiones CLI. Modelo y
esfuerzo: selector del chat, `/modelo` y `/esfuerzo` (campo `effort` en `AGENT.md`). Evita mezclar contextos o permisos y cargar
configuraciones anteriores, pero vuelve a enviar contexto y consume cuota. Claude no ejecuta
herramientas nativas de lectura: usa `read_file`, `list_dir` y `search_text` de VectorIA.
El veredicto también usa las herramientas existentes `approve`/`request_changes`, en lugar de
interpretar palabras como APROBADO en texto libre. Tras dos revisiones negativas se escala.

Ambos ejecutables están disponibles: Claude Code **2.1.332** y Codex
**0.171.0-alpha.13.2**. Se contrastaron `--help`, `codex exec --help` y los comandos oficiales
de estado: Claude autenticado con `claude.ai`/Pro; Codex con ChatGPT. No se leyeron ni copiaron
archivos de credenciales. Fedora 45 KDE, Python real de la sesión **3.15.2**.

- `providers/cli.py`: stdin temporal, entorno con lista positiva, comprobación de sesión
  por plan, JSONL incremental, entrada ≤2 MiB, salida total ≤1 MiB, 300 s por llamada
  (configurable 1–1800), muerte del grupo de procesos y errores sin fallback automático.
- Claude: `--restricted --safe-mode --tools "" --strict-mcp-config`, sin permisos automáticos.
  Codex: `--no-daemon`, `--ignore-user-config --ignore-rules --ephemeral`, login forzado ChatGPT,
  sin shell/unified_exec/apps/hooks/subagentes/plugins. No hay banderas de bypass.
- `max_tokens` del agente no fija el límite nativo del CLI. Se aplican los límites anteriores.
- `cli.output` no persiste; respuestas y auditoría de herramientas mantienen el comportamiento
  habitual de VectorIA. Consola muestra texto plano y no ejecuta comandos escritos en ella.
- La aprobación muestra descripción completa y criterios. Solo `/cadena @claude @chatgpt …`
  o la combinación literal de menciones + plan + validación inicia el flujo; no se interpreta
  libremente una conversación entre agentes. El resumen final es determinista, sin API extra.

### Comprobaciones y pasos indispensables

Suite final: **227 pruebas, OK (1 omitida: imagen Podman ausente)**; 13 pruebas nuevas CLI.
Arranque y cierre con datos temporales, plantillas CLI y enlaces locales comprobados.

Las pruebas nuevas usan `tests/fixtures/fake_cli.py`, nunca cuentas reales: texto y uso,
redacción entre fragmentos, entorno sin claves, directorio aislado, errores, JSON inválido,
salida excesiva, cancelación y timeout sin descendientes activos; cadena completa con cambios,
aprobación y merge en un repo temporal. Navegación, filtro y límite de Consola comprobados
con Qt offscreen; captura inspeccionada. Esto **no prueba** los permisos efectivos del CLI
real ni su obediencia al protocolo de herramientas: el piloto sigue pendiente.

1. Reiniciar VectorIA: instala las nuevas plantillas si faltan, sin sobrescribir agentes.
2. Abrir una carpeta y enviar una pregunta corta a cada agente. No hace falta instalar los
   CLI en este equipo según la detección actual. Si caduca la sesión, entrar a mano en el CLI.
3. En un repo desechable con un commit, ejecutar `/cadena @claude @chatgpt …`, aprobar el plan,
   comprobar diff, revisión, Oficina y Consola y probar `Ctrl+.` en KDE.
4. Para ejecutar comandos/tests, construir la imagen de **Ajustes → Sandbox** con permiso de
   Daniel; sin ella esas acciones se deniegan, aunque el chat y la escritura por herramientas
   puedan funcionar. Ninguna imagen se construyó durante este trabajo.

El plan original de fases se conserva debajo como referencia; los detalles anteriores
describen el código entregado y sus diferencias deliberadas.

## Idea original
VectorIA ejecuta los programas oficiales en modo sin pantalla (`claude -p`, `codex exec`) con
la sesión ya iniciada de Daniel y lee su salida. No se interpreta una terminal visible: el
panel **Consola** solo muestra lo que hacen.

## Reglas de esta extensión
- Nunca leer, copiar ni mover credenciales (`~/.claude`, `~/.codex/auth.json`). Daniel inicia
  sesión a mano una vez en cada programa.
- Quitar `ANTHROPIC_API_KEY`, `OPENAI_API_KEY` y similares del entorno del proceso: si existen,
  facturarían por API en vez de usar el plan.
- Prohibido `--dangerously-skip-permissions` o equivalentes. Sin aprobaciones automáticas.
- Cada llamada: tiempo máximo, salida acotada (reutilizar `tools/sandbox.BoundedOutput` y
  `_capture`) y `Ctrl+.` mata el grupo de procesos.
- Proyecto privado: ambos son proveedores `US`; vale la política actual (`enforce_policy`).
- Gemini con AI Pro queda fuera: sus términos prohíben usar su sesión desde otro programa.
- Flags exactos: confirmar con `claude --help` y `codex exec --help` antes de fijarlos; no
  inventar opciones.

## Fases
| # | Qué | Quién | Hecho cuando |
|---|---|---|---|
| C1 | Agente `@claude` en solo lectura | Claude | Pregunta en el chat → respuesta con streaming; cancelar funciona |
| C2 | Panel **Consola** | ChatGPT | Se ven en vivo los eventos de cada agente CLI |
| C3 | Agente `@chatgpt` (Codex) | Claude, tras instalar Daniel | Igual que C1, con Codex |
| C4 | Cadena plan → ejecuta → valida | ChatGPT | Una tarea de prueba termina en «Listo para integrar» |

### C1 · `@claude` (proveedor `claude-cli`)
- Nuevo `vectoria/providers/cli.py`: clase `CliProvider(Provider)`; `chat()` lanza
  `claude -p --output-format stream-json` (comprobar si exige `--verbose`) con el mensaje por
  stdin, `cwd` = carpeta del proyecto, y convierte los eventos en `on_token` / `ChatResponse`.
- Herramientas propias de Claude Code limitadas a lectura (`--tools` / `--allowedTools` con
  lectura y búsqueda). VectorIA no le pasa sus herramientas.
- Continuidad: guardar el `session_id` por conversación y agente; siguiente turno con
  `--resume <id>`.
- Registro: entrada `claude-cli` en `providers/registry.py` (`type: cli`, `needs_key: false`,
  región `US`, sin precio → coste «sin precio»). Plantilla `templates/agents/claude.md`.
- Errores en español: no instalado, sesión no iniciada, límite del plan alcanzado (mostrar el
  texto del programa, sin reintentar).

### C2 · Consola
- `ui/views/console.py`: pestaña junto a Chat/Oficina/Tareas, un desplegable por agente, texto
  plano con los eventos (lecturas, comandos propuestos, respuesta). Límite de líneas en memoria.
- Los eventos llegan por el `EventBus` (nuevo tipo `cli.output`), nunca se guardan con secretos
  (`redact`).

### C3 · `@chatgpt` (proveedor `codex-cli`)
- Daniel instala Codex y ejecuta `codex` una vez para iniciar sesión con Plus.
- Mismo `CliProvider` con perfil Codex: `codex exec` en modo solo lectura primero; salida JSON si
  existe (verificar).
- Escritura (para C4): solo en el worktree de la tarea (`tools/git.Worktrees`), nunca en la
  carpeta del proyecto.

### C4 · Cadena
- Disparador: mensaje con dos menciones y verbo de plan/validación, o `/cadena @claude @chatgpt
  <petición>`. Sin interpretación libre.
- Pasos, reutilizando `TaskBoard` y Aprobaciones:
  1. `@claude` devuelve un plan breve con criterios de aceptación.
  2. Daniel aprueba el plan (panel de aprobaciones).
  3. `@chatgpt` lo ejecuta en el worktree.
  4. `@claude` revisa el diff y la salida: `APROBADO` o `CAMBIOS: …` (formato fijo al final).
  5. Máximo 2 rondas de cambios; después pregunta a Daniel.
  6. «Listo para integrar» → botón **Integrar** (merge local, como hoy).
- Oficina: cada paso anima el traspaso entre los dos escritorios.

## Pruebas (sin red ni cupos reales)
- `tests/fixtures/fake_claude.py` y `fake_codex.py` que imitan la salida JSON documentada.
- Casos: respuesta normal, streaming, `--resume`, cancelación sin procesos vivos, salida enorme,
  programa ausente, sesión no iniciada, variables de API eliminadas del entorno, cadena completa
  con una ronda de cambios.
- Prueba real: solo Daniel, con una pregunta corta, al cerrar cada fase.

## Fuera de alcance
Terminal interactiva incrustada, Gemini por suscripción, ejecución en paralelo de la cadena,
modelos distintos por paso.
