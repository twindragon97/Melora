# ADR-0032 — Modelo de datos de la importación de Spotify (M20)

- Estado: **Aceptada**, 2026-10-29 (D-284: el owner aprueba la especificación de M20; la enmienda a ADR-0023 §2 la acepta el orquestador).
- Alcance: **sólo la arquitectura de datos**. Contrato HTTP, textos, algoritmo de lectura, progreso y pruebas van
  a la especificación de M20 (encargo aparte).
- Fuentes: D-30, D-31, D-32, D-33, D-40, D-53, D-57, D-206, D-280..D-283 en `docs/discovery/open-questions.md`;
  `docs/discovery/m20-spotify-import-inventory.md` §3-§4; `docs/research/spotify-import-2026-10.md` §6 (sonda).
- Migración que implica: **0042** (la última es 0041; 0033-0041 son inmutables y no se tocan).
- **Enmienda una ADR aceptada:** ADR-0023 §2 (ver §2 de esta).

## Contexto

El inventario (§3.2) deja cuatro huecos de servidor, todos «missing backend contract»:

1. `playlist` no tiene columnas de origen (`0024_playlist.py:40-64`), y D-31/D-283.2/.3 piden conservarlo y
   mostrar «Imported from Spotify» con enlace; D-282.3 pide detectar «ya la importaste».
2. `playlist_item.track_id` es `NOT NULL` (`0024:79-84`), pero D-281.4 exige **todas** las posiciones en el orden
   de Spotify, con las no resueltas como filas «Needs your pick» / «Not found» que no se reproducen.
3. Los expedientes de *matching* de importación nacen sin `track_id` y «no se pueden elegir» (`0014`), y la
   elección de M12 asume una pista que ya existe. Además, todos los estados de `match_resolution`
   (`0011_matching.py:67-76`) son **resultados**: no hay estado legal para un expediente que aún no se ha
   resuelto.
4. No hay sitio para el trabajo de importación (estado, progreso, resumen de D-30, segundo plano de D-281.5), y
   `bulk_download_item` exige `track_id` o `external_video_id` (`0032_bulk_download.py:166-169`), que una fila de
   Spotify sin resolver no tiene.

Datos medidos que condicionan el diseño (sonda §6): `pathfinder` da `revisionId` de la playlist y, por pista,
`uri`, `artists`, `albumOfTrack` y `trackDuration`; el token anónimo trae `accessTokenExpirationTimestampMs`;
el embed corta en 100 filas.

## Decisión

### 1. Origen de la playlist: columnas en `playlist`

Se añaden a `playlist`, todas anulables y con un CHECK «todas o ninguna» (salvo `origin_revision`, que puede
faltar por D-53):

| Columna | Contenido |
|---|---|
| `origin_provider` | `'spotify'` (tupla literal `_PLAYLIST_ORIGIN_PROVIDERS`, para la prueba de arquitectura) |
| `origin_external_id` | id base62 de la playlist (22 caracteres, CHECK por regex). **No** la URL pegada |
| `origin_revision` | `revisionId` de `pathfinder` en el momento de la lectura; base del futuro «volver a sincronizar» |
| `imported_at` | instante en que se creó la copia |

- **La URL no se guarda**: el enlace de «Imported from Spotify» se deriva (`https://open.spotify.com/playlist/<id>`).
  Así no se persisten `?si=` ni `intl-xx/`, que son parámetros de rastreo/locale del usuario, y hay una sola forma
  canónica.
- **«Ya la importaste» (D-282.3)** = existe alguna playlist **del mismo usuario**, no borrada, con el mismo
  `(origin_provider, origin_external_id)`. Índice parcial **no único** `(user_id, origin_provider,
  origin_external_id) WHERE deleted_at IS NULL AND origin_provider IS NOT NULL`. No único a propósito: D-282.3
  permite «importarla otra vez como copia aparte», así que dos copias vivas son un estado válido. La consulta
  nunca mira playlists de otros usuarios (D-24, D-34).
