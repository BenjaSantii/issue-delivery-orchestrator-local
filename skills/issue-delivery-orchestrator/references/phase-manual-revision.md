# Revisión manual

En un run express no abrir conversación de QA: el chat principal ejecuta el QA Script según
[express-lane.md](express-lane.md). Lo demás de esta sección (runtime, reviewer del
modo, DB, evidencia, `publish-run` y checkpoint) aplica igual.

Si `observabilityVersion: 1`, leer [fresh-qa.md](fresh-qa.md) y abrir/registrar una
conversación nueva de QA, con el mismo runtime y los artefactos aprobados fijados al SHA.
En Conductor usa el `--model`/`--effort` pedidos para el QA o, si no se indican, hereda los del
chat que llama, sin fijar Codex. En Paseo abre otro agente en el
mismo workspace; ver "En Paseo" en fresh-qa.md. Esperar al QA con `qa-wait` en segundo plano, sin polling.
Si el QA se detiene, retomarlo con `qa-resume` (o `qa-session --replace` si no puede seguir);
nunca crear sesiones de QA a mano. Ver "Si el QA se detiene" en fresh-qa.md.
Los pasos de verificación siguientes los ejecuta ese reviewer, no el implementador. El
controlador espera sus resultados, publica la evidencia y completa el checkpoint. Verificar
consecuencias persistidas en DB, además del comportamiento UI/API. Los runs anteriores mantienen
su flujo previo; no añadirles el flag ni actualizar sus chats para aplicar estas reglas.

En modo Conductor, la validación móvil siempre es simulación web según
`issue-delivery-mobile-web-review`; no requiere teléfono, ADB ni emulador nativo. Registrar las
limitaciones del SO como informativas, sin afirmar validación nativa.
Aplicar [conductor-validation.md](conductor-validation.md): vistas web en
localhost:3001–3004 y contratos nativos validados con Jest o scripts, con sus assertions como
evidencia del caso. No exigir WAIVED si la validación acordada pasa.
Si el cambio tiene comportamiento nativo, aplicar además
[native-device-validation.md](native-device-validation.md): la prueba en dispositivo es
obligatoria antes del merge y, con cambios en ambas plataformas, Android va primero. En Conductor
queda como pendiente en la PR y en el handoff. Fuera de Conductor se hace con ADB según
[native-adb-evidence.md](native-adb-evidence.md), que permite provider=adb sin cambiar
el reviewer web persistido y conserva los demás gates.

1. Inicializar un runtime persistente:

   ```bash
   python3 <plugin-root>/scripts/issue-delivery <issue> runtime-init
   ```

2. Levantar sólo las apps necesarias mediante `pnpm local-runtime` o `pnpm agent:*`, registrar sus PID y usar el runtime activo.
   Cuando el runtime responda por primera vez, escribir en el run la receta que funcionó
   (servicios en orden de arranque, cada uno con `start`, `health` y `timeoutSeconds`) y
   registrarla con `runtime-recipe --file <ruta>`. Los secretos se leen con comandos dentro de
   `start` (`export JWT_SECRET=$(...)`), nunca como valores literales. Tras un reinicio de la VM,
   una reanudación o la pérdida del binding del runtime, ejecutar `runtime-restore` en vez de
   reconstruir el arranque a mano; si bloquea, corregir la receta con lo aprendido y repetir.
3. Ramificar exclusivamente por `developmentMode` y `reviewerMethod`:

   - `paseo` con `reviewerMethod=playwright`: seguir la rama `conductor` de abajo desde el
     checkout adoptado. Las reglas exclusivas de Conductor Cloud (QA sólo por web, credenciales
     del proyecto de Conductor) no aplican.
   - `paseo` o `vanilla` con `reviewerMethod=cua-driver`: invocar `issue-delivery-cua-review` desde el checkout adoptado.
     Usar el escritorio local (host) por defecto y conservar `reviewerMethod=cua-driver`:
     ejecutar `launch-browser --url <url-local>` para abrir el navegador del run.
     Usar Docker sólo cuando el usuario lo indique, creando o reanudando sólo el sandbox del run
     según [driver-contract.md](../../issue-delivery-cua-review/references/driver-contract.md).
   - `codex`: no ejecutar `launch-browser`; exigir la app de Codex y Browser disponible,
     e invocar `issue-delivery-browser-review`. Permitir Playwright headless sólo para una story
     con brecha demostrada de `file-upload` o `hover`, sin cambiar reviewer ni modo.
   - `conductor`: no ejecutar `launch-browser`; invocar `issue-delivery-playwright-review` dentro
     de la VM y conservar `reviewerMethod=playwright`. Delegar las historias de teléfono, teclado o
     gestos táctiles al agente `mobile-web-reviewer` (o a `issue-delivery-mobile-web-review` en
     hosts sin agentes).

   En cualquier modo, una historia de teléfono puede sumar el diagnóstico de
   `mobile-web-reviewer`; fuera de `conductor` sus `FAIL` son findings, pero el PASS sigue saliendo
   del reviewer del modo.

