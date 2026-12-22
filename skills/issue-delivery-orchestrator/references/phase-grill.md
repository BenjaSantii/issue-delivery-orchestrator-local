# Grill

1. Leer la issue, el repositorio y todos los `AGENTS.md` aplicables.
2. Invocar `issue-delivery-grill` en esta conversación. Si ya existe spec/tickets, tratarlos como base y reconciliar los mismos bloques e IDs.
3. Si existe Figma, inspeccionarlo mediante su MCP. Si no es accesible, bloquear antes de implementar, salvo que el usuario entregue explícitamente un PNG o PDF como fallback.
4. Etiquetar cada user story con una superficie verificable: `UI`, `API-assembled` o `command-test`.
   Construir en el spec la sección `## QA Script` según [qa-script.md](qa-script.md):
   caminos felices, casos borde, permisos, fallos y concurrencia que la revisión manual ejecutará.
   El usuario la aprueba junto con el spec y el motor la valida al publicarlo.
5. Obtener aprobación explícita del spec y del desglose.
6. Invocar, en orden, `issue-delivery-spec-publisher`, `issue-delivery-prototype` (sólo si el spec
   dice `Prototype: yes` o el usuario lo pide, y el usuario no lo salta) e
   `issue-delivery-ticket-publisher`.
   Registrar la suma de `Estimated size` de los tickets con `size-estimate --lines <n>`. Si el
   desglose propuso slices, seguir [slicing.md](slicing.md); dividir o no es decisión
   del usuario.
7. Informar inmediatamente todo ticket HITL: ID, título, justificación, acción humana, dependencias y momento aproximado de pausa. No usar HITL para tareas difíciles que un agente sí puede resolver.
8. Guardar snapshots aprobados dentro del run y completar:

   ```bash
   python3 <plugin-root>/scripts/issue-delivery <issue> checkpoint --phase grill \
     --artifact spec=<ruta> --artifact tickets=<ruta>
   ```
