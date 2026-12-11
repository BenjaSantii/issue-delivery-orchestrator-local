# Validación nativa en dispositivo

Un cambio con comportamiento nativo se prueba en un dispositivo antes del merge. La simulación web,
Jest y los adaptadores nativos simulados no reemplazan esa prueba.

## Qué cuenta como cambio nativo

- Código nativo: Kotlin, Java, Swift u Objective-C, módulos Expo locales y config plugins.
- Configuración nativa: `app.config.*`, `app.json`, `build.gradle`, `Podfile`, `AndroidManifest.xml`,
  `Info.plist` y entitlements.
- Dependencias que agregan, quitan o actualizan un módulo nativo.
- JS que usa APIs del sistema operativo: permisos, ubicación o GPS, segundo plano, notificaciones,
  cámara, micrófono o audio, archivos, biometría y deep links.

Un cambio de UI o de lógica JS que no toca APIs del sistema operativo no lo exige.

## Qué plataforma

- Si el cambio afecta a una sola plataforma, probar en esa.
- Si afecta a Android y a iOS, Android es obligatorio y va primero. iOS se prueba después si hay un
  iPhone disponible. Si no se prueba, queda en `No ejecutado` con la causa.

## Cómo

Fuera de Conductor, probar con ADB según [native-adb-evidence.md](native-adb-evidence.md). Si no hay
un dispositivo conectado, pedirle al usuario que conecte uno. No marcar las historias nativas como
PASS sin esa prueba.

En Conductor no hay dispositivo. Hacer la validación web y los tests acordados, registrar
`nativeValidation: pending-device` y además:

- En el bloque `Validación` de la PR, agregar una sección `Pendiente` con
  `Prueba en dispositivo <Android|iOS>` y los casos que hay que recorrer.
- En el handoff, decir que la PR no está lista para merge hasta esa prueba.

La prueba la hace después una sesión local con ADB, que publica la evidencia y mueve el pendiente a
`Manual` en el bloque `Validación`.
