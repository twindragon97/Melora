# Carátulas: inventario de tamaños y propuesta de escalera (D-78)

Fecha: 2026-10-25. Para ADR-0007 §2 (perfil de ingesta) y §4 (escalera de derivados). **Es una propuesta
para el owner, no una decisión.**

Fuentes: `Melora UI-UX Design/Melora App.dc.html` (móvil), `Melora App Desktop.dc.html` (escritorio),
`TrackRow.dc.html` y `MeloraClient/lib` (`ArtworkImage` y quien lo llama). Medido con datos del proveedor de
`artwork-thumbnail-measurement.md`.

Leyenda: **O** = observado en CSS o código · **I** = inferido (cálculo sobre un ancho de pantalla supuesto)
· **D** = desconocido.

## 1. Supuestos de pantalla

- **Móvil, 3×.** El prototipo usa 393 de marco con 9 de relleno, es decir **375 lógicos** de pantalla (O).
  Para el peor caso real se calcula también:
  - iPhone Pro Max: 430 lógicos a 3×;
  - Android QHD: 412 lógicos a 3,5×, 1440 px físicos.
- **La interfaz de móvil se elige por plataforma, no por ancho** (O `layout_resolver.dart:57`): en Android
  siempre es la de móvil. Así que **las tabletas Android también llegan a estas pantallas**.
- **Escritorio, 2×** (HiDPI). La barra lateral mide 250 y el panel derecho 312 (O). El contenido lleva un
  relleno de 30 + 30 (O).
- **Ventana de referencia:** 1440 lógicos, y 1920 como caso grande (4K al 200 %). También se calcula 4K al
  150 % (2560 lógicos a 1,5×), y el resultado no supera al de 2×.
- **Físicos = lógicos × densidad.** El móvil se calcula a 3× y el escritorio a 2×.

## 2. Inventario

| # | Pantalla · elemento | Lógicos | Físicos | Fuente | Escalón |
|---|---|---|---|---|---|
| **Móvil** |||||
| M1 | Fila de pista (TrackRow, la miniatura más repetida, D-82): Home quick picks, detalle, Downloads, búsqueda | 48 | 144 (168 a 3,5×) | O `TrackRow.dc.html:11`, `track_row.dart:168`, `downloads_screen.dart:300` | P1 |
| M2 | Miniplayer | 42 | 126 | O html:695, `mobile_shell.dart:323` | P1 |
| M3 | Filas de Library (playlists, etc.) | 48 | 144 | O html:405, `playlist_card.dart:133` | P1 |
| M4 | Filas de resultados de búsqueda (álbum, artista, playlist) | 48 | 144 | O `search_entity_rows.dart:109` | P1 |
| M5 | Hoja «añadir a playlist», elegir candidata, «From» de la cola | 44 | 132 | O html:815/835, `needs_pick_screen.dart:235`, `detail_scaffold.dart:1539` | P1 |
| M6 | Filas de ajustes y Last.fm | 36 | 108 | O html:589 | P1 |
| M7 | Cola: pista sonando y filas | 48 | 144 | O html:773, `queue_screen.dart:499` (por defecto 48) | P1 |
| M8 | Acceso rápido de Home | 56 | 168 | O `app_spacing.dart:150` | P1 |
| M9 | Vista previa de importación de Spotify | 72 | 216 | O `spotify_import_screen.dart:284` | P2 |
| M10 | Artistas similares (círculo) | 96 | 288 | O html:386 | P2 |
| M11 | Library › Artists, rejilla de 3 columnas (círculo) | ≈102 (120 en 430) | 307 (361) | I `library_index_screens.dart:529` | P2 (P3) |
| M12 | Home «Recently played», carrusel | 132 | 396 | O html:144 | P3 |
| M13 | Home «Because you…» y álbumes del artista, carrusel | 126 | 378 | O html:190/371 | P3 |
| M14 | Home «Your playlists» (**mosaico**) | 150 | 450 | O html:208 | P3 |
| M15 | Cabecera de álbum, playlist o artista (círculo si es artista: `detail.radius`) | 128 | 384 | O html:329, `detail_scaffold.dart:335` | P3 |
| M16 | Library, rejilla de 2 columnas (Recently added, Albums) | ≈161 (189 en 430) | 485 (567) | I html:416-419, `library_index_screens.dart:424` | P4 |
| M17 | **Reproductor completo**: ancho menos 44 | 331 / 349 / 386 · 368 a 3,5× | 993 / 1047 / 1158 · 1288 | O html:724-730, `player_screen.dart:123,161` | **P5** |
| M18 | Tarjetas de mix (212 × 238) | 212 × 238 | 636 × 714 | O html:164. **D**: hoy son un degradado; si llevan mosaico (D-13), cae en P4 | (P4) |
| **Escritorio** |||||
| E1 | Playlist en la barra lateral | 30 | 60 | O html:90, `desktop_sidebar.dart:275` | P1 |
| E2 | Fila de la cola (panel) | 36 | 72 | O html:736, `desktop_queue_panel.dart:284` | P1 |
| E3 | Filas de búsqueda y lista de Home | 40 | 80 | O html:159, `search_entity_rows.dart:127` | P1 |
| E4 | Tabla de pistas, Downloads, «sonando» en la cola | 42 (40 compacta) | 84 | O html:269/302/466/705, `track_table_row.dart:202` | P1 |
| E5 | Modal | 44 | 88 | O html:815 | P1 |
| E6 | Accesos rápidos de Home | 48 | 96 | O html:125, `desktop_home_screen.dart:278` | P1 |
| E7 | **Barra de reproducción** | 52 | 104 | O html:765, `desktop_playback_bar.dart:79` | P1 |
| E8 | Artistas similares (círculo) | 108 | 216 | O html:534, `desktop_tiles.dart:44` | P2 |
| E9 | Rejilla de álbumes del artista, `minmax(160,1fr)` | 160–215 | 320–430 | I html:516, `artist_sections.dart:55` | P3 |
| E10 | Rejilla de Library, `minmax(168,1fr)`, con playlists (**mosaico**) y artistas (círculo) | 168–225 | 336–450 | I html:558, `desktop_library_screen.dart:307` | P3 |
| E11 | Cabecera de detalle | 196 | 392 | O html:427, `detail_desktop.dart:193` | P3 |
| E12 | **Panel «Now playing»** (312 − 28) | ≈284 | 568 | O html:666-677, `desktop_now_playing_panel.dart:64` | P4 |
| E13 | Home «Recently played». En Flutter: hasta 6 columnas, mínimo 120, a todo el ancho | 1440: ≈125 · 1920 sin panel: ≈257 | 250 · 513 | I `desktop_home_screen.dart:144,587` | P4 |
| E13b | El mismo, según el HTML: 2 columnas dentro de la columna 1fr | 1440: ≈161 · 1920 sin panel: ≈330 | 322 · 660 | I html:151/205-208 | P4 |
| E14 | Tarjetas de mix, `minmax(230,1fr)` × 216 | ≥230 × 216 | ≥460 × 432 | O html:139-141. **D**: hoy son un degradado | (P3/P4) |
| E15 | Mosaicos en fila (búsqueda) y rejilla de Downloads, `minTileWidth` 120 y 180 | 120+ / 180+ | 240+ / 360+ | O `desktop_search_screen.dart:200`, `desktop_downloads_screen.dart:115`. **D**: el contenido exacto | P2/P3 |

