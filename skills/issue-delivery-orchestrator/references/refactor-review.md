# Criterios obligatorios de Refactor

Aplicar esta revisión únicamente al código humano de producto creado o modificado por el run.
Obedecer primero los `AGENTS.md` aplicables cuando establezcan una regla más específica. Excluir
lockfiles, migraciones generadas, snapshots y otros artefactos generados mecánicamente; registrar
cada exclusión.

## Tratamiento de tests

Excluir del scope de Refactor todos los archivos de test: unitarios e integración (`*.spec.*`,
`*.test.*`, directorios `__tests__` o equivalentes) y E2E (por ejemplo Playwright, Cypress o el
patrón definido por el repositorio). No aplicarles los gates de capas, helpers, clean code ni
tamaño, y no refactorizarlos por iniciativa propia durante esta fase.

Permitir modificar un test sólo cuando un archivo de producto refactorizado obligue a mantener sus
referencias y el comportamiento validado:

- actualizar imports o paths después de mover una unidad;
- ajustar nombres de símbolos, tipos, fixtures o mocks;
- actualizar selectores o referencias E2E que cambiaron legítimamente;
- alinear referencias de expectativas con nombres o shapes aprobados, sin cambiar el comportamiento
  esperado ni debilitar la aserción.

Limitar el cambio al ajuste necesario. No reestructurar suites, extraer helpers de test, reorganizar
casos, cambiar estilo ni ampliar o reducir cobertura como parte de Refactor. Si el test falla por un
problema ajeno al refactor, no modificarlo para ponerlo verde. Registrar cada test ajustado, el
archivo de producto que originó el cambio y la referencia concreta que debió alinearse.

## Preparar la revisión

1. Construir el scope de Refactor desde los archivos de producto del diff de implementación y los
   commits adoptados de la issue. Mantener los tests en un conjunto separado de alineación.
2. Identificar archivos de producto creados y modificados, su cantidad de líneas actual y, para
   archivos existentes, su cantidad de líneas en el baseline anterior al run.
3. Clasificar los archivos de producto por responsabilidad: controller, service, repository,
   helper/utilidad, componente u otro.
4. Inspeccionar implementaciones y llamadas reales; no aprobar por nombre de archivo.

## Gate de capas

### Controllers

- Mantenerlos como adaptadores de transporte: recibir y validar la entrada, obtener contexto,
  delegar a un service y formar la respuesta.
- Rechazar reglas de negocio, decisiones de dominio, coordinación de casos de uso, acceso directo a
  repositories, formación de queries, filtrado de entidades o mutaciones de persistencia.
- Extraer toda lógica de negocio introducida hacia el service dueño.

### Services

- Mantener en el service dueño las reglas, decisiones, invariantes y coordinación del caso de uso.
- Rechazar formación de queries: query builders, joins, condiciones ORM, selects, ordenamiento,
  paginación o composición de filtros de persistencia.
- Delegar cada consulta a un método específico del repository, nombrado por la intención del caso
  de uso. Evitar pasar al repository una query formada por el service.
- No trasladar reglas de negocio al repository para eliminar lógica del service.

### Repositories

- Limitar su responsabilidad a consultas, persistencia y traducción de datos de su módulo.
- Permitir la construcción de queries necesaria para implementar sus métodos específicos.
- Rechazar reglas de negocio, decisiones de flujo, autorización de dominio, coordinación de casos
  de uso o comportamiento que dependa de la intención del usuario.

Marcar `NOT_APPLICABLE` con evidencia cuando el diff no cree ni modifique alguna de estas capas.

## Gate de helpers y reutilización

Antes de aceptar un helper nuevo:

1. Buscar por intención, nombre, firmas y operaciones equivalentes primero dentro de la app y luego
   en todo el repositorio.
2. Reutilizar una opción existente cuando su contrato y ownership sean compatibles; no duplicarla
   con otro nombre.
3. Si el mismo helper ya existe localizado en otro lugar y ambos son consumidores reales, extraer
   las dos implementaciones hacia el scope compartido más estrecho que las pueda poseer.
4. No crear una abstracción compartida para un único consumidor ni ampliar un contrato sólo para
   aparentar reutilización.

Registrar búsquedas ejecutadas, coincidencias evaluadas y decisión de reuse, extracción o
implementación local.

