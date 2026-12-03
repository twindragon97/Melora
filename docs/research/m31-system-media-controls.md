# M31 — Controles de reproducción del sistema (Android + Windows): investigación

- **Fecha de verificación:** 2026-12-03.
- **Alcance:** sólo investigación (D-427). No hay código, ni ADR, ni cambios fuera de este fichero.
- **Autor:** `integration-researcher`.
- **Convención de fuentes:** **[OF]** documentación oficial leída hoy (Android Developers, Microsoft Learn, pub.dev
  del propio paquete, código fuente del paquete); **[3º]** foros, prensa o comunidad; **[3º-búsq]** resultado de
  búsqueda cuyo resumen no he verificado enlace a enlace. **[MEDIDO]** comprobado hoy en este repositorio.
  **[INFERIDO]** deducción mía sin fuente directa: confirmarlo antes de construir encima.

## 0. Punto de partida medido en el repositorio

- `MeloraClient/pubspec.lock` **[MEDIDO]**: `just_audio 0.10.6`, `just_audio_media_kit 2.1.0`,
  `media_kit 1.2.6`, `media_kit_libs_windows_audio 1.0.9`, `audio_session 0.2.4` (transitiva). SDK:
  `dart >=3.11.5`, `flutter >=3.41.0`. No hay `audio_service`, `just_audio_background`, `smtc_windows` ni
  `audio_service_win`.
- **La libmpv que empaqueta Melora en Windows es una build git del 2023-09-24** **[MEDIDO]**:
  `media_kit_libs_windows_audio-1.0.9/windows/CMakeLists.txt:66` →
  `mpv-dev-x86_64-20230924-git-652a1dd.7z` (repo `media-kit/libmpv-win32-audio-build`).
- Ni `media_kit 1.2.6` ni `just_audio_media_kit 2.1.0` mencionan `media-controls` ni teclas multimedia en su
  código Dart **[MEDIDO]** (búsqueda sin resultados).
- **Carátulas** **[MEDIDO]**: `MeloraClient/lib/ui/artwork_provider.dart` (ADR-0030) descarga por una **URL
  firmada con `?ticket=` que se renueva** y guarda los bytes en disco en
  `getApplicationCacheDirectory()/artwork/<artwork_id>-<perfil>` (sin extensión). El cierre de sesión vacía esa
  caché (D-249). O sea: el problema no es un *bearer* en cabecera sino un **ticket en la URL**, y ya existe un
  **fichero local** utilizable.

## 1. Android

### 1.1 Paquetes candidatos

| Paquete | Versión | Estado | Relación con just_audio 0.10.x | Fuente |
|---|---|---|---|---|
| `audio_service` | **0.18.19** (hace ~5 meses; AGP 9, build `.kts`) | Mantenido por ryanheise (mismo autor que just_audio), editor verificado. 0.18.18 sube compile/target a 35 y AGP 8.5.2. | Independiente del motor: el `AudioHandler` lo escribe uno y envuelve el `AudioPlayer` existente. | [OF] https://pub.dev/packages/audio_service , https://pub.dev/packages/audio_service/changelog |
| `just_audio_background` | **0.0.1-beta.17** (hace ~18 meses) | Beta perpetua, construido **sobre** `audio_service ^0.18.18`. | Sólo «un único `AudioPlayer`»; para controlar los botones de la notificación remite a `audio_service`. | [OF] https://pub.dev/packages/just_audio_background |
| Media3 `MediaSessionService` propio (Kotlin) | — | Lo que recomienda Google | Exigiría que ExoPlayer viviera en un servicio propio, fuera del plugin de just_audio: reescribir el motor. Descartado. | [OF] https://developer.android.com/media/media3/session/background-playback |

**Lectura:** `just_audio_background` no sirve para Melora: no permite el botón de «Me gusta» ni modelar nuestra
cola de dos listas (ADR-0019) — y es `audio_service` por debajo de todos modos. **`audio_service` es la opción.**
Notas:
- `audio_service` sigue sobre `androidx.media` 1.6 (MediaSessionCompat, API «legacy»), no sobre Media3 **[OF,
  changelog 0.18.7]**. Google desaconseja la legacy para código nuevo pero la sigue documentando, y en Android 13+ la
  UI de sistema se rellena desde la sesión igualmente **[OF]** https://developer.android.com/media/implement/surfaces/mobile .
