# ADR-0047: Controles de reproducción del sistema (Android y Windows) en el cliente (M31)

- Status: **Accepted (2026-12-03, D-429)**. Decisiones de producto que lo enmarcan y que **no** se reabren aquí: **D-427**
  (Android y Windows en el mismo milestone; notificación, bloqueo, auriculares/Bluetooth y servicio en primer plano en
  Android; teclas multimedia y panel de medios en Windows) y **D-428** (botones, «Me gusta» siempre a Liked, ciclo de
  vida del patrón de la plataforma, panel de Windows siempre activo, bloqueo con título/artista/carátula, cerrar
  sesión para y retira).
- Date: 2026-12-03
- Origen: `docs/research/m31-system-media-controls.md` (en adelante, «la investigación») y
  `docs/specifications/m31-system-media-controls.md` (el plan).
- Marcas: **[DECISIÓN]** es firme; **[A MEDIR]** depende de una medición del plan antes de construir encima;
  **[RIESGO]** es un coste aceptado con su disparador de revisión; **[PROPIA]** es una solución nuestra, no de la
  plataforma ni de Spotify (`look-at-spotify-first.md`).

## Context

El cliente no tiene integración con los controles multimedia del sistema: ni `audio_service`, ni servicio en primer
plano, ni SMTC (investigación §0, medido). D-125 lo dejó fuera de M18 y D-427 lo abre como M31.

Hechos del cliente que condicionan el diseño, medidos en `MeloraClient/lib` el 2026-12-03:

| hecho | dónde |
|---|---|
| `PlaybackController` es **la única** fuente de estado de reproducción; la UI sólo lee este provider (D-124) | `state/playback_controller.dart:1237` (`playbackControllerProvider`) |
| Métodos: `togglePlayPause()` :491, `next()` :544, `previous()` :549, `seek(Duration)` :751, `stop()` :882. **No hay `play()`/`pause()` discretos** | idem |
| La posición se sondea con un `Timer` de 1 s (`_scheduleTick` :948, `_onTick` :961; con pista real copia `_realAudioPlayback.position` en :985). El **fin de pista no depende del Timer**: llega por `RealAudioPlayback.setOnTrackEnded` → `_handleRealTrackEnded` :1006 | idem |
| La contabilidad de escucha (*scrobbling*, M22) **sí depende del ritmo del tick**: sólo suma avances `> 0` y `<= 2 × playbackTickInterval` | `state/listen_accumulator.dart:190-197` |
| La duración del catálogo **no coincide** con la del audio real (D-126, comentario en `playback_controller.dart:980-983`) | — |
| Motor: `AudioEngine` (`playback/audio_engine.dart:15`) con una única `JustAudioEngine` (`playback/just_audio_engine.dart:17`), **construida perezosamente** por `audioEngineProvider` (`state/real_audio_playback_provider.dart:24`) | — |
| Arranque: `main.dart:11-12` (`ensureInitialized` + `initializeAudioEngineForPlatform`) y `ProviderScope` con un override de `sessionVolumeProvider` (:16) | `main.dart` |
| Cola: **una sola lista** (`state/queue_controller.dart:82`). ADR-0019 (dos listas) está **Proposed, sin implementar** | — |
| «Me gusta»: `LibrarySavesController.like/unlike(trackId)` (`state/library_saves_controller.dart:374/377`, devuelven `LibrarySavesErrorCode?`); estado en `likedOverrides[trackId]`; el propio controlador pide `contains` de la pista que suena (`_refreshLikedOfPlaying` :213). El corazón se **omite** si la pista es externa o falta `Permission.libraryManageOwn` (`features/shell/desktop_playback_bar.dart:466-485`) | — |
| Cierre de sesión: `SessionController._clearUserScopedState` para el motor (`state/session_controller.dart:1219-1221`) antes de invalidar | — |
| Cierre de ventana: `AppLifecycleListener.onExitRequested` hace `dispose()` del motor (`app/melora_app.dart:66-70`) | — |
| `MainActivity` hereda de `FlutterActivity` | `android/app/src/main/kotlin/io/melora/melora_client/MainActivity.kt:5` |
| Textos: `AppStrings` se resuelve contra el idioma activo **sin `BuildContext`** (ADR-0045 §1), así que las etiquetas de los controles y el nombre del canal salen de ahí | — |