4. Verificar las historias `UI` con el reviewer seleccionado y las demás mediante su superficie declarada.
   Si el spec aprobado tiene `## QA Script`, ejecutar **todos** sus casos según
   [qa-script.md](qa-script.md): los `UI` con el reviewer del modo y los `API` o
   `command` con scripts del run contra el Local Runtime, incluida la concurrencia real. Guardar
   `validation/qa-results.json` y publicarlo con `publish-run` (comentario en Linear con
   capturas y salidas). Un `FAIL` o `BLOCKED` se repara antes de seguir; sólo el usuario puede
   convertirlo en `WAIVED`.
5. Ningún reviewer edita código. Guardar cada finding en el run y repararlo con un worker nuevo
   (`implement-package --ticket <ID> --finding <ruta>`, ver [phase-implement.md](phase-implement.md)); repetir sólo las
   historias invalidadas con el mismo método.
   Con QA fresco, abrir el nuevo QA con `qa-session --rerun <QA-ID>` por cada caso invalidado
   (`--rerun all` ante duda o cambios transversales), según fresh-qa.md. Si el spec o los tickets
   cambiaron, se heredan los PASS cuya fila del QA Script no cambió y se repiten los demás; tras
   la revisión manual eso exige `--user-approved`. La ronda parcial corre con el esfuerzo
   `qa.rerunEffort` del perfil (`medium`) salvo `--effort`. Si el spec o los tickets cambiaron
   pero no el commit ni ninguna fila del QA Script, usar `qa-carry` en vez de `--rerun`: fija el
   QA terminado (todo `PASS` o `WAIVED`) al spec actual sin correr QA y bloquea si una fila cambió
   o hay casos nuevos; tras la revisión manual exige `--user-approved`. El motor sólo mira las
   filas: el riesgo de un cambio fuera de la tabla lo asume el usuario con esa autorización
   ("Tras un cambio del spec sin cambio de código" en fresh-qa.md).
6. Permitir como máximo dos ciclos revisión-reparación. Si el segundo falla, no
   intentar otro: ejecutar `block --decision` con el diagnóstico y consultar al usuario.
7. Leer
   [evidence-annotations.md](evidence-annotations.md). Conservar en `validation/ui/`
   únicamente capturas del estado final aceptado, con nombres convencionales, y escribir una línea
   por historia en `validation/notes.md`. Callouts sólo cuando el caption no baste.
8. Ejecutar `python3 <plugin-root>/scripts/issue-delivery <issue> publish-run`. Antes de la PR
   publica en Linear y deja `validation/ui-manifest.json` listo para el checkpoint.

Al terminar la revisión final o bloquear el run, cerrar sólo el navegador propio del run en host
o, si se usó Docker, retirar sólo su sandbox Cua, y registrar la limpieza según el contrato.
`stop-processes` y el cleanup del Local Runtime no limpian el contenedor. En `conductor`, cerrar
los procesos de Chromium que lanzaron los scripts del run. Conservar el entorno mientras haya
ciclos revisión-reparación activos.

Fuera de `conductor`, leer [headless-assistance.md](headless-assistance.md); en
`conductor` no aplica porque Playwright ya es el reviewer. Mantener el reviewer del modo como
primera opción para toda story. Si no puede ejecutar `file-upload` o mantener/demostrar un `hover`
real, demostrar la brecha y activar Playwright headless sólo para esa story. Un resultado
incorrecto de la app es `FAIL`, no una brecha de capacidad. Bloquear cuando Playwright tampoco
pueda cubrirla. No degradar cobertura ni cambiar automáticamente de reviewer o modo.

Completar la fase con:

```bash
python3 <plugin-root>/scripts/issue-delivery <issue> checkpoint \
  --phase manual-revision --artifact ui-manifest=<run>/validation/ui-manifest.json \
  [--artifact qa-results=<run>/validation/qa-results.json]
```

El checkpoint vuelve a preparar y validar las anotaciones. Con un QA Script aprobado exige además
`qa-results`, todos sus casos en `PASS` o `WAIVED` y su publicación para el HEAD actual.
