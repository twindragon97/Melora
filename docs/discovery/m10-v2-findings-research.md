# M10 v2 — Investigación previa a los tres hallazgos del owner

Verificado: **2026-10-18**. Entrada: `docs/specifications/m10-owner-findings-v2.md`.
Regla aplicada: `.claude/rules/look-at-spotify-first.md` (Spotify primero, luego
otras apps; sólo después algo propio, dicho como propio).

Leyenda de fuentes:
- **[OF]** documentación oficial del fabricante (leída directamente salvo que se diga).
- **[FS]** foros, prensa o terceros. Cuando dice *«resumen de buscador»* es que la
  página no se pudo leer entera y el dato viene del extracto del buscador.

En cada pregunta se separa **estructura** (consistente entre fuentes → decisión)
de **etiquetas** (textos/iconos exactos, cambian entre versiones → propuesta revisable).

---

## 1. Álbum con pistas que no están en el servidor

### Hallazgos

**Spotify**
- Premium descarga **álbumes, playlists y podcasts**; **no** se descargan canciones
  sueltas («ponlas en una playlist y descarga la playlist»). La descarga se lanza
  con el botón de descarga de la página del álbum/playlist; el estado final
  «Downloaded» es la **flecha verde**, y pulsarla otra vez quita la descarga. Cada
  pista muestra su propio estado (descargada / «tracks not downloaded»). [OF]
- La documentación oficial **no describe ningún indicador de progreso**: sólo
  estados finales. [OF, por omisión]
- Existe un contador de progreso («x de y» / porcentaje) en móvil, conocido sobre
  todo por hilos de errores: se congela, cuenta distinto en cada dispositivo. Un
  comentarista sostiene que la UI sólo se refresca al empezar y al terminar. [FS]
- Play y Shuffle **separados** en álbumes y playlists (antes un solo botón que en
  Free forzaba aleatorio). Prensa de 2023; la nota de que escritorio sólo tenía
  Play es de entonces y puede no ser actual. [FS, fechado]
- Pistas no reproducibles en un álbum: el álbum se publica entero y la pista sin
  licencia **aparece en gris** y no se reproduce; hay (o hubo) un ajuste para
  ocultarlas. Qué hace exactamente Play al llegar a una gris (saltarla) no está
  documentado: es lo observado comúnmente, **inferido**. [FS]

**YouTube Music**
- Descarga (Premium) desde el menú de cualquier álbum/playlist o con la **flecha de
  descarga de la página de detalle**. Las playlists descargadas se refrescan a
  diario en segundo plano con Wi-Fi. Reconectar cada 30 días. [OF]
- Tampoco documenta indicador de progreso ni qué pasa con una pista que no se
  puede descargar. [OF, por omisión]
- Añadir un álbum a la biblioteca añade sus canciones a Songs y su artista a
  Artists (rediseño 2020). [FS, fechado]

**Diferencia álbum / playlist** (estructura común a Spotify y YouTube Music):
ambas páginas comparten Play, Shuffle, Download y menú «…»; el álbum añade
**Save/♥** (guardar en biblioteca), artista y año, **orden fijo**; las acciones de
edición —renombrar, añadir/quitar, reordenar, portada, descripción— son **sólo**
de playlists propias. Nota: esto último es conocimiento del producto contrastable
en la app; no se encontró una página oficial que lo enumere. [FS/observado]

**Melora hoy (medido en código)**: `trackActionsFor`
(`MeloraClient/lib/domain/track_list.dart:416`) sólo ofrece `play` a filas
`available`; `notAvailable` ofrece `download` con permiso. No se comprobó qué hace
el **Play de cabecera** de una playlist con externas (M9): ver pregunta abierta 1.

### Recomendación
- Página de álbum externo guardado = **controles de playlist** (Play, Shuffle,
  Download all, `_StatusCard`, Download por fila) **+ propios de álbum**
  (Save/Saved, orden fijo, artista/año) **− los de edición** (renombrar,
  añadir/quitar, reordenar). Coincide con la estructura de Spotify y YouTube Music.
- Play/Shuffle con pistas sin audio: **heredar exactamente lo que ya hacen las
  playlists de M9**; el patrón del sector (reproducir las disponibles y saltar las
  grises) es inferido, no documentado.
- `_StatusCard` (sin descargar / descargándose / en cola / en el servidor,
  desaparece al completar) **es más rico que nada documentado** por Spotify o
  YouTube Music, que sólo definen el estado final. Mantenerlo: decisión propia de
  Melora, ya tomada en D-82 §5.
