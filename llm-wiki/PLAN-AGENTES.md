# Plan · Agentes de API y terminal, continuidad del chat y kitty

T-040 · 26 de noviembre de 2026 · Para GPT-6.2 Sol, esfuerzo alto. Empieza por
[ESTADO](ESTADO.md), [REGLAS](REGLAS.md) y la implementación vigente de [PLAN-CLI](PLAN-CLI.md).
Entrega cada tramo de implementación con sus pruebas y un commit local. Conserva los cambios
ajenos al tramo. Registra en [TAREAS](TAREAS.md) y ESTADO qué se entregó y qué sigue sin verificar.

El piloto en `c61c30b` confirmó que Codex podía resumir lo dicho por Claude Code. Un
`@chatgpt hola` registró **16 061 tokens de entrada y 17 de salida**. Es una observación,
no un promedio ni un coste: aún falta distinguir entrada en caché. Hoy se lanza un proceso
por turno, se reconstruye el contexto y la Consola muestra cada inicio y fin. Los agentes
CLI vienen con IDs fijos y la cadena depende de esos IDs.

**Orden de trabajo:** O2 → O1 → A1–A4 → O3 → A5 → O4 → K1. A5 no depende de O4.
G0 queda listo en terminal al completar el acceso manual. G2 (adaptador de VectorIA)
depende de las comprobaciones de G1. K2 queda pendiente de P-019.

## O2 y O1 · Prioridad 1 · Tono y medición

- **O2 · Tono.** En el chat CLI, indicar que la conversación ya está en marcha y que el
  agente responda directamente, sin saludos ni despedidas de rutina. Mantener el aviso
  de inicio y fin del proceso en Consola como información operativa.
- **O1 · Uso.** Reutilizar `Usage` y revisar su paso por el proveedor, el almacenamiento
  y el pie del mensaje. Registrar la lectura de caché informada por Claude
  (`cache_read_input_tokens`) y Codex (`cached_input_tokens`). Si el evento informa
  creación de caché como categoría aparte, preservarla. Documentar la semántica de
  entrada de cada proveedor para no sumar dos veces los tokens en caché. Distinguir
  ausencia del dato de cero y conservar la lectura de registros anteriores.
- **Comprobación.** Usar eventos CLI simulados de ambos proveedores con y sin caché y
  verificar el pie del mensaje. Registrar la línea base por proveedor, modelo y esfuerzo,
  con una conversación de ejemplo fija, tokens de entrada, salida y caché, y latencia.
  Separar arranque en frío de segundo turno. Las pruebas automáticas usan procesos falsos;
  el piloto con cuenta real se coordina con Daniel. El contador de tokens no estima por
  sí solo el coste de una suscripción.

## A1–A4 · Prioridad 1 · Crear y elegir agentes

**Hecho directo con Daniel (T-042, 2026-11-29):** en el formulario de `ui/views/agents.py` ya
hay «Tipo» (API/Terminal, filtra «Proveedor» por `cfg.type`) y «Esfuerzo» (`EFFORTS`, se guarda
como `effort`); `gemini-cli` (Antigravity) ya aparece como proveedor Terminal. Sigue pendiente de
A1–A4: presets declarativos de herramientas (A2), «Usar por defecto» (A3) y «Duplicar».

- **A1/A4 · Formulario.** Sustituir el cuadro de ID de
  `vectoria/ui/views/agents.py` por un formulario con ID, nombre, tipo (API/Terminal),
  proveedor filtrado por tipo, modelo, esfuerzo, rol y preset de herramientas. Usar las
  sugerencias del registro y las capacidades de modelo/esfuerzo de cada proveedor.
  Compartir los campos con la edición. «Duplicar» pide un ID nuevo y copia la
  definición, sin copiar memoria ni conversaciones. Varios agentes pueden compartir
  `claude-cli` o `codex-cli` con IDs y modelos distintos.
- **A2 · Presets declarativos.** En `templates/presets.yaml`, definir `conversar`
  (memoria y lectura), `programar` (lectura, escritura en worktree y comandos en Podman)
  y `revisar` (lectura y veredictos `approve`/`request_changes`). El formulario permite
  ajustar casillas. Los presets seleccionan herramientas de VectorIA. Las capacidades
  efectivas del chat, de la cadena y de AgentRuntime siguen aplicándose.
