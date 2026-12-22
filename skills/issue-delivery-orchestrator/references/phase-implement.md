# Implement

En runs con `observabilityVersion: 1`, leer [run-metrics.md](run-metrics.md).
El controlador registra metrics-start antes de cada ticket y metrics-finish tras su intento,
actualizando el comentario de Linear; metrics-finish importa solo los tokens de los workers del
ticket. Usar otro intento para reparaciones. Los checkpoints registran las fases automáticamente.
Antes de cada resumen final, pausa o bloqueo, ejecutar `metrics-session --label Generador`, como
indica run-metrics.md.

Procesar tickets en su orden aprobado. Cada ticket lo implementa un worker nuevo, sin el historial
de este chat; el principal conserva preguntas, aprobaciones, metrics, `size-check` y checkpoints.
Así el chat principal no acumula el contexto de cada ticket y cada llamada relee menos historial.

1. Generar el paquete del ticket:

   ```bash
   python3 <plugin-root>/scripts/issue-delivery <issue> implement-package --ticket <TICKET-ID>
   ```

   El paquete trae rutas absolutas, el spec y tickets aprobados, el bloque del ticket, el SHA
   inicial, los commits ya aceptados del run y lo que el worker debe devolver. Usa el modelo del
   run (`--implement-model` al crearlo) o `--model` en la llamada; sin ninguno hereda el del
   principal, que es lo normal.
2. Lanzar el worker con `spawn` de la salida según el host: Claude Code con la herramienta `Agent`
   (`subagent_type: general-purpose` y `model` si viene); Codex con `spawn_agent` y
   `fork_turns="none"`. Pasarle sólo `prompt` de la salida. No usar forks que copien la
   conversación ni ejecutar el ticket en el principal. Un solo worker edita el worktree a la vez.
3. Esperar su resultado sin reescribirlo. Con `DONE` o `NO_OP`, verificar el commit y el recibo de
   `test` antes de aceptarlo; con `NEEDS_USER_DECISION` o `BLOCKED`, resolverlo en el principal.
4. Si el ticket queda rojo o un reviewer devuelve un finding, guardar la evidencia en el run y
   lanzar otro worker nuevo con `implement-package --ticket <ID> --finding <ruta>`. No continuar la
   reparación en el principal.

- Terminar primero los tickets AFK no bloqueados.
- Pausar justo antes de un HITL y pedir la acción mínima al usuario.
- Crear un commit descriptivo por ticket validado, sin push. Un commit no debe mezclar tickets:
  los commits por ticket son los puntos de corte si luego hay que dividir.
- Después de cada commit de ticket ejecutar `size-check`. Con `NEEDS_DECISION`, pausar y
  preguntar al usuario si cortar aquí o seguir en un PR, según
  [slicing.md](slicing.md). Nunca dividir sin su decisión.
- Si ya está satisfecho, registrar `NO_OP` con evidencia y validación; no crear commits vacíos.
- Limitar a tres ciclos implementación-reparación por ticket. Bloquear si sigue rojo.
- Incluir commits preexistentes adoptados en la revisión del diff completo, sin reescribirlos.

Completar `implement` sólo con todos los tickets aceptados:

```bash
python3 <plugin-root>/scripts/issue-delivery <issue> checkpoint --phase implement
```

## Checks del proyecto

El perfil puede declarar `projectChecks`: scripts que el repositorio trae y que sólo corre el
orquestador, nunca CI ni hooks de git. Los checkpoints de `implement`, `refactor` y
`review-convergence` los ejecutan contra el diff del run y bloquean con cada finding. Un check cuyo
script no existe en el worktree se salta. Para verlos antes del checkpoint:

```bash
python3 <plugin-root>/scripts/issue-delivery <issue> project-checks
```

- Corregir cada finding con lo que dice su mensaje. No rodearlo moviendo la explicación a un
  string, un nombre o un log.
- Un finding marcado `acceptable` admite una excepción con motivo. Registrarla sólo cuando el
  mensaje no aplica al cambio, e informar cada excepción en el handoff:

  ```bash
  python3 <plugin-root>/scripts/issue-delivery <issue> accept-check --check <nombre> --id <id> --reason "<motivo>"
  ```

- Un finding sin `acceptable`, como un comentario nuevo o un `eslint-disable`, no admite excepción.
  Si no se puede corregir, bloquear con `block --decision` y el motivo para que decida el usuario.
