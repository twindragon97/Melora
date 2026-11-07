# ADR-0040 · `image_picker` para elegir la foto de perfil

- **Estado:** Accepted (orquestador, 2026-11-07)
- **Contexto:** M24a-1b C3. Para editar el perfil hay que poder subir una foto (spec `m24a-users.md` §2.5, criterio 3:
  «subir una foto del móvil»). El cliente no tenía ningún selector de ficheros ni de imágenes. Las dependencias eran
  dio, flutter_riverpod, flutter_secure_storage, go_router, just_audio, just_audio_media_kit,
  media_kit_libs_windows_audio, path_provider, url_launcher y win32.

## Decisión

Se añade **`image_picker`**, el paquete de flutter.dev, con su implementación federada para Windows.

## Por qué, siguiendo `.claude/rules/look-at-spotify-first.md`

- En el móvil, Spotify cambia la foto del perfil eligiéndola de la **galería** o haciéndola con la **cámara**.
  `image_picker` da exactamente eso en Android (`ImageSource.gallery` / `ImageSource.camera`).
- En Windows abre el diálogo de archivos del sistema, que es lo esperable en escritorio.
- Es de primera parte (flutter.dev), igual que el resto de plugins de plataforma que ya usamos.

## Alternativas descartadas

- **`file_selector`** (flutter.dev): en Android abre el selector de documentos (SAF), no la galería ni la cámara. Es
  peor para la experiencia que se describe arriba.
- **`file_picker`** (de terceros): cubre las dos plataformas pero tiene más superficie nativa y no aporta nada que haga
  falta aquí.

## Consecuencias

- **La foto entra como bytes.** El cliente comprueba los 2 MiB antes de subirla, por cortesía; quien decide es el
  servidor (B8).
- **Permisos de Android.** El selector de fotos del sistema (Android 13+) no pide permisos. Si se ofrece la cámara, hay
  que revisar los permisos y el manifiesto.
- **Pruebas.** El selector va detrás de un proveedor que las pruebas sustituyen; ninguna prueba toca el plugin real.