- **Compatibilidad de dependencias sin medir.** No he podido leer el `pubspec.yaml` de 0.18.19 (el del repo que
  obtuve era de una versión antigua). Hay que medir `audio_session`, `rxdart` y `flutter_cache_manager` contra
  nuestro `pubspec.lock` con un `flutter pub add audio_service --dry-run` en el primer encargo.

### 1.2 Requisitos para targetSdk 36

Manifiesto (de **[OF]** pub.dev `audio_service` y **[OF]** Media3 background-playback):

```xml
<uses-permission android:name="android.permission.WAKE_LOCK"/>
<uses-permission android:name="android.permission.FOREGROUND_SERVICE"/>
<uses-permission android:name="android.permission.FOREGROUND_SERVICE_MEDIA_PLAYBACK"/>

<service android:name="com.ryanheise.audioservice.AudioService"
    android:foregroundServiceType="mediaPlayback"
    android:exported="true" tools:ignore="Instantiatable">
  <intent-filter><action android:name="android.media.browse.MediaBrowserService"/></intent-filter>
</service>
<receiver android:name="com.ryanheise.audioservice.MediaButtonReceiver"
    android:exported="true" tools:ignore="Instantiatable">
  <intent-filter><action android:name="android.intent.action.MEDIA_BUTTON"/></intent-filter>
</receiver>
```

- `FOREGROUND_SERVICE_MEDIA_PLAYBACK` y `foregroundServiceType="mediaPlayback"`: obligatorios desde target 34
  **[OF]**.
- **Target 35 → 36, lo que he leído:** Android 15 prohíbe lanzar un servicio `mediaPlayback` desde un receptor de
  `BOOT_COMPLETED` (no nos afecta: no lo hacemos) **[OF]**
  https://developer.android.com/about/versions/15/behavior-changes-15 . La página de cambios de Android 16 para
  target 36 **no trae nada sobre servicios en primer plano ni sesiones multimedia** (sí borde a borde obligatorio,
  *predictive back*, etc.) **[OF]** https://developer.android.com/about/versions/16/behavior-changes-16 . Lo que
  `audio_service` declara probado es target **35** (0.18.18); **36 con `audio_service` no está verificado** por
  nadie que yo haya encontrado.
- **Arranque del servicio desde segundo plano (riesgo real):** con `androidStopForegroundOnPause = true` (defecto),
  tras pausar el servicio deja el primer plano; reanudar desde la notificación o desde un botón Bluetooth exige
  **volver a entrar** en primer plano desde segundo plano. Android 12+ restringe eso, con excepciones para
  interacciones del usuario con notificaciones y botones multimedia **[INFERIDO — no he leído la lista de
  excepciones hoy]**. Se mide (§5.5).
- **`MainActivity`** debe heredar de `com.ryanheise.audioservice.AudioServiceActivity` (o
  `AudioServiceFragmentActivity`), o sobrescribir `provideFlutterEngine`/`getCachedEngineId`/
  `shouldDestroyEngineWithHost` **[OF]**. Motivo: el motor Flutter se cachea para sobrevivir a la actividad.
- **`POST_NOTIFICATIONS`**: respuesta oficial — **las notificaciones de sesión multimedia están exentas**
  («Notifications related to media sessions are exempt from this behavior change»), y **no hace falta el permiso
  para lanzar un servicio en primer plano** **[OF]**
  https://developer.android.com/develop/ui/views/notifications/notification-permission . **Recomendación: no
  pedirlo en M31.** Riesgo: capas de fabricante; se mide con el permiso revocado
  (`adb shell pm revoke <pkg> android.permission.POST_NOTIFICATIONS`).
- **R8/ProGuard**: la página de `audio_service` no pide reglas `-keep` de código; sólo `res/raw/keep.xml` con
  `tools:keep="@drawable/*"` si se usan **iconos propios** de notificación (el corazón), porque R8 los elimina
  **[OF]**. Probar en **release**, no en debug.

### 1.3 ¿Se corta la música con la pantalla apagada sin servicio en primer plano?

Google: para seguir reproduciendo con el dispositivo bloqueado o usando otra app, reproductor y sesión deben vivir
**en un servicio** («To enable background playback, you should contain the Player and MediaSession inside a
separate Service») **[OF]** https://developer.android.com/media/media3/session/background-playback . La doc no da
un plazo: el proceso sin servicio en primer plano queda expuesto a congelación/muerte por el sistema, y el momento
depende de versión y fabricante **[INFERIDO]**. **Se mide hoy, antes de diseñar** (§5.1).

### 1.4 Botones de auriculares / Bluetooth