**Escritorio no tiene un reproductor grande.** No aparece en el HTML (O: no hay pantalla completa ni
«expanded»). Lo más grande del escritorio es E12 o E13b, siempre por debajo de 720 físicos.

## 3. Propuesta: escalera de 5 perfiles, por lado mayor en píxeles físicos

| Perfil | Lado | Cubre (peor caso) | Sitios |
|---|---|---|---|
| **P1** | **192** | 48 a 3,5× (168), 56 a 3× (168), 52 a 2× (104) | Todas las filas, miniplayer, barra de reproducción, barra lateral: M1–M8, E1–E7 |
| **P2** | **320** | Círculos de 96 a 3× (288) y de 108 a 2× (216); 72 a 3× (216) | M9–M11, E8 |
| **P3** | **480** | 160 lógicos a 3× (480) y 240 a 2× (480) | Carruseles y cabeceras de móvil, rejillas y cabecera de escritorio: M12–M15, E9–E11 |
| **P4** | **720** | 189 a 3× (567), 330 a 2× (660) | Rejilla de 2 columnas de móvil, panel «Now playing», Recently played de escritorio: M16, E12, E13 |
| **P5** | **1200** | Reproductor de móvil hasta 430 a 3× (1158) | M17 |

Por qué estos cortes:

- **Entre escalones hay un factor de 1,5 a 1,67.** Así, servir el escalón inmediato superior (la regla del
  §4) desperdicia como mucho unas 2,8 veces los píxeles decodificados. Pasa, por ejemplo, con un círculo de
  216 servido desde P2 (320 px); en los demás casos se queda en torno a 2 veces.
- **P1 en 192 y no en 144:** con 144 haría falta ampliar en los Android de 3,5× y en el acceso rápido de 56.
  Además, P1 es la miniatura más repetida (D-82): una fila de TrackRow a 192 px en WebP son unos pocos KB.
- **P5 en 1200 cubre** los iPhone de hasta 430 lógicos y todos los Android de 1080 px (≈966). El único
  caso que se queda corto es Android QHD, a 1288: amplía un 7 %, que no se aprecia.