- Nunca se persiste el token anónimo ni nada de la sesión de Spotify: vive en memoria del proceso que lee y se
  descarta al terminar la lectura (D-281.1, sonda §6.3).

### 2. Filas no resueltas: `playlist_item.track_id` anulable + `resolution_id`

Cambios en `playlist_item`:

- `track_id` pasa a **anulable** (sigue `ON DELETE RESTRICT`).
- Columna nueva `resolution_id` → `match_resolution.id`, anulable, **`ON DELETE RESTRICT`**.
- CHECK `track_id IS NOT NULL OR resolution_id IS NOT NULL`: una fila nunca está vacía.

Semántica:

- **Toda fila importada lleva `resolution_id`**, resuelta o no; las añadidas a mano siguen sin él. El expediente
  ya guarda lo que la fila necesita para pintarse y para un futuro *resync*: `target_title`, `target_artists`,
  `target_album`, `target_duration_s` y `source_reference = 'spotify:track:<id>'` (`0011_matching.py:105-112`).
  No se duplica en una instantánea JSONB.
- **Estado nuevo `queued` en `match_resolution`**: el expediente creado con la fila, antes de que el resolvedor lo
  procese. 0042 redefine **entera** la tupla literal `_STATES` (la prueba de arquitectura toma la definición más
  reciente) y `matching/models.py` añade el valor. Es la única forma de que §4.3 cree todas las filas en una
  transacción sin violar el CHECK de arriba.
- El estado visible sale de `match_resolution.state` y `track_id`: con pista ⇒ fila normal; sin pista y
  `queued`/`transient_failure` ⇒ pendiente; `needs_choice` ⇒ «Needs your pick»;
  `no_candidates`/`insufficient_metadata`/`dismissed` ⇒ «Not found» (mapeo exacto, en la spec).
- **Reutilizar lo ya resuelto (D-31, «comprobar la pool global»).** Si para el mismo `source_reference` ya existe
  un expediente resuelto (`track_id IS NOT NULL`, de cualquier usuario), la fila se crea **apuntando a ese
  expediente** y con su `track_id` copiado: ni expediente nuevo ni búsqueda en YouTube Music. Un mapeo resuelto es
  evidencia del catálogo compartido (D-33: la pool es global), y la fila nunca expone de quién vino. 0042 añade
  el índice `ix_match_resolution_source_reference (source_reference) WHERE track_id IS NOT NULL`.
- **Los expedientes abiertos son privados.** Un expediente sin pista referenciado por una fila de playlist debe
  tener `requested_by_user_id` = dueño de la playlist (regla del servicio; la spec decide si además se comprueba en
  base): la pregunta es del usuario y una fila nunca depende de la pregunta de otro.
- **Resolver después = `UPDATE playlist_item SET track_id = …` en el sitio**: no cambia `id`, `position` ni
  `added_at`. Por eso el orden de Spotify se conserva sin regla de mezcla.
- **Enmienda de ADR-0023 §2:** rellenar `track_id` de una fila que tenía `resolution_id` **no sube
  `playlist.revision`**. `revision` protege lo que el usuario edita (nombre, descripción, orden, pertenencia);
  rellenar una casilla ya existente se parece a la disponibilidad por usuario que ADR-0023 §2 ya deja fuera del
  `ETag`. Si subiera, una importación de miles de filas resolviéndose en segundo plano haría fallar con 409 cada
  `move`/`PATCH` del usuario. Quitar o mover una fila no resuelta es una mutación normal y sí la sube.
- `MAX_ITEMS_PER_PLAYLIST` (10 000) cuenta también las no resueltas, coherente con D-283.1.
- M28 (mosaicos) y cualquier otra lectura de portada/reproducción **sólo cuentan filas con `track_id`**.

