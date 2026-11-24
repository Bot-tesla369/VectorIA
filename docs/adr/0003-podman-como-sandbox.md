# ADR 0003 — Podman rootless como único entorno de ejecución de comandos

- **Estado:** aceptada (2026-11-23)
- **Contexto:** los agentes necesitan ejecutar tests y comandos, pero nunca deben tocar el host.
  El sistema tiene Podman 5.8 rootless y SELinux en modo *enforcing*.

## Decisión

- Todo `run_command` se ejecuta en `vectoria-sandbox:latest` (fedora-minimal + python3 + git +
  nodejs), construida localmente desde `sandbox/Containerfile` con aprobación explícita.
- Parámetros fijos: `--rm --network=none --userns=keep-id --cap-drop=ALL
  --security-opt no-new-privileges --pids-limit 256 --memory 2g --cpus 2`, volumen del worktree
  con `:Z`, sin variables de entorno del host, timeout de 120 s y salida truncada.
- La red solo se habilita con aprobación por comando y queda registrada en la auditoría.
- Si Podman no está disponible, `run_command` se **deshabilita**; nunca hay ejecución en el host
  como alternativa.

## Consecuencias

- ✅ Aislamiento fuerte sin privilegios de root; SELinux añade otra capa.
- ✅ Reproducible: la misma imagen para todos los agentes.
- ⚠️ `:Z` reetiqueta el worktree; por eso solo se monta el worktree de la tarea, nunca el
  proyecto completo ni el `$HOME`.
- ⚠️ Instalar dependencias requiere red puntual y aprobación; conviene cachear en la imagen las
  herramientas habituales.
