# PR

Leer [pr-quality.md](pr-quality.md) completamente antes de esta fase. El motor exige los
gates siguientes. La revisión local está sujeta al permiso explícito del usuario; un gate pendiente
no autoriza su ejecución. No abrir la PR para "ver qué dice el bot".

0. **Tamaño.** Ejecutar `size-check`. Con `NEEDS_DECISION` sin decisión registrada, preguntar al
   usuario y dividir o registrar `size-decision` antes de seguir; `ensure-pr` rechaza una PR nueva
   en ese estado.
1. **Paridad con CI.** Antes de invocar `test`, revisar el delta de tests según
   [retained-tests.md](../../test/references/retained-tests.md); delegar el recorte de duplicados
   nuevos a Implement y conservar los casos del QA Script. No usar el Refactor de producto
   para ampliar o reducir cobertura. Invocar `test` en modo paridad con CI `completa` sobre el
   delta completo del candidato final contra `origin/<prTarget>`. Es la única corrida de suites
   completas del run; los tickets, el refactor y la convergencia usan tests focales. Reparar todo `branch-caused` con
   `issue-delivery-implement` antes de seguir. Nunca pushear una branch que ya se sabe roja en
   lint, typecheck, tests o chequeos de
   contrato/migraciones.
2. **Review previa a la PR (opcional).** LocalReviewer no es requisito en ningún modo. No
   ejecutarlo, no pedir permiso para correrlo y no esperar un recibo para abrir la PR: seguir tras
   QA y paridad CI y declarar en la validación `LocalReviewer: NOT_RUN — opcional`, sin fabricar
   PASS. Si el usuario pide una ejecución, correrla con el alcance, SHA y provider/modo que
   autorice, según `pr-blocker-convergence` y [pr-quality.md](pr-quality.md), procesar
   sus findings como ronda `00` y registrar el recibo con `record-pre-review --receipt <ruta>`.
   Las revisiones posteriores de GitHub se mantienen en todos los modos.
3. **PR y validación visible.** Crear el body dentro del run, escribir
   `validation/pr-validation.md` y ejecutar:

   ```bash
   python3 <plugin-root>/scripts/issue-delivery <issue> ensure-pr --body-file <ruta>
   python3 <plugin-root>/scripts/issue-delivery <issue> publish-run
   ```

   `publish-run` publica evidencia UI, resultados QA y el bloque de validación desde la carpeta
   del run. En la PR deja una imagen por historia, el resto colapsado y links a Linear, que guarda
   el detalle completo. Los comandos `publish-evidence`, `publish-qa-results` y
   `publish-validation` siguen disponibles para publicar una sola parte.

   El bloque de validación reemplaza el bloque marcado del body con el recibo del HEAD
   pusheado. Los checkpoints `pr-creation` y `review-convergence` bloquean si ese bloque no
   corresponde al HEAD actual.

El motor sube las capturas a Linear y a la evidence branch del perfil, fuera del diff de producto.
No editar a mano el comentario de evidencia ni insertar URLs de uploads de Linear en GitHub.

Si un run antiguo ya publicó links rotos, repararlos sin repetir la validación funcional:

```bash
python3 <plugin-root>/scripts/issue-delivery <issue> repair-evidence-links
```

Este comando debe rehostear exactamente las PNG ya aceptadas y actualizar el comentario idempotente; no autoriza a sustituirlas por capturas distintas.

La PR debe ser normal, no draft, siempre hacia la branch target del perfil, sin asignar reviewers.
Reutilizar una PR abierta compatible. Una PR cerrada sin merge requiere decisión; una ya mergeada
exige issue/branch de seguimiento.

Completar la fase con `python3 <plugin-root>/scripts/issue-delivery <issue> checkpoint --phase pr-creation`.
