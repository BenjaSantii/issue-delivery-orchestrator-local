# QA en conversación nueva y consecuencias persistidas

Aplica sólo a runs con `observabilityVersion: 1`. No modificar el contrato ni los chats de
ejecuciones existentes. Los runs con `Lane: express` no abren conversación de QA: el chat principal
ejecuta el guion y escribe `"qaMode": "main-session"`, según [express-lane.md](express-lane.md);
"Qué comprobar" sigue aplicando. Complementa la revisión de código. LocalReviewer es opcional en todos los
modos. La calibración con ejemplos
humanos queda fuera de esta implementación.

## Abrir el reviewer

Tras Implement/Refactor, preparar una vez el Local Runtime con sus cuentas y datos sembrados.
El chat que implementa se llama `Generador`; el evaluador se llama `QA <run> <commit> <contrato>`.
El implementador entrega spec, tickets, SHA, runtime y URLs; no un relato de por qué su trabajo
debería aprobarse. Mantener el código quieto mientras QA verifica ese candidato.

En Conductor, desde el controlador con acceso al CLI autenticado del host:

```bash
python3 <plugin-root>/scripts/issue-delivery <issue> qa-session \
  --workspace <workspace-id> --implementation-session <session-id> \
  --url http://localhost:<puerto> [--model <modelo> [--effort <esfuerzo>]]
```

Si el run se creó con `--qa-model`/`--qa-effort` (los pone `cloud-launch` en el primer mensaje),
`qa-session` usa esa configuración cuando no recibe `--model`; si no la hay, usa `QA Model`/
`QA Effort` del spec aprobado del run. El Generador no elige el modelo.

`--implementation-session` identifica el chat que llama al QA. Con `--model`, el QA usa ese
modelo del catálogo de Conductor y `--effort`, o el `defaultEffort` del agente si se omite;
el usuario o el lanzamiento eligen así un modelo distinto del Generador. `--effort` sin
`--model` se rechaza. Un modelo o esfuerzo que no esté en el catálogo bloquea; no se cae en
silencio a la herencia. Sin `--model`, el comando hereda agente, modelo y esfuerzo del chat que
llama, desde la configuración real de Conductor; no fija Codex.
Al heredar, si la sesión no expone el modelo, seleccionarlo en Conductor antes de repetir; no
adivinarlo. Conductor no guarda el esfuerzo mientras el chat usa el default del agente: en ese
caso el comando toma el `defaultEffort` del catálogo, que es el que el chat ejecuta.
El estado registra `configurationSource` (`explicit` o `inherited`). El comando verifica la
configuración del chat creado y no reutiliza silenciosamente un QA con otro modelo o esfuerzo.

Una reejecución parcial (`--rerun` con IDs, no `all`) sin `--effort` usa el esfuerzo
`qa.rerunEffort` del perfil, `medium` por defecto, en vez del `QA Effort` del spec o del run; un
`--replace` de esa ronda lo conserva. La primera corrida y `--rerun all` siguen con el esfuerzo de
siempre. Si la configuración no lleva esfuerzo o el modelo no ofrece ese nivel, se queda con el
suyo. El estado lo marca con `effortSource: qa.rerunEffort`.

El comando crea otra sesión en el mismo workspace, sin resume ni historial heredado. Registra
su ID y fija el commit y los hashes de los artefactos aprobados. Reintentar el comando recupera
la sesión de ese candidato, sin duplicarla. Un cambio de código o del contrato exige otra sesión.
Si el CLI no está disponible, ejecutar este paso desde el controlador del host con acceso al
estado del run; no sustituirlo por `codex exec`, `claude --print` o autoevaluación del implementador.

