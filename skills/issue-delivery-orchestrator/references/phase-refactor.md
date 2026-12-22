# Refactor

En un run express no hay Refactor: el checkpoint de `implement` pasa directo a `manual-revision`.

Leer [refactor-review.md](refactor-review.md) completamente. Revisar el diff de
implementación contra los `AGENTS.md` aplicables y ejecutar cada gate de esa referencia.

Si `size-check` informa cero líneas de producto (sólo tests, documentos o archivos generados), no
lanzar el worker: los gates de esa referencia sólo miran código de producto. El principal ejecuta el
`Check` de cada fila de `### Applicable rules and ADRs`, escribe el recibo con los demás gates en
`NOT_APPLICABLE` y completa el checkpoint. Si un `Check` falla, sí lanzar el worker.

En los demás casos, la revisión y sus correcciones las hace un worker nuevo, para que el chat
principal no cargue el diff completo: ejecutar `refactor-package`, lanzar el worker con `spawn` y
`prompt` de la salida y esperar su resultado. Con `observabilityVersion: 1`, medirlo con
`metrics-start --unit refactor --attempt <N>` antes de lanzarlo y `metrics-finish` con la misma
unidad al terminar; así sus tokens quedan separados de los del chat principal.
El paquete trae el baseline del delta, el allowlist, el spec, esta referencia y la ruta del recibo.
El principal verifica el recibo y completa el checkpoint; no revisa el diff en este chat.

- Allowlist: archivos cambiados por la implementación de este run y por commits preexistentes adoptados de la issue.
- Salir del allowlist sólo para corregir una violación concreta de `AGENTS.md`; registrar regla, archivo y razón.
- No hacer refactors especulativos.
- Invocar `test` después del último cambio de cada commit de refactor y consumir su recibo.
- Guardar el recibo de revisión bajo el directorio ignorado del run. No completar la fase con
  criterios `FAIL` o sin evidencia.

Completar la fase con:

```bash
python3 <plugin-root>/scripts/issue-delivery <issue> checkpoint --phase refactor \
  --artifact refactor-review=<ruta-del-recibo>
```
