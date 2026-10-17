# M10 — Hallazgos del owner en la prueba v2 (2026-10-18)

Recogidos al final del día para seguir mañana. **Nada de esto está empezado.**
El flujo es el de siempre: investigar (Spotify primero), preguntar lo que sea de
producto, implementar por piezas, revisar y auditar el diff nuevo antes del
APROBADO.

## 1. Álbum de YouTube Music guardado: faltan los controles de lista

En la página de un álbum de YouTube Music guardado faltan **Play**, **Download
all** y **Shuffle**: los mismos controles que cualquier playlist, más los propios
de un álbum guardado (Save/Saved).

**Aclaración del owner (2026-10-18), el modelo mental a respetar:** un álbum de
YouTube Music guardado es **como una playlist a la que le has añadido canciones
que aún no están descargadas** — un «hijo» de la playlist. En base es lo mismo:
tiene **todo el comportamiento de una playlist** (Play, Shuffle, Download all,
cómo se comporta con canciones sin audio, etc.), y **además** sus
comportamientos propios por ser un álbum (Save/Saved, orden fijo de pistas, no
se editan sus canciones, artista y año…). Se parece pero no es lo mismo: lo
común se hereda de la playlist, lo de álbum se añade encima.

**Lo heredado incluye el recuadro de estado** (aclaración del owner, mismo día):
el recuadro informativo de la cabecera que dice cuántas canciones están **sin
descargar**, cuántas **descargándose** (y en cola) y cuántas **en el servidor**, y
que **desaparece** cuando todas están descargadas. En el código es `_StatusCard`
(`MeloraClient/lib/features/detail/detail_scaffold.dart` ~577 en móvil y
`detail_desktop.dart` ~487 en escritorio), que se pinta sólo si
`list.summary.available < list.summary.total` (D-82 §5: la cabecera enseña el
resumen agregado y cada fila su propio estado). El álbum externo guardado tiene
que mostrarlo igual, con el mismo resumen.

Consecuencia para el diseño: reutilizar lo que ya hacen las playlists con
canciones externas (M9: filas sin audio, Download por fila, reproducción) en vez
de inventar un comportamiento nuevo para el álbum, y listar explícitamente qué
cosas de playlist **no** aplican a un álbum (renombrar, añadir/quitar, reordenar).

Notas para empezar:
- Página: `MeloraClient/lib/features/search/external_album_screen.dart` (C20 sólo
  añadió Save en la cabecera).
- Reproducir canciones que aún no están en el servidor plantea cómo se comporta
  Play con pistas sin audio (¿descargar y encolar?, ¿saltar las que no hay?).
  Mirar cómo lo resuelve el resto de la app (Liked, playlists con externas) y
  Spotify/YouTube Music antes de decidir.
- «Download all» sobre un álbum externo materializa cada pista (tope diario de
  descargas desde búsqueda, cuota del proveedor).

## 2. Artistas: siempre la página de YouTube Music, sin duplicados en Search

Captura del owner: buscar «avantasia» muestra **dos** Avantasia, uno en «On your
server» y otro en «Not on your server yet», y siguió al de YouTube Music. Su
regla: **un artista no «está» en el servidor; eso es para las canciones. Los
artistas siempre cargan la página de la fuente principal (YouTube Music).**

Hechos medidos que hay que contarle mañana:
- El Avantasia «del servidor» **no** es el de la demo borrada (D-202 retiró
  `m6-demo-catalog-v1`): es del lote de **pistas reales** `m12-real-tracks`
  (Avantasia, AC/DC, Led Zeppelin, Queen, «Artista Que No Existe»), que se
  conservó a propósito porque lleva sus likes, escuchas, playlists y audios.
- Ese Avantasia del catálogo tiene la referencia `youtube_music`
  `UCoo3R3_6QAn0cXTkgaM-QKQ` (relleno de hoy), que es el mismo canal que se
  sigue desde YouTube Music: por identidad (D-205) ya son el mismo artista, y en
  Library → Artists debería salir **una** tarjeta. Lo que no se unifica es
  **Search**, que lista el del catálogo y el externo por separado.

Implica un cambio de modelo que es decisión de producto:
- Search de artistas: un solo resultado por identidad, que abre la página viva.
- ¿La página de artista del catálogo desaparece y toda página de artista es la de
  YouTube Music (marcando lo que ya está en el servidor)? Eso toca D-193
  (seguir artistas del catálogo), la ruta de artista del catálogo, Library →
  Artists y la identidad (ADR-0025).
- Artistas sin canal conocido (Queen hoy, artistas de importaciones de Spotify):
  qué página abren.

## 3. Página de artista: falta la descripción

La página de YouTube Music muestra la **descripción** del artista (en Avantasia:
«superbanda de power metal… formada en Fulda en 1999…») con un botón **«Más»**
para desplegar el resto, porque puede ser muy larga. Falta en la página de
artista de Melora.

Notas para empezar:
- Ver si `ytmusicapi.get_artist` la trae (`description`) y añadirla al contrato
  de `GET /api/v1/external/artists/{browse_id}` (adaptador → puerto → ruta).
- Cliente: texto recortado a unas líneas con «More»/«Less», en las dos shells;
  cuidado con textos larguísimos y con el idioma (YouTube Music la da según la
  región/idioma de la petición).
- Mirar cómo lo hace Spotify («About» del artista) antes de fijar el diseño.

## Estado al cerrar el día

- Servidor y apps desplegados con todo lo de la v2 (último commit de código del
  servidor `858a936`, cliente `44b0aa4`); Windows y Android recompilados y
  abiertos.
- MusicBrainz: el owner iba a poner `MELORA_MUSICBRAINZ_CONTACT` en su `.env` y
  reiniciar el worker; no comprobado.
- M10 **sin APROBADO**: estos tres hallazgos se arreglan dentro de M10.