Antes de crear el QA, escribir en el run un brief operativo (por ejemplo
`validation/qa-brief.md`) y pasarlo con `qa-session ... --brief <ruta>`. Contiene sólo hechos para
operar: URLs por rol, cuentas de prueba, datos sembrados con sus IDs, la ruta o pantalla de cada
historia y cómo llegar a cada estado del QA Script. No incluye por qué el trabajo debería aprobarse
ni el relato de la implementación. Sin él, el QA lee código del producto para descubrir esos datos,
lo que en runs medidos fue entre 16 % y 21 % de su consumo.

Después de crear el QA, el Generador espera bloqueado, sin turnos de polling:

```bash
python3 <plugin-root>/scripts/issue-delivery <issue> qa-wait [--timeout-minutes 360]
```

Espera a que el chat registrado deje de estar `working` y devuelve su estado, un resumen de
`validation/qa-results.json` (existe, `reviewSessionId`, casos por estado) y `state`:
`complete` si el QA escribió todos los casos pendientes, o `stopped` con `missing`, `reason`
(`usage-limit` y su hora `resets`, o `unknown`). Inactivo no es terminado: un límite de uso o un
reinicio de la VM también lo dejan inactivo. No valida: el checkpoint lo hace. Con `stopped` por
límite, terminar el turno sin `sleep`; lo retoma un agente externo con `cloud-recover`. Si el
Generador está corriendo y el QA sigue detenido, retomarlo con `qa-resume`. En Claude ejecutarlo con Bash en segundo plano (`run_in_background`) y
terminar el turno; el host vuelve a invocar al Generador cuando el comando termina. En hosts
sin notificación, ejecutarlo en primer plano con un timeout mayor que el suyo. No consultar el
chat de QA con `session status`, `sleep` ni mensajes mientras espera. Si vence, devuelve
BLOCKED y se vuelve a ejecutar; si el QA quedó inactivo sin resultados, revisar su chat antes
de reintentar.

### Si el QA se detiene

El QA actualiza `qa-results.json` después de cada caso, así que un corte no borra lo resuelto.
Cuando su chat se detiene sin terminar (límite de uso, reinicio de la VM, caída del runtime):

1. Volver a levantar el runtime sobre el mismo SHA y comprobar que responde.
2. Retomar **el mismo chat** con
   `qa-resume [--note <ruta-en-el-run>]`. El mensaje le pide seguir donde quedó, sin repetir
   casos ya resueltos; la nota cuenta qué se restauró. Un chat cortado por límite se retoma igual
   después de cambiar de cuenta o de que el límite se reinicie: no hace falta otro.
3. Sólo si ese chat no puede continuar (borrado, contexto agotado o falla al retomarlo), crear un
   reemplazo con `qa-session ... --replace`. Hereda los casos que el QA anterior ya resolvió en
   ese commit y ejecuta sólo los pendientes. También sirve cuando la sesión que implementa cambió
   (por ejemplo una reanudación).

Nunca crear sesiones de QA a mano con `conductor session create` ni registrarlas con scripts
propios: se pierden la recuperación por nombre y la herencia de casos. Si `qa-session` o
`qa-resume` bloquean, detenerse y avisar al usuario con el error.

### QA largo

Con más de seis casos por ejecutar, el chat de QA coordina: agrupa 3 a 5 casos por historia o
superficie y los ejecuta con subagentes nuevos, uno a la vez, porque comparten runtime, DB y datos
sembrados. Él junta los resultados y escribe `qa-results.json` después de cada grupo. Así su
contexto no acumula las capturas y salidas de todos los casos.

### Arnés y scripts reutilizables

Levantar la app completa por caso (por ejemplo un backend con ts-node) y reescribir los scripts en
cada ronda se llevó la mayor parte del tiempo de QA medido. El prompt del QA pide:

- para casos `command` o `API` que llaman código de una app, un único arnés de larga vida por app
  que inicializa el contexto una vez y recibe comandos por stdin o HTTP local, reutilizado entre
  casos (y entre los subagentes de un QA largo);
- agrupar los casos que comparten precondición y setup, y restaurar la DB sólo cuando la
  precondición del caso lo exige;
