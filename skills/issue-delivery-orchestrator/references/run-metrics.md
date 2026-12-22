# Métricas de entrega

Aplica sólo si `status` devuelve `observabilityVersion: 1`. No añadir el flag a un estado
existente ni instrumentar una entrega en curso para migrarla. Los datos viven en `metrics/`
bajo el run ignorado; no pertenecen al código de producto.

## Tickets e intentos

El controlador es el único escritor de métricas/publicaciones. Antes de empezar un ticket,
con un límite de commit limpio, ejecutar:

```bash
python3 <plugin-root>/scripts/issue-delivery <issue> metrics-start \
  --unit TICKET-001 --attempt 1 --model gpt-6.1-sol --effort high
```

Después del commit validado, o al terminar un intento fallido/bloqueado, ejecutar:

```bash
python3 <plugin-root>/scripts/issue-delivery <issue> metrics-finish \
  --unit TICKET-001 --attempt 1 --status PASS --receipt <run>/metrics/receipts/TICKET-001.json
```

Estados: `PASS`, `FAIL`, `BLOCKED`, `NO_OP`. PASS/NO_OP requieren un límite limpio. Un intento
FAIL/BLOCKED con cambios sin commit conserva el tiempo y declara su delta como N/D; no commitear
código roto sólo para medirlo. No falsear un PASS para registrar tiempo. Un nuevo ciclo usa otro
`--attempt`; reintentar finish del mismo intento es idempotente, no una reparación nueva.

Recibo opcional de observaciones (omitir lo que no se haya medido):

```json
{
  "checks": {"passed": 12, "failed": 0, "blocked": 0},
  "repairCycles": 1,
  "findings": [{"id": "F-ROUTE-RACE", "severity": "high", "duplicateOf": null}],
  "waitingIntervals": [
    {"reason": "infrastructure", "startedAt": "2026-10-20T10:00:01Z", "finishedAt": "2026-10-20T10:00:09Z"}
  ]
}
```

Los intervalos deben estar dentro de la unidad y no solaparse. `human` e `infrastructure`
se separan del tiempo total; sin intervalos observados, el desglose de ejecución es N/D,
no cero. IDs de findings estables en todo el run; `duplicateOf` apunta al hallazgo ya conocido.
No aumentar conteos por repetir el mismo fallo o volver a ejecutar el mismo comando.

## Fases y tokens

Cada checkpoint registra automáticamente una unidad `phase-<fase>`, con tiempo y delta entre
sus commits. Puede recibir las observaciones con `checkpoint --metrics-receipt <ruta>`.
Los fallos y ciclos se anotan al ocurrir y se resumen en ese recibo al cerrar la fase.

Los tokens salen de los transcripts que Claude Code escribe en la misma máquina
(`<CLAUDE_CONFIG_DIR o ~/.claude>/projects/*/<sesión>.jsonl`, con un archivo por sub-agente).
Funciona igual en Paseo y en la VM de Conductor, cuenta cada solicitud una vez por su ID de
mensaje y registra el modelo y el esfuerzo que se enviaron de verdad, no los que se declararon en
metrics-start.

`metrics-finish` de un ticket importa solo, como `dedicated`, los workers que este chat lanzó con
un paquete de ese ticket (o de un finding con el mismo nombre que la unidad) dentro del intervalo
del intento. No hace falta otro comando; su salida dice en `workerUsage` si lo logró. Para
reintentar a mano: `metrics-usage --unit TICKET-001 --attempt 1`.

Para importar otra sesión en una unidad:

```bash
python3 <plugin-root>/scripts/issue-delivery <issue> metrics-usage \
  --unit TICKET-001 --attempt 1 --session <id> --attribution dedicated
```

`dedicated` sólo sirve para una sesión contenida enteramente en el intervalo de ese ticket,
iniciada después de metrics-start y terminada antes de metrics-finish. Si comparte contexto o
trabajo con varios tickets/fases, usar `shared`: el consumo queda identificado como compartido,
sin repartirlo artificialmente. No crear sesiones extra sólo para conseguir esta atribución.
Repetir imports no suma de nuevo los mismos reportes; el total del run deduplica solicitudes.
Nunca sumar contadores acumulativos, caché o razonamiento encima de entrada+salida.

