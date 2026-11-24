# VectorIA

Plataforma **local** de orquestación multiagente para Linux (KDE Plasma 6). Varios agentes de IA de
distintos proveedores (Claude, GPT, Gemini, DeepSeek, Kimi, GLM, Qwen, Ollama…) trabajan como un
equipo coordinado por un orquestador. Uso personal: no se publica ni se sincroniza con nada.

> **Estado:** beta · Fase 2 — agentes con `AGENT.md`, memoria persistente, skills y `@menciones`.
> El orquestador y las tareas en paralelo llegan en la Fase 3.

## Requisitos

Todo viene del sistema (sin `pip`):

- Python 3.14, PyQt6 6.11 (`python3-pyqt6`)
- `httpx`, `keyring`, `PyYAML`
- Opcional: `podman` (sandbox, Fase 4) y `ollama` (modelos locales)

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
| Ollama | compatible OpenAI | `http://localhost:11434/v1` (sin clave) | LOCAL |

- Los modelos se listan con **Cargar modelos**; los sugeridos y los precios son orientativos:
  verifícalos. Sin precio, el coste se muestra como «sin precio».
- En Ollama el modelo lleva etiqueta (p. ej. `qwen3.5:2b-q4_K_M`). Para desactivar el
  razonamiento de un modelo local, añade `reasoning_effort: none` a su `extra_body`.
- Un proyecto **privado** nunca envía contexto a proveedores `CN`. Antes de cada envío se
  redactan los secretos que aparezcan en tu mensaje.
- Presupuesto diario por proveedor: aviso al 80 % y aprobación para pasar del 100 %.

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
- **Skills**: `skills/<nombre>/SKILL.md` (formato Claude Code). Solo texto; el agente ve el
  catálogo y carga el cuerpo con `use_skill`.
- Beta: las herramientas de archivos, comandos y orquestación aparecen en el editor pero aún
  no se ejecutan (fases 3–4); el agente recibe un aviso si intenta usarlas.

## Atajos

| Atajo | Acción |
|---|---|
| `Enter` / `Shift+Enter` | Enviar / nueva línea |
| `Ctrl+1` · `Ctrl+2` · `Ctrl+3` | Chat · Oficina · Tareas |
| `Ctrl+K` | Paleta de comandos |
| `Ctrl+.` | Detener todo |
| `Ctrl+N` | Nueva conversación |
| `Ctrl+B` · `Ctrl+J` | Plegar barra lateral · panel del equipo |
| `Ctrl+L` | Ir a la barra de mensajes |

Comandos en la barra: `/plan`, `/detener`, `/equipo`, `/coste`, `/limpiar`.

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
  orchestration/ tools/   @menciones y herramientas (memoria y skills; resto en fases 3–4)
templates/  sandbox/  tests/  docs/adr/
```

### Fases

0. Fundaciones ✅ · 1. Proveedores y chat ✅ · 2. Agentes, memoria y skills ✅ · 3. Orquestación ·
4. Herramientas seguras y sandbox · 5. Oficina virtual · 6. Extras (dictado, MCP, plugins…)