- que la proyección antes/después lea sólo las tablas de la query del caso;
- guardar arnés y scripts en `validation/qa/scripts/` del run.

Si una ronda anterior del mismo run, o el run más reciente del mismo worktree bajo
`.local-runtime/issue-delivery-orchestrator/`, dejó scripts (en `validation/qa/scripts/` o, en runs
anteriores, junto a las salidas en `validation/qa/`), el prompt nombra esa carpeta: el QA los
reutiliza adaptando los IDs de runtime y de datos sembrados, en vez de reescribirlos.

## En Superset

Desde la terminal del Generador, dentro del workspace de Superset:

```bash
python3 <plugin-root>/scripts/issue-delivery <issue> qa-session \
  --url http://localhost:<puerto> [--url ...] [--brief <ruta-en-el-run>] \
  [--agent <preset|UUID|etiqueta>] [--model <modelo> [--effort <esfuerzo>]]
python3 <plugin-root>/scripts/issue-delivery <issue> qa-wait   # en segundo plano
```

- **Workspace y Generador.** El workspace sale de `SUPERSET_WORKSPACE_ID`. La terminal que
  implementa se toma del QA anterior o, la primera vez, es la única terminal viva; si hay más,
  `qa-session` bloquea y pide `--implementation-session <terminal>` (`superset terminals list
  --local --workspace $SUPERSET_WORKSPACE_ID`).
- **Agente y modelo.** En orden: flags de `qa-session`, `--qa-agent`/`--qa-model`/`--qa-effort`
  con los que se creó el run (los pone `superset-launch`), `QA Model`/`QA Effort` del spec y,
  por defecto, el preset `claude` con `sonnet` y esfuerzo `high` (`medium` si el spec dice
  `Lane: small`). El agente acepta el preset, el UUID de la configuración o su etiqueta, como
  `Claude dev4`. El modelo debe ser `haiku`, `sonnet`, `opus`, `fable` o un ID `claude-*`, con
  `[1m]` opcional; un ID de Conductor como `sonnet-5-5-1m` se traduce a `sonnet[1m]`. Superset
  no valida el modelo, así que `qa-session` lo hace antes de crear la sesión.
- **ID del QA.** El agente de QA no ve el ID de su terminal. `qa-session` lo escribe en
  `validation/qa-session.json` al crearla y el prompt le indica copiarlo a `reviewSessionId`.
- **Aviso de confianza.** Si el agente de QA usa otro perfil que el Generador, Claude Code pide
  confiar en la carpeta. `qa-session` lo acepta solo y espera a que el agente arranque.
- **Esperar y retomar.** `qa-wait` usa `superset agents wait --until settled` y detecta el límite
  de uso en la transcripción. `qa-resume` escribe el mensaje de reanudación en la terminal del
  QA. Si esa terminal ya no existe, usar `qa-session --replace`.

Nunca crear el QA a mano con `superset agents create`: se pierden el registro, el ID del QA y la
herencia de casos.

## En T3

Desde el thread de T3 que implementa:

```bash
python3 <plugin-root>/scripts/issue-delivery <issue> qa-session \
  --url http://localhost:<puerto> [--url ...] [--brief <ruta-en-el-run>] \
  [--agent <provider-instance>] [--model <modelo> [--effort <esfuerzo>]]
```

El motor no puede abrir el thread del QA: el CLI de T3 sólo crea threads en la carpeta del proyecto
o en un worktree nuevo, y el QA tiene que correr en este mismo checkout. Por eso el primer
`qa-session` responde `status: needs_agent_launch` con un pedido y escribe
`validation/qa-launch.json` y `validation/qa-prompt.md`. Con ese pedido:

1. Llamar a la herramienta `t3_thread_launch` con el `title`, `providerInstanceId`, `model` y
   `effort` del pedido, el workspace `{"type": "existing_worktree", "worktreePath": ...}` y como
   mensaje el texto exacto de `messageFile`. No resumirlo ni editarlo.