- **Supuesto: el reproductor tiene un tope en tableta** (pregunta 2). Sin ese tope, P5 no tiene techo.

## 4. Propuesta: perfil de ingesta

**1280 px de lado mayor**, pedidos al proveedor como `=w1280-h1280-…` (álbumes) y `-p` (artistas),
según `artwork-thumbnail-measurement.md`.

- **Cubre P5 sin ampliar.** Deja un margen de 80 px (≈7 %), y ese margen tiene dos usos:
  - recortar un original que no sea exactamente cuadrado, o quitarle un marco, sin bajar de 1200;
  - igualar el caso QHD (1288) en menos de un 1 %.
- **Peso estimado (I):** unos 350–450 KB en JPEG. Sale de interpolar lo medido: 1000 px ≈ 266 KB y el
  tamaño nativo (1440) ≈ 410–850 KB. Es menos de lo que costaría guardar el nativo, y bastante menos que
  2000 px.
- **Si el original es más pequeño** (el proveedor devuelve el tamaño nativo y no amplía, O), **ningún
  derivado lo amplía**. Los perfiles que no alcance se sirven al tamaño del original.
  - **D:** cuántas portadas reales tienen menos de 1280. Hay que medirlo sobre las 13 pistas reales antes
    de cerrar la cifra.
- **Alternativa más barata:** P5 = 1080 con ingesta de 1152. Cubre Android de 1080 px y iPhone de hasta
  393 lógicos (1047). Se quedan cortos el iPhone Pro Max (1158, un 7 %) y Android QHD (1288, un 19 %).
  Ahorra en torno a un 20–25 % por original.

## 5. Mosaico y BlurHash

- **Mosaico (ADR-0007 §6):** se dibuja en los mismos sitios que la portada de una playlist o un mix: M3,
  M5, M14, M15, M16, E1, E10, E11, E13 y E15. Su mayor uso es **P4 (720)**.
  - Propuesta: generarlo a **720 px**. En 2×2, cada celda mide **360 px** y sale del derivado **P3 (480)**
    de cada portada, no del original.
  - En las composiciones de 2 y 3 portadas, que siguen sin diseñar (§12.4), una celda puede llegar a los
    720 de lado, por ejemplo con un corte de 360 × 720. Esa celda saldría de **P4**. La escalera no cambia.
  - El mosaico no necesita P5, porque no hay reproductor de playlist a pantalla completa.
- **BlurHash (D-245/D-246):** se decodifica a unos 32 px, de la miniatura `w32`. **No forma parte de la
  escalera** ni influye en ella.

## 6. Preguntas para el owner

1. **Bloqueante para la cifra.** ¿El escalón mayor es 1200 (con ingesta de 1280) o 1080 (con ingesta de
   1152)? Recomendación: **1200/1280**.
2. **Bloqueante.** ¿Se limita la portada del reproductor de móvil en tableta y en horizontal?
   - Hoy es `min(ancho, alto)` sin tope (`player_screen.dart:161`).
   - Las tabletas Android sí llegan a esta pantalla, porque la interfaz se elige por plataforma.
   - En una tableta en vertical pediría más de 2000 px.
   - Propuesta: un tope de unos 400 lógicos, para que P5 siga bastando.
   - **D:** qué hace Spotify; hay que mirarlo según la regla de mirar Spotify primero. → Mirado en el §7.
3. **Mosaico: ¿un solo fichero de 720 o la escalera P1–P4?** Hoy el §4 guarda un único `<mosaic_key>.webp`.
   Con un solo fichero, una fila de 48 decodifica 720 px.
   - Recomendación: P1–P4, generados de forma perezosa igual que los derivados.
4. **Artistas: ¿el mismo perfil de ingesta?** Su uso mayor es P4: E13 con un círculo y E10. Bastarían unos
   800 px, pero un único perfil es más simple (§2). Recomendación: **el mismo, 1280**.
5. **No bloqueante.** E13 se aparta del HTML: Flutter usa una fila de 6 columnas y el HTML 2 columnas en la
   columna 1fr. Las dos versiones caben en P4, así que la escalera no cambia.

## 7. Reproductor en tableta y horizontal

Investigado el 2026-10-25 para la pregunta 2, según `.claude/rules/look-at-spotify-first.md`. Sólo con
búsqueda web y lectura de texto:

- **no se ha abierto la aplicación en ninguna tableta**;
- **no se ha podido ver ninguna captura**, porque la herramienta sólo devuelve texto. Todo lo que sigue sale
  del texto de las páginas.

### Lo que dicen las fuentes

