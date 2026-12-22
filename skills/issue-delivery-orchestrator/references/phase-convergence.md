# Convergencia remota

Consultar el feedback remoto no requiere ejecutar LocalReviewer. La reparación de blockers y la
paridad con CI tampoco lo autorizan. Respetar el modo de sólo verificación cuando el usuario lo
pida, y mantener separadas las pruebas focales de una revisión de código.

Invocar `pr-blocker-convergence` como único contrato de clasificación, ledger, selección de herramientas y detección de ciclos. En un stack: si este run es hijo, ejecutar `restack` al inicio de cada ronda y
después del merge del padre, y volver a publicar la validación si hubo push; si es padre, informar
al usuario tras cada push que los hijos deben restackear. Ejecutar automáticamente hasta cuatro
rondas:

```bash
python3 <plugin-root>/scripts/issue-delivery <issue> wait-review
```

`wait-review` bloquea en el motor hasta la quietud de la ronda. Ejecutarlo con Bash en segundo
plano (`run_in_background`) y terminar el turno; el host vuelve a invocar al chat al terminar. No
consultar la PR con `sleep` ni turnos de espera.

Cada ronda usa los tiempos y autores automatizados declarados por el perfil. En el perfil TurboShop,
esperar diez minutos de quietud desde el último cambio relevante, con un máximo de veinte minutos
por ronda y polling cada quince segundos. Procesar sólo problemas concretos de los bots configurados
y sólo la sección `BLOCKERS` de los `blockerBots` (x100 en TurboShop). En TurboShop, los hilos en línea de
TurboReview (`turboreview[bot]`) son de un bot configurado: se procesan en este ciclo y su "Review Summary"
no es un blocker. Ignorar summaries, walkthroughs, sugerencias
opcionales y comentarios humanos durante el ciclo automático.

1. Entregar el snapshot completo a `pr-blocker-convergence`; esa skill agrega nuevos blockers, deduplica por causa raíz y decide `FIX`, `SKIP`, `NEEDS_USER_DECISION` o `STOP`.
2. Sin QA por blockers: Durante PR y convergencia de blockers no se ejecuta QA ni revisión UI de forma automática: la evidencia de cada `FIX` son los tests focales y la paridad con CI en modo `focal`. Si un `FIX` puede cambiar algo que un caso del QA Script o una historia UI observa, registrarlo en el ledger, nombrar esos casos y pedir al usuario que autorice una ronda; sólo con su autorización correr `qa-session ... --rerun <casos> --user-approved "<sus palabras>"`. Nunca repetir el QA completo por blockers salvo que el usuario lo pida.
   `publish-run` ya no exige un QA nuevo tras estos pushes, y el bloque de validación de la PR indica en
   qué commit se verificó el QA.
   Reparar automáticamente cada `FIX/MODEL` con un worker nuevo: guardar el blocker en el run y
   ejecutar `implement-package --finding <ruta>` (con `--ticket` sólo si pertenece a uno). Agrupar
   en un mismo worker los `FIX` de una misma causa raíz. Usar un commit por causa raíz, validar con las herramientas declaradas, repetir la paridad con CI en modo `focal` sobre lo que cambió en la ronda y hacer un único push por ronda. Inmediatamente después del push, regenerar `validation/pr-validation.md` y ejecutar `publish-run` antes de `wait-review`, para que cada corrida del reviewer vea la validación del SHA que revisa.
3. Si una solicitud exige negocio, arquitectura incompatible o cambiar un acuerdo vigente, registrar `NEEDS_USER_DECISION`, completar primero trabajo independiente seguro y pausar.
4. Si una cadena acumula dos iteraciones de reparación fallidas, registrar `STOP`, no intentar otro parche y avisar al usuario con la línea temporal y alternativas.
5. Si el usuario mantiene el spec, guardar `SKIP/PRIOR_DECISION`. Si acepta al reviewer, reconciliar primero spec y tickets en Linear y recién después editar.
6. Después de validar y pushear cada `FIX`, resolver su thread inline o reconocer su comentario
   general de un `blockerBots` con:

   ```bash
   python3 <plugin-root>/scripts/issue-delivery <issue> acknowledge-blocker --comment-id <id> --decision FIX
   ```