Los gestiona la `MediaSession`: el `MediaButtonReceiver` del manifiesto + los callbacks del handler (`play`,
`pause`, `skipToNext`, `skipToPrevious`, `click(MediaButton)`) **[OF]** pub.dev `audio_service` y doc Media3.
Llegan al `BaseAudioHandler`, que los traduce a nuestra cola.

### 1.5 Qué botones admite el sistema (Android 13+) y el corazón

- **[OF]** https://developer.android.com/media/implement/surfaces/mobile : en 13+ los botones se **derivan del
  estado de la sesión**, hasta 5 huecos: (1) play/pausa/spinner; (2) anterior o acción propia; (3) siguiente o
  acción propia; (4) y (5) acciones propias. En vista compacta sólo 1-3. La barra de progreso se activa si el estado
  incluye `ACTION_SEEK_TO` y los metadatos traen duración.
- **`audio_service` sí tiene acciones propias:** `const MediaControl.custom({required String androidIcon, required
  String label, required String name, Map<String,dynamic>? extras})`; el nombre y los extras llegan a
  `AudioHandler.customAction`; los iconos van en `android/app/src/main/res/drawable-*` **[OF]**
  https://pub.dev/documentation/audio_service/latest/audio_service/MediaControl-class.html . Changelog 0.18.11:
  «custom media controls» y stop/rew/ff en target 13 **[OF]**. → El corazón de «Me gusta» cabe en el hueco 4.
  **Sin medir:** que el icono del hueco se actualice al cambiar el estado (relleno/vacío) — §5.3.

### 1.6 Pausa larga y deslizar la app

- `audio_service`: `androidStopForegroundOnPause = true` por defecto → al pausar sale del primer plano
  (`stopForeground(false)`): la notificación **se queda pero se puede descartar** y el sistema puede matar el
  servicio; `androidNotificationOngoing = true` exige ese flag a `true` **[OF, código fuente `audio_service.dart` y
  `AudioService.java`]**.
- Media3 (referencia de Google): pausado/parado **más de 10 minutos** sin interacción → sale del primer plano para
  que el sistema pueda destruirlo; deslizar la app de recientes: por defecto **sigue si está sonando y se para si
  no** **[OF]** background-playback. `audio_service` expone `onTaskRemoved` al handler: lo decidimos nosotros.

### 1.7 Carátula en la notificación / pantalla de bloqueo

- `audio_service` **no descarga en nativo**: el lado Dart resuelve `artUri` — `file://` se usa directo; `http(s)`
  se baja con `flutter_cache_manager` y al nativo se le pasa la **ruta local** (`extras['artCacheFile']`); el nativo
  sólo hace `BitmapFactory.decodeFile` con caché LRU y reescalado opcional (`artDownscaleWidth/Height`) **[OF,
  código fuente]**. `MediaItem.artHeaders` existe («The HTTP headers to use when sending an HTTP request for
  artUri», desde 0.18.6) **[OF]**.
- **Para Melora no hace falta `artHeaders`**: nuestra URL lleva un `?ticket=` que caduca y **no conviene
  publicarla**: `artUri` se copia a `METADATA_KEY_DISPLAY_ICON_URI` de la sesión **[OF, código]**, legible por los
  `MediaController` del sistema **[INFERIDO]**. Recomendación: pasar **`file://` del fichero ya cacheado por
  `ArtworkDiskCache`** (asegurando antes que está en disco), nunca la URL firmada.

## 2. Windows (SMTC y teclas multimedia con libmpv)

### 2.1 Cómo funciona en Windows

El *overlay* de Windows y las teclas multimedia van por **SMTC** (`Windows.Media.SystemMediaTransportControls`). La
doc de Microsoft que he leído cubre la integración **manual**: habilitar botones (`IsPlayEnabled`,
`IsPauseEnabled`, `IsNextEnabled`, `IsPreviousEnabled`), atender `ButtonPressed` (que llega **fuera del hilo de
UI**), `PlaybackStatus`, `DisplayUpdater` (título, artista, `Thumbnail` vía
`RandomAccessStreamReference.CreateFromUri`), línea de tiempo (actualizar «aprox. cada 5 s»; `MinSeekTime` y
`MaxSeekTime` son necesarios para recibir peticiones de búsqueda) y propiedades `AutoRepeatMode`,
`ShuffleEnabled`, `PlaybackRate`. **No hay botón de valoración/«Me gusta»** en lo que documenta esa página **[OF]**
https://learn.microsoft.com/en-us/windows/apps/develop/media-playback/system-media-transport-controls . Cómo
obtiene SMTC una app Win32 (interop `GetForWindow`) **no lo he leído hoy** — lo resuelven los paquetes de §2.3.
Sin SMTC, las teclas multimedia sólo llegarían como `WM_APPCOMMAND` a la ventana con foco, y Flutter no las traduce
**[INFERIDO]**.