## Gate de diseño y clean code

Revisar y corregir únicamente problemas introducidos o agravados por el run:

- responsabilidades mezcladas o ownership duplicado;
- lógica duplicada, divergente o conocimiento repetido;
- god objects, módulos superficiales o wrappers pass-through sin conocimiento propio;
- funciones largas, anidamiento evitable, control de flujo difícil de seguir o side effects
  ocultos;
- APIs con boolean flags ambiguos, parámetros primitivos sin semántica o contratos más amplios que
  sus consumidores reales;
- acoplamiento indebido entre módulos, abstracciones con fugas o dependencias en dirección
  contraria a la arquitectura;
- estado global mutable, magic values relevantes, código muerto y generalización especulativa;
- nombres que no expresen intención o comentarios usados para compensar una estructura confusa.

No aplicar patrones de diseño por catálogo. Cada refactor debe eliminar un problema observable y
mantener interfaces pequeñas, cohesión alta y complejidad oculta por el dueño correcto.

## Gate de reglas y ADRs

Ejecutar el `Check` de cada fila de `### Applicable rules and ADRs` del spec contra el diff del run.
Corregir dentro del allowlist cada violación concreta y registrar la fila, la evidencia y el
cambio. Si una regla o un ADR que gobierna un archivo del diff no está en la tabla, aplicarlo
igual y anotarlo en el recibo. Si cumplirlo exige cambiar una decisión del spec, devolver
`NEEDS_USER_DECISION`.

## Gate de UI

Si el scope incluye archivos que renderizan UI, leer [ui-review.md](ui-review.md) completamente y
aplicarlo a esos archivos. Si no incluye ninguno, marcar `NOT_APPLICABLE` con evidencia.

## Gate de tamaño

Medir con `wc -l` todos los archivos humanos de producto creados o modificados. No contar tests:

- Un archivo nuevo no puede superar 200 líneas. Dividirlo por responsabilidades cohesivas antes de
  aprobarlo.
- Un archivo existente de hasta 200 líneas no puede cruzar el límite debido al run.
- Un archivo que ya superaba 200 líneas puede conservar su deuda previa, pero el run no debe
  aumentarlo materialmente. Usar como umbral operativo un crecimiento neto superior a 20 líneas o
  la incorporación de una responsabilidad nueva: cualquiera de ambos exige extraer el nuevo bloque
  hacia su dueño correcto.
- No dividir mecánicamente sólo para satisfacer el conteo. La extracción debe mejorar ownership,
  cohesión o profundidad del módulo.

Si un formato humano es indivisible por contrato y supera el límite, bloquear o registrar una
excepción sustentada en el spec o `AGENTS.md`; no inventar excepciones por conveniencia.

## Recibo y cierre

Guardar un recibo Markdown bajo
`.local-runtime/issue-delivery-orchestrator/<run-id>/validation/refactor-review.md` con:

| Gate | Resultado | Evidencia | Cambios realizados |
| --- | --- | --- | --- |
| Controllers | PASS / FIXED / NOT_APPLICABLE | Paths y símbolos | Resumen |
| Services | PASS / FIXED / NOT_APPLICABLE | Paths y símbolos | Resumen |
| Repositories | PASS / FIXED / NOT_APPLICABLE | Paths y símbolos | Resumen |
| Helpers/reuse | PASS / FIXED / NOT_APPLICABLE | Búsquedas y paths | Resumen |
| Diseño/clean code | PASS / FIXED | Findings inspeccionados | Resumen |
| Reglas y ADRs | PASS / FIXED | Filas del spec y resultado de cada Check | Resumen |
| UI | PASS / FIXED / NOT_APPLICABLE | Archivos UI revisados y observaciones | Resumen |
| Tamaño | PASS / FIXED | Conteos baseline/final | Resumen |

Incluir además:

- allowlist final;
- tests excluidos del Refactor y tests ajustados únicamente para alinear referencias;
- excepciones y exclusiones justificadas;
- archivos que salieron del allowlist para corregir `AGENTS.md`;
- recibo de `test` posterior al último refactor;
- resultado final y validaciones no ejecutadas.

No emitir el checkpoint de Refactor mientras exista un gate `FAIL`, una excepción sin fuente o una
validación atribuible al refactor pendiente.
