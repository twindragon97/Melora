# M10 — Hallazgos del owner en la prueba v3 (2026-10-19)

## 1. Quitar Shuffle en Liked Songs vacía la cola

Al desactivar Shuffle reproduciendo desde Liked Songs, la cola se limpia en vez
de volver al orden original. El owner sospecha que influye una canción en estado
«Queued» (sin audio); está por comprobar. **Hecho** en `1d7dbd4` y `eb0dfcf` (ver abajo).

## 2. Descargar desde Liked Songs se queda en «Queued»

Medido por el orquestador en el servidor de desarrollo: «Dying for an Angel»,
trabajo creado a las 16:34:33 UTC, primer intento fallido, el worker lo reintentó
y lo publicó a las 16:39:47 (~5 min); el servidor ya la da por disponible con
audio. **La app dejó de actualizar la fila**: el registro de acceso mostró los
sondeos cada 10 s, luego espaciados (72 s, 81 s) y parados a las 16:38:30, antes
de publicar. Causa: en escritorio el sondeo se pausaba al perder el foco la
ventana. **Hecho** en `94962f3`.

## 3. Quitar «Not on your server yet» de los artistas en Search

Con D-211 un artista no «vive» en el servidor, así que en los resultados de
artistas sobran la etiqueta «NOT ON YOUR SERVER YET» y su subtítulo («Melora found
these elsewhere…»). **Hecho** en `ee04eaf`: la lista de artistas va sin etiquetas.

## Investigación y decisión del punto 1 (2026-10-19)

Causa (agente, con pruebas): la cola no se borra; «Next up» se queda vacío porque
al quitar el aleatorio se restauraba el orden original completo y la pista actual
volvía a su posición original (a menudo de las últimas). Además, `setQueue` con
el aleatorio ya activo ignoraba la pista pulsada y empezaba por una al azar, y
activar el aleatorio dejaba la pista actual en su índice.

Cómo lo hace Spotify (foros de la comunidad de Spotify y un tercero, **no**
documentación oficial — [FS]):
- **Quitar el aleatorio** sigue con la canción que va **después** de la actual en
  el orden original; volver a la primera se reporta como fallo, así que **sin
  vuelta al principio**.
- **Activar el aleatorio** deja la canción actual sonando y **la primera**, con el
  resto barajado detrás.

Fuentes: <https://community.spotify.com/t5/Android/When-I-remove-shuffle-it-should-play-the-next-song-in-the/m-p/5899870/highlight/true>,
<https://community.spotify.com/t5/Android/Liked-Songs-Switching-from-shuffle-to-linear-playback-resets/td-p/5762752>,
<https://invent.kde.org/multimedia/elisa/-/merge_requests/379>.

Decisión: se implementa ese modelo; la propuesta inicial del agente (dar la vuelta
al principio al quitar el aleatorio) se descartó por inventada.