### 2.2 ¿Lo hace libmpv sola?

- mpv añadió `--media-controls` en **0.39.0** y en 0.40 quitó el valor `player` («handled internally now»)
  **[OF]** https://raw.githubusercontent.com/mpv-player/mpv/master/DOCS/interface-changes.rst ; existe
  `osdep/win32/smtc.cpp` en mpv 0.41 **[OF]** https://sources.debian.org/src/mpv/0.41.0-2/osdep/win32/smtc.cpp .
- Nuestra build es del 2023-09-24 **[MEDIDO]**; que eso es **anterior a 0.39** lo deduzco porque 0.39 es
  posterior a esa fecha **[INFERIDO — no he leído la fecha de release de 0.39]** → muy probablemente **sin SMTC**.
- `--input-media-keys`: **no verificado** (el manual de mpv se truncó al leerlo). Lo zanja una medición: pulsar
  una tecla multimedia **hoy** con Melora sonando en Windows, con y sin foco (§5.4).
- Aunque se actualizara, la SMTC de mpv describiría el *playlist* de mpv, no nuestra cola de dos listas ni nuestros
  metadatos, y `media_kit` no la expone **[INFERIDO]**. **Descartado como vía.**

### 2.3 Candidatos

| Paquete | Versión | Nativo | Licencia | Estado | Fuente |
|---|---|---|---|---|---|
| `audio_service_win` | **0.1.0** (hace ~11 días) | **C++ con CMake** (`smtc_session.cpp`, `platform_dispatcher.cpp`; sin Rust) | MIT | Implementación federada de `audio_service`: se activa sola al añadirla; usa el mismo `BaseAudioHandler`; editor **no verificado**, 6 estrellas, 24 commits, 2 issues y 2 PR abiertos | [OF] https://pub.dev/packages/audio_service_win , https://github.com/HemantKArya/audio_service_win |
| `smtc_windows` | **1.1.0** (hace ~15 meses) | **Rust** vía `flutter_rust_bridge ^2.11.1`; exige **`rustup`** | MIT | Editor verificado (krtirtho.dev); ~17 k descargas, 140 puntos; API propia (`updateMetadata`, `PlaybackTimeline`, `buttonPressStream`, `setPlaybackStatus`) | [OF] https://pub.dev/packages/smtc_windows |
| libmpv `--media-controls` | — | — | — | Muy probablemente no disponible en nuestra build (§2.2) | [OF]+[MEDIDO]+[INFERIDO] |

- `audio_service` por sí solo **no** tiene Windows (Android, iOS, macOS, web; Linux vía `audio_service_mpris`)
  **[OF]**. Desde 0.18.0 trae una implementación por defecto para Windows/Linux **[OF changelog]**, que entiendo es
  no-op: el `AudioHandler` funciona en Dart aunque no haya SMTC **[INFERIDO]**.
- **Toolchain**: `smtc_windows` añade **Rust** al build de Windows y al workflow de release (CI); su convivencia con
  nuestro `VCToolsVersion 14.44.35207` fijado **no está medida**. `audio_service_win` es C++/CMake como el resto de
  la shell, así que hereda el mismo pin **[INFERIDO]**; si su CMake descarga CppWinRT/NuGet no lo he podido ver.
- **Carátula en SMTC**: la miniatura se da como `RandomAccessStreamReference` desde URI o fichero **[OF]**; no
  admite cabeceras **[INFERIDO]**. Igual que en Android: **`file://` del fichero cacheado**. Riesgo: el fichero no
  tiene extensión (`<artwork_id>-<perfil>`) y no sé si SMTC lo decodifica sin ella — medir.

## 3. Una sola abstracción

**Sí: una sola integración Dart.** Diseño recomendado:

1. Un `MeloraAudioHandler extends BaseAudioHandler` que **envuelve el motor actual** (no lo sustituye):
   traduce `playing/position/processingState` de just_audio a `playbackState`, el ítem actual a `mediaItem`, y los
   callbacks (`play`, `pause`, `seek`, `skipToNext`, `skipToPrevious`, `customAction('like')`) a las operaciones
   **de nuestra cola de dos listas** (ADR-0019), no a la lista interna de just_audio.
