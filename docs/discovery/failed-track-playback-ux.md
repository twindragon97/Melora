# Qué ve el usuario cuando una pista falla **al reproducirla**

**Fecha de investigación:** 2026-10-14. **Regla que la manda:**
`.claude/rules/look-at-spotify-first.md`. **Para:** una decisión de producto
del owner. Este documento no recomienda; ordena lo que dicen las fuentes.

**Alcance.** El caso es una pista que parecía reproducible y falla en el
momento de reproducirla (no carga, se corta la red, el servidor no responde).
El caso **previo** —marcar la pista antes de tocarla (`is_playable`,
`restrictions`, relinking, filas en gris)— está en `docs/improvements.md`,
bloque 17, y aquí no se repite.

## 0. Resumen de la evidencia, antes de las tablas

- **Ninguna de las cuatro apps documenta oficialmente qué hace su reproductor
  cuando falla una pista en curso.** Los centros de ayuda oficiales de Spotify,
  YouTube Music y Apple hablan de **pasos de solución** (reiniciar, red, caché)
  y de **filas en gris**, no del estado del reproductor. Coherente con lo que ya
  encontró el bloque 17: el caso está diseñado para no ocurrir.
- Lo que hay sobre el comportamiento en sí viene de **foros de usuarios**, y
  casi siempre en hilos que lo cuentan **como una avería**, no como diseño.
- La única **guía oficial de diseño** que toca la pregunta es de **plataforma**
  (Android `MediaSession`, Google), dirigida a quien programa apps de medios,
  **no un comportamiento observado de ninguna app**.
- Los foros de Spotify (`community.spotify.com`) se renderizan con JavaScript:
  **todas las lecturas directas devolvieron sólo el título**. Las citas de esos
  hilos que aparecen abajo llegaron a través del **resumen del buscador**, no de
  la página abierta. Se marcan así: **[vía buscador, hilo no abierto]**. Son el
  escalón más débil de evidencia de este documento.

**Leyenda de la columna «tipo»:**
- **Oficial**: centro de ayuda o documentación de la propia empresa.
- **Plataforma**: guía oficial de Google para desarrolladores; no describe una
  app concreta.
- **Terceros (leído)**: foro o artículo, página abierta y leída.
- **Terceros (vía buscador)**: foro, cita sacada del resumen del buscador; el
  hilo no se pudo abrir.

**Estructura frente a etiquetas** (lo exige la regla): las tablas describen el
**comportamiento**. Los **textos exactos** de los mensajes van aparte, en la
§1.7, porque vienen de foros o de páginas antiguas y **pueden variar entre
versiones**.

## 1. Las seis preguntas

### 1.1. ¿El reproductor se queda en la pista que falló, con un estado de error visible?

| App | Qué se observa | Fuente | Tipo |
|---|---|---|---|
| Spotify (escritorio) | La reproducción **se para** y a veces aparece una **barra** con el mensaje de error; según el autor, **la mayoría de las veces no aparece ninguna barra**. Los controles (play, siguiente, pausa) **dejan de responder** y elegir otra canción tampoco funciona hasta reiniciar la app. | woorkup.com, actualizado 2022-02-03 [L3] | Terceros (leído) |
| Spotify (escritorio, Windows) | La pista se queda **parada en 0:00** y a veces **ni carga la portada**. | hilo de community.spotify.com [L1] | Terceros (vía buscador) |
| Spotify (escritorio, Mac) | Suena la pista entera menos los dos últimos segundos; ahí **se para y sale el mensaje de error**. | hilo «[Mac Desktop] Can't Play Current Song» [L2] | Terceros (vía buscador) |
| YouTube (vídeo, **no** YouTube Music) | Existen mensajes de error con acción **«Tap to retry»** (véase §1.7). La página **no dice dónde aparecen** ni qué hace el reintento. **No afirma que se apliquen a YouTube Music.** | support.google.com/youtube/answer/3037019 [L8] | Oficial (de YouTube, no de YT Music) |
| YouTube Music | La ayuda oficial **no describe** el estado del reproductor ante un fallo. Sólo un mensaje no relacionado (cuenta en uso en otro sitio, que **pausa**). | support.google.com/youtubemusic/answer/9027741 [L9] | Oficial |
| Apple Music | La ayuda oficial habla de pistas **en gris** y del mensaje de país/región, **no** de fallos en curso. | support.apple.com/en-us/HT204406 [L11] | Oficial |
| Guía Android | «Whenever playback is interrupted, you should generate a fatal error: Set the transport state to `STATE_ERROR` [...]. **As long as playback is blocked by the error, the PlaybackState should continue to report `STATE_ERROR`** and the error.» Es decir: **quedarse** en estado de error, con mensaje para el usuario, mientras dure el bloqueo. Para coches: el mensaje debe ser «user-facing» y localizado. | developer.android.com/media/legacy/mediasession [L13]; developer.android.com/training/cars/media/errors [L14] | Plataforma |
| Tidal, Deezer | **No encontrado** en las apps propias. Lo que aparece es de **integraciones de terceros** (Plex, Sonos, Roon), véase §1.2. | — | — |