**Medido el 2026-12-03 (P0.2 del plan):** `flutter pub add audio_service --dry-run` en `MeloraClient` resuelve **sin
conflictos**: añade `audio_service 0.18.19`, `audio_service_platform_interface 0.1.3`, `audio_service_web 0.1.4` y,
**transitivamente**, `flutter_cache_manager 3.5.0`, `js 0.7.2` y `sqflite 2.4.2+1` (+ `sqflite_android`,
`sqflite_common`, `sqflite_darwin`, `sqflite_platform_interface`). **10 dependencias añadidas, ninguna subida ni
bajada.**

## Decision

### [DECISIÓN] 1. `audio_service 0.18.19` como única integración Dart, versión fijada exacta

Se añade `audio_service: 0.18.19` (sin `^`). `just_audio_background` se descarta (no admite acción propia para el
corazón; investigación §1.1). Media3 propio en Kotlin se descarta (obligaría a sacar ExoPlayer del plugin de
just_audio).

Entran transitivamente `flutter_cache_manager` y `sqflite`. **Invariante:** `MediaItem.artUri` es **siempre
`file://`** o `null`; nunca `http(s)`. Así `flutter_cache_manager` no llega a descargar nada, y en concreto **nunca
pide una URL de carátula con `?ticket=`** (ADR-0030) ni la guarda en su caché/SQLite, que **no** se vacía al cerrar
sesión (D-249 sólo vacía `ArtworkDiskCache`). El invariante se cubre con una prueba unitaria del puente (§6).
`MediaItem.artHeaders` no se usa.

### [DECISIÓN] 2. El handler es un adaptador fino sobre `PlaybackController`, no sobre el motor

Esto **diverge de la investigación §3.1**, que proponía que el handler envolviera el `AudioPlayer` de just_audio y
hablara con la cola de dos listas. Las dos premisas no se sostienen: la cola de dos listas no existe (ADR-0019 sin
implementar) y envolver el motor crearía una **segunda fuente de verdad** frente a `PlaybackController` (riesgo R5 de
la investigación).

`MeloraAudioHandler extends BaseAudioHandler` hace sólo dos traducciones:

- **Sistema → app:** cada callback llama a **un método público de `PlaybackController`** (o de
  `LibrarySavesController` para el corazón). El handler no decide nada de la cola, ni de qué suena después, ni toca el
  motor.
- **App → sistema:** un puente (§3) observa `playbackControllerProvider` y escribe `mediaItem` y `playbackState`.

Reglas del adaptador:

- **No lee nunca `audioEngineProvider` ni `realAudioPlaybackProvider`**: el motor sigue construyéndose perezosamente
  y las pruebas no tocan un `MethodChannel`.
- **No publica `queue`** a `audio_service`. Ni Android Auto ni navegación de cola están en M31.
- Sin pista actual, `play`/`skip*`/`seek` son no-op (como la UI: `desktop_playback_bar.dart:161`).
- `play` y `pause` del sistema llegan **separados**, y el controlador sólo tiene `togglePlayPause`. Se añaden a
  `PlaybackController` **`play()` y `pause()` idempotentes** (pausar lo pausado no hace nada) en vez de comparar
  estado en el adaptador: un botón de auriculares que llega dos veces no debe alternar dos veces. `togglePlayPause`
  pasa a delegar en ellos. Es el único cambio de API del controlador.
- `click(MediaButton.media)` (botón único de auriculares) se deja en el comportamiento por defecto de
  `BaseAudioHandler` (un toque alterna; doble/triple, siguiente/anterior), que acaba en los mismos métodos.
- **`stop` del sistema** (p. ej. descartar la notificación en pausa) llama a `PlaybackController.stop()`.

