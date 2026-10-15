# Cómo pintan las apps de streaming el progreso de una descarga en la fila

Investigación de producto (regla `look-at-spotify-first.md`). Verificado el
**2026-10-15** con búsqueda web; sin capturas propias ni cuentas.

Pregunta: qué muestra la **fila** de una canción mientras está en cola, mientras
se descarga, al terminar y si falla/espera, en Spotify y, en su defecto,
YouTube Music y Apple Music.

Leyenda de fuentes: **[O]** oficial del fabricante · **[F]** foro de la
comunidad (incluye moderadores) · **[T]** artículo de terceros ·
**[N]** conocimiento previo no confirmado con fuente en esta sesión
(tratar como hipótesis).

## 1. Spotify

### Lo oficial [O]
La página de soporte «Listen offline» sólo documenta dos estados: icono
**Download** (no descargado) e icono **Downloaded** («download successful»),
botón de **flecha verde** para quitar la descarga, y el contenido no descargado
**atenuado** en modo offline. **No describe estados de cola ni de progreso.**
Límites: 10 000 pistas por dispositivo, 5 dispositivos, volver online cada 30
días. Según esa página no se descarga una canción suelta: se descarga una
playlist/álbum (las canciones sueltas van vía Liked Songs/playlist).

### Lo de la comunidad [F]
Consistente entre hilos de años distintos (iOS, Android, Windows):

| estado | fila de la canción |
|---|---|
| en cola | **flecha gris** («not downloaded yet, but it is going to be downloaded») |
| descargando | **símbolo de carga / círculo girando** («wheel of progress») |
| terminada | **flecha verde** |
| fallo / atascada | no hay estado de error: la fila **se queda en gris o girando** indefinidamente |

- Un moderador explica que la UI de la pista **sólo se actualiza al empezar y
  al terminar** la descarga: el giro es **indeterminado**, sin porcentaje.
- El progreso **numérico** existe a nivel de **colección**, no de fila: hilos
  de iOS describen en la cabecera de la playlist un indicador con barra/rueda y
  un contador **«1 of 2»** canciones; en escritorio, una playlist grande queda
  «perpetually Waiting» / «awaiting download».
- El texto **«Waiting to download»** aparece en títulos de hilos (iOS y
  escritorio). La causa típica que dan los moderadores: ajuste de descargar
  sólo con Wi-Fi, app en segundo plano, poco almacenamiento.

### Hipótesis [N]
En la app móvil actual, la cabecera de la playlist muestra el botón de
descarga con un **anillo de progreso** que se rellena y un texto tipo
«Downloading… x/y» o «Waiting to download» bajo el título; al terminar, el
botón queda verde relleno. No confirmado con fuente hoy.

## 2. Otras apps

### YouTube Music
- [O] La ayuda documenta cómo descargar (menú → Download; flecha en la página
  de álbum/playlist), el ajuste **sólo Wi-Fi**, refresco diario de playlists
  descargadas en Wi-Fi y la regla de **30 días**. **No describe iconos ni
  progreso.**
- [T] Artículos de baja calidad atribuyen un estado «waiting» a red débil o al
  ajuste sólo Wi-Fi. No útil para la UI.
- [N] La fila muestra un **anillo de progreso determinado** alrededor del icono
  de descarga mientras baja y un **check/flecha rellena** al terminar; la
  pantalla Downloads lista lo pendiente. No confirmado hoy.

### Apple Music
- [O] El artículo «Add and download music» sólo dice: botón **Download** para
  álbum/playlist; para una canción, **More → Download**. **No describe
  indicador de descargado ni progreso.**
- [F] Apple Community: icono de **nube con flecha** = en biblioteca, no en el
  dispositivo; el problema recurrente es un **icono girando indefinidamente**
  sin completar.
- [T] Guías discrepan sobre el estado final (la nube desaparece / pasa a check).
- [N] Mientras baja, la fila muestra un **círculo de progreso que se rellena**
  (determinado, sin número) con opción de tocarlo para cancelar; al terminar,
  una **flecha pequeña gris** dentro de un círculo junto a la canción. No
  confirmado hoy.

## 3. Estructura consistente (vale como decisión)

1. **Tres estados visuales por fila**: pendiente / en curso / descargada,
   distinguibles por **icono y color**, no por texto en la fila.
