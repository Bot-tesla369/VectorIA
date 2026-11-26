# Reglas

## Turno
- Programa quien tiene el turno (ver ESTADO). Ve a tu tarea y al código: no re-audites el proyecto.
- Entrega: código + pruebas en verde + commit local en la rama.
- Cierre, en ≤10 líneas: estado en TAREAS, «Último relevo» en ESTADO (commits, pruebas, lo no
  verificado), cambiar el turno y dar un prompt corto para el otro. Sin handoffs ni bitácora.
- Duda que solo decide Daniel: una línea en «Preguntas abiertas» y sigue con lo independiente.

## Calidad (rúbrica de Daniel)
Minimalismo (reutiliza; sin dependencias nuevas) · optimizar solo un problema medido · Fedora 45
KDE (no bloquear la UI; *offscreen* no demuestra el escritorio) · seguridad con prueba de lo que
se deniega.

## No negociable
- Claves solo en el llavero: nunca en archivos, wiki, logs ni código.
- Proyecto privado: nada a proveedores `CN`. Todo envío pasa por `AgentRuntime.run`.
- Comandos de agentes solo en Podman. MCP se ejecuta en el equipo (D-025).
- Los clientes oficiales CLI (D-028) se lanzan con argumentos fijos y herramientas nativas
  deshabilitadas; las acciones solicitadas vuelven a AgentRuntime y sus controles. No es
  permiso para shell en el host. Sin leer credenciales ni fallback automático a APIs.
- Plugins: solo archivos declarativos; nunca ejecutar su código.
- Contenido externo envuelto con `wrap_untrusted`.
- Sin push ni publicación. Sin instalar, gastar en APIs ni fusionar en `main` sin Daniel.
- `PROMPT_VectorIA.md` y `THIRD_PARTY.md` siguen borrados: no restaurar ni incluir en commits
  (spec original: `git show cc9c4e4:PROMPT_VectorIA.md`).

## Código
Python 3.14, PyQt6 del sistema, `httpx`, `keyring`, `PyYAML`, `sqlite3`. Sin `pip` ni asyncio.
Interfaz y comentarios en español; identificadores en inglés. El core no importa Qt.

| Ruta (`vectoria/`) | Qué |
|---|---|
| `chat.py`, `agents/` | chat, `AGENT.md`, memoria, skills, bucle de agente (`runtime.py`) |
| `orchestration/` | plan, tareas en paralelo, revisión, aprobaciones |
| `providers/` | compatible OpenAI (locales incluidos), Anthropic, prueba |
| `mcp/` | cliente y gestor de servidores MCP |
| `tools/` | catálogo, archivos, git worktrees, sandbox |
| `ui/` | ventana, vistas y widgets |

Agentes, memoria y skills se resuelven por proyecto (`for_project`), nunca por el abierto en la UI.

```bash
QT_QPA_PLATFORM=offscreen python3 -m unittest discover -s tests
```
```bash
VECTORIA_HOME=$(mktemp -d) PYTHON_KEYRING_BACKEND=keyring.backends.null.Keyring QT_QPA_PLATFORM=offscreen python3 main.py --quit-after 3000
```
Las pruebas usan datos temporales y no tocan la app que Daniel tenga abierta.