### [DECISIÓN] 3. Cómo convive `AudioService.init` con Riverpod y el motor perezoso

Se sigue el patrón que ya hay en `main.dart:16` (override de `sessionVolumeProvider`):

1. En `main()`, tras `initializeAudioEngineForPlatform()`, se llama a `AudioService.init(builder: () =>
   MeloraAudioHandler(), config: …)` **antes de `runApp`**. Si lanza, se registra el error y se sigue con un handler
   **no-op**: la app arranca sin controles del sistema antes que no arrancar.
2. El handler se inyecta con `mediaSessionHandlerProvider.overrideWithValue(handler)`. **El valor por defecto del
   provider es un no-op**, así que las pruebas existentes y cualquier `ProviderContainer` de prueba no tocan el plugin.
3. El handler no tiene `Ref`. Recibe sus destinos con un **`attach(…)`** que hace el puente al montarse
   (callbacks hacia `PlaybackController` y `LibrarySavesController`) y un `detach()`. **Sin destinos enganchados, todo
   callback del sistema es inerte.** Eso es lo que hace segura la frontera de sesión (§9).
4. El puente vive **una vez** en `melora_app.dart` (widget propio o lógica de `_MeloraAppState`) y hace `ref.listen`
   de `playbackControllerProvider` y de `librarySavesControllerProvider` (selección de
   `likedOverrides[currentTrackId]`). Escucharlo mantiene vivo `LibrarySavesController`, que ya pide `contains` de la
   pista que suena (`_refreshLikedOfPlaying`): el corazón del sistema tiene estado real **sin ninguna pantalla de
   reproductor montada** [A MEDIR en P3/P5: que el disparo por cambio de pista llega así].

Alternativa descartada: crear un `ProviderContainer` explícito en `main()` y pasarlo a `UncontrolledProviderScope`
para que el handler lea providers directamente. Funcionaría, pero cambia el arranque de toda la app y de sus pruebas
por la necesidad de un solo componente, y daría al handler acceso a cualquier provider, que es justo lo que §2
prohíbe.

### [DECISIÓN] 4. Posición y duración

**Posición: sólo en transiciones, la extrapola el sistema.** `PlaybackState` lleva `updatePosition` + `updateTime` +
`speed`, y tanto Android como SMTC extrapolan. El puente publica `playbackState` **sólo** cuando cambia `playing`,
`processingState`, la pista, o hay un salto, y **no** en cada tick de 1 s. Así el estrangulamiento del `Timer` en
segundo plano **no** congela la barra del sistema. Para detectar un salto sin evento propio, el puente compara la
posición recibida con la extrapolada y publica si difieren más de 2 s (umbral **[PROPIA]**, ajustable).

**Duración:** `PlaybackSessionState.duration` (hoy, `Track.duration`) en `MediaItem.duration`; sin duración no hay
barra (investigación §1.5). `seek` va en `systemActions` para la barra arrastrable.
**[RIESGO]** por D-126 la duración del catálogo puede no coincidir con la del audio real: la barra del sistema puede
llegar al final antes o después que la pista. Se acepta en M31 (la barra de la app tiene el mismo dato); disparador:
que el owner lo note en P10, y entonces el arreglo es en el estado del controlador, no en el handler.

**[RIESGO R7, medido el 2026-12-03]** `listen_accumulator.dart:194-197` **descarta** cualquier avance de posición
mayor que dos ticks. Si Android espacia el `Timer` con la pantalla bloqueada, la escucha deja de contar y no se hace
*scrobble*. Con el servicio en primer plano el proceso no debería congelarse, pero no está medido: lo mide P5 y, si
se pierde, entra una pieza propia (P2b del plan) porque un *scrobble* perdido con la pantalla bloqueada es un defecto
visible para el owner.

### [DECISIÓN] 5. Botones y corazón (D-428.1/2) — **corazón retirado por D-430**

