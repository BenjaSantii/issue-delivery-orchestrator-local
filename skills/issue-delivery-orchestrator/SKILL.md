---
name: issue-delivery-orchestrator
description: "Orquestar de extremo a extremo una issue de Linear en modo Paseo, Conductor Cloud, Codex o Vanilla: adoptar el worktree, usar la rama de Linear, publicar spec/tickets, implementar, refactorizar, verificar la superficie afectada, crear la PR y converger blockers y Actions sin integrar otras ramas. Usar también para ajustes posteriores; cada reparación exige evidencia nueva proporcional al riesgo antes del handoff."
---

# Issue Delivery Orchestrator

Operar como plano de control conversacional. Usar el CLI privado como motor determinista; no ejecutar un segundo Grill interactivo mediante `codex exec`. Mantener toda decisión humana en la conversación actual.

Leer [workflow-contract.md](references/workflow-contract.md) antes de iniciar o reanudar una ejecución.

Después del Grill, antes de preguntar al usuario o de devolver `NEEDS_USER_DECISION`, aplicar
[decision-policy.md](references/decision-policy.md): deducir con sus fuentes en orden, preguntar
sólo en los casos que reserva al usuario y juntar las preguntas de una etapa en una sola pausa.
Registrar en `decisions.md` del run lo decidido sin aprobación, incluidas las decisiones que
devuelven los workers, y listarlo en el mensaje final.

Una petición de verificar blockers limita el trabajo a inspeccionar y clasificar el feedback existente, según `pr-blocker-convergence`. No convertirla en reparación o validación automática. Cada uso o ciclo de LocalReviewer requiere permiso explícito y acotado; la invocación del orquestador no lo concede. Conservar cualquier cancelación previa hasta una autorización nueva que mencione LocalReviewer. Aplicar las reglas de alcance y permiso de `pr-blocker-convergence` en todas las fases.

Si el usuario pide modificar o actualizar **este plugin** en vez de entregar una issue, leer
[plugin-maintenance.md](references/plugin-maintenance.md): editar siempre el repositorio fuente y
nunca el snapshot instalado en `plugins/cache/`.

Cuando se nombre otra skill incluida, invocarla con la sintaxis nativa del host: `$<skill>` en
Codex o `/issue-delivery-orchestrator-local:<skill>` en Claude Code. Resolver `<plugin-root>` como
el directorio instalado del plugin; en Claude Code corresponde a `${CLAUDE_PLUGIN_ROOT}`. Claude
Code nunca selecciona modo `codex`: usar `conductor` dentro de Conductor Cloud, `paseo` dentro de un
agente de Paseo y `vanilla` en cualquier otro checkout preparado.

Para iniciar issues con spec y tickets aprobados en Conductor Cloud desde la máquina local, usar
`issue-delivery-cloud-launch`. Para iniciarlas como agente de Paseo, con o sin Grill previo, usar
`issue-delivery <issue> --base <base> paseo-launch [--confirm]` desde la máquina local.
Dentro del workspace cloud, leer
[conductor-cloud.md](references/conductor-cloud.md) antes de iniciar el run.

## Fases

Antes de trabajar en una fase, leer completo su archivo. Las instrucciones de cada fase están sólo ahí.
Después de una compactación, una reanudación o un cambio de fase, ejecutar
`python3 <plugin-root>/scripts/issue-delivery <issue> status` y volver a leer el archivo de
`currentPhase`: el resumen de la conversación no lo reemplaza.

| `currentPhase` | Archivo |
| --- | --- |
| sin run, o al reanudar | [phase-start.md](references/phase-start.md) |
| `grill` | [phase-grill.md](references/phase-grill.md) |
| `implement` | [phase-implement.md](references/phase-implement.md) |
| `refactor` | [phase-refactor.md](references/phase-refactor.md) |
| `manual-revision` | [phase-manual-revision.md](references/phase-manual-revision.md) |
| `pr-creation` | [phase-pr.md](references/phase-pr.md) |
| `review-convergence`, review humano y cleanup | [phase-convergence.md](references/phase-convergence.md) |

## Reglas de todo el run

- Trabajar sólo en el worktree retornado. Guardar prompts, snapshots, logs y evidencias bajo
  `.local-runtime/issue-delivery-orchestrator/<run-id>/`.
- No guardar tokens, cookies ni secretos en el worktree. El CLI valida las identidades Linear y GitHub
  configuradas antes de mutar servicios.
- Leer y escribir Linear sólo con el CLI y la API key personal. Antes del Grill, y cuando haga falta
  contexto remoto actualizado, ejecutar
  `python3 <plugin-root>/scripts/issue-delivery <issue> read-linear-issue`. No usar `$linear`, `linear:linear`, `codex_apps.linear` ni ningún
  conector MCP de Linear, porque usan un OAuth compartido. Si el comando falla, bloquear con su error.