### 1.2. ¿O salta solo a la siguiente? ¿Avisa?

| App | Qué se observa | Fuente | Tipo |
|---|---|---|---|
| Spotify (Android) | Un **voluntario** del foro, a un usuario cuyas canciones cambiaban a los ~20 s: «It sounds like your music is playing from your cache, and then unable to load the rest of the song, so **it skips**.» Le pregunta además si salió algún mensaje, lo que sugiere que el salto puede ser **sin aviso**. | hilo «Song keeps changing after 20 seconds» [L4] | Terceros (vía buscador) |
| Spotify (escritorio, Windows) | Hilo titulado literalmente **«Skips All Tracks»**: la lista va saltando todas las pistas mostrando «Spotify can't play this right now»; el usuario lo arregló reinstalando el driver de audio. Se percibe **como avería**. | hilo «Skips All Tracks» [L5] | Terceros (vía buscador) |
| Spotify (descargas) | Una pista en gris **y las 2-6 siguientes** se ignoran y la reproducción sigue más abajo de la lista. | hilos de community.spotify.com sobre descargas [L6] | Terceros (vía buscador) |
| Spotify (escritorio, 2022) | El caso contrario: **no** salta, se para y «won't play the next song». | woorkup.com [L3] | Terceros (leído) |
| Apple Music (iPhone) | Un usuario (no empleado de Apple) supone: «If the music has not been provided with enough Data to stream then it **might skip to the next song** that can be played». Es una conjetura, no una observación verificada. | discussions.apple.com/thread/252360850, 2021-01-25 [L10] | Terceros (leído) |
| Plex reproduciendo Tidal | «An error occurred while playing this item» aparece **y la canción salta inmediatamente a la siguiente**. Es **Plex**, no la app de Tidal. | forums.plex.tv [L15] | Terceros (vía buscador) |
| Sonos reproduciendo YouTube Music | Mensaje de que la música no se puede decodificar **y salta la canción**. Es **Sonos**, no la app de YT Music. | en.community.sonos.com [L16] | Terceros (vía buscador) |
| Guía Android | No dice si saltar o no. Su ejemplo de error **no fatal** («la app no puede atender una petición pero puede seguir sonando») es pedir «siguiente» en la última pista; ese error **se notifica una sola vez**. | [L13] | Plataforma |

### 1.3. ¿O sólo sale un aviso pasajero y nada más cambia?

| App | Qué se observa | Fuente | Tipo |
|---|---|---|---|
| Todas | **No se ha encontrado ninguna fuente**, oficial ni de terceros, que describa un aviso pasajero (toast, snackbar) como **única** reacción a un fallo de reproducción en Spotify, YouTube Music, Apple Music, Tidal o Deezer. | — | — |
| Spotify (escritorio) | Lo más parecido: la «barra» de [L3], pero ahí la reproducción **sí** cambia (se para y los controles dejan de responder). El artículo no dice si la barra desaparece sola. | [L3] | Terceros (leído) |
| Guía Android | Separa los dos casos: si la reproducción **queda bloqueada**, el estado de error es **persistente**; el aviso de una sola vez es para errores **no fatales**, en los que **sigue sonando**. | [L13] | Plataforma |