2. Repetir el mismo `qa-session` agregando `--launched <threadId>`. El motor comprueba con
   `t3 thread show` que el thread corre en este worktree, con ese título, proveedor y modelo, y lo
   registra. Escribe el ID en `validation/qa-session.json`, que el QA copia a `reviewSessionId`.
3. Esperar con `qa-wait` en segundo plano.

- **Generador.** Es el thread que llama, tomado de `T3CODE_THREAD_ID`.
- **Proveedor y modelo.** En orden: flags de `qa-session`, `--qa-agent`/`--qa-model`/`--qa-effort`
  del run, `QA Model`/`QA Effort` del spec y, por defecto, el proveedor del thread que implementa
  con `sonnet` y esfuerzo `high` (`medium` con `Lane: small`). `--agent` es el ID de una instancia
  de proveedor de T3, como `claudeAgent` o `claude-dev4`. El modelo se traduce al slug de T3
  (`sonnet-5-5-1m` y `sonnet` pasan a `claude-sonnet-5-5`) con la lista de modelos que T3 guarda en
  `~/.t3/caches/<instancia>.json`.
- **Esperar y retomar.** `qa-wait` consulta `t3 thread show` hasta que el thread no tenga un run
  activo y detecta el límite de uso en sus últimos mensajes. `qa-resume` le escribe con
  `t3 thread send`. Si el thread ya no sirve, usar `qa-session --replace` y repetir el lanzamiento.

No abrir el QA con `t3 thread start` ni en otro worktree: el registro lo rechaza.

## En Paseo

Desde el agente de Paseo que implementa:

```bash
python3 <plugin-root>/scripts/issue-delivery <issue> qa-session --url <url> [--agent <provider>]
python3 <plugin-root>/scripts/issue-delivery <issue> qa-wait
python3 <plugin-root>/scripts/issue-delivery <issue> qa-resume
```

- **Generador.** Es el agente que llama, tomado de `PASEO_AGENT_ID`.
- **QA.** `qa-session` crea otro agente con `paseo run` en el mismo workspace y el mismo worktree,
  en modo `bypassPermissions`, y escribe su ID en `validation/qa-session.json`. El provider es
  `claude-dev5` salvo `--agent`. El modelo sigue el orden de siempre (`--model`, el spec, `sonnet`
  con `high`) y se traduce al ID del provider con `paseo provider models`; el esfuerzo pasa como
  `--thinking`.
- **Esperar y retomar.** `qa-wait` usa `paseo wait` y `paseo inspect`, y busca el límite de uso en
  `paseo logs`. `qa-resume` le escribe con `paseo send`. Si el agente ya no sirve, usar
  `qa-session --replace`.

No crear el agente de QA a mano con `paseo run`: el registro sólo acepta el que crea `qa-session`.

## Otros hosts

En Codex/Vanilla, usar el mecanismo del host para abrir un chat o reviewer con contexto
nuevo, en el mismo worktree/runtime, y registrar su recibo con `qa-register --receipt <ruta>`:

```json
{"host": "codex", "freshContext": true, "implementationSessionId": "impl-id", "reviewSessionId": "qa-id"}
```

El controlador obtiene esos IDs del host; no inventarlos ni renombrar el mismo chat como QA.
Conductor exige la creación/verificación real con qa-session y no admite este registro manual.
Si el host no puede crear un contexto independiente, devolver BLOCKED. Entregar al nuevo chat
las entradas anteriores y esta referencia. No crear otro worktree ni levantar otro stack.

## Qué comprobar