**Por qué `RESTRICT` en `resolution_id`:** hoy no existe purga de `match_resolution` (comprobado: ningún
`DELETE FROM match_resolution` en `src`), y `0014` ya fija que el expediente es evidencia que no se borra en
silencio. Si M24a o una retención futura quisiera purgar, el `RESTRICT` la hará fallar y obligará a decidir qué
pasa con la fila, que es lo correcto.

### 3. «Needs your pick» para pistas sin `track_id`

Se amplía M11/M12 en cuatro puntos, sin URL nueva para elegir (la elección ya va por
`/api/v1/resolutions/{id}/choice`, `routes/matching.py:318`):

1. **Elegir sin pista previa.** Si el expediente tiene `track_id IS NULL`, la elección materializa la pista desde
   el `video_id` del candidato elegido por el camino existente (`catalog/search_result_materialization.py`, que
   ya parte de un `video_id`), escribe `match_resolution.track_id` y `track_recording`, y en la **misma
   transacción** rellena `track_id` de todas las `playlist_item` con ese `resolution_id`. La identidad sale del
   candidato de YouTube Music, nunca de los nombres de Spotify (D-206: no se crea artista por nombre solo).
   Lo mismo hace la resolución automática de confianza alta (D-33).
2. **Descarga de lo resuelto tarde.** Si el trabajo de importación tiene `download_requested` y su lote
   (`bulk_id`) sigue `active`, la misma transacción inserta el `bulk_download_item` de la pista recién resuelta;
   si el lote ya terminó, se pide la descarga individual de siempre. Sin esto, todo lo elegido en «Needs your
   pick» quedaría fuera del lote, que se creó cuando esas filas no tenían identidad.
3. **Un expediente abierto por pista de Spotify y usuario.** El índice de `0014` excluye a propósito
   `track_id IS NULL`; se añade el análogo: único parcial `(requested_by_user_id, source_reference) WHERE
   track_id IS NULL AND state IN ('queued', 'needs_choice', 'transient_failure')`. Cubre los estados abiertos, no
   sólo `needs_choice`: si no, dos importaciones de la misma canción abrirían dos expedientes mientras el primero
   sigue en cola. Si la canción está dos veces en una playlist (D-175) o en dos importaciones, todas las filas
   apuntan al mismo expediente y se resuelven juntas.
4. **Listado.** La lista de «Needs your pick» del usuario incluye los expedientes de importación pendientes
   (hoy cuelga de `/tracks/{track_id}/resolution`). El mismo mecanismo sirve al enlace de canción con varias
   candidatas (D-282.2): no se inventa otro.

El tope diario de materialización (`search_result_materialization.py:4`) aplica también aquí; la spec decide cómo
se refleja en una importación grande (precedente: `deferred_reason = 'daily_cap'` de los lotes).

### 4. El trabajo de importación: tabla propia `playlist_import`

**No** se reutiliza `bulk_download_request`: el trabajo existe aunque se desmarque «Descargar» (D-31) y aunque el
usuario no tenga `downloads.request` (D-282.4), y antes de resolver no hay ni `track_id` ni `external_video_id`.

`playlist_import` (privada del usuario):

- `user_id` → `app_user` `ON DELETE CASCADE`.
- `origin_provider`, `origin_external_id` (como en §1).
- `state` en tupla literal `_PLAYLIST_IMPORT_STATES` (propuesta: `reading`, `resolving`, `finished`, `failed`);
  `failure_class` acotada (proveedor caído, no encontrada/privada, lectura incompleta, límite de tasa…; la lista
  exacta en la spec).
- `playlist_id` → `playlist` `ON DELETE SET NULL` (nula mientras se lee).
- `download_requested` (la casilla de D-31) y `bulk_id` → `bulk_download_request` `ON DELETE SET NULL`.
- `source_total`, `skipped_local`, `skipped_episode`: lo único del resumen que **no** son filas (D-283.6).
- `created_at`, `finished_at`.

Las seis cifras de D-30 **se derivan** al leer (filas + estado de sus expedientes + ítems del lote), no se
guardan contadores que puedan desincronizarse.