### 1.4. ¿Qué muestra la barra de progreso?

| App | Qué se observa | Fuente | Tipo |
|---|---|---|---|
| Spotify (escritorio, Windows) | «The time stays at **0:00**». | [L1] | Terceros (vía buscador) |
| Spotify (sin conexión) | Tras quedarse sin conexión, muchas canciones pierden la portada, no se pueden reproducir y la app **se queda en 0:00** en vez de saltarlas. | [L6] | Terceros (vía buscador) |
| Spotify (Mac) | Se para **a dos segundos del final**, o sea que la barra queda donde se cortó. | [L2] | Terceros (vía buscador) |
| YouTube Music, Apple Music, Tidal, Deezer | **No encontrado.** | — | — |

### 1.5. ¿Qué pasa al pulsar play sobre la pista que falló?

| App | Qué se observa | Fuente | Tipo |
|---|---|---|---|
| Spotify (escritorio, 2022) | Los controles **no responden**; sólo cerrar y reabrir la app lo arregla (en web, recargar). | [L3] | Terceros (leído) |
| YouTube (vídeo) | Los mensajes llevan «**Tap to retry**», lo que implica que **tocar reintenta**; la página **no explica** qué hace ese reintento. **No consta para YouTube Music.** | [L8] | Oficial (de YouTube) |
| Spotify (descargas) | «Songs won't play **unless skipped**» (título de hilo): la pista no arranca hasta pasar a otra. Sólo el título; el contenido no se pudo leer. | [L7] | Terceros (vía buscador) |
| Apple Music, Tidal, Deezer | **No encontrado.** | — | — |

### 1.6. ¿Se comporta distinto si el fallo es de red o de la propia pista?

| App | Qué se observa | Fuente | Tipo |
|---|---|---|---|
| Spotify | La ayuda oficial distingue las causas **antes de reproducir**: las filas salen en gris si el dispositivo está en modo sin conexión, si la conexión es mala o si la pista no está en tu mercado. **No describe** una diferencia **durante** la reproducción. | support.spotify.com «Spotify not playing» [L17]; «Spotify is offline» [L18] | Oficial |
| Spotify | En los foros, las dos causas aparecen con resultados **contradictorios**: la caché a medias (red) se describe como **salto** [L4]; sin conexión se describe como **quedarse en 0:00** [L6]. No es una regla: son dos informes de usuarios distintos. | [L4], [L6] | Terceros (vía buscador) |
| YouTube Music | La ayuda oficial sólo trata la red como **requisito** (≥ 3 Mbps en Wi-Fi, buena cobertura). No dice que la interfaz se comporte de otra forma. | [L9] | Oficial |
| Apple Music | La ayuda oficial separa causas de **catálogo** (retirada, región, restricciones de contenido explícito) de causas de **red/sincronización**, pero todas como pistas **en gris** antes de tocar, no como fallos en curso. | [L11] | Oficial |
| Guía Android | Hay **códigos de error** distintos para que el mensaje explique la causa (ejemplo: `ERROR_CODE_NOT_AVAILABLE_IN_REGION`); «If a user must interact with their phone to resolve an issue, include this instruction in the error message.» Diferencia el **texto**, no el comportamiento. | [L14] | Plataforma |

### 1.7. Etiquetas: textos exactos (pueden variar entre versiones)

Sólo como referencia. Ninguno debe copiarse como si fuera el estándar.

