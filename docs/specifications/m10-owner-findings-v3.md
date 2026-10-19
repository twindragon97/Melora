# M10 — Hallazgos del owner en la prueba v3 (2026-10-19)

## 1. Quitar Shuffle en Liked Songs vacía la cola

Al desactivar Shuffle reproduciendo desde Liked Songs, la cola se limpia en vez
de volver al orden original. El owner sospecha que influye una canción en estado
«Queued» (sin audio); está por comprobar. **Pendiente** (pieza de cliente después
de la 2).

## 2. Descargar desde Liked Songs se queda en «Queued»

Medido por el orquestador en el servidor de desarrollo: «Dying for an Angel»,
trabajo creado a las 16:34:33 UTC, primer intento fallido, el worker lo reintentó
y lo publicó a las 16:39:47 (~5 min); el servidor ya la da por disponible con
audio. **La app dejó de actualizar la fila**: el fallo está en el cliente (sondeo
de Liked Songs). **En curso.**

## 3. Quitar «Not on your server yet» de los artistas en Search

Con D-211 un artista no «vive» en el servidor, así que en los resultados de
artistas sobran la etiqueta «NOT ON YOUR SERVER YET» y su subtítulo («Melora found
these elsewhere…»). **Pendiente** (pieza de cliente).
