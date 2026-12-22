# Iniciar o reanudar

1. Resolver `<plugin-root>` como el directorio que contiene `.codex-plugin/plugin.json` o
   `.claude-plugin/plugin.json`. Ejecutar
   `python3 <plugin-root>/scripts/issue-delivery config` y bloquear si faltan
   `LINEAR_EXPECTED_EMAIL`, `GITHUB_EXPECTED_LOGIN` o no puede resolverse el repositorio objetivo
   desde la configuración o el worktree actual.
2. Exigir una issue existente de Linear por ID o URL. Para un run nuevo, permitir un modo explícito
   del usuario o detectarlo desde el worktree actual:

   - `codex`: iniciar el chat en la app de Codex con **Worktree** seleccionado y elegir la base
     solicitada, o la `defaultBase` del perfil. Codex crea el worktree antes de ejecutar el loop.
     Fijar el chat hasta el merge y cleanup final.
   - `vanilla`: iniciar Codex CLI o Claude Code directamente en un checkout o worktree ya preparado
     por el usuario o su herramienta habitual. Ejecutar el setup local del repositorio antes del
     loop y seleccionar siempre `--mode vanilla`. En Claude Code, elegir este modo salvo que el
     checkout tenga una señal válida de Paseo o de Conductor Cloud.
   - `paseo`: agente de Paseo (`PASEO_AGENT_ID`) en un workspace con worktree, creado con
     `paseo-launch` o desde la app.
   - `conductor`: workspace de Conductor Cloud (`CONDUCTOR_IS_LOCAL=0`), normalmente creado con
     `issue-delivery-cloud-launch`. Preparar la VM según
     [conductor-cloud.md](conductor-cloud.md) y seleccionar `--mode conductor`.

3. Antes de cambiar de directorio, ejecutar `git rev-parse --show-toplevel` en el workspace actual y
   conservar esa ruta absoluta. No iniciar modo `codex` desde Local ni modo `vanilla` fuera del checkout que se desea adoptar. No crear, solicitar ni
   delegar otro worktree mediante `create_thread`, subagentes, `git worktree add` o cualquier
   mecanismo equivalente. Si el worktree actual no es adoptable, bloquear en la misma sesión y
   pedir al usuario que abra manualmente otro con su setup local.
4. Ejecutar, agregando `--mode <paseo|conductor|codex|vanilla>` sólo cuando el usuario indique
   uno o el checkout sea de Conductor Cloud:

   ```bash
   python3 <plugin-root>/scripts/issue-delivery <issue> --worktree <ruta> \
     [--mode <paseo|conductor|codex|vanilla>] \
     [--base <branch>] [--stack-parent <rama-del-slice-padre>] [--new-run]
   ```

   Usar `--stack-parent` sólo para un slice hijo de un stack (ver
   [slicing.md](slicing.md)): el run parte de esa rama y su PR apunta a ella.

5. Confirmar `modeSource` y `developmentMode` en la respuesta. La detección usa, en orden:
   `CONDUCTOR_IS_LOCAL=0` (Conductor Cloud), `PASEO_AGENT_ID` (Paseo), raíces configuradas y componentes inequívocos de la ruta
   como `.codex`. Si no encuentra ninguna señal, elegir `vanilla` con
   `modeSource: vanilla-fallback`; si detecta señales contradictorias, pedir el modo al usuario. El
   modo determina el workspace y reviewer durante todo el run:

   - `codex` adopta el worktree del chat, acepta su `detached HEAD`, lo conecta a la rama de Linear
     y usa `issue-delivery-browser-review`.
   - `paseo` adopta el worktree del agente y bloquea en el checkout principal. Acepta cualquier rama
     inicial sin commits fuera de la base y la cambia a la rama de Linear. Usa
     `issue-delivery-cua-review`; en un host Linux sin pantalla, o con `--reviewer playwright`, fija
     `reviewerMethod=playwright` y usa `issue-delivery-playwright-review`. El QA corre en otro agente de Paseo;
     ver [fresh-qa.md](fresh-qa.md#en-paseo).
   - `vanilla` adopta el checkout/worktree indicado, permite partir desde `origin/<base>`,
     `detached HEAD` seguro o la rama de la issue, conecta la rama de Linear y usa
     `issue-delivery-cua-review`.
   - `conductor` adopta el checkout cloud desde la rama inicial que crea Conductor, siempre que su
     historia esté contenida en la base o en la rama de la issue, conecta la rama de Linear y usa
     `issue-delivery-playwright-review`.

6. Publicar inmediatamente en el chat, para runs nuevos y reanudados, los valores exactos de
   `modeDecision` devueltos por el motor. Usar un mensaje autocontenido como:

   ```text
   Modo decidido: <mode> (fuente: <source>).
   Reviewer: <reviewer>.
   Worktree adoptado: <worktree>.
   ```

   Un run nuevo mueve la issue al primer estado `started` de su equipo (In Progress) si aún no
   había empezado, y lo informa en `linearState`. Si trae `error`, mencionarlo y seguir con el
   Grill; no mover el estado a mano.

   No continuar al Grill ni presentar el modo sólo en logs o handoff final. Si `source` es
   `vanilla-fallback`, decir expresamente que se eligió Vanilla porque no hubo señales de otro
   modo. Si el motor bloquea la adopción del fallback por un checkout dirty, anunciar igualmente
   la decisión incluida en el error antes de pedir que se preserven o limpien los cambios.
7. Usar la branch base del perfil por defecto. En modo Codex, crear una rama inexistente desde el
   último `origin/<base>`; reutilizar la rama local o remota de la issue cuando exista.
8. No cambiar modo, worktree ni reviewer después de crear el run. Obedecer `currentPhase`,
   `developmentMode` y `reviewerMethod`; no recrear un run preservado.
   En modo Codex, no usar Handoff a Local: el estado ignorado bajo `.local-runtime` debe permanecer
   en el mismo worktree/chat.

Para TurboShop, asignar las nuevas tareas y sub-issues de Sales Force al usuario
de Linear autenticado. Shipment y las demás apps quedan sin asignar. Una
indicación explícita del usuario sobre el responsable tiene prioridad. En
`create-sub-issue`, usar `--assignee <ID-de-usuario>`, `--assignee me` o
`--assignee none` para esa excepción o cuando el slice pertenezca a otra app que
su padre. Determinar la app por el alcance real, sin inferirla de una mención
incidental. No cambiar asignaciones de tareas existentes por esta preferencia.

Toda adopción exige el mismo repositorio y `.local-runtime` ignorado. Codex admite el `detached HEAD` creado por la app.
Para todo run nuevo, el CLI descarta cambios trackeados y archivos no trackeados del worktree antes
de adoptar; preservar archivos ignorados como `.env`, dependencias y `.local-runtime`, y registrar
las rutas descartadas en `discardedInitialStatus`. No abandonar commits propios: bloquear si el
`HEAD` contiene commits que no estén preservados en la branch de la issue o la base remota. Nunca
limpiar al reanudar un run existente.

Excepción de seguridad: si `vanilla` fue elegido mediante `vanilla-fallback`, exigir un checkout
sin cambios trackeados ni archivos no ignorados y bloquear antes de limpiar si está dirty. Permitir
la limpieza normal sólo después de que el usuario preserve/limpie esos cambios o seleccione
explícitamente `modo vanilla`.