2. **Pendiente = icono atenuado (gris)**, sin animación. La espera larga
   (sin red, Wi-Fi only, almacenamiento) **se ve igual que la cola normal**:
   ninguna fuente muestra un estado distinto en la fila.
3. **En curso = indicador circular** junto al icono. En Spotify, indeterminado.
   **Ningún servicio muestra porcentaje numérico en la fila.**
4. **Terminada = icono de acento** (verde en Spotify). Es el único estado que
   documenta oficialmente Spotify.
5. **El progreso numérico, cuando existe, es de colección** («x de y
   canciones»), en la cabecera, no en la fila.
6. **No hay estado de error en la fila** en ninguna fuente: el fallo se ve como
   pendiente perpetuo. Esto es una carencia de la que se queja la gente, no un
   modelo a copiar.

## 4. Textos revisables (de foro, pueden variar por versión)

- «Waiting to download» (Spotify, cabecera/estado de colección; títulos de hilos).
- «Downloading», «x of y» (Spotify iOS, cabecera).
- «awaiting download», «Waiting» (Spotify escritorio).
- Colores: gris = pendiente, verde = descargado (Spotify; el verde sí es oficial).

## 5. Aplicación a Melora (propuesta, a decidir por el owner)

Estado del servidor → fila:

| servidor | fila (propuesta) | origen |
|---|---|---|
| `queued` | icono descarga **gris**, sin animación | estructura Spotify |
| `downloading` sin bytes totales | **círculo indeterminado** | estructura Spotify |
| `downloading` con bytes totales | **anillo determinado** sin número | Apple/YT [N]; propio en el detalle |
| `available` | icono **acento** relleno | estructura Spotify |
| reintento por límite de YouTube | igual que `queued` (gris) | estructura: la espera no se distingue |
| fallo definitivo | icono de aviso + acción reintentar | **propio** (ningún servicio lo tiene) |

Sin porcentaje en la fila. Si se quiere explicar la espera («Esperando para
reintentar»), va en un texto secundario o tooltip, **dicho como solución
propia**.

## 6. Enlaces

Oficiales:
- Spotify, Listen offline: https://support.spotify.com/us/article/listen-offline/
- YouTube Music, descargas: https://support.google.com/youtubemusic/answer/6313535
- Apple, Add and download music: https://support.apple.com/en-us/HT204839

Foros (Spotify Community):
- Flechas gris/verde y símbolo de carga, UI sólo se actualiza al empezar/terminar: https://community.spotify.com/t5/Desktop-Windows/Large-playlist-perpetually-quot-Waiting-quot-for-download/m-p/1610366/highlight/true
- Green and Grey Arrows: https://community.spotify.com/t5/iOS-iPhone-iPad/Green-and-Grey-Arrows/m-p/1453692/highlight/true
- Stuck on «Waiting to download»: https://community.spotify.com/t5/iOS-iPhone-iPad/Stuck-on-quot-Waiting-to-download-quot/m-p/4789677/highlight/true
- Waiting to Download tras terminar: https://community.spotify.com/t5/iOS-iPhone-iPad/Spotify-Stuck-on-quot-Waiting-to-Download-quot-Even-After-Local/td-p/4731621
- Download progress indicator is not updating (Android): https://community.spotify.com/t5/Android/Download-progress-indicator-is-not-updating/m-p/5224458
- Contador «1 of 2» en iOS: https://community.spotify.com/t5/iOS-iPhone-iPad/Playlist-not-fully-downloaded/m-p/4912256/highlight/true
- Pending download (iOS): https://community.spotify.com/t5/iOS-iPhone-iPad/Downloaded-songs-show-pending-download-and-preventing-play-when/m-p/5574389

Foros/terceros Apple:
- Down arrow icon next to songs: https://discussions.apple.com/thread/256176553
- Songs stuck on download: https://developer.apple.com/forums/thread/6235

Terceros (antiguo, con cautela):
- Dummies, iconos de Spotify: https://www.dummies.com/article/technology/digital-audio-radio/spotify/descriptions-and-meanings-of-spotify-icons-179494/

Nota: las páginas de la comunidad de Spotify redirigen a `/forum/t5/...` y no
devolvieron el cuerpo al leerlas; lo citado procede de los extractos del
buscador.