**Secuencia decidida:**

1. Vista previa: lectura de cabecera y primera página; sin persistir nada.
2. Al confirmar: fila `playlist_import` en `reading`. Lectura **completa** en memoria; si falla o queda
   incompleta ⇒ `failed`, sin playlist (D-283.5, D-40: nunca una playlist a medias que parezca entera).
3. Lectura completa ⇒ **una transacción**: `playlist` con origen y **todas** las filas, cada una apuntando a un
   expediente ya resuelto reutilizado (§2) o a uno nuevo `request_kind = 'import'` en `queued`;
   `state = resolving`. Desde aquí la playlist existe y se puede abrir con filas pendientes; pasar a segundo plano
   (D-281.5) no requiere nada más.
4. La resolución rellena filas en el sitio (§2). El estado vive en base, no en memoria: si el proceso se reinicia
   en `resolving`, se reanuda desde los expedientes `queued`; si se reinicia en `reading`, el trabajo pasa a
   `failed` («prueba otra vez»).
5. Si `download_requested`, se crea `bulk_download_request(source_kind = 'playlist_import', source_ref =
   <playlist_import.id>)` con las filas resueltas que falten — valor que `0032` ya admite — y el resto del
   recorrido (cupo D-57, «en espera» D-283.1, tiempo real M19) es el de M14 sin cambios; lo resuelto después
   entra por §3.2. `source_ref` es el id del **trabajo** y no el de la playlist: dos copias de la misma
   importación tienen lotes distintos, y un «Download all» posterior sobre la página usa
   `source_kind = 'playlist'`, así que no chocan bajo el único de D-217.

### 5. Álbum y canción: sin esquema nuevo

- **Álbum (D-282.1):** se busca en YouTube Music y se guarda por el camino de D-257 (`ytm:MPREb_…`, página única
  de ADR-0031). No crea `playlist_import` ni origen.
- **Canción (D-282.2):** se busca y se abre; si hay varias candidatas, «Needs your pick» por §3.4. No descarga.

## Alternativas descartadas

- **Origen en tabla aparte 1:1 (`playlist_origin`).** Deja `playlist` más limpia, pero toda lectura que pinte la
  marca «Imported from Spotify» pagaría un *join* para cuatro columnas que sólo tiene una playlist. Se
  reconsidera si aparecen varios orígenes por playlist (no hay requisito).
- **Índice único de origen por usuario.** Contradice D-282.3 b (copia aparte).
- **Tabla de «ítem pendiente» separada de `playlist_item`.** El orden es un entero denso con `UNIQUE
  (playlist_id, position)` diferido (`0024:89-95`); repartir posiciones entre dos tablas obliga a inventar una
  regla de mezcla y a mantenerla en cada `move`, y resolver una fila sería mover datos entre tablas.
- **Pista de catálogo sin audio creada desde los metadatos de Spotify.** Contamina el catálogo compartido con
  identidades no verificadas, crearía artistas por nombre (contra D-206) y expone a todos lo que un usuario
  importó; D-33 prefiere preguntar antes que meter algo dudoso en la pool global.
- **`display_snapshot` JSONB en `playlist_item` en vez de expediente `queued` (precedente `0032`).** Evitaría el
  estado nuevo, pero duplica `target_*` del expediente y dejaría dos fuentes de verdad para lo que pinta una
  fila; sólo compensaría si los expedientes se purgaran, y no se purgan (§2).
- **Expediente nuevo por usuario aunque la pista ya esté resuelta.** Una búsqueda en YouTube Music por usuario y
  pista, contra D-31 («reutilizar las que ya existen») y contra el tope diario.
- **Reutilizar `bulk_download_request` como trabajo de importación.** Ver §4.
- **Persistir el *payload* leído para reanudar `reading`.** Habría que guardar metadatos de terceros y, con el
  token caducando, la reanudación no ahorraría la relectura; fallar y repetir es más simple y es lo que pide
  D-283.5.