> **Enmienda (2026-12-03, D-430).** La auditoría de seguridad de P2-P6 midió que `audio_service` 0.18.19 hace que
> `onGetRoot` devuelva una raíz a **cualquier** cliente (`AudioService.java:817-821`, con la comprobación del que
> llama comentada). Cualquier app instalada podía conectarse como navegador multimedia y lanzar
> `customAction('like')`, una escritura en el servidor que no iniciaba ninguna interfaz de confianza.
>
> El owner eligió **quitar el corazón** en vez de aceptar el riesgo o mantener una lista de apps permitidas. Quedan
> `controls = [skipToPrevious, play|pause, skipToNext]` más `systemActions {seek}`. `customAction` es inerte para
> cualquier nombre. Los iconos del corazón y sus entradas en `keep.xml` se retiraron en P8b.
>
> El texto de abajo queda como historia de lo que se decidió primero.
>
> **Lo que sigue alcanzable desde fuera, y se acepta como en cualquier reproductor:**
> - transporte (play, pausa, anterior, siguiente y salto) y los metadatos de la pista que suena;
> - la notificación es `VISIBILITY_PUBLIC`, así que la pista se ve en la pantalla de bloqueo (D-428.5);
> - en Windows, cualquier proceso de la sesión de escritorio lee SMTC y envía transporte.
>
> **Restricción (B), reformulada:** la app **nunca** pone `artCacheFile`. Sin embargo, `audio_service` lo añade él
> mismo con el valor del `artUri` ya validado (`audio_service.dart:1046-1059`), así que no salta la comprobación.

- **Android:** `controls = [skipToPrevious, play|pause, skipToNext, like]` + `systemActions {seek}`;
  `androidCompactActionIndices = [0, 1, 2]`. El corazón es `MediaControl.custom(name: 'like', …)` con dos iconos
  propios (relleno/vacío) en `res/drawable` y `res/raw/keep.xml` con `tools:keep` sobre esos iconos, porque R8 los
  quita en release (investigación §1.2). `customAction('like')` alterna con `LibrarySavesController.like/unlike` según
  `likedOverrides[track.id]`, **siempre a Liked**.
- El corazón **no se publica** si la pista es externa o falta `libraryManageOwn` (mismas condiciones que
  `DesktopLikeButton`).
- Sin stop, aleatorio ni repetir en los controles: D-428 no los pide.
- **Fallback de D-428.1:** si en release el corazón no aparece o su icono no sigue al estado, se publican sólo los
  básicos y se avisa al owner. Es una rama de salida de P4/P5 del plan, no una decisión nueva.
- **Feedback (`ui-feedback.md`, R6):** el icono del corazón del sistema refleja `likedOverrides`, que es la misma
  fuente que el corazón de la app; un fallo de `like/unlike` recibe **el mismo tratamiento que el corazón de la app**
  (el encargo de P3 mide cuál es y lo reutiliza; no se inventa un aviso propio en la notificación).
- **Windows:** SMTC no tiene botón de valoración documentado (investigación §2.1): anterior, play/pausa, siguiente y
  línea de tiempo. Sin corazón.

### [DECISIÓN] 6. Carátula: `file://` desde `ArtworkDiskCache`, nunca la URL firmada

El puente obtiene el fichero local a través de `ArtworkLoader.load(artworkId, perfil)` (`ui/artwork_provider.dart:240`),
que lo deja en disco, y publica `Uri.file(ruta)`. Si `ArtworkLoader` no expone la ruta, se le añade un acceso de
sólo lectura a la ruta del fichero cacheado; nunca a la URL. Mientras no está, `artUri = null` y se republica al
llegar. Si la pista cambia mientras se carga, el resultado viejo se descarta. Prueba unitaria obligatoria: **ningún
`MediaItem` publicado lleva un `artUri` con esquema distinto de `file`**.

[A MEDIR, P1] SMTC con un fichero **sin extensión** (`<artwork_id>-<perfil>`). Si no lo decodifica, se copia a un
fichero con extensión **dentro del mismo directorio de caché**, que se vacía al cerrar sesión (D-249).
**Medido en P7 (ver §10.3):** el problema en Windows no era la extensión sino el formato WebP; el plugin lo recodifica
a PNG en memoria. Android no pasa por ese código.

