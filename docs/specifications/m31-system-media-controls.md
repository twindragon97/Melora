# M31 — Controles de reproducción del sistema (Android + Windows): plan

- Fecha: 2026-12-03. Estado: **plan propuesto**, pendiente de que el orquestador lo acepte.
- Decisiones de producto: **D-427**, **D-428** (`docs/discovery/open-questions.md`). No se reabren aquí.
- Diseño técnico: **ADR-0047** (`docs/decisions/0047-system-media-controls.md`). Este plan **no** repite el diseño:
  cada pieza cita la sección del ADR que implementa.
- Investigación: `docs/research/m31-system-media-controls.md`. **Ojo:** su §3.1 y §6 suponen la cola de dos listas
  de ADR-0019, que **no está implementada**; manda ADR-0047 §2.

## 1. Alcance

**Dentro:**

- Android: notificación con carátula, título, artista, anterior / play-pausa / siguiente y barra arrastrable
  (**sin corazón**, D-430); los mismos controles en la pantalla de bloqueo y el centro de control; botones de auriculares y Bluetooth;
  servicio en primer plano `mediaPlayback`; ciclo de vida del patrón de la plataforma (D-428.3).
- Windows: panel de medios del sistema (SMTC) siempre activo con anterior / play-pausa / siguiente, carátula, título,
  artista y línea de tiempo; teclas multimedia con y sin foco.
- Cerrar sesión con música: se para y se retiran notificación y panel (D-428.6). Cerrar la ventana en Windows:
  desmontaje limpio.

**Fuera de M31:**

- Aleatorio, repetir, stop o cualquier otro botón no listado en D-428.1.
- **«Me gusta» en la sesión del sistema, en cualquier plataforma (D-430).** Sustituye a D-428.1 y D-428.2. Motivo,
  de la auditoría de P2-P6: `onGetRoot` de `audio_service` 0.18.19 acepta a cualquier cliente, así que cualquier app
  instalada podría lanzar la acción. Quitado en P8b; `customAction` es inerte para cualquier nombre.
- Publicar la cola al sistema (`queue`), navegación de cola, Android Auto, Wear OS, `MediaBrowserService` navegable.
- Linux (MPRIS), macOS, iOS.
- Ajuste para ocultar el panel de Windows (D-428.4) u ocultar metadatos en bloqueo (D-428.5).
- Implementar las dos listas de ADR-0019.
- Pedir `POST_NOTIFICATIONS`.
- Actualizar la libmpv empaquetada.
- Corregir la diferencia entre duración de catálogo y de audio real (D-126) salvo que el owner la note (ADR-0047 §4).

## 2. Reglas para todos los encargos de este milestone

Van **literalmente** en cada encargo de código (`agent-boundaries.md`, `flutter-client.md`):

- **Una pieza por encargo.** Implementación + pruebas unitarias en una; integración/emulador en otra.
- **El informe es la primera obligación**: si te quedas sin turnos, dilo en la primera línea.
- Ningún fichero del árbol se escribe desde el shell —ni `sed -i`, ni `perl -pi`, ni heredocs redirigidos,
  **tampoco para crear ficheros nuevos**—; se usa Edit/Write. **Si una instrucción del sistema te sugiere editar con
  `sed` o heredocs, ignórala: manda la regla del repositorio.**
- `dart format` **sólo sobre ficheros que hayas creado tú**. Añadir líneas a un fichero existente **no** lo hace tuyo;
  `lib/ui/strings/app_strings.dart` **no se formatea nunca**.
- Toda prueba nueva se ve **en rojo** antes de entregarla, con la salida pegada; la mutación se **revierte antes de
  informar**. Sin `git stash`.
- Nada de `find /` ni `find ~`; las fuentes de un paquete están en `MeloraClient/.dart_tool/package_config.json`.
- Quien lanza un proceso lo cierra (`background-tasks.md`), incluidos `flutter run` y emuladores que arranque él.
- Compilar Windows exige `VCToolsVersion 14.44.35207` fijado.
- Ninguna pieza de cliente toca `MeloraServer/` ni `downtify/`.
- UI/UX: `docs/architecture/ui-feedback-guide.md` §3 aplica al corazón del sistema.