| Texto | App | Fuente | Tipo |
|---|---|---|---|
| «Spotify can't play the current song.» / «Can't play the current track» | Spotify escritorio | [L3], [L1], [L2] | Terceros |
| «Spotify can't play this right now. If you have the file on your computer, you can import it.» | Spotify escritorio (sobre todo ficheros locales) | [L19] | Terceros (vía buscador) |
| «Playback error. Tap to retry.» / «Something went wrong. Tap to retry.» / «Connection to server lost.» | YouTube (vídeo) | [L8] | Oficial (de YouTube, no de YT Music) |
| «Song unavailable» | YouTube Music, al mezclar descargas | piunikaweb.com, 2022-06 / 2023-03 [L12] | Terceros (leído) |
| «This item is not currently available in your country or region» | Apple Music (caso previo a reproducir) | [L11] | Oficial |

## 2. Las opciones del owner

Contrastadas con lo que hace Melora hoy (medido por el orquestador): aviso
pasajero que **sustituye** a los anteriores, reproductor **en pausa** sin señal
de error, barra a **0:00**, **salta** a la siguiente con repetir apagado,
**reintenta** con repetir-una, tope de **3 fallos seguidos**, y play
**reintenta**.

**A. Quedarse en la pista con un estado de error persistente** (y play =
reintentar).
- Lo siguen: es lo que pide la **guía de plataforma de Android** para un error
  que bloquea la reproducción (estado de error mantenido mientras dure, con
  mensaje para el usuario) [L13][L14]. YouTube (vídeo) muestra mensajes con
  «Tap to retry» [L8], pero sin documentación de dónde ni cómo, y **sin
  confirmar para YouTube Music**. Spotify escritorio se para en la pista según
  [L1][L3], pero **sin** un estado de error fiable (la barra «la mayoría de las
  veces no aparece») y con los controles muertos, que es la queja, no el
  diseño.
- Qué cambia respecto a hoy: la pausa deja de parecer una pausa cualquiera.

**B. Saltar sola a la siguiente**, con o sin aviso.
- Lo siguen: Spotify según varios hilos [L4][L5][L6]; Apple Music según una
  **conjetura** de un usuario [L10]; Plex sobre Tidal y Sonos sobre YouTube
  Music [L15][L16] (integraciones, no las apps propias).
- **Lo que las fuentes dicen sobre la percepción, sin pasar de ahí:** este es el
  patrón que los usuarios de Spotify **más denuncian como avería** («Skips All
  Tracks», «Song keeps changing after 20 seconds»). Es el que Melora ya usa con
  repetir apagado. No hay fuente oficial de ninguna app que lo describa como
  diseño.

**C. Sólo un aviso pasajero, sin más cambio.**
- Lo siguen: **ninguna fuente encontrada.** La guía de Android reserva el aviso
  de una sola vez para errores en los que **la reproducción sigue** [L13], que no
  es el caso de una pista que no carga.

**D. Combinaciones** (dichas como tales, no como estándar): por ejemplo, saltar
y avisar, o quedarse con estado de error y además aviso. Las fuentes no dan
ninguna app que lo haga así de forma documentada.

**Sobre red frente a pista (pregunta 6):** ninguna fuente oficial describe un
comportamiento distinto en reproducción; lo que sí está documentado es
**distinto texto** según la causa (Android, [L14]) y **distinto marcado previo**
según la causa (Spotify, Apple: en gris por red, mercado o catálogo, [L17][L11]).
Si el owner quiere diferenciar, las fuentes apoyan diferenciar **el mensaje**,
no necesariamente el comportamiento.

## 3. Lo que no se ha podido averiguar

- **Qué hace hoy (2026) el reproductor de Spotify** en móvil o escritorio al
  fallar una pista: no hay documentación oficial, y los hilos del foro no se
  pudieron abrir (devuelven sólo el título). Lo que hay es de 2021-2022 o llegó
  por el resumen del buscador.
- **El aspecto visual** del estado de error de ninguna app (icono, color, cómo
  queda el botón de play). Ninguna fuente leída lo describe; las capturas de
  [L3] y [L12] existen pero no se pueden ver desde aquí.
- **YouTube Music**: si usa los mensajes «Tap to retry» de YouTube, si salta o
  si se queda. Ni la ayuda oficial ni lo encontrado en foros lo dice.
- **Apple Music**: nada de fuente oficial sobre fallos en curso; sólo una
  conjetura de un usuario.