- Estado final «todo descargado»: equivalente a la flecha verde de Spotify; la
  etiqueta exacta es revisable.

---

## 2. Identidad de artista: una sola página

### Hallazgos: tres modelos distintos

- **Spotify — Local Files.** La función oficial sólo dice que los ficheros locales
  salen en *Your Library → Local Files* y se pueden meter en playlists. [OF]
  En foros: la app **enlaza** la canción local al perfil del artista **sólo si los
  metadatos coinciden** con el catálogo (un «30 Seconds to Mars» frente a «Thirty
  Seconds To Mars» rompe el enlace); **no hay enlace manual**; si no casa, el
  nombre del artista no es pulsable. Nunca crea una segunda página de artista.
  [FS, resumen de buscador, hilos de varios años]
- **YouTube Music.** Una página canónica por artista, con una sección **«From your
  library»** (hasta 5 canciones/álbumes guardados, «See all» abre una lista con
  Shuffle y orden). Lo subido a mano (Uploads) va aparte, en Library → Songs →
  Uploads. [FS, 9to5Google 2022]
- **Apple Music.** Lo contrario: el artista de *Library → Artists* abre una página
  **limitada a tu biblioteca**; el menú «…» ofrece **«Show in Apple Music»** para
  ir al catálogo. Usuarios se quejan de que antes enlazaba al catálogo completo y
  ahora no. [OF parcial: guía de Apple TV dice que el artista muestra lo de tu
  biblioteca; el resto FS, Apple Community]

### Recomendación
- La regla del owner («un artista no está en el servidor; siempre abre la página
  de la fuente») **coincide con el modelo de YouTube Music** y con el espíritu de
  Spotify (una página canónica; lo local se cuelga de ella si la identidad casa).
- Propuesta: **Search devuelve un resultado por identidad** (D-205/ADR-0025) que
  abre la página viva de YouTube Music, y esa página lleva una sección
  **«En tu servidor»** (análoga a «From your library») con lo ya descargado.
  Etiqueta revisable.
- Artistas **sin canal conocido** (Queen hoy, importaciones de Spotify): no hay
  página viva que abrir. Opciones: (a) página del catálogo como reserva, que es lo
  que hace Apple; (b) intentar resolver el canal al abrir; (c) nombre no pulsable,
  como Spotify cuando no casa. **Decisión del owner**, no se recomienda una.

---

## 3. «About» / descripción del artista

### Hallazgos

- **Spotify.** La bio la escribe el artista en Spotify for Artists: **hasta 1.500
  caracteres**, con @tags que enlazan a artistas/álbumes/playlists/pistas; vive en
  la sección **About** del perfil. Debe cumplir las normas de plataforma. [OF]
  Contenido histórico de About: bio, oyentes mensuales, top ciudades, galería de
  imágenes (2015). [FS, fechado] Cómo se recorta en la página y el «ver más» no
  está documentado: etiqueta.
- **Idioma en Spotify.** No hay fuente oficial. Un único post de foro afirma que
  se muestra la bio del artista y, para otros idiomas, el texto de la Wikipedia en
  ese idioma. **No verificado**; no se usa como base. [FS, un post]
- **YouTube Music.** La página muestra la descripción recortada con **«Más»**
  (captura del owner). `ytmusicapi.get_artist` devuelve `description` (texto) y
  `descriptionRuns` (con enlaces), además de `views`, `subscribers` y
  `monthlyListeners`. [OF de la librería, no de Google]
- **Medido por el proyecto:** para Avantasia la descripción en `en` tiene 1.313
  caracteres y en `es` 482. Son **textos distintos, no traducciones**, así que el
  idioma de la petición decide qué cuenta Melora. El parámetro `language` de
  ytmusicapi no se verificó en la documentación.
- **Apple Music.** La bio la gestiona el artista en el perfil de Apple Music for
  Artists (datos biográficos + preguntas); antes venía de agregadores (TiVo). [OF +
  FS fechado]

### Recomendación
- Bloque **About** en la página de artista: texto recortado a unas líneas con
  **Más/Menos** en las dos shells (estructura común a YouTube Music y Spotify;
  etiquetas revisables). Mostrar `descriptionRuns` como texto plano en primera
  versión; enlaces, más adelante.
- Idioma: **pedir en el idioma de la app del usuario y caer a `en` si viene vacío**.
  Elección propia de Melora: no hay estándar documentado.