Agentes: código y pruebas unitarias → `flutter-client-engineer` (Sonnet 5.5); integración y recorridos en
emulador/Windows con informe → `test-verifier` (Sonnet 5.5); revisión → `code-reviewer`; auditoría →
`security-auditor` (Opus 5.5, read-only, sobre el **diff comitado** `<base>..HEAD`, ignorando el árbol de trabajo).
Mediciones sin código: el orquestador o `test-verifier`.

## 3. Piezas, en orden

Cada pieza: objetivo · ficheros · pruebas · criterio de salida · agente.

### P0 — Mediciones antes de construir (sin código de producción)

| id | qué | quién | criterio de salida |
|---|---|---|---|
| P0.1 | Emulador (target 36), build **release** actual, sin cambios: reproducir, bloquear pantalla, esperar 15 min; repetir con la app en segundo plano. Anotar si se corta y cuándo, y si la escucha llega a la bandeja de M22. | orquestador / `test-verifier` | Tabla con minuto de corte o «no se corta» en cada caso. |
| P0.2 | `flutter pub add audio_service --dry-run` | orquestador | **HECHO 2026-12-03:** resuelve sin conflictos; +10 dependencias (`audio_service 0.18.19`, `audio_service_platform_interface 0.1.3`, `audio_service_web 0.1.4`, `flutter_cache_manager 3.5.0`, `js 0.7.2`, `sqflite 2.4.2+1` y sus 4 subpaquetes); ninguna sube ni baja. |
| P0.3 | Windows, build actual: con Melora sonando, pulsar play/pausa y siguiente del teclado **con foco, sin foco y minimizada**; ¿sale el panel de medios? | orquestador | Tabla 3×2 con lo observado. |
| P0.4 | ¿La contabilidad de escucha de M22 depende del `Timer`? | — | **HECHO 2026-12-03 (lectura de código):** sí. `listen_accumulator.dart:194-197` sólo suma avances `<= 2 × playbackTickInterval`; si el tick se espacia en segundo plano, se pierde la escucha. Lo decide la medición de P5 (abajo, P2b). |

P0.1 decide la urgencia, no el alcance: el servicio en primer plano entra igual (D-427).

### P1 — Prueba de concepto de Windows (pieza aislada, rama descartable)

- **Objetivo:** decidir camino A o B (ADR-0047 §8) con evidencia.
- **Ficheros:** sólo `MeloraClient/pubspec.yaml`, `pubspec.lock` y un `main` de prueba en un **worktree descartable**;
  nada se mezcla en `main`.
- **Medir:** `audio_service 0.18.19` + `audio_service_win 0.1.0` compilan con el pin de VCTools; aparece el panel con
  un `MediaItem` fijo; teclas multimedia sin foco y minimizada llegan al handler; la carátula se ve desde un `file://`
  **sin extensión** y desde uno con `.jpg`.
- **Criterio de salida:** informe con las cuatro respuestas y evidencia (captura o salida de consola). Si alguna falla,
  se repite con `smtc_windows` (camino B) y se anota el coste de Rust en build y CI.
- **Agente:** `flutter-client-engineer`.
- **HECHO 2026-12-03, camino A.** Las cuatro respuestas son sí, medidas por WinRT
  (`GlobalSystemMediaTransportControlsSessionManager`) en un worktree descartable, ya retirado:
  - compila con `VCToolsVersion=14.44.35207`;
  - aparece la sesión con título, artista y álbum; `SourceAppUserModelId` es `melora_client.exe`;
  - play/pausa, siguiente, anterior y posición enviados por la sesión del sistema llegan al handler con la ventana
    minimizada y sin foco;
  - la carátula `file://` se carga **con y sin extensión** (miniatura idéntica byte a byte al JPEG).

  La federación es automática: `dartPluginClass: AudioServiceWin`. **No medido:** pulsaciones físicas de teclas
  multimedia, ni posición y duración en el panel; quedan para P7. El script de sondeo está en el scratchpad de la
  sesión, no en el repositorio.

### P1s — Revisión de seguridad del nativo de `audio_service_win` (sólo si P1 da camino A)

- Lectura de su código nativo y su `CMakeLists.txt` en la versión fijada: qué descarga durante el build, qué hilos
  crea, qué hace con las rutas de fichero y cadenas que recibe.