### [DECISIÓN] 7. Android: servicio y `MainActivity`

- Manifiesto: `WAKE_LOCK`, `FOREGROUND_SERVICE`, `FOREGROUND_SERVICE_MEDIA_PLAYBACK`; `AudioService` con
  `foregroundServiceType="mediaPlayback"` y `MediaButtonReceiver` (investigación §1.2). **Sin `POST_NOTIFICATIONS`**:
  las notificaciones de sesión multimedia están exentas [OF].
- `MainActivity : AudioServiceActivity()`. Efecto: el motor de Flutter se cachea y **sobrevive a la actividad**, así
  que el árbol de Riverpod sigue vivo con la música sonando tras deslizar de recientes. **[RIESGO R4]** toca arranque
  y enlaces profundos: el plan lo comprueba en P5.
- Ciclo de vida (D-428.3), configuración de la plataforma: `androidStopForegroundOnPause: true` (en pausa la
  notificación se puede descartar), `androidNotificationOngoing: false`. `onTaskRemoved`: si suena, sigue; si no,
  `stop()`.
- [A MEDIR, P5] «el sistema la retira tras un rato» en pausa: los 10 min son de **Media3**, no de `audio_service`. Si
  `audio_service` no lo hace solo, un temporizador nuestro que llame a `stop()` tras 10 min en pausa sería
  **[PROPIA]** (imitando Media3), y se le dice así al owner antes de añadirlo.
- [A MEDIR, P5] reanudar desde la notificación o Bluetooth tras una pausa larga (restricciones de arranque en primer
  plano, R9).

### [DECISIÓN] 8. Windows: `audio_service_win` si pasa la prueba de concepto; si no, `smtc_windows` tras adaptador

- **Camino A:** `audio_service_win: 0.1.0` fijado exacto, implementación federada: el mismo handler alimenta SMTC.
  Requisitos para adoptarlo, todos en el plan: compila con `VCToolsVersion 14.44.35207`; aparece el panel; teclas
  multimedia **sin foco y minimizada**; carátula desde fichero; y **revisión de seguridad de su código nativo**
  (0.1.0, editor no verificado, R2) antes de mezclarlo.
- **Camino B:** `smtc_windows 1.1.0` detrás de un `WindowsSmtcBridge` que escucha `mediaItem`/`playbackState` del
  mismo handler y le devuelve los botones. Añade Rust al build y a la CI de release (ADR-0046): exige **enmienda de
  este ADR** antes de entrar.
- El panel está **siempre activo**, sin ajuste (D-428.4).

### [DECISIÓN] 9. Desmontaje: cierre de sesión y cierre de ventana

Hay **dos** puntos, no uno:

1. `SessionController._clearUserScopedState` (`session_controller.dart:1202`): junto al `stop()` del motor, se llama a
   `tearDown()` del handler, que publica `playbackState` en `idle`, `mediaItem = null`, desengancha los destinos y en
   Android para el servicio (retira la notificación). En Windows, SMTC queda vacío/deshabilitado. D-428.6.
2. `onExitRequested` en `melora_app.dart:66-70`: `tearDown()` **antes** del `dispose()` del motor, para que ningún
   botón del sistema llegue a un motor liberado.

Tras `tearDown`, **todo callback del sistema es inerte** hasta que el puente vuelva a enganchar con la sesión nueva, y
no vuelve a enganchar hasta que haya usuario y pista. Esto cierra la misma clase de fallo que la nota de
`playback_controller.dart:288-298`: sin ello, el botón de auriculares de quien entra podría reanudar la pista de quien
salió, y la notificación mostraría su título.

**Tal como quedó implementado (P8, P8b y P8c, 2026-12-04, tras dos rondas de revisión y auditoría):**

- **Cuándo se vuelve a enganchar.** Sólo en la **transición** a sonando (antes no sonaba y ahora sí), con pista y con
  usuario. Un tick de posición, o un motor que se está liberando al salir, no vuelve a enganchar.
