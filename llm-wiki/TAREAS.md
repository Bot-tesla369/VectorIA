# Pendientes 📌

Siguientes IDs: T-046, P-027, D-031. Ejecutar solo lo solicitado; no todo este listado.

## Validar con Daniel
- T-045: reiniciar VectorIA, actualizar Plugins y cargar una skill. Núcleo y descarga real OK.
  Código: `plugins/importer.py`, `agents/skills.py`, `ui/views/plugins.py` bajo `vectoria/`.
- T-039/T-041–T-044: probar chat con kitty/CLI reales, modelo/esfuerzo y `Ctrl+.`;
  cadena en repo desechable, con aprobación, diff y revisión. Luego cerrar los cambios pendientes.
  Código: `providers/{cli,terminal_bridge}.py`, `ui/{main_window,terminal_launcher}.py`.
- Probar un MCP real; G0: confirmar sesión Pro en `agy`, manualmente, sin leer credenciales.

## T-040 · mejoras pendientes, en orden
1. O2: respuestas directas sin saludos. O1: medir entrada/salida/caché y latencia por
   proveedor/modelo/esfuerzo; diferenciar dato ausente de cero y evitar doble conteo de caché.
2. A2/A3 y resto A1/A4: presets declarativos, agente por defecto y duplicar sin memoria;
   tipo, proveedor, modelo y esfuerzo ya existen. Código: `ui/views/agents.py`, `templates/`.
3. O3: enviar solo herramientas efectivas del chat. A5: cadena por roles e IDs configurables;
   validar roles distintos, permisos y proyecto antes de lanzar proveedores o crear tareas.
4. O4: evaluar transporte persistente solo manteniendo aislamiento por proyecto/conversación/
   agente, permisos, límites, cancelación y recuperación sin repetir efectos. Cerrar por
   cambio de configuración, salida o 10 min inactivo. `exec resume` espera P-020.
5. K1: duplicar eventos redactados en kitty de solo lectura; FIFO privada `0600`, sin bloquear
   Qt, limpiar al cerrar. Código: `ui/views/console.py`, `ui/terminal_launcher.py`.
6. G1/G2: adaptador Gemini aislado solo tras verificar uso admitido del plan y desactivación de
   herramientas/MCP/configuración heredada. G2 sigue bloqueado; comprobar si D-030 lo hace innecesario.

Pruebas de estas mejoras: fixtures CLI y Qt; piloto real con Daniel. Sin bypass ni fallback a API.

## Riesgos conocidos, sin corregir
- Puente Terminal: mensajes/respuestas sin filtro de secretos; fallo de `kitty @` puede
  terminar en respuesta vacía tras esperar. `ui/main_window.py`, `providers/terminal_bridge.py`.
- README describe principalmente el CLI aislado; falta explicar allí la excepción D-030.

## Decisiones y aplazadas
- P-016/T-019: filtro de secretos en archivos/resultados; P-017/T-020: memoria por proyecto.
- P-018: fusionar en `main`; P-020: guardar sesiones de Codex para reanudarlas.
- T-021: confianza en `.vectoria/` ajeno. Comunicación entre terminales: alcance sin concretar.
- Resto aplazado: equipos, escritura libre desde chat, resumen de contexto, voz, `web_fetch`,
  más UI, Ctrl+C/git, gasto, Kimi y herramientas OpenAI. Recuperar detalles solo al retomarlos.
- T-034/Ollama quedó superada por D-029. No instalar Ollama.