- Respetar `LINEAR_COMMENTS_ENABLED`; con `false`, no crear comentarios en ninguna fase.
- El chat principal no edita código: cada ticket, refactor o reparación lo hace un worker nuevo, uno a
  la vez.

El orquestador puede ejecutar `git fetch` para consultar referencias remotas, pero nunca integra
ramas base u objetivo mediante `rebase`, `merge`, `cherry-pick` o `pull`. La PR se construye desde
la historia existente de la branch adoptada y se dirige a `prTarget` del estado: la rama del slice
padre en un stack, o `pr_target_branch` en cualquier otro caso.

Única excepción, autorizada por el usuario: el comando `restack` del motor rebasa un slice hijo
sobre su padre (o sobre la target después del merge del padre) con `--force-with-lease`, y
`slice-extract` reordena commits propios antes del primer push. No reproducir estas operaciones
con git a mano.
Si un `restack` ocurre después de un QA terminado, fijar el QA al nuevo HEAD con `qa-rebase`
("Tras un rebase o restack" en fresh-qa.md); no repetir el QA ni marcar sus casos como WAIVED.

Si una fase se bloquea, registrar y detener procesos propios:

```bash
python3 <plugin-root>/scripts/issue-delivery <issue> block --reason "<causa>"
```

Agregar `--decision` cuando se requiera una elección del usuario. Tras resolverla:

```bash
python3 <plugin-root>/scripts/issue-delivery <issue> resume
```

## Invariante de reparación y handoff

Aplicar esta regla en cualquier fase y también después de `completed_preserved`. Aplicarla a toda modificación correctiva posterior al inicio de Implement, sin importar si nace de un reporte del usuario, finding de Cua, review humano o automatizado, Action fallida, conflicto o descubrimiento del agente.

Considerar ciclo de reparación toda instrucción que pida ajustar, corregir o cambiar una implementación existente, o que reporte que algo no funciona, se ve mal o no cumple lo esperado. No tratarla como una edición aislada.

1. Reanudar el mismo run y worktree. Capturar el reporte exacto como escenario de aceptación de reparación.
2. Identificar las historias afectadas. Si el caso no estaba en el spec, crear una historia temporal `REPAIR-<n>` dentro del estado ignorado del run con precondición, pasos y resultado esperado; no ampliar el spec remoto por un bug compatible con su intención.
3. Lanzar un worker nuevo de reparación con `implement-package --ticket <ID> --finding <ruta>` (ver
   [phase-implement.md](references/phase-implement.md)) que siga `issue-delivery-implement`, delegue la validación automatizada enfocada a
   `test` y deje la branch en su estado final.
4. Declarar en el ledger del blocker la superficie afectada y la evidencia mínima necesaria: `STATIC`, `TEST`, `API_COMMAND`, `LOCAL_RUNTIME` o `UI`.
5. Levantar Local Runtime sólo cuando la integración o el estado ejecutándose sean parte del riesgo. Para `UI`, invocar el reviewer fijado por el modo: `issue-delivery-cua-review` con `reviewerMethod=cua-driver`, `issue-delivery-browser-review` con `codex-browser` o `issue-delivery-playwright-review` con `playwright`.
6. No invocar CUA/browser para cambios exclusivamente backend, documentación, tests, build o lógica no observable en UI. Si una reparación puede invalidar una historia UI aceptada, repetir sólo esa historia con el reviewer fijado.
7. Si la verificación detecta un fallo, volver a `issue-delivery-implement` y repetir. Delegar la detección de ciclos y el límite de dos iteraciones fallidas a `pr-blocker-convergence`.
8. Considerar obsoleta sólo la evidencia cuya superficie pueda verse afectada por el último cambio. Actualizar capturas publicadas cuando corresponda.

Excepción para PR y convergencia de blockers: no correr QA ni reviewer UI sin que el usuario autorice
una ronda (ver [phase-convergence.md](references/phase-convergence.md)); la evidencia de esos cambios son tests y paridad con CI.

Prohibir el handoff hasta disponer de evidencia posterior al último cambio para cada superficie afectada, con SHA verificado. Para UI, exigir PASS del reviewer del modo; para las demás, exigir el test, comando o análisis declarado en el ledger. Si la herramienta necesaria no está disponible, bloquear y explicar el impedimento; no degradar la cobertura.

## Vía express

Si el usuario pide express al lanzar ("express", "hazla express"), o la issue cumple la
elegibilidad y el usuario acepta la propuesta, leer
[express-lane.md](references/express-lane.md) completo y seguirlo: Grill sin entrevista con una
sola aprobación de spec y ticket, sin Refactor, QA ejecutado por este chat con
`"qaMode": "main-session"`, reparación sin preguntar de hallazgos obvios y, al final, squash and
merge con `express-merge` cuando todos los gates pasan. Si el código muestra que
la issue no cumple, volver al flujo normal y decirlo. El resto de esta skill aplica igual.