- **Qué se hace al desmontar.** Tras `tearDown()` se llama a `bridge.reset()`, tanto al cerrar sesión como al salir.
  `_publishItem` y `_loadArtwork` no publican con el handler desenganchado, así que una carátula que termine de cargar
  tarde no resucita la pista de quien salió.

**Invariantes de las que depende el vaciado** (auditoría de P8c, medido en las fuentes de los paquetes):

- `mediaItem.add(null)` **no llega al nativo**. Lo que vacía es el paso a `idle`: en Android `AudioService._stop()`,
  y en Windows `stopService` → `clear`.
- Por eso se mantienen dos cosas:
  - **«idle implica sin pista»** en `PlaybackController`;
  - **el `mediaItem` se publica antes que el `playbackState`** en la primera publicación tras enganchar. El plugin de
    Windows guarda en memoria los últimos metadatos y los reenvía con el primer estado no idle.
- Si un cambio futuro rompe cualquiera de las dos, hay que forzar el vaciado dentro de `tearDown()`.

### [ENMIENDA 2026-12-04] 10. Windows: copia parcheada de `audio_service_win` en `third_party/`

El recorrido de P7 encontró dos defectos nativos del paquete 0.1.0, ambos regresión de M31 al cerrar la app. Medido
contra una build de antes de M31 (`e2e84071`). 0.1.0 es la última versión publicada y ninguno de los dos está
reportado arriba; la incidencia abierta #5 describe otro defecto de 0.0.3.

**Decisión:** el paquete se copia a `MeloraClient/third_party/audio_service_win` (MIT, con `LICENSE`) y se depende de
él con `path:`.
- Los parches están documentados en `MELORA_PATCH.md`.
- `diff -r` contra pub.dev sólo muestra esos parches.
- No se actualiza desde pub.dev sin rehacerlos.

1. **El destructor ya no llama a `SetMethodCallHandler(nullptr)`.**
   - En Flutter 3.41.7, `~FlutterWindowsEngine` desengancha el messenger y *después* llama a `Stop()`, que es quien
     destruye los plugins.
   - Esa llamada dereferenciaba un motor nulo dentro de `WM_DESTROY`, y el proceso salía con `0xC000041D`, también sin
     reproducir.
   - El messenger del registrar se destruye justo después, con su mapa de manejadores, así que no desregistrar es seguro.
2. **El SMTC se obtiene con `ISystemMediaTransportControlsInterop::GetForWindow` sobre la ventana raíz, no con un
   `MediaPlayer`.**
   - El `MediaPlayer` crea una ventana oculta de nivel superior (`MediaPlayer SMTC window`).
   - `WindowsLifecycleManager::IsLastWindowOfProcess` cuenta las ventanas sin padre de todo el proceso. Con dos ventanas
     **no pregunta a Dart al cerrar**: `onExitRequested` no corría, el motor no se liberaba (el arreglo de M17 quedaba
     anulado) y el proceso a veces moría con `Callback invoked after it has been deleted` de libmpv.
   - La ventana raíz se resuelve al crear el SMTC, porque los plugins se registran antes de que la vista cuelgue de la
     ventana.