El reviewer no edita producto ni repara: ejecuta el guion aprobado sobre la app real, con el
reviewer web/nativo del modo y el especialista móvil cuando corresponda. Guarda scripts y
evidencia bajo el run ignorado. Comprueba el efecto de cada operación y su lectura posterior,
no sólo el clic, selector, toast o código HTTP.
En Conductor esto siempre significa web y simulación de teléfono con la skill mobile-web-review;
no pedir teléfono/ADB ni bloquear por su ausencia. Declarar las limitaciones de SO/GPS/permisos
como no observadas y usar simulación/tests de callbacks para las reglas verificables.
Aplicar [conductor-validation.md](conductor-validation.md): usar localhost en puertos 3001–3004
para las vistas web; comprobar GPS, Alert y otros contratos nativos con Jest o scripts. Un caso
respaldado por esas assertions y su evidencia web aplicable puede ser PASS sin dispositivo ni
WAIVED. Conservar la distinción entre lógica probada y comportamiento del SO no observado.

Para casos que escriben, reintentan, rechazan o revierten persistencia, verificar la DB local:

- capturar antes y después mediante queries que proyecten los campos del caso;
- comprobar valores, IDs, relaciones, auditoría, ausencia de duplicados y ausencia de cambios
  indebidos en rechazos/rollback, según el contrato;
- consultar con transacciones READ ONLY y registrar la salida de `SHOW transaction_read_only`;
- usar la conexión de la DB del runtime registrado, nunca producción. No publicar DSN, tokens,
  datos reales ni credenciales. No escribir directamente en DB para fabricar el resultado;
- guardar los estados como JSON, query redactada y prueba del destino local/read-only.

Al diseñar el guion, marcar `DB` en Evidence para todo caso que requiera esta comprobación.
La concurrencia siempre la exige. Falta de acceso a DB es BLOCKED, no NOT_APPLICABLE. Sólo
un caso visual/sin consecuencia persistida puede declarar NOT_APPLICABLE con una razón concreta.

## Resultado

El reviewer escribe `validation/qa-results.json` y el manifiesto UI del modo, y devuelve findings
reproducibles al controlador. Añadir `reviewSessionId` al nivel raíz y, en cada caso PASS:

```json
{
  "persistence": {
    "status": "VERIFIED",
    "runtimeId": "<runtime-id>",
    "expectation": "Una sola evaluación asociada a la visita correcta",
    "before": "<run>/validation/qa/QA-001-before.json",
    "after": "<run>/validation/qa/QA-001-after.json",
    "query": "<run>/validation/qa/QA-001.sql",
    "readOnlyProof": "<run>/validation/qa/QA-001-readonly.json",
    "expectedAfter": {"visitId": "seeded-visit", "count": 1, "score": 7}
  }
}
```

El archivo after debe contener exactamente la proyección JSON esperada. La prueba read-only
se construye con el destino del runtime y el resultado observado de la consulta del servidor:

```json
{"runtimeId": "<runtime-id>", "target": "local-runtime", "transactionReadOnly": true}
```

Para un caso sin DB: `"persistence": {"status": "NOT_APPLICABLE", "reason": "Sólo cambia el espaciado"}`.
No se acepta esta excepción en concurrencia ni cuando el guion marca Evidence con DB.

El controlador consume los archivos, publica con `publish-run` y completa el checkpoint.
Si el spec o los tickets se vuelven a publicar con `publish-linear-block` después del checkpoint
del Grill, el motor reescribe la copia aprobada del run con el bloque que Linear guardó
(normalizado) y registra su hash en `publishedArtifacts`. El QA lee siempre el texto publicado; el
QA ya hecho queda fijado al anterior y su próxima ronda es un `--rerun` que hereda las filas
iguales; si el commit no cambió y ninguna fila del QA Script cambió, `qa-carry` lo vuelve a fijar
sin correr QA ("Tras un cambio del spec sin cambio de código").
Se rechazan resultados del implementador, de otro reviewer, de otro runtime/commit/contrato o
con estado persistido distinto del esperado. El motor valida el recibo y los artefactos; la
ejecución real de las queries y la procedencia del contexto nativo se auditan con la sesión del
host, no se prueban criptográficamente con un JSON. Mantener FAIL/BLOCKED y waivers del usuario.
Reparar mediante Implement y repetir los casos invalidados desde una conversación independiente.