- **A3 · Agente por defecto.** Exponer «Usar por defecto» en Agentes y mostrar el
  seleccionado en la cabecera. Reutilizar `chat.agent` y resolver el ID con los agentes
  del proyecto activo. Una mención explícita tiene prioridad. Si el agente guardado
  no está disponible, usar la selección válida que resuelve hoy la aplicación.
- **Comprobación.** En Qt offscreen, crear dos agentes con el mismo proveedor CLI,
  rechazar ID inválido o duplicado, aplicar y ajustar un preset, duplicar y verificar
  el agente por defecto con y sin mención y al cambiar de proyecto.

## O3 y A5 · Prioridad 1 · Catálogo del chat y cadena por roles

- **O3 · Catálogo efectivo.** Serializar solo las herramientas que el chat puede
  ejecutar para el agente mediante los handlers vigentes (`CHAT_READ_TOOLS` y el
  conjunto configurado). Acortar descripciones sin suprimir sus restricciones.
  Comparar bytes del contexto y tokens con O1. Verificar que un agente sin
  herramientas puede responder y que las herramientas excluidas siguen denegadas.
- **A5 · Roles.** En Ajustes → Cadena, configurar planificador/revisor y ejecutor usando
  IDs de agentes del proyecto. Mantener los pares actuales como valores compatibles
  donde existan. Los roles deben apuntar a agentes distintos con proveedores CLI
  admitidos y capacidades efectivas para su función. El ejecutor requiere escritura
  en worktree. Resolver y validar el par antes de crear tareas. Conservar aprobación
  humana, límite de rondas y permisos de la cadena. Mantener operativo
  `/cadena @planificador @ejecutor …` con IDs válidos.
- **Comprobación.** Ejecutar la cadena simulada con IDs personalizados. Probar
  configuración anterior, rol inexistente, roles duplicados y ejecutor sin escritura.
  Un fallo de validación no debe lanzar proveedores ni crear tareas.

## O4 · Prioridad 1 · Evaluar sesiones persistentes

Primero validar el transporte por proveedor con las restricciones de PLAN-CLI. Para
Claude, comprobar `--input-format stream-json`, `--output-format stream-json` y
`--no-session-persistence` en la versión instalada y demostrar dos turnos por stdin.
Para Codex, evaluar `app-server` por stdio solo si permite conservar todos los controles.
Si un perfil falla la comprobación, conservar su ejecución por turno. `exec resume`
con sesiones en disco queda pendiente de P-020.

Para cada perfil habilitado, aislar la sesión por **proyecto, conversación y agente**,
con un turno activo por sesión y una configuración fija. Guardar el último mensaje
entregado para generar el delta en orden, incluido lo dicho por otros agentes como
datos no confiables. `ChatService._history` hoy reconstruye el historial y sirve para
la recuperación, pero no mantiene ese cursor. Avanzarlo al completar el turno.
Al fallar el proceso, reconstruir el historial en el siguiente turno. Si ya hubo
una acción confirmada, no reejecutar automáticamente el turno fallido.

Cerrar a los 10 minutos de inactividad, al cambiar de proyecto o configuración del
agente, al salir o al cancelar con `Ctrl+.`. Mantener los límites de entrada y salida,
el tiempo máximo por turno, la redacción y el cierre de todo el grupo de procesos.
Las instrucciones y el catálogo se inicializan por sesión válida. Medir con O1 el
efecto sobre los tokens informados: enviar menos bytes por stdin no demuestra que
el proveedor facture o procese menos contexto.

**Comprobación.** Con `tests/fixtures/fake_cli.py`, probar dos turnos en un proceso,
delta sin duplicados, aislamiento, recuperación, cancelación e inactividad con
reloj controlado. Antes de habilitar un perfil real, confirmar que sus herramientas
nativas siguen desactivadas y comparar acotadamente dos turnos con Daniel.

## G · Gemini por terminal con Google AI Pro

