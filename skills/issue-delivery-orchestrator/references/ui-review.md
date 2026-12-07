# Gate de UI en Refactor

Reglas adaptadas de `baseline-ui` y `fixing-accessibility` de
[ibelick/skills](https://github.com/ibelick/skills) (MIT, commit `aa3806d`).

## Cuándo aplica

Sólo a archivos de producto del allowlist que renderizan UI: componentes, pantallas, layouts,
estilos y config de tema. Si el diff no toca UI, marcar el gate `NOT_APPLICABLE` con evidencia.

## Precedencia

1. Los `AGENTS.md` y reglas del repositorio que apliquen (por ejemplo `docs/rules/ui.md`,
   `forms.md`, `expo.md`).
2. Lo que el spec, el prototipo aprobado o el Figma citado deciden. Este gate nunca cambia una
   decisión visual aprobada: si una regla la contradice, registrarla como observación y no tocarla.
3. Las reglas de abajo.

Corregir sólo violaciones introducidas o agravadas por el run, con el cambio mínimo. No migrar
librerías, no rediseñar y no tocar UI fuera del allowlist.

## Sistema existente

- Usar los primitivos de componentes que la app ya tiene (Radix, componentes del DS, componentes
  propios de Expo) antes de crear uno nuevo. No mezclar dos sistemas de primitivos en la misma
  interacción.
- Usar los tokens del tema y de Tailwind/NativeWind que ya existen. Rechazar colores, radios,
  sombras, tamaños de fuente o espaciados escritos a mano cuando existe un token para ese rol.
- Usar la utilidad de clases del proyecto (`cn` o equivalente) para clases condicionales, no
  concatenación manual de strings.
- Usar la escala de `z-index` existente; nada de valores arbitrarios.
- No reconstruir a mano teclado, foco o cierre de overlays si el primitivo ya lo resuelve.

## Layout

- Web: `h-dvh` en vez de `h-screen` para alturas de pantalla completa.
- Elementos fijos o pegados al borde respetan el safe area (`safe-area-inset` en web,
  `SafeAreaView` o insets en Expo).
- Los errores se muestran junto a la acción o el campo que los causó.
- Los estados vacíos ofrecen una acción clara cuando el spec la define.

## Animación

- Sólo si el spec la pide o ya existía. Usar la librería que la app ya usa.
- Animar `transform` y `opacity`. Rechazar animaciones de `width`, `height`, `top`, `left`,
  `margin` o `padding`.
- Feedback de interacción en 200 ms o menos.
- Respetar `prefers-reduced-motion` (web) o `AccessibilityInfo.isReduceMotionEnabled` (Expo) en
  movimiento no esencial.
- No animar superficies grandes con `blur` o `backdrop-filter`. `will-change` sólo durante la
  animación.

## React

- No usar `useEffect` para lo que se puede calcular en el render (estado derivado, filtros,
  formato).

## Accesibilidad web

- Todo control interactivo tiene nombre accesible. Botones de sólo ícono llevan `aria-label` y el
  ícono `aria-hidden`.
- Elementos nativos (`button`, `a`, `input`) antes que `div`/`span` con `onClick` o roles.
- Todo campo tiene label. Errores ligados con `aria-describedby` y `aria-invalid`.
- Foco visible: no quitar el outline sin reemplazo. Sin `tabindex` mayor que 0.
- Diálogos: foco inicial adentro, Escape cierra y el foco vuelve al disparador (los primitivos de
  Radix ya lo hacen; verificar que no se rompa).
- Acciones destructivas o irreversibles piden confirmación con el diálogo de alerta del proyecto,
  salvo que el spec decida otra cosa.
- Los toasts no son la única forma de comunicar un error crítico.
- No agregar `aria-*` cuando la semántica nativa ya resuelve el caso.

## Accesibilidad Expo

- Controles sin texto visible llevan `accessibilityLabel`; los táctiles personalizados,
  `accessibilityRole`.
- Área táctil de al menos 44×44 (usar `hitSlop` si el elemento visual es más chico).
- Estados deshabilitado o seleccionado se exponen con `accessibilityState`, no sólo con color.
- Errores de formulario visibles junto al campo y anunciados cuando el primitivo lo soporte.

## Recibo

Registrar en la fila `UI` del recibo de Refactor los archivos revisados, cada violación corregida
(archivo, regla y cambio) y las observaciones que no se corrigieron por precedencia.