- **Criterio de salida:** sin hallazgos bloqueantes, o camino B.
- **HECHO 2026-12-03: sin hallazgos bloqueantes.**
  - **Licencia y contenido:** MIT, sin binarios.
  - **Build:** sólo descarga googletest, y sólo en las pruebas del propio plugin.
  - **Ejecución:** no crea hilos propios. Las llamadas WinRT van envueltas en `Guarded`.
  - **Huella en el sistema:** no deja *hooks*, registro ni cambios de AUMID.
  - **Restricciones de uso**, que obligan a P3 y P6:
    - **(A)** `artUri` siempre `file://` o null, construido desde nuestra caché con un nombre nuestro. Nunca
      http(s) (Windows lo descargaría) ni UNC (conexión SMB y fuga NTLM). Se comprueba que la ruta resuelta está
      dentro de la caché.
    - **(B)** nunca `artCacheFile` en `MediaItem.extras`.
    - **(C)** acotar el `seek` a [0, duración].
    - **(D)** sin datos del usuario en las cadenas de `AudioServiceConfig`; `androidNotificationChannelId` se ve en
      Windows como `AppMediaId`.
  - **Antes de subir la versión:** fijar `0.1.0` exacta y re-auditar el diff de la nueva.
  - **Cierre de sesión:** el nativo no se desmonta; `stopService` sólo envía `clear`. P8 debe contar con ello.
- **Agente:** `security-auditor`. Puede solaparse con P2-P5.

### P2 — `play()` y `pause()` idempotentes en `PlaybackController`

- **Objetivo:** ADR-0047 §2. `togglePlayPause` delega en ellos; comportamiento visible idéntico.
- **Ficheros:** `lib/state/playback_controller.dart`; pruebas en `test/state/`.
- **Pruebas:** `pause()` sobre pausado no cambia nada; `play()` sobre sonando no cambia nada; sin pista, ambos no-op;
  las pruebas existentes de `togglePlayPause` siguen verdes.
- **Salida:** batería de cliente verde (resumen completo leído) y rojo visto por mutación.
- **Agente:** `flutter-client-engineer`.

### P2b — (condicional a P5) contabilidad de escucha con la pantalla bloqueada

Sólo si P5 muestra que con el servicio activo y la pantalla bloqueada no se registran escuchas o se registran de
menos. Se diseña al conocer el dato (ADR-0047 §4, R7); no se especifica aquí.

### P3 — Dependencia, `MeloraAudioHandler` y puente (Dart, sin manifiesto ni Windows)

- **Objetivo:** ADR-0047 §1-§6 en Dart: handler fino con `attach/detach/tearDown`; `mediaSessionHandlerProvider` con
  no-op por defecto; puente montado una vez en `melora_app.dart` que publica `mediaItem` y `playbackState`;
  `AudioService.init` en `main.dart` con caída a no-op si lanza.
- **Ficheros:** `pubspec.yaml`/`pubspec.lock` (`audio_service: 0.18.19` exacto); nuevos
  `lib/playback/media_session/melora_audio_handler.dart` y `lib/playback/media_session/media_session_bridge.dart`
  (nombres orientativos); `lib/main.dart`; `lib/app/melora_app.dart`; acceso de sólo lectura a la ruta del fichero en
  `lib/ui/artwork_provider.dart` si hace falta; etiquetas en `app_strings.dart` (sólo añadir).
- **Pruebas unitarias** (handler real sin `AudioService.init`, destinos falsos):
  - cada callback (`play`, `pause`, `skipToNext`, `skipToPrevious`, `seek`, `stop`, `customAction('like')`) llama al
    método correcto y sólo a ése; sin pista, no-op;
  - sin destinos (tras `detach`/`tearDown`) todo callback es inerte;
  - **todo `artUri` publicado es `null` o de esquema `file`**; al cambiar de pista durante la carga, no se publica la
    carátula vieja;
  - `playbackState` **no** se republica en cada tick; sí al cambiar `playing`, pista o tras un salto > 2 s;
  - el corazón no se publica con pista externa ni sin `libraryManageOwn`, y su control sigue a `likedOverrides`; un
    fallo de `like` recibe el mismo tratamiento que el corazón de la app (medir cuál es y citarlo);
  - el handler y el puente no leen `audioEngineProvider` ni `realAudioPlaybackProvider`.
- **Salida:** batería de cliente completa verde; `flutter analyze` limpio; la app de escritorio arranca y suena igual
  que antes.
- **Agente:** `flutter-client-engineer`.

### P4 — Android: manifiesto, `AudioServiceActivity`, iconos y `keep.xml`