**Spotify, oficial.** El anuncio del rediseño para tabletas, del 2026-04-16
([newsroom.spotify.com](https://newsroom.spotify.com/2026-04-16/new-tablet-app-experience/)), dice tres
cosas:

- La interfaz *«reconfigures—not just resizes—as you switch between portrait and landscape»*.
- Tiene una barra lateral plegable para *«browse and discover alongside your playback, or expands for deeper
  focus»*.
- Permite *«keep music or video playing on one side of the screen»* mientras se navega por el otro.

No dice cómo es el reproductor por dentro ni **da ninguna medida de la portada** (O). La cobertura de
[9to5Mac](https://9to5mac.com/2026/04/16/spotifys-latest-update-is-a-redesign-for-ipads-with-four-features/)
tampoco da medidas.

**Spotify, terceros.**

- [BGR, 2026-04-17](https://www.bgr.com/2150589/spotify-major-revamp-tablets-what-new/), sobre el mismo
  rediseño:
  - con la navegación en paralelo, *«the player view is displayed on the right side of the screen»*;
  - la barra lateral se puede plegar para que el reproductor ocupe toda la app.
  - No habla del tamaño de la portada.
- [MacStories](https://www.macstories.net/news/spotify-brings-new-design-your-music-to-ipad-app/), sobre la
  app de iPad: *«the Now Playing screen shows a large cover art on the right, with handy controls floating
  on the left side»*. La página no trae fecha; sus enlaces apuntan al **2014-10-30**, así que es antigua.
- [Android Central](https://www.androidcentral.com/spotify-no-longer-sucks-android-tablets-and-chromebooks),
  sobre un rediseño anterior para tabletas Android:
  - según el resumen del buscador, trajo *«larger album art»*;
  - el cuerpo del artículo no se pudo leer, así que ni la fecha ni el detalle están verificados (**D**);
  - «más grande» no significa «sin tope».

**YouTube Music, terceros.** [9to5Google, 2022-02-11](https://9to5google.com/2022/02/11/youtube-music-tablet-ui/)
cuenta dos cosas:

- la tableta tenía un «Now Playing» propio **con la cola siempre a la derecha**;
- en una tableta de 11" en horizontal acabó mostrando **la interfaz de móvil con márgenes negros a los
  lados**.

En las dos variantes la portada no ocupa todo el ancho.

**Apple Music.** No sirve como prueba para la tableta:

- La [guía oficial del iPad](https://support.apple.com/en-al/guide/ipad/ipadcdc3376e/ios) sólo explica cómo
  se abre la letra en horizontal, no el tamaño de la portada.
- La letra al lado de la portada en horizontal es una novedad de iOS 27 **en el iPhone**
  ([9to5Mac](https://9to5mac.com/2026/09/18/apple-music-in-ios-27-five-new-features-iphone/)).
- En el iPad: **D**.

### Lo que se puede afirmar

- **Verificado (oficial):** en tableta, Spotify reorganiza la interfaz al girarla en vez de escalarla, y
  permite tener el reproductor en un lado mientras se navega por el otro.
- **Verificado (terceros):**
  - En el rediseño de 2026, el reproductor de Spotify ocupa el lado derecho mientras se navega (BGR).
  - En 2014, el reproductor de iPad ponía la portada a un lado y los controles al otro (MacStories).
  - YouTube Music en tableta nunca estiró la portada a todo el ancho (9to5Google).
- **No encontrado:** ninguna fuente describe una portada que crezca hasta el ancho de una tableta de 12", y
  ninguna publica un tope en lógicos (**D**).
- **Inferido:** Spotify y YouTube Music **limitan** la portada en pantallas grandes, poniéndola junto a otros
  paneles o centrando una columna estrecha. El tope exacto se desconoce.

### Recomendación (propia, no de Spotify)

**Sí al tope.** Ninguna aplicación observada deja crecer la portada sin límite, pero nadie publica la cifra,
así que la cifra es nuestra.

- **Opción simple: 400 lógicos.**
  - No toca ningún teléfono, porque el mayor de M17 es 386.
  - En una tableta típica a 2× sale de 800 px, muy por debajo de P5.
  - Inconveniente: en una tableta de 12" en vertical, la portada ocuparía sólo un tercio del ancho.
- **Opción ajustada a la densidad: `max(400, 1200 / devicePixelRatio)` lógicos.**
  - Da 600 lógicos a 2× y ≈533 a 2,25×, sin pasar de 1200 px físicos.
  - A 3× se queda en 400 (1200 px).
  - A 3,5×, la rama de 400 pide 1400 px. Es el mismo caso QHD que el §3 ya acepta ampliar desde P5 y, de
    hecho, el teléfono QHD no llega al tope: su portada es de 368.
  - Aprovecha mejor la tableta sin pedir más al servidor.
- **En horizontal**, la regla `min(ancho, alto)` ya limita la portada al alto disponible. Lo que hace Spotify,
  con el reproductor junto a otro panel, sería un cambio de diseño posterior, no una condición de la
  escalera.