- **Tidal y Deezer**: nada de sus apps propias; sólo integraciones de terceros.
- **Si un aviso pasajero desaparece solo o se queda** en Spotify escritorio.
- **Qué hace exactamente el «Tap to retry»** de YouTube.
- Si en alguna app hay un **tope de fallos seguidos**: no encontrado en ninguna.

## 4. Enlaces

Leídos (página abierta):

- [L3] https://woorkup.com/spotify-cant-play-current-song/ — terceros, actualizado 2022-02-03.
- [L8] https://support.google.com/youtube/answer/3037019?hl=en — oficial YouTube (vídeo).
- [L9] https://support.google.com/youtubemusic/answer/9027741?hl=en — oficial YouTube Music.
- [L10] https://discussions.apple.com/thread/252360850 — terceros (foro de Apple, usuarios sin etiqueta de empleado), 2021-01-25.
- [L11] https://support.apple.com/en-us/HT204406 — oficial Apple («If songs are missing or grayed out in your music library in the Music app», publicado 2026-03-24).
- [L12] https://piunikaweb.com/2023/03/06/youtube-music-shuffle-song-unavailable-error-repeating-songs-issues/ — terceros, 2022-06-24 / 2023-03-06.
- [L13] https://developer.android.com/media/legacy/mediasession — plataforma (Google), sección «States and errors». La página advierte que estas API ya no se actualizan y remite a Media3.
- [L14] https://developer.android.com/training/cars/media/errors — plataforma (Google), «Handle errors | Android for Cars».
- [L17] https://support.spotify.com/in-en/article/spotify-not-playing/ — oficial Spotify.
- [L18] https://support.spotify.com/us/article/spotify-is-offline/ — oficial Spotify.

Sin poder leer la página (citas sólo vía resumen del buscador, o ni eso):

- [L1] https://community.spotify.com/t5/Desktop-Windows/Can-t-play-the-current-song/m-p/4574400/highlight/true — sólo título.
- [L2] https://community.spotify.com/t5/Ongoing-Issues/Mac-Desktop-Can-t-Play-Current-Song-Error-Message/idi-p/4999057 — sólo título.
- https://community.spotify.com/t5/Desktop-Windows/Spotify-randomly-stops-playing-and-displays-quot-Can-t-play/m-p/4998893/highlight/true — sólo título.
- [L4] https://community.spotify.com/t5/Android/Song-keeps-changing-after-20-seconds/td-p/5503262 — sólo título.
- [L5] https://community.spotify.com/t5/Desktop-Windows/Skips-All-Tracks/m-p/4929722/highlight/true — no abierto.
- [L6] https://community.spotify.com/t5/iOS-iPhone-iPad/Offline-Issues-Disappearing-tracks-and-tracks-not-playing/m-p/1512943/highlight/true y https://community.spotify.com/t5/Android/Local-songs-being-skipped/m-p/4577136/highlight/true — no abiertos.
- [L7] https://community.spotify.com/t5/Your-Library/Songs-won-t-play-unless-skipped/m-p/6274740/highlight/true — no abierto.
- [L15] https://forums.plex.tv/t/tidal-songs-automatically-skipping/775811 — no abierto.
- [L16] https://en.community.sonos.com/controllers-music-services-229131/issues-with-decoding-youtube-music-6836938/index2.html — no abierto.
- [L19] https://community.spotify.com/t5/Desktop-Windows/Spotify-can-t-play-this-right-now-If-you-have-the-file-on-your/td-p/5259398/highlight/true/page/8 — no abierto.
- https://community.spotify.com/t5/FAQs/quot-Can-t-play-the-current-track-quot-error/ta-p/1279790 — FAQ del foro de Spotify, **404**.
- https://www.androidauthority.com/youtube-music-offline-downloads-not-playing-3622901 — **403**.

Descartado expresamente: una página de `featurespace.com` sobre un supuesto
«fallo de julio de 2026», con afirmaciones no verificables; y listas de
«soluciones habituales» que el buscador marcó como conocimiento general sin
fuente.