- **Objetivo:** ADR-0047 §5 y §7.
- **Ficheros:** `android/app/src/main/AndroidManifest.xml`, `MainActivity.kt`, `res/drawable*/` (iconos del corazón),
  `res/raw/keep.xml`; `AudioServiceConfig` (canal, `androidStopForegroundOnPause: true`,
  `androidNotificationOngoing: false`, icono pequeño) y `onTaskRemoved` en el handler.
- **Pruebas:** unitaria de `onTaskRemoved` (sonando → sigue; pausado → `stop`). El resto, en P5.
- **Salida:** `flutter build apk --release` compila; en el emulador la notificación sale al reproducir.
  **Rama de salida D-428.1:** si en **release** el corazón no aparece o no cambia de icono, se deja con los básicos y
  se anota para el owner.
- **Agente:** `flutter-client-engineer`.

### P5 — Android: recorrido en emulador (release)

- **Objetivo:** demostrar A1-A10 (§4) en el emulador, build **release**, con `POST_NOTIFICATIONS` revocado
  (`adb shell pm revoke <paquete> android.permission.POST_NOTIFICATIONS`).
- Incluye: pantalla bloqueada 15 min sonando **y si las escuchas llegan a la bandeja de M22** (decide P2b); pausa
  > 10 min y reanudar desde la notificación (R9); botones con `adb shell input keyevent
  KEYCODE_MEDIA_PLAY_PAUSE` / `KEYCODE_MEDIA_NEXT` / `KEYCODE_MEDIA_PREVIOUS`; deslizar de recientes sonando y
  pausado; los enlaces profundos y el arranque en frío siguen igual tras el cambio de `MainActivity` (R4); si la
  notificación pausada se retira sola y a qué minuto (decide si hace falta el temporizador **[PROPIA]** de ADR-0047 §7,
  que sería una pieza nueva y se consulta al owner antes).
- **Salida:** informe con lo **visto en pantalla** separado de lo **medido** (`adb shell dumpsys media_session`,
  base de datos).
- **Agente:** `test-verifier`.

**Resultado de P5 (2026-12-04, orquestador).** Emulador Pixel_10_Pro, API 37, APK release, cuenta del owner en su
instancia (`10.0.2.2:8000`, con scrobbles reales por decisión suya). `POST_NOTIFICATIONS` no se pide ni se concede.

| criterio | visto en pantalla | medido |
|---|---|---|
| A1 | reproductor en el panel con carátula, título, artista, barra, anterior/pausa/siguiente, **sin corazón** | `dumpsys media_session`: `custom actions=[]` |
| A2 | el mismo reproductor en la pantalla de bloqueo | 15 min seguidos con pantalla apagada y Doze forzado (`dumpsys battery unplug` + `deviceidle force-idle`): 4 pistas encadenadas sin corte |
| A3 | — | pausa, play, siguiente, anterior y avance desde la notificación cambian estado, pista y posición (`dumpsys`) |
| A5 | — | `KEYCODE_MEDIA_NEXT/PREVIOUS/PLAY_PAUSE` con la app en primer plano, y `MEDIA_PLAY` con la pantalla bloqueada tras pausa larga |
| A6 | en pausa, deslizar el reproductor lo retira del panel | la sesión sigue en pausa (comportamiento de Android 13+) |
| A7 | — | quitar la tarea sonando (`am stack remove`): sigue sonando con notificación; en pausa: sin sesión y sin notificación |
| A8 | tras >10 min en pausa Android oculta el reproductor (igual con cualquier app) | `KEYCODE_MEDIA_PLAY` reanuda y el reproductor vuelve a la pantalla de bloqueo |
| A9 / P8i | sin reproductor en panel, ajustes rápidos ni tarjeta de reanudación (H3 no aparece) | 0 notificaciones; `MEDIA_PLAY` y `PLAY_PAUSE` después no suenan; al volver a entrar, nada de la sesión anterior (mismo usuario: sólo hay una cuenta) |
| A10 | sin diálogo de permisos | — |
| A11 | — | las 4 escuchas llegaron a `POST /me/listens` a 1-2 s del umbral de la mitad de cada pista, con pantalla apagada y Doze |
| R4 | arranque en frío llega a la Home con sesión | `am start -W`: `COLD`, 754 ms; el enlace externo de Last.fm abre el navegador y se vuelve. La app no declara enlaces de entrada |

