# ADR-0026 — El volumen de la app en Windows es el de su sesión de audio (`win32`)

- Estado: **aceptado** (2026-10-19), tras la prueba del owner del arreglo `13e7606`.

## Contexto

En Windows la barra de volumen de la app movía el volumen interno del
reproductor (libmpv por `just_audio_media_kit`), que va aparte del mezclador de
Windows y usa una curva cúbica: a la mitad casi no se oye. El owner pidió que la
barra **sea** el control de la app en el mezclador de Windows, como Spotify de
escritorio, en los dos sentidos.

`just_audio_media_kit` 2.1.0 no expone el `Player` de media_kit (campo privado),
así que la propiedad `ao-volume` de mpv no es alcanzable. El control de la sesión
de audio de Windows es la API Core Audio (`ISimpleAudioVolume`), que en Dart da el
paquete `win32`.

## Decisión

- Se declara `win32` como **dependencia directa** del cliente. Ya estaba resuelto
  en el lock como dependencia transitiva (`flutter_secure_storage_windows`, 6.4.0),
  así que no entra código nuevo de terceros; sólo se puede importar sin
  `depend_on_referenced_packages`.
- Sólo en Windows, el volumen y el silencio de la app se aplican a la **sesión de
  audio del proceso** (`IAudioSessionManager2` → `ISimpleAudioVolume`), y el
  reproductor interno se queda al 100 %. La barra refleja los cambios hechos en el
  mezclador, con un sondeo acotado mientras la ventana está a la vista.
- En el resto de plataformas sigue el volumen del reproductor (`13e7606`).
- El mezclador muestra «Melora» por la información de versión del ejecutable
  (`windows/runner/Runner.rc`), sin renombrar `melora_client.exe`.

## Alternativas descartadas

- Motor propio sobre `media_kit` en Windows para llegar a `ao-volume`: añade una
  dependencia directa y un motor nuevo, y no resuelve por sí solo el sentido
  mezclador → app.
- Plugin nativo en C++ con canal de métodos: sin paquetes, pero el mayor trabajo
  para el mismo resultado.

## Consecuencias

- La sesión de Windows puede no existir hasta que suena la primera pista; el
  código lo tolera y aplica el volumen al aparecer.
- Windows recuerda el volumen de la sesión por aplicación entre reinicios.
- Se asume una sola sesión por proceso: libmpv usa la sesión predeterminada
  del dispositivo de salida. Si el dispositivo cambia, la sesión se vuelve a
  buscar al empezar cada pista y cada ~10 s mientras se sondea.
