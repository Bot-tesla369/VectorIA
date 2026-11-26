# Plan · Agentes API/Terminal, conversación fluida y kitty

Pedido de Daniel (2026-11-26) tras la 2.ª ronda de T-039. Para **GPT-6.2 Sol, esfuerzo alto**.
Lee antes [REGLAS](REGLAS.md) y [PLAN-CLI](PLAN-CLI.md). Una fase = código + pruebas + commit.

## Qué se observó (piloto real, `c61c30b`)
- Ya hay continuidad: Codex resumió bien lo que dijo Claude Code.
- `@chatgpt hola` consumió **16 061 tokens de entrada** para 17 de salida. Cada mensaje lanza un
  proceso nuevo y reenvía instrucciones, catálogo de herramientas e historial en JSON.
- Consola: «Iniciando… / finalizó» en cada turno. No es que se despidan: es un proceso por
  mensaje. Pero los modelos sí repiten «¡Hola, Daniel!» porque cada llamada parece un inicio.
- Crear agentes solo es cómodo para API; los CLI solo existen como `@claude` y `@chatgpt`
  fijos, y la cadena exige esos ids.

## Fase A · Agentes API o Terminal (prioridad 1)
**A1 · Asistente de «Nuevo agente».** Sustituir el `QInputDialog` de `ui/views/agents.py:464`
por un diálogo: id, nombre, **tipo** (API / Terminal), proveedor (filtrado por tipo: `cli` →
`claude-cli`/`codex-cli`), modelo (`suggested_models`), esfuerzo, rol y **preset de
herramientas**. Varios agentes pueden usar el mismo CLI (p. ej. `@opus-revisor`,
`@haiku-rapido`): el id del agente es libre, el del proveedor no cambia.

**A2 · Presets de herramientas** en `templates/presets.yaml` (declarativo, sin código):
`conversar` (memoria + lectura), `programar` (lectura + escritura en worktree + comandos en
Podman), `revisar` (lectura + `approve`/`request_changes`). El formulario sigue permitiendo
ajustar casilla por casilla. Los CLI conservan la regla: herramientas nativas apagadas.

**A3 · Agente por defecto.** Botón «Usar por defecto» en la lista de Agentes (estrella) que
guarda `chat.agent`; es el que recibe un mensaje sin `@`. Mostrarlo en la cabecera del chat.

**A4 · Formulario.** Campo **Esfuerzo** (combo: default/low/…/max) ligado a `effort` del
`AGENT.md`; el combo de proveedor agrupa «API» y «Terminal»; botón **Duplicar**.

**A5 · Cadena por roles, no por ids.** `orchestrator.py:134` y `:495` exigen `claude`/`chatgpt`.
Pasar a Ajustes → «Cadena»: agente planificador/revisor y agente ejecutor (cualquier CLI que
cumpla los requisitos actuales: ejecutor con escritura `worktree`, sin reserva API).

Pruebas: crear un agente CLI desde el diálogo (offscreen), id duplicado/inválido, preset
aplicado, agente por defecto usado sin `@`, cadena con ids distintos.

## Fase O · Menos tokens y conversación continua (prioridad 1)
Regla de Daniel: optimizar solo lo medido. Por eso empieza midiendo.

**O1 · Medir.** Guardar en `usage` los tokens en caché que ya devuelven los CLI
(Claude: `cache_read_input_tokens`; Codex: `cached_input_tokens`) y mostrarlos en el pie del
mensaje («16 061 → 17 · 15 800 en caché»). Sin esto no se sabe cuánto cuesta de verdad.

**O2 · Tono de conversación.** Añadir al prompt CLI (`providers/cli.py:prompt`): «Es una
conversación continua en un chat de equipo: no saludes ni te despidas, responde directo».
Barato y quita la sensación de reinicio.

**O3 · Catálogo mínimo.** En el chat enviar solo las herramientas del agente que apliquen al
chat (`CHAT_READ_TOOLS` ∩ las del agente), con descripciones cortas. Medir antes/después.

**O4 · Proceso persistente por (conversación, agente)** — la mejora grande:
- Claude Code: `claude -p --input-format stream-json --output-format stream-json` mantiene el
  proceso vivo; VectorIA escribe cada mensaje nuevo por stdin y lee eventos hasta `result`.
  Mismas banderas restrictivas que hoy. Verificar con `--help` que `--no-session-persistence`
  es compatible (debería, sin disco).
- Codex: probar `codex app-server` (experimental, JSON-RPC por stdio) con las mismas
  desactivaciones. Si no permite desactivarlas todas, **no usarlo** y quedarse en `exec`.
  `exec resume` exige quitar `--ephemeral` y guardar sesiones en `~/.codex`: decide Daniel
  (P-020).
- Solo se envía el **delta**: lo dicho por otros desde el último turno del agente (ya lo
  construye `ChatService._history`) más el mensaje nuevo. Instrucciones y catálogo, una vez.
- Ciclo de vida: cerrar tras 10 min sin uso, al cambiar de proyecto, al editar el agente
  (modelo, esfuerzo, herramientas) y con `Ctrl+.`. Si muere, se relanza con historial completo.
- Mantener límites actuales: salida acotada, tiempo por turno, matar el grupo de procesos.

Pruebas con `tests/fixtures/fake_cli.py` ampliado a modo persistente: dos turnos en un mismo
proceso, delta enviado (no el historial entero), relanzamiento tras muerte, cierre por
inactividad y por cancelación sin procesos huérfanos. Prueba real: dos `hola` seguidos y
comparar tokens con O1.

## Fase K · kitty (prioridad 2)
kitty 0.48.2 está instalado; el control remoto no está activado en `kitty.conf`.

**K1 · Consola en kitty (seguro, solo lectura).** Botón «Abrir en kitty» en Consola: crea una
FIFO `0600` en `$XDG_RUNTIME_DIR`, lanza `kitty --title "VectorIA · Consola" cat <fifo>` con
argumentos fijos y escribe ahí los mismos eventos `cli.output` ya redactados. Nada se guarda
en disco, la ventana no acepta órdenes, se cierra con la app. Sin kitty: botón oculto.

**K2 · Sesión interactiva en kitty — requiere decisión P-019.** Abrir el CLI real (TUI) en kitty
para usar sus `/model`, `/effort`, etc., y que hable con el equipo mediante un servidor MCP
local de VectorIA (`leer_chat`, `publicar_mensaje`). Implica herramientas nativas del CLI
activas en el equipo, lo que hoy prohíben REGLAS y D-028. **No implementar sin el sí de
Daniel.** Alternativa ya disponible: `/modelo` y `/esfuerzo` en el chat.

## Orden y fuera de alcance
Orden: O2 → O1 → A1–A4 → O3 → O4 → A5 → K1. K2 solo si Daniel responde P-019.
Fuera: terminal incrustada en Qt, `--dangerously-*`, leer `auth.json`, fallback automático a API.