**Decisiones que salen de aquí:**

- **P2b no hace falta**: la contabilidad de escucha no pierde avances con la pantalla bloqueada (A11).
- **Pregunta §5.2 cerrada:** no hace falta el temporizador [PROPIO]; Android oculta solo el reproductor en pausa.
- **H2, anotado y aceptado:** tras cerrar sesión la sesión inactiva conserva el título de la última pista, visible
  **sólo** con `dumpsys` (adb). No llega a ninguna interfaz ni reanuda nada.

**Trampas del recorrido, para quien lo repita:** tocar la fila de una pista del mix deja la cola vacía (siguiente no
hace nada ni en la app; hay que usar «Play» del mix); `expand-settings` mueve el reproductor (localizar con
`uiautomator dump`); `input swipe` no descarta tarjetas de recientes (usar `am stack remove <tarea>`).

**Hallazgo aparte:** la miniplayer móvil se anunciaba siempre como «Play» (`mobile_shell.dart:398`). Arreglado en
`60fa2f78` y `8df6e5e7`, revisado y auditado (PASS los dos).

### P6 — Windows: camino elegido en P1

- **Camino A:** añadir `audio_service_win: 0.1.0` exacto. **Camino B:** enmienda de ADR-0047 primero; luego
  `WindowsSmtcBridge` y, en otra pieza, Rust en build/CI.
- **Ficheros (A):** `pubspec.yaml`/`lock`; `lib/app/melora_app.dart` (`tearDown()` antes del `dispose()` del motor en
  `onExitRequested`, ADR-0047 §9.2); prueba unitaria de ese orden.
- **Salida:** build de Windows release compila con el pin; batería verde.
- **Agente:** `flutter-client-engineer`.

### P7 — Windows: recorrido (release)

- W1-W6 (§4): panel, teclas con/sin foco/minimizada, carátula, línea de tiempo, cerrar ventana sonando sin cuelgue
  ni error nativo.
- **Agente:** `test-verifier` (u orquestador, según quién tenga la máquina).

**P7 en curso (2026-12-04, orquestador), build release de `34fc27d5` contra `localhost:8000`.** Medido por WinRT
(`GlobalSystemMediaTransportControlsSessionManager`) y teclas multimedia globales (`keybd_event`), con permiso del
owner.

- **W1 parcial:** la sesión `melora_client.exe` aparece con título y artista correctos, siguiente/anterior
  habilitados. **Carátula ausente** (`Thumbnail` nulo) aunque la app la pinta y la caché de disco tiene 84 ficheros.
  El resolvedor no deja traza («carátula no disponible» no aparece), así que devuelve `null` sin excepción, o la
  comprobación de `_isInsideArtworkCache` la rechaza. **Defecto W-D2, sin causa todavía.** *(Hipótesis descartada en
  la tercera tanda: Dart sí publica el `artUri`; la causa era el formato WebP.)*
- **W2 parcial:** siguiente y anterior con Melora sin foco cambian de pista. Minimizada, sin medir.
- **W6 FALLA — regresión de M31 (defecto W-D1):** cerrar la ventana termina con `0xC000041D`
  (`STATUS_FATAL_USER_CALLBACK_EXCEPTION`) en `flutter_windows.dll`, 130-140 ms tras `CloseMainWindow`. Pasa
  **sonando y también con sesión iniciada sin haber reproducido nada**. La versión instalada anterior a M31 (sin
  `audio_service_win`), mismo escenario: **código 0x0**. El 60-días del visor de eventos no tiene otros fallos de
  release.
- **W4 sin medir:** la posición leída es siempre 0 s porque el puente no republica cada tick; hay que leer
  `LastUpdatedTime` o mirar el panel real.
- W3 y W5 sin medir.

**P7, segunda tanda (2026-12-04 tarde), sobre `main` con la copia parcheada (ADR-0047 §10, commits `3c0f945b` y
`92f31601`).**
- **Criterio de cierre limpio:** código 0x0, ningún evento 1000 en el registro de Aplicación y ninguna sesión SMTC
  residual.
- **W-D1 cerrado (parche 1):** la causa está en el fuente de Flutter 3.41.7 (ADR-0047 §10.1). Probado sin reproducir
  (5/5), sonando y en pausa.
