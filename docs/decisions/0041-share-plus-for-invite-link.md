# ADR-0041 · `share_plus` para compartir el enlace de invitación

- **Estado:** Accepted (owner, D-338, 2026-11-08)
- **Contexto:** M24a-3, añadido pedido por el owner en D-338. El marco 02b «Invite created» del diseño móvil
  (`docs/design/m24a-mobile.html`) muestra dos botones a la misma anchura bajo el enlace: **Copy** (secundario) y
  **Share** (principal). Hasta ahora sólo existía Copy. El marco de escritorio (D02) **no** tiene Share. El marco 06
  (Reset password, futuro) repite el mismo par Copy/Share, así que la decisión tiene que servirle también. El cliente no
  tenía ninguna forma de abrir la hoja de compartir del sistema.

## Decisión

Se añade **`share_plus`** (Flutter Community Plus). Con Flutter 3.41.7 stable, `flutter pub add share_plus --dry-run`
resuelve `share_plus 13.3.1` y sólo añade `share_plus_platform_interface 7.2.0`; el resto de transitivas ya estaban.
Licencia: BSD-3-Clause, verificada en los `LICENSE` del pub cache al añadirlo: `share_plus` («Copyright 2017, the
Flutter project authors») y `share_plus_platform_interface` («The Chromium Authors»).

- **Qué se comparte:** sólo el texto del enlace, sin asunto ni texto adicional. Es decisión propia y revisable; si más
  adelante se quiere un texto de acompañamiento («Te invito a Melora…»), se cambia aquí.
- **Dónde:** sólo el shell móvil muestra Share (Android hoy; iOS cuando exista). El shell de escritorio no lo muestra,
  fiel a D02. El marco 06 reutilizará el mismo par y el mismo método.

## Por qué, siguiendo `.claude/rules/look-at-spotify-first.md`

- Spotify, al compartir un enlace en el móvil, abre la **hoja de compartir del sistema** y deja que el usuario elija la
  app. Melora hace lo mismo; `share_plus` es la forma estándar de abrirla desde Flutter.
- Es el paquete mantenido de referencia para esto en Flutter, con implementación federada por plataforma.

## Alternativas descartadas

- **`MethodChannel` propio con `Intent.ACTION_SEND`** en Android: son pocas líneas, pero es código nativo nuestro que
  habría que mantener, y repetir en iOS cuando exista (`UIActivityViewController`). Un paquete mantenido que sólo añade
  una transitiva sale más barato que ese mantenimiento.
- **Sólo Copy:** es lo que había; el owner pidió explícitamente Share (D-338).

## Consecuencias

- **Dependencia nueva** en `MeloraClient/pubspec.yaml`: `share_plus` y su `share_plus_platform_interface`.
- **Permisos de Android:** ninguno para compartir texto. Si algún día se comparten ficheros, hay que revisarlo.
- **Seguridad.** El enlace lleva el código de invitación de un solo uso, que equivale a una credencial temporal.
  Compartirlo es acción explícita del usuario, igual que Copy, y la app de destino la elige él en la hoja del sistema.
  **No se registra** el enlace ni el resultado del share en logs.
- **Feedback** (`docs/architecture/ui-feedback-guide.md`). Si el usuario cancela la hoja, no pasa nada: sin aviso de
  error. Si `share` lanza, se muestra un error persistente y el enlace **sigue en pantalla**, para que pueda copiarlo.
- **Pruebas.** El método de compartir se inyecta (detrás de un proveedor que las pruebas sustituyen, como en ADR-0040);
  ninguna prueba de widget llama a la plataforma real. Se prueba que Share pasa exactamente el enlace, que una
  cancelación no muestra error, que un fallo deja el error persistente y el enlace visible, y que el shell de
  escritorio no muestra el botón.
