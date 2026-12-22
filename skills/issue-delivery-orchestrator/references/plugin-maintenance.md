# Mantenimiento del plugin

Aplica sólo cuando el usuario pide modificar, corregir o actualizar **este plugin**. No aplica a la
entrega de issues de producto.

## Fuente canónica

El repositorio fuente es:

```text
~/agent-kit/plugins/issue-delivery-orchestrator-local
```

En la máquina local, Claude Code carga el plugin directamente desde esa ruta (`Read from` en
`claude plugin list`). Las instalaciones desde GitHub, como las de Conductor, y Codex usan una copia
por versión en el caché:

- Claude Code: `~/.claude/plugins/cache/agent-kit/issue-delivery-orchestrator-local/<version>/`
- Codex: `~/.codex/plugins/cache/agent-kit/issue-delivery-orchestrator-local/<version>/`

Ambos hosts instalan desde el mismo marketplace `agent-kit`, cuya raíz es
`~/agent-kit`: Codex lee `.agents/plugins/marketplace.json` y Claude Code
`.claude-plugin/marketplace.json`.

Editar el caché no cambia la fuente y se pierde en la siguiente instalación.

## Regla

1. Resolver `<plugin-root>` y compararlo con la fuente canónica. Si `<plugin-root>` está bajo un
   directorio `plugins/cache/`, la sesión corre desde un snapshot instalado.
2. Aplicar **todas** las ediciones en la fuente canónica, nunca en el caché.
3. Si la fuente canónica no existe en esta máquina, bloquear y pedir su ruta al usuario en lugar de
   editar el snapshot.

## Publicar el cambio

Incrementar la versión en **ambos** manifiestos al publicar; las instalaciones con copia en caché no
toman el cambio si la versión no cambia.

- `.claude-plugin/plugin.json` → `version`
- `.codex-plugin/plugin.json` → `version` (conserva el sufijo de build `+codex.<timestamp>`)

Validar antes de reinstalar:

```bash
corepack pnpm test
```

En la máquina local basta `/reload-plugins` o una sesión nueva. En una instalación desde GitHub, usar
`update`, no `install`, que corta con "already installed":

```bash
claude plugin marketplace update agent-kit
claude plugin update issue-delivery-orchestrator-local@agent-kit
```

Reinstalar en Codex. `marketplace upgrade` sólo refresca snapshots de marketplaces **Git**; el
marketplace `agent-kit` es local, así que basta el bump de versión y volver a agregar el plugin.

```bash
codex plugin add issue-delivery-orchestrator-local@agent-kit
```

Codex no expone un equivalente a `--plugin-dir`: cada cambio exige bump de versión y reinstalación.