2. `AudioService.init(builder: ..., config: AudioServiceConfig(...))` en ambas plataformas.
3. **Android**: `audio_service` nativo.
4. **Windows**, dos caminos que **no cambian el handler**:
   - **A (preferido si pasa la prueba de concepto):** añadir `audio_service_win`; al ser federado, el mismo handler
     alimenta SMTC sin código específico. Sin Rust.
   - **B (respaldo):** un adaptador pequeño `WindowsSmtcBridge` que escucha `handler.playbackState`/`mediaItem`, los
     vuelca a `smtc_windows` y devuelve `buttonPressStream` al handler. Con Rust.
   La elección A/B es **técnica** y sale de una prueba de concepto (compila con el pin de VCTools, aparece el
   overlay, funcionan teclas sin foco, carátula desde fichero), no del owner.

`audio_engine_init.dart` no cambia (ExoPlayer en Android, media_kit en Windows). Riesgo de diseño: dos fuentes de
verdad (UI ↔ handler); la UI debería leer del mismo estado que alimenta al handler **[INFERIDO]**.

## 4. Cómo lo hace Spotify

### Estructura (consistente entre fuentes)

- **Android, notificación / centro de control (13+)**: carátula, título, artista, **barra de progreso
  arrastrable**, **anterior / play-pausa / siguiente**, y **dos huecos extra** que por defecto son **Aleatorio** y
  **Me gusta**, configurables; en pódcast pasan a ±15 s, velocidad y «añadir a biblioteca»; soporte del reproductor
  de Android 13 desde la versión 8.7.92.521 (dic. 2022). **[3º-búsq]** — resumen de búsqueda sobre:
  https://www.androidcentral.com/streaming-tv/spotify/spotify-android-13-media-player-update ,
  https://9to5google.com/2022/12/05/spotify-android-13-media-player/ ,
  https://www.sammobile.com/news/spotify-android-13-media-player-support/ (no verificado enlace a enlace).
- **Pantalla de bloqueo**: misma superficie de sistema que el centro de control, luego los mismos controles **[OF
  Android: los controles salen de la sesión]**.
- El «+»/«Me gusta» de la notificación: en una playlist editable añade a esa playlist; en otro contexto, a
  «Canciones que te gustan» **[3º-búsq, comunidad Spotify]**
  https://community.spotify.com/t5/Android/Like-button-in-notification-playback-widget-inconsistency/td-p/6390774 .
  Hay quejas de que el icono no se actualiza tras pulsarlo **[3º-búsq]**
  https://community.spotify.com/t5/Android/Like-button-not-updating/td-p/5588138 .
- **Windows**: Spotify escritorio publica en **SMTC** (overlay al usar teclas multimedia); tenía el ajuste «Show
  desktop overlay when using media keys», que en el cliente nuevo ha aparecido y desaparecido **[3º-búsq]**
  https://community.spotify.com/t5/Desktop-Windows/Media-Overlay/td-p/5139199 ,
  https://community.spotify.com/t5/Desktop-Windows/Media-overlay-reappeared-the-option-to-disable-it-disappeared/td-p/5098173 ,
  https://learn.microsoft.com/en-us/answers/a/5860692 . El overlay sólo puede mostrar los botones que SMTC
  documenta (§2.1), sin «Me gusta».

### Etiquetas exactas (pueden variar)

«Add to Liked Songs», el icono «+» frente a corazón y el nombre del ajuste del overlay vienen de foros y prensa y han
cambiado entre versiones: **propuesta revisable**, no decisión.

### Lo que no he encontrado

Qué hace Spotify con la notificación **tras una pausa larga** o al **deslizar la app**: sin fuente fiable. Se cae
al patrón de la plataforma (Media3, §1.6) — **solución de la plataforma, dicha como tal**.

## 5. Riesgos, incógnitas y qué medir primero

Medir **antes** de diseñar, en este orden:

1. **Hoy, sin cambios**, en el emulador (target 36) y si hay, en un móvil real: reproducir, bloquear pantalla,
   esperar 10-15 min; ídem con la app en segundo plano. Anotar si se corta y cuándo. Repetir en **release**.
2. `flutter pub add audio_service --dry-run` (y luego `audio_service_win`): ¿resuelve sin conflictos con
   `pubspec.lock`?
3. Prueba de concepto Android: con `POST_NOTIFICATIONS` revocado, ¿aparecen controles en centro de control y
   bloqueo? ¿El corazón (`MediaControl.custom`) sale en **release** con R8 y su icono cambia al pulsarlo?