7. Cuando todo feedback automatizado todavía pendiente tenga decisión `SKIP` —sin `FIX`, `NEEDS_USER_DECISION` ni `STOP` restantes— crear dentro del run:

   ```json
   {
     "skips": [
       {
         "commentId": 123,
         "title": "Título breve",
         "reason": "Motivo público, concreto y autocontenido."
       }
     ]
   }
   ```

   Publicar una explicación visible antes de cerrar o reconocer esos blockers:

   ```bash
   python3 <plugin-root>/scripts/issue-delivery <issue> publish-skip-summary --input <ruta-json>
   ```

   El comando consulta ambas superficies en vivo y exige que el archivo cubra exactamente todos los
   blockers automatizados pendientes. Crea o actualiza idempotentemente un único comentario general
   de la PR bajo la identidad GitHub configurada. No incluir datos privados del ledger.
8. Sólo después de publicar el resumen, resolver los threads inline con `SKIP` y reconocer cada
   comentario general de un `blockerBots`:

   ```bash
   python3 <plugin-root>/scripts/issue-delivery <issue> acknowledge-blocker --comment-id <id> --decision SKIP
   ```

   `acknowledge-blocker` añade idempotentemente `+1` bajo la identidad configurada, registra el
   recibo y rechaza un `SKIP` sin resumen público.
9. Monitorear Actions. Reparar sólo fallos causados o agravados por la branch. Esperar los checks
   con `gh pr checks <pr> --watch` en segundo plano, sin polling. Para un job fallido, leer sólo
   `gh run view <run-id> --log-failed`, guardado en el run, y entregar al worker la parte del error.
10. Aplicar la invariante de reparación según la superficie declarada. Usar CUA/browser sólo para comportamiento UI afectado; registrar `ninguna` cuando no se requiera herramienta especial.

Terminar como `completed_with_base_failures` cuando sólo queden fallos demostrablemente heredados. Terminar antes si el gate queda limpio. Después de la cuarta ronda, no pedir extensiones ni seguir reparando automáticamente: informar el estado completo, incluidos blockers nuevos de esa ronda. Un `STOP` o `NEEDS_USER_DECISION` bloquea el checkpoint hasta decisión explícita.

Antes de aceptar la ronda final, ejecutar un refetch determinista de ambas superficies de
review:

```bash
python3 <plugin-root>/scripts/issue-delivery <issue> review-gate
python3 <plugin-root>/scripts/issue-delivery <issue> checkpoint --phase review-convergence
```

`review-gate` consulta en vivo los `reviewThreads` inline mediante GraphQL y los comentarios
generales de la PR. Debe bloquear mientras exista un thread automatizado sin resolver o un
comentario general accionable de un `blockerBots` sin `+1` de la identidad GitHub configurada. También bloquea si queda
un thread inline humano sin resolver, que debe responder o resolver una persona. El checkpoint de `review-convergence` vuelve a ejecutar el
mismo gate y no puede omitirse aunque el snapshot de una ronda esté incompleto o desactualizado.
También rechaza todo `SKIP` reconocido que no figure en un resumen público. Procesar todo
resultado pendiente con `pr-blocker-convergence` antes de reintentar. El informe final debe
indicar ronda, SHA, cantidades por disposición, blockers nuevos versus repetidos, checks, gate,
herramientas planificadas y herramientas realmente usadas.

El CLI detiene procesos propios y conserva worktree, rama, runtimes y estado.

## Review humano posterior y cleanup

Ignorar review humano salvo petición explícita. Para atenderlo, reanudar el mismo run en `review-convergence`, procesar únicamente feedback autorizado y aplicar íntegramente la invariante de reparación y handoff, además de los gates de spec, validación y evidencia.

Después del merge y sólo por petición explícita:

```bash
python3 <plugin-root>/scripts/issue-delivery <issue> cleanup
```

Eliminar recursos de todos los runtimes y el perfil del navegador. Preservar worktree y branch local. Rechazar cleanup antes del merge salvo `--force` explícito del usuario.
