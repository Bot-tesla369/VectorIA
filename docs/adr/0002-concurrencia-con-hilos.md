# ADR 0002 — Concurrencia con hilos y un EventBus, sin asyncio

- **Estado:** aceptada (2026-11-23)
- **Contexto:** la UI es PyQt6 y no hay `qasync` en el sistema. Los agentes hacen llamadas HTTP
  largas (streaming) y deben poder ejecutarse varios en paralelo (3 por defecto).

## Decisión

- El core es Python puro, **sin importar Qt**. Las tareas largas se ejecutan en un
  `ThreadPoolExecutor` (o `QThreadPool` desde la UI).
- El core publica eventos en un `EventBus` thread-safe (`vectoria/events.py`).
- `ui/bridge.py` se suscribe al bus y reemite cada evento como señal Qt; al vivir el `QObject`
  en el hilo principal, la entrega es en cola y los widgets solo se tocan desde el hilo de UI.
- La cancelación se propaga con `threading.Event` hasta la petición HTTP en curso.
- SQLite usa una sola conexión protegida por `RLock` y modo WAL.

## Consecuencias

- ✅ El core se prueba sin interfaz y sin event loop.
- ✅ Modelo mental simple: hilos de trabajo + señales.
- ⚠️ Hay que evitar bloquear el hilo de UI (nada de llamadas de red ahí) y cuidar el acceso
  compartido (el store ya serializa).
- ⚠️ Los eventos `agent.token` son de alta frecuencia: no se guardan en la tabla `events`
  y la UI deberá agruparlos (p. ej. cada 30–50 ms) para no saturar el repintado.