## Consecuencias

- **Migración 0042** (una pieza): columnas de origen e índice en `playlist`; `playlist_item.track_id` anulable,
  `resolution_id` y su CHECK; en `match_resolution`, estado `queued` (tupla `_STATES` completa como literal),
  índice único parcial de expedientes abiertos sin pista e índice por `source_reference`; tabla `playlist_import`
  con permisos de `melora_app` como `0032`.
- **`playlist_import` referencia `app_user`**: entra en el `TRUNCATE` de
  `MeloraServer/tests/integration/test_owner_bootstrap.py` (que falla a propósito si falta) y en
  `USER_SCOPED_TABLES` de `MeloraServer/src/melora/data/user_scoped_tables.py` (lo comprueba
  `test_user_scoped_tables_registry.py`). Las tuplas nuevas van como literales con nombre para
  `tests/architecture`. La pieza ejecuta la batería de integración **completa**.
- **`track_id` anulable toca a todos los lectores de `playlist_item`** (`library/playlist_store.py`,
  `routes/playlists.py`, `media/artwork_refs.py`, `media/artwork_janitor.py`, `library/like_store.py`,
  `interfaces/http/listen_visibility.py`, `catalog/demo_seed.py`): cada uno debe filtrar `track_id IS NOT NULL`
  (mosaico, reproducción, lotes) o hacer `LEFT JOIN` (listado). Un `JOIN` interno olvidado **ocultaría** filas en
  silencio; la spec lista el tratamiento por fichero y las pruebas lo cubren.
- **El estado `queued` es nuevo para todo consumidor de `match_resolution`** (resolvedor, rutas de M12, vistas de
  administración): la spec comprueba que ninguno lo trate como resultado.
- **Discriminadores del cliente:** las filas sin pista son una forma nueva en la respuesta de playlist. El cliente
  instalado elige el tipo por presencia de clave (lección «aditivo no basta»), así que la spec debe comprobar el
  parser antes de decidir el orden de entrega `api`+`worker`/cliente.
- La resolución en segundo plano no sube `playlist.revision` (enmienda a ADR-0023 §2); los clientes se enteran
  por recarga o por el canal de tiempo real.
- `match_resolution` queda referenciada por filas de playlist con `RESTRICT`: cualquier purga futura (M24a,
  retención) tendrá que decidir antes qué hace con esas filas.
- Privacidad: origen, filas, expedientes abiertos y trabajo son del usuario y caen con él (los expedientes, por
  `SET NULL` del solicitante, como hoy); el catálogo sólo recibe pistas materializadas desde YouTube Music. Nada de
  lo importado es visible para otro usuario; sólo se comparte el mapeo resuelto Spotify → pista, sin solicitante.
- Downtify (GPL-3.0) sigue siendo sólo referencia de comportamiento (D-01).

## Queda para la especificación

- Contrato HTTP: vista previa, creación, consulta del trabajo, lista de «Needs your pick» ampliada, forma de una
  fila sin pista y del origen en la respuesta de playlist.
- Mapeo exacto `match_resolution.state` → etiqueta de fila, y qué hace «descartar» una elección en una fila.
- Tratamiento de `NULL` por fichero lector; regla de reproducción (saltar filas sin pista en cola y encadenado).
- Proceso que ejecuta lectura y resolución (dónde corre el drenaje) y su reanudación; ritmo frente al tope diario.
- Manejo de la caducidad del token durante la lectura; detección de locales y episodios (sonda §6.5, sin medir).
- Recorte de nombre > 100 y descripción > 300 (D-283 P11), aviso de mixes personalizados (D-281.3).
- Lista final de `_PLAYLIST_IMPORT_STATES` y de `failure_class`.
- Retención de `playlist_import` terminados (D-58 fija 30 días para la atribución de descargas; aquí no hay aún
  equivalente).