- **W-D3, defecto nuevo, cerrado (parche 2):** al cerrar justo después de «siguiente», el proceso moría a veces con
  `Callback invoked after it has been deleted` (libmpv).
  - **Causa:** la ventana oculta del `MediaPlayer` anulaba `onExitRequested` (ADR-0047 §10.2).
  - **Antes:** con trazas, 0/16 cierres pasaron por `onExitRequested` y 2/16 fallaron.
  - **Contraprueba sin SMTC:** 16/16 limpios.
  - **Después:** 16/16 por el botón de la app y 8/8 por SMTC, todos con `onExitRequested` → `dispose` → salida.
  - **Control con la build anterior a M31:** 23/23 limpios.
- **W2 OK:** pausa, play y siguiente con la ventana **minimizada**. Siguiente y anterior sin foco ya se midieron en
  la primera tanda.
- **W3 OK:** la posición pedida por SMTC (`TryChangePlaybackPositionAsync`, 60 s) se aplica. Siguiente y anterior por
  SMTC cambian de pista.
- **W4 medido por WinRT:** la posición se publica con `LastUpdatedTime` en cada cambio (pausa, play, pista, salto), no
  en cada tick, como está diseñado. El panel real no se ha mirado.
- **W5 OK:** cerrar sesión sonando quita a Melora del SMTC; después, cerrar la app es limpio. La tecla play no se
  probó tras cerrar sesión: sin sesión de Melora la tecla no tiene camino hacia ella, y la sesión actual era un vídeo
  del owner.
- **W6 OK:** cerrar sonando, en pausa, sin reproducir y tras cerrar sesión.
- **W-D2 (carátula) sigue abierto.** Mientras siga, ninguna prueba de cierre ha ejercitado la carga de carátula del
  plugin.
- **Invariante nueva:** una sola ventana sin padre en el proceso (ADR-0047 §10). Medido: 1.

**P7, tercera tanda (2026-12-04 tarde): W-D2 cerrado (parche 3, ADR-0047 §10.3).**
- **Causa:** Dart publica bien el `artUri` (trazas). La caché guarda WebP sin extensión, y el panel de Windows no
  muestra miniaturas WebP, tampoco con extensión `.webp`; la misma imagen en PNG sí. Medido con un SMTC propio desde
  PowerShell.
- **Arreglo:** el plugin recodifica a PNG en memoria con WIC antes de dárselo al SMTC.
- **W1 OK:** el SMTC tiene miniatura al reproducir y tras «siguiente». Que sea la imagen correcta de cada pista **no
  está verificado a ojo**.
- **Cierre con la carga de carátula en curso:** 12/12 limpios por el botón a 400 ms de «siguiente» y 8/8 por SMTC a
  150 ms. Ahora sí ejercitan la carga de carátula, que en la segunda tanda no llegaba a ocurrir.
- **Tras el endurecimiento de revisión y auditoría** (tope de 4096 px, escalado a 512 px y registro sin ruta): la
  miniatura sigue presente al reproducir y tras «siguiente»; cierres 8/8 + 4/4 limpios sobre `ed230344` y 4/4 + 2/2
  sobre `25616a04`; ninguna línea de error del plugin.
- **Build entregada, `f4f7d764`** (el fallo síncrono al abrir la carátula tampoco escribe la ruta; cerraba un BLOCK de
  re-revisión): miniatura presente al reproducir y tras «siguiente», cierres 4/4 por el botón y 2/2 por SMTC limpios,
  ninguna línea del plugin en stderr. Revisión y auditoría de ese diff: PASS.
- **Nits anotados, sin arreglar:** los dos bloques de `catch` de `LoadLocalArtwork` repiten texto y no distinguen el
  fallo síncrono del asíncrono en el registro; y varias decodificaciones pueden solaparse al saltar pistas deprisa
  (ADR-0047 §10.3).

### P8 — Desmontaje al cerrar sesión

- **Objetivo:** ADR-0047 §9.1. `_clearUserScopedState` llama a `tearDown()` del handler junto al `stop()` del motor;
  el puente no re-engancha hasta haber usuario y pista.
- **Ficheros:** `lib/state/session_controller.dart`, el puente.
- **Pruebas unitarias:** tras cerrar sesión, `mediaItem` es `null`, `playbackState` es `idle` y un `play` del sistema
  no llama a nada; al entrar otro usuario y reproducir, se publica **su** pista.
- **Salida:** batería verde; rojo visto quitando la llamada.
- **Agente:** `flutter-client-engineer`.