- **G0 · Instalación local.** Google retiró el inicio con cuenta personal en Gemini CLI
  (`gemini`) el 18 de junio de 2026. El cliente vigente para Google AI Pro es
  **Antigravity CLI** (`agy`). En Fedora quedó instalado `agy` **1.5.18** en
  `~/.local/bin` sin `sudo`, con SHA-512 y `agy --version` comprobados. Falta que Daniel
  abra `agy` desde la carpeta del proyecto, inicie sesión con su cuenta personal con
  Pro y pruebe un mensaje corto. Fuentes de Google:
  [retirada de Gemini CLI para cuentas personales](https://developers.google.com/gemini-code-assist/docs/deprecations/code-assist-individuals)
  y [arranque de Antigravity CLI](https://antigravity.google/docs/cli-getting-started?authuser=0).
- **G1 · Condiciones para el adaptador.** Esta es una ampliación separada de D-028.
  Confirmar que Google admite el uso de la suscripción desde una integración local
  como VectorIA y que la versión instalada permite desactivar de forma verificable
  las herramientas nativas, el acceso a archivos del proyecto, MCP y cualquier
  configuración ejecutable heredada, sin leer ni copiar credenciales. Google
  documenta [modo no interactivo con NDJSON](https://antigravity.google/docs/cli/headless/)
  y [ACP para clientes de editor](https://antigravity.google/docs/ide/extensions/acp/) con
  cuenta personal. `agy --help` 1.5.18 confirma ambos transportes, pero no una opción para
  apagar todas las herramientas nativas. Comprobar las denegaciones antes de usar
  archivos del proyecto. Si falta evidencia de algún requisito, usar `agy` directamente
  en la terminal.
- **G2 · Integración si G1 se verifica.** Ya existe `gemini-cli` en el registro
  (T-042, 2026-11-29; perfil `agy` en `providers/cli.py`) y es seleccionable en Agentes con
  modelo y esfuerzo, pero `CliProvider.chat()` lo rechaza a propósito con un error claro
  mientras G1 siga sin verificar. Falta, cuando G1 se confirme: el transporte real (NDJSON o
  ACP), reutilizando la política de privacidad y límites de VectorIA. Aceptar solo
  autenticación personal compatible con el plan. Excluir claves API heredadas y tratar falta de
  sesión y cuota agotada como errores separados, sin cambiar a API. Probar
  streaming, uso, cierre y denegaciones con un proceso falso. Validar con Daniel
  una pregunta corta sin datos privados después del inicio de sesión.

## K · Prioridad 2 · kitty

- **K0 · Terminales nativas desde Consola — hecha (T-041, 2026-11-29).** Daniel decidió
  P-019 a favor para esta vía: fila por modelo (Claude Code, Codex, Gemini/Antigravity)
  en Consola, «Abrir terminal» lanza una sesión interactiva nativa en kitty, al margen
  de `AgentRuntime`/`CliProvider`. Ver T-041 en [TAREAS](TAREAS.md). La comunicación
  dinámica entre terminales (oficina virtual) queda pendiente de que Daniel la concrete.
- **K1 · Consola de solo lectura.** «Abrir en kitty» duplica los eventos ya
  redactados de Consola en una FIFO `0600`, dentro de un subdirectorio privado
  de `XDG_RUNTIME_DIR`. Lanzar `kitty` con argumentos fijos y `cat` como lector,
  sin control remoto. La escritura no debe bloquear Qt si el lector tarda, se
  cierra o no está disponible. Cerrar el proceso y limpiar la FIFO al salir.
  Ocultar el botón si falta kitty. Verificar arranque, cierre y redacción, también
  en KDE, porque Qt offscreen no comprueba la ventana real. Sigue sin implementar.
- **K2 · CLI interactivo enlazado al chat.** El puente MCP propuesto (`leer_chat`,
  `publicar_mensaje`) para que las terminales de K0 se comuniquen entre sí y con el
  chat sigue pendiente de que Daniel lo concrete (la «oficina virtual» dinámica que
  mencionó). El chat ya ofrece `/modelo` y `/esfuerzo`.

Fuera de alcance: terminal incrustada en Qt, banderas de bypass, lectura de archivos
de credenciales y cambio automático a API.
