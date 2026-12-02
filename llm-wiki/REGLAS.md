# Reglas de trabajo 🛠️

- Trabaja sobre la petición concreta: estado → tarea → archivos afectados. No reaudites todo.
- Wiki: mantener estos tres `.md` cortos. Actualiza lo vigente; evita índices, registros,
  planes y resúmenes duplicados. Una tarea: objetivo, ubicación, siguiente paso y validación.
- Cierre: resultado, pruebas reales y límite pendiente en pocas líneas; commit local del
  alcance propio cuando corresponda. Conserva cambios ajenos. Sin push ni merge sin Daniel.
- Python 3.11+ y PyQt6 (del sistema o `.venv`), `httpx`, `keyring`, `PyYAML`, SQLite. Sin dependencias nuevas innecesarias. Core sin Qt; UI y comentarios en español. Operaciones largas fuera de Qt.
- Multiplataforma: mantener compatibilidad con Linux (Fedora, Debian/Ubuntu, Arch), Windows 11 y macOS (`platform_utils.py`).
- Agentes, memoria y skills se resuelven por proyecto (`for_project`).
- Claves solo en llavero; no leer/copiar credenciales. Privado: no enviar a proveedores CN.
- API, orquestador y cadena: permisos de `AgentRuntime`; comandos en Podman. CLI aislado,
  sin herramientas nativas ni configuración ejecutable heredada; sin fallback automático a API.
- Excepción D-030 autorizada: chat 1:1 Terminal y Consola usan CLI nativo en kitty;
  sus acciones son reales y quedan fuera del sandbox. No extender esta excepción a la cadena.
  El puente solo lee el registro de sesión local del CLI y reenvía la respuesta final.
- MCP corre en el equipo: activación manual y permiso por herramienta (D-025).
- Plugins solo declarativos; no ejecutar código importado. Externos con `wrap_untrusted`.
- Sin gasto, instalación ni cambios sensibles ajenos a lo solicitado.
- `PROMPT_VectorIA.md` y `THIRD_PARTY.md`: borrados deliberadamente; no restaurar.

Validación pertinente al cambio; no repetir toda la suite para editar documentación:
`QT_QPA_PLATFORM=offscreen python3 -m unittest discover -s tests`.
Pruebas con datos temporales; offscreen no demuestra funcionamiento en KDE real.