Antes de cada resumen final, pausa o bloqueo, importar el chat propio con sus sub-agentes:

```bash
python3 <plugin-root>/scripts/issue-delivery <issue> metrics-session --label Generador
```

Con ese import el reporte también reparte los tokens por fase, según la hora de cada solicitud: por
eso las filas `phase-*` quedan N/D hasta que se importa el chat. Incluyen los tickets y workers de
esa fase, así que no se suman con las demás filas.

Queda en una fila propia `session-Generador`; sólo faltan las solicitudes del turno en curso
posteriores al comando. Al terminar el chat de QA: `metrics-session --session <id-qa> --label QA`.
En Paseo `<id-qa>` puede ser el ID del agente; el motor lo traduce a la sesión de Claude.
Reimportar una sesión no duplica tokens.

Conductor sirve a Claude por un proxy propio (`served_by_anthropic: false` en el init). El proxy
no cambia los tokens que devuelve la API, pero su stream trae los tokens de salida de cada
mensaje a medias y su `modelUsage` mezcla el chat con todos sus sub-agentes; por eso el
transcript local manda. Si no existe, se usa el de Conductor como antes: el evento `result` de
cada turno, con la diferencia de `modelUsage` contra el turno anterior. En Conductor,
`metrics-session` además lee del CLI los límites de turno que miden las esperas. Cada import
guarda `route` (proveedor y credencial del transcript) para separar los dos hosts al comparar.

Se puede importar un export completo del CLI de Conductor con `--transcript <archivo-en-el-run>`;
conservar exports bajo `logs/` o `metrics/receipts/`, no junto a los registros internos
`metrics/*.json`. Un formato no soportado, una transcripción truncada o un host sin datos reales
se muestran como N/D. No estimar tokens ni deducir dinero facturado de una suscripción: el
`costUSD` de Claude Code es precio de lista calculado en local.

## Esperas automáticas

El motor mide las esperas sin que el agente las reporte. No hay que agregar intervalos al
recibo para estos casos:

- `resume` guarda como espera humana el tiempo entre `block` y la reanudación.
- `wait-review` guarda su duración como espera de infraestructura.
- `metrics-session` guarda, del chat importado, el tiempo entre el fin de un turno y el siguiente
  mensaje como espera humana, y la duración de cada comando de test, lint o typecheck. Los chats
  con etiqueta `QA...` aportan tests, no esperas humanas.

El comentario muestra por unidad la espera humana, la de infraestructura, el tiempo de tests/lint
y la ejecución, que es el total menos las esperas. Las esperas solapadas cuentan una vez. Sin un
chat principal importado que cubra la unidad, la ejecución queda N/D y la espera humana se marca
`(sin chat)`, porque sólo incluye los bloqueos. Por eso conviene importar el chat principal con
`metrics-session` antes del resumen final, como indica la sección anterior. Un Grill hecho en
otra conversación, por ejemplo local antes de `cloud-launch`, no entra en estas mediciones.

## Linear e interpretación

metrics-finish, metrics-usage y los checkpoints actualizan un único comentario
`Métricas de entrega — <run-id>`. Con comentarios deshabilitados, usan el bloque `metrics` de la
descripción, conservando el resto. `publish-metrics` reintenta una publicación fallida desde los
datos locales. Un fallo de publicación no invalida código validado, pero debe reportarse.

El comentario separa producto/tests, adiciones/eliminaciones y el delta final contra la target
(o declara que sólo pudo medir desde la adopción). Tickets, fases y reparaciones se solapan:
no sumar sus tiempos/deltas como si fueran trabajo independiente. El total de tokens es sólo
el consumo observado de solicitudes únicas importadas, no necesariamente toda la entrega.
Comparar por modelo, esfuerzo y dificultad, junto con los fallos distintos que cada etapa
detectó. Tokens por línea y cantidad de tests no son medidas de calidad ni gates de aprobación.