4. **Windows**: hoy, ¿una tecla multimedia hace algo con y sin foco? Después, `audio_service_win` compila con
   `VCToolsVersion 14.44.35207`; aparece el overlay; teclas sin foco y minimizada; carátula desde fichero **sin
   extensión**.
5. Android: pausar, esperar > 10 min, reanudar desde la notificación y desde un botón Bluetooth (reentrada en
   primer plano desde segundo plano).

Riesgos:

- **R1 – fuga del ticket de carátula** si se pasa la URL firmada como `artUri`. Mitigación: `file://` local. Y al
  **cerrar sesión** hay que vaciar `mediaItem`/parar el servicio igual que se vacía la caché (D-249): si no, la
  notificación muestra la canción de la cuenta anterior.
- **R2 – `audio_service_win` es muy joven** (0.1.0, 11 días, editor no verificado). Fijar versión exacta y revisar
  su código nativo antes de adoptarlo; respaldo `smtc_windows` (con Rust en build y CI).
- **R3 – `audio_service` en API legacy** (`androidx.media` 1.6) y probado hasta target 35; target 36 sin verificar.
- **R4 – `MainActivity` cambia de base** (`AudioServiceActivity`): toca arranque, *deep links* y ciclo de vida del
  motor.
- **R5 – doble fuente de verdad** de la cola; el «siguiente» del sistema debe respetar la prioridad de la cola
  manual (ADR-0019).
- **R6 – «Me gusta» desde el sistema** es una escritura al servidor sin UI delante: aplicar `ui-feedback.md` (el
  icono refleja el estado real; un fallo no se revierte en silencio). A Spotify le pasa (§4).
- **R7 – scrobbling**: comprobar que el contador de escucha de M22 sigue contando con la app en segundo plano
  **[INFERIDO]**.
- **R8 – capas de fabricante** (HyperOS, One UI) que reordenan u ocultan huecos personalizados **[3º-búsq]**.
- **R9 – reanudar tras pausa larga** puede fallar por las restricciones de arranque en primer plano (§1.2).

## 6. Enfoque recomendado

`audio_service 0.18.19` con un único `MeloraAudioHandler` que envuelve el motor actual y habla con la cola de dos
listas; en Android, servicio `mediaPlayback` con las entradas de §1.2 y `MainActivity` sobre
`AudioServiceActivity`; en Windows, `audio_service_win` federado si la prueba de concepto pasa y `smtc_windows`
detrás de un adaptador si no; carátula siempre como `file://` desde `ArtworkDiskCache`; sin pedir
`POST_NOTIFICATIONS`. Primeros encargos: **medir §5.1, §5.2 y §5.4 (la parte de «hoy»)**, que es donde está la
incertidumbre. Requiere ADR (dependencia mayor nueva y cambio de `MainActivity`).

## 7. Decisiones del owner (producto)

1. **Botones en Android (notificación/bloqueo).** Recomendado: **anterior, play/pausa, siguiente, barra de progreso
   arrastrable y «Me gusta»** (corazón), como Spotify. Alternativas: sin «Me gusta»; o «Me gusta» + «Aleatorio»
   (los dos de Spotify). *Depende de §5.3: si el corazón no se comporta en release, se cae a la primera
   alternativa.*
2. **Qué hace el «Me gusta» del sistema.** Recomendado: **siempre «Canciones que te gustan»** (nuestro Liked).
   Alternativa: como Spotify, a la playlist actual si es editable.
3. **Al deslizar Melora de recientes.** Recomendado: **si suena, sigue; si está en pausa, se cierra todo**
   (defecto de Android/Media3). Alternativa: parar siempre.
4. **Pausa larga en Android.** Recomendado: **la notificación queda pero se puede descartar al pausar**, y el
   sistema la retira tras un rato (patrón de la plataforma). Alternativa: fija mientras haya cola.
5. **Windows: overlay de SMTC.** Recomendado: **siempre activo, sin ajuste** (anterior, play/pausa, siguiente,
   carátula). Alternativa: un ajuste para ocultarlo como el de Spotify.
6. **Metadatos en la pantalla de bloqueo.** Recomendado: **mostrar título, artista y carátula**. Alternativa:
   ocultarlos por privacidad.
7. **Al cerrar sesión con música sonando.** Recomendado: **parar y retirar notificación/SMTC** (coherente con
   vaciar la caché, D-249). Alternativa: dejar terminar la canción.