## Reejecución parcial tras una reparación

Un commit nuevo exige otra conversación de QA, pero no repetir todo el guion. Al crearla, el
Generador lista los casos que su reparación puede afectar (los mismos que
`issue-delivery-implement` declara invalidados) y los pasa con `--rerun`:

```bash
python3 <plugin-root>/scripts/issue-delivery <issue> qa-session \
  --workspace <workspace-id> --implementation-session <session-id> \
  --url http://localhost:<puerto> --rerun QA-002 --rerun QA-005
```

- Se reejecutan los casos pedidos, todo caso que no quedó `PASS` y los que falten. Los `PASS`
  restantes se heredan con su commit y su evidencia; una cadena de reparaciones conserva el
  commit original de cada caso.
- El motor archiva el resultado anterior como `validation/qa-results-<commit12>.json` y registra
  en `qaSession.carried` el origen de cada caso heredado. El nuevo QA escribe sólo los casos que
  ejecuta y no toca la evidencia de los heredados.
- Sólo se reutiliza si el resultado anterior es del QA registrado y su commit, y ese commit sigue
  siendo ancestro de HEAD. Si no, `qa-session` devuelve BLOCKED y se repite sin `--rerun`.
- Cambios del spec o los tickets. `qaSession.qaCaseSha256` guarda un hash por fila de la tabla
  `## QA Script` del spec aprobado. Si el spec o los tickets cambiaron desde el QA anterior (por
  ejemplo una ronda de review que reescribió el spec sin tocar el guion), se siguen heredando los
  `PASS` cuya fila no cambió; se reejecutan además los casos nuevos y todo caso cuya fila cambió.
  Antes de completar la revisión manual basta el `--rerun` explícito; después, la herencia a
  través del cambio exige `--user-approved`. Cada heredado así lleva `artifactsChanged` (`spec`,
  `tickets`) en `qaSession.carried`, y el comentario de QA en Linear y GitHub lo indica. Los QA
  registrados antes de esta versión no guardan esos hashes: con el spec o los tickets cambiados,
  `qa-session --rerun` bloquea y el QA se repite completo. Si además el commit es el mismo y
  ninguna fila cambió, no hay caso que repetir: usar `qa-carry` (sección siguiente).
- No pedir con `--rerun` un caso `command` cuyo único paso sea correr tests, typecheck o lint si la
  reparación ya los corrió con la skill `test` sobre el commit nuevo y pasaron: se hereda su PASS.
  Anotar en el handoff qué comando de `test` lo cubre. Sí repetirlo si la reparación no los corrió
  o si falló alguno.
- Ante duda, `--rerun all`. Migraciones, schemas o contratos compartidos, auth/permisos y
  cambios transversales (layout, navegación, datos sembrados) siempre usan `all`.
- El checkpoint valida los heredados contra su archivo archivado (capturas, salidas y
  persistencia) y el comentario de Linear indica qué casos se heredaron y de qué commit.

## Tras un cambio del spec sin cambio de código

Cuando un cambio pequeño del spec o los tickets aprobados (por ejemplo una ronda de review que
reescribe prosa y se republica con `publish-linear-block`) no toca ninguna fila del QA Script ni
el código, no hay casos que repetir y `qa-session --rerun` no aplica. Con el QA terminado:

```bash
python3 <plugin-root>/scripts/issue-delivery <issue> qa-carry [--user-approved "<palabras del usuario>"]
```

No lanza ningún reviewer: igual que `qa-rebase`, archiva el resultado del QA como
`validation/qa-results-<commit12>-<sesión8>-carry.json`, escribe el `qa-results.json` de HEAD con
todos los casos heredados y fija el QA al spec, los tickets y los hashes de fila actuales. Exige:

- un QA registrado y terminado, con resultados del reviewer registrado;
- HEAD igual al commit verificado. Si el commit cambió, bloquea: tras un rebase con el mismo parche
  usar `qa-rebase`, si no `qa-session --rerun`;
- hashes por caso (`qaCaseSha256`); los QA registrados antes de la 1.10.0 bloquean y se repiten con
  `qa-session --rerun all`;
- todas las filas del QA Script con el mismo hash y el mismo conjunto de casos. Si cambió una fila
  o hay un caso nuevo, bloquea con esos casos y remite a `qa-session --rerun <casos>`, que hereda
  el resto; si se eliminó un caso, también bloquea;
- todos los casos en `PASS` o `WAIVED`. Un `WAIVED` se hereda con la excepción del usuario sólo en
  el mismo commit: una reparación o un rebase posterior lo reejecuta.

Si la revisión manual ya se completó, exige `--user-approved` con las palabras del usuario y las
guarda. Si el spec y los tickets no cambiaron respecto de lo fijado, responde `unchanged` sin
tocar nada. `qaSession.specCarries` registra cada herencia (artefactos cambiados, hashes
anteriores, hora y autorización) y los comentarios de QA en Linear y GitHub dicen que el QA se
heredó sin repetirse tras el cambio, con las palabras del usuario cuando las hay. Después correr
`publish-run` y el checkpoint: el checkpoint exige el comentario publicado para el spec y los
tickets actuales, no sólo para el commit.

Usarlo sólo cuando el cambio no altera lo que el QA verificó (prosa, alcance fuera del guion,
tickets reformulados). El motor compara sólo las filas de la tabla `## QA Script`: el riesgo de que
un cambio fuera de la tabla invalide un caso no lo detecta nadie más. Ese riesgo lo asume el
usuario con su autorización: tras la revisión manual el motor exige sus palabras, y antes el
controlador sólo lo usa si el cambio claramente no toca lo verificado. Ante duda, preguntar al
usuario y usar `qa-session --rerun` con los casos afectados.

## Tras un rebase o restack

Un `restack` o un rebase cambia el commit aunque el parche de la rama sea el mismo, y el QA está
fijado a un commit. No repetir el QA ni marcar casos como WAIVED por eso. Con el QA terminado:

```bash
python3 <plugin-root>/scripts/issue-delivery <issue> qa-rebase [--rerun <QA-ID>] [--old-base <sha>]
```

El motor compara el parche propio de la rama antes y después (`git patch-id` contra su base) y, si
es idéntico, fija el QA al nuevo HEAD: cada PASS se hereda del commit equivalente y el comentario
lo indica. Si el spec o los tickets cambiaron, aplica la regla de filas de la reejecución parcial:
los casos cuya fila cambió quedan pendientes y, tras la revisión manual, hace falta
`--user-approved`. Antes, revisar qué cambió entre la base vieja y
la nueva (`git diff --stat <base-vieja> <base-nueva>`): si toca la superficie de un caso, pasarlo
con `--rerun` y ejecutarlo con `qa-session ... --replace`. Si el parche cambió, el comando bloquea
y el QA corre de nuevo para HEAD. Los runs que registraron el QA antes de esta versión no guardan
la base: pasarla con `--old-base` (la punta de la rama padre o el merge-base de entonces).

## Después de la revisión manual

Una vez completada la revisión manual, el QA no se repite por blockers de review o de CI: `publish-run`
omite republicar un QA de un commit anterior y la validación de la PR dice en qué commit se verificó.
En las fases `pr-creation` y `review-convergence`, `qa-session` bloquea salvo que el usuario autorice una
ronda: pasar sus palabras con `--user-approved` y sólo los casos que el cambio puede afectar con
`--rerun`. Un `qa-rebase` tras un restack no ejecuta QA y no necesita autorización; un `qa-carry`
tras un cambio del spec tampoco ejecuta QA, pero sí exige `--user-approved`.