3. **La carátula se recodifica a PNG antes de dársela al SMTC** (defecto W-D2, carátula ausente en el panel).
   - Dart publica bien el `artUri` (`file:///…/artwork/<id>-<perfil>`, medido con trazas). El fallo era el formato:
     la caché guarda **WebP** (`RIFF…WEBP`), y el panel de Windows **no muestra miniaturas WebP**, ni siquiera con
     extensión `.webp`. La misma imagen en PNG sí sale. Medido con un SMTC propio desde PowerShell.
   - Por tanto la medida pendiente de §6 queda resuelta: lo que importa no es la extensión, es el formato, y copiar a
     un fichero con extensión no habría bastado.
   - El plugin abre el fichero, lo decodifica con WIC (`BitmapDecoder`), lo codifica a PNG en un
     `InMemoryRandomAccessStream` y entrega ese flujo. Todo en el hilo del pool que ya cargaba el fichero, nunca en el
     de la plataforma. No se escribe nada en disco, así que no hay copia que vaciar al cerrar sesión (D-249).
   - Un fallo se escribe en `stderr` (`audio_service_win: artwork could not be prepared`) y la pista sale sin
     carátula, como antes. Sólo se escribe el HRESULT, las dimensiones o un texto fijo, nunca la ruta ni el mensaje
     del sistema; por eso la apertura del fichero no pasa por `Guarded`, que sí escribe ese mensaje.
   - **Endurecimiento tras revisión y auditoría:** una fuente con un lado 0 o mayor de 4096 px no se decodifica; el
     resto se decodifica ya reducida a 512 px por el lado mayor. Esto **acota** la memoria (peor caso ~64 MiB
     transitorios por carga, según el códec), no la elimina. El fichero de la caché se cierra antes de codificar.
   - **Sin resolver, anotado:** saltar muchas pistas seguidas puede dejar varias decodificaciones en paralelo, porque
     la generación sólo se comprueba al aplicar. Comprobarla antes exigiría leerla fuera del hilo de la plataforma.
   - Medido en la build release: el SMTC tiene miniatura al reproducir y tras «siguiente». Con la carga de carátula
     en curso, el cierre poco después de «siguiente» sale limpio: 12/12 por el botón de la app a 400 ms y 8/8 por SMTC
     a 150 ms. **No se ha comprobado a ojo que cada miniatura sea la imagen de su pista.**

**Consecuencia sobre §9.2:** hasta este arreglo, el desmontaje al salir **nunca se ejecutó en Windows**: ninguno de
16 cierres pasó por `onExitRequested`. Las pruebas de cierre anteriores a esta enmienda no lo cubrían.

**Invariante nueva, de Windows: la app tiene una sola ventana sin padre.** Cualquier plugin que cree otra ventana de
nivel superior (no `HWND_MESSAGE`) vuelve a anular `onExitRequested`, y por tanto la liberación del motor y el
desmontaje. Se comprueba en P7 enumerando con `EnumThreadWindows` las ventanas con `GetParent == NULL` de los hilos del
proceso, que es el mismo recuento que hace Flutter.

**Medido sobre la build final (2026-12-04), release:**
- **Cierre sin reproducir:** 5/5 limpios.
- **Cierre sonando, en pausa, y tras cerrar sesión sonando:** limpios. Tras cerrar sesión, Melora desaparece del SMTC.
- **Cierre 800 ms después de «siguiente»:** 16/16 por el botón de la app y 8/8 por SMTC. Con trazas: las 24 pasan por
  `onExitRequested` → `dispose` → salida, sin excepciones.
  - Antes del arreglo 2, con la misma prueba, fallaban 2 de 16 de la build con trazas.
- **Limpio significa:** código 0x0, ningún evento 1000 en el registro de Aplicación y ninguna sesión SMTC residual.
- **Teclas multimedia:** funcionan con la ventana enfocada y minimizada. El salto de posición pedido por SMTC se aplica.

## Consequences

- Una dependencia mayor nueva (`audio_service`) y transitivas con caché propia (`flutter_cache_manager`, `sqflite`),
  neutralizadas por el invariante `file://`.
- `MainActivity` cambia de base. El motor de Flutter sobrevive a la actividad: cualquier código que asumiera
  «actividad destruida = proceso acabado» deja de ser cierto.
- `PlaybackController` gana `play()`/`pause()`; ningún otro cambio de su API.
- **[RIESGO R3]** `audio_service` usa `androidx.media` 1.6 (legacy) y está probado hasta target 35; el nuestro es 36.
  Disparador de revisión: cualquier fallo de la notificación en Android 16 que no se explique por nuestro código.
- **[RIESGO R8]** capas de fabricante pueden ocultar el hueco del corazón. Se acepta; no se compensa.
- Si ADR-0019 (dos listas) se implementa algún día, el adaptador no cambia: `next/previous` siguen siendo del
  controlador.