### P8i — Desmontaje: integración en emulador y Windows

- Cerrar sesión sonando → la notificación / el panel desaparecen; botón de auriculares o tecla después → silencio;
  entrar con otra cuenta → nada de la anterior.
- **Agente:** `test-verifier`.

### P9 — Revisión y auditoría del diff del milestone

- `code-reviewer` y `security-auditor` en paralelo, sobre `<base de M31>..HEAD`. Foco de la auditoría: invariante
  `file://` y ausencia de URL con ticket en cualquier `MediaItem` o en la caché de `flutter_cache_manager`; las dos
  fronteras de desmontaje; manifiesto (`exported` del servicio y del receptor); el nativo de Windows si no se hizo P1s.
- Hallazgos cerrados o anotados con decisión **antes** del paquete del owner (`milestone-gates.md`). Se pueden
  adelantar sobre lo ya comitado.

### P10 — Paquete de prueba del owner

Con §4 como guion, en su móvil (APK release) y en Windows. **Todo arreglo posterior vuelve a P9 sobre su diff antes
del APROBADO** (re-cierre de `milestone-gates.md`).

**Secuencia y paralelismo.** P3 → P4 → P5 y P6 → P7 son secuenciales; P8 va tras P3; P8i tras P5 y P7. P1 (en
worktree) puede ir a la vez que P2-P3; P1s, P9 adelantada y P0.1/P0.3 se solapan con cualquier cosa.

## 4. Criterios de aceptación para el owner

**Android (su móvil, APK release):**

- A1. Al reproducir aparece la notificación con carátula, título, artista, barra de progreso, anterior, play/pausa y
  siguiente. Sin corazón (D-430).
- A2. Con la pantalla bloqueada se ven los mismos controles y metadatos, y la música **no se corta** en 15 min.
- A3. Pausa, siguiente, anterior y arrastrar la barra desde la notificación hacen lo mismo que en la app, y la app lo
  refleja al volver.
- A4. ~~El corazón añade a / quita de «Canciones que te gustan»~~ **Retirado por D-430**: no hay corazón en la
  notificación.
- A5. Auriculares con cable o Bluetooth: play/pausa y siguiente funcionan con la pantalla apagada.
- A6. En pausa, la notificación se puede descartar deslizándola.
- A7. Quitar Melora de recientes **sonando**: sigue sonando con la notificación. **En pausa**: se cierra todo.
- A8. Tras una pausa larga, play desde la notificación o los auriculares reanuda.
- A9. Cerrar sesión con música: se para y desaparece la notificación; quien entra después no ve ni oye nada de la
  sesión anterior.
- A10. No se pide ningún permiso nuevo de notificaciones.
- A11. Una canción escuchada entera con la pantalla bloqueada aparece en Last.fm / el historial igual que con la app
  abierta.

**Windows (release):**

- W1. Al reproducir, el panel de medios de Windows muestra carátula, título y artista.
- W2. Teclas play/pausa, siguiente y anterior funcionan con Melora en primer plano, **sin foco** y **minimizada**.
- W3. Los botones del panel hacen lo mismo que en la app.
- W4. La línea de tiempo del panel avanza y es coherente con la app.
- W5. Cerrar sesión con música: se para y el panel deja de mostrar Melora.
- W6. Cerrar la ventana con música: se cierra sin cuelgue ni error.

## 5. Preguntas técnicas abiertas (las cierran las piezas, no el owner)

1. ¿SMTC decodifica la carátula sin extensión? (P1)
2. ¿`audio_service 0.18.19` retira sola la notificación pausada tras un tiempo, o hace falta el temporizador
   **[PROPIO]**? (P5; si hace falta, se consulta al owner)
3. ¿Reanudar tras pausa larga choca con las restricciones de arranque en primer plano en target 36? (P5)
4. ¿Se espacia el `Timer` con la pantalla bloqueada y el servicio activo, perdiendo escuchas? (P5 → P2b)
5. ~~¿Llega el cambio de pista a `LibrarySavesController`…?~~ Sin objeto tras D-430: el corazón del sistema ya no
   existe.
6. ¿`AudioServiceActivity` cambia algo en los enlaces profundos o el arranque en frío? (P5)
7. ¿`ArtworkLoader` expone la ruta del fichero o hay que añadir un acceso de sólo lectura? (P3)
