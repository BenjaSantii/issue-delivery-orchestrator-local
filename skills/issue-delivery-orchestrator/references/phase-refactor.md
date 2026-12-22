# Refactor

En un run express no hay Refactor: el checkpoint de `implement` pasa directo a `manual-revision`.

Leer [refactor-review.md](refactor-review.md) completamente. Revisar el diff de
implementación contra los `AGENTS.md` aplicables y ejecutar cada gate de esa referencia.

La revisión y sus correcciones las hace un worker nuevo, igual que en Implement: ejecutar
`refactor-package`, lanzar el worker con `spawn` y `prompt` de la salida y esperar su resultado.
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