- Limitar el tamaño en servidor (las bios del sector rondan 1.500 caracteres; la
  de Avantasia en inglés ya pasa de 1.300).

---

## Preguntas abiertas para el owner

1. Play / Shuffle en un álbum con pistas sin descargar: ¿se hereda tal cual lo que
   hacen hoy las playlists con externas de M9 (hay que medirlo: la fila sin audio
   no ofrece `play`), o Play sobre una no descargada debe **lanzar su descarga y
   encolarla**?
2. ¿Download all de un álbum cuenta contra el **tope diario de descargas desde
   búsqueda** pista a pista, como si fueran descargas sueltas?
3. ¿Desaparece la página de artista del catálogo y toda página de artista es la de
   YouTube Music con una sección «En tu servidor»?
4. Artistas sin canal conocido: ¿(a) página del catálogo como reserva, (b) buscar el
   canal al abrir, o (c) no pulsable?
5. Seguir artistas (D-193): ¿pasa a seguir siempre por identidad de YouTube Music?
6. Idioma de la descripción: ¿idioma de la app con reserva en inglés, o siempre el
   de la región del servidor?

---

## Fuentes

### Pregunta 1
- [OF] Spotify — Listen offline: https://support.spotify.com/us/article/listen-offline/
- [OF] YouTube Music — Download music & podcasts to listen offline: https://support.google.com/youtubemusic/answer/6313535?hl=en&co=GENIE.Platform%3DAndroid
- [FS] Spotify Community — contador de descarga congelado: https://community.spotify.com/t5/Android/Download-progress-indicator-is-not-updating/m-p/5224458
- [FS] Spotify Community — Download counter is frozen: https://community.spotify.com/t5/iOS-iPhone-iPad/Download-counter-is-frozen/m-p/5610888/highlight/true
- [FS] Android Central — Play y Shuffle separados (2023): https://androidcentral.com/apps-software/spotify-bringing-separate-play-and-shuffle-buttons
- [FS] Spotify Community — Albums & Playlists have both Play & Shuffle: https://community.spotify.com/t5/Implemented-Ideas/Albums-amp-Playlists-Have-BOTH-Play-amp-Shuffle-buttons-at-the/idi-p/5300744/page/6
- [FS] Spotify Community — pista que falta en un álbum: https://community.spotify.com/t5/Content-Questions/Track-missing-from-an-album/m-p/3861802/highlight/true
- [FS] Spotify Community — mostrar canciones no disponibles: https://community.spotify.com/t5/Desktop-Windows/How-can-I-display-songs-that-are-not-available/m-p/5206318
- [FS] Android Police — biblioteca de YouTube Music (2020): https://www.androidpolice.com/2020/04/03/youtube-music-rolling-out-improved-more-logical-library/

### Pregunta 2
- [OF] Spotify — Local files: https://support.spotify.com/us/article/local-files/
- [FS] Spotify Community — Local Files: Artist not clickable: https://community.spotify.com/t5/Desktop-Windows/Local-Files-Artist-not-clickable/m-p/4575238/highlight/true
- [FS] Spotify Community — Spotify local files not linked: https://community.spotify.com/t5/Desktop-Windows/Spotify-local-files-not-linked/m-p/4532483/highlight/true
- [FS] 9to5Google — «From your library» en la página de artista (2022): https://9to5google.com/2022/03/01/youtube-music-from-your-library/
- [OF] Apple — guía de Apple TV, artistas de la biblioteca: https://support.apple.com/en-az/guide/tv/atvb9ed3ea39/tvos
- [FS] Apple Community — artista de la biblioteca y catálogo: https://discussions.apple.com/thread/256053163
- [FS] Apple Community — «Go to Artist» con ficheros locales: https://discussions.apple.com/thread/255389209

### Pregunta 3
- [OF] Spotify for Artists — Adding a bio: https://support.spotify.com/us/artists/article/adding-a-bio-to-your-spotify-artist-profile/
- [FS] Hypebot — páginas About de Spotify (2015): https://www.hypebot.com/spotify-adds-artist-about-pages-with-bios-stats-more
- [FS] Foro (bio en varios idiomas, no verificado): https://www.jeffbullas.com/thread/what-is-the-best-way-to-manage-my-artist-bio-in-multiple-languages-on-spotify
- [OF librería] ytmusicapi — get_artist: https://ytmusicapi.readthedocs.io/en/stable/reference/browsing.html
- [OF] Apple Music for Artists — perfil: https://artists.apple.com/support/3391-artist-content-profile
