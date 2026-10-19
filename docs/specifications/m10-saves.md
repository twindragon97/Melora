# M10 — Likes, álbumes guardados y follows

> **Cambios de M10 v2 (álbum externo como playlist, contexto `external_album`): `docs/specifications/m10-v2-as-built.md` §5-§6.**

> Estado: **plan escrito para revisión del orquestador**, 2026-10-17. Sin código.
> Actualizado con las respuestas del owner **D-196**, **D-197** y **D-198**
> (§6.1) y con la conclusión de Q4 (§2.2.3).
> Lo que **no** se comprobó al escribirlo (se dice donde se usa): T1 sigue
> **inferido** (discovery §3.2; lo confirma la prueba roja de C3); no se leyeron
> los menús `⋯` del prototipo (C22 del discovery); no se midió qué responde hoy
> `parse_context` a un `kind` desconocido (lo mide S12).
>
> Decisiones que lo fijan: **D-185** (corazón; «Add to playlist» aparte),
> **D-186** (like sin audio), **D-187** (Liked: lo último arriba, vistas locales,
> Play y Shuffle), **D-188** (sin like en externos), **D-189** (Catalogue fuera),
> **D-190** (Home de escritorio), **D-191** («Recently added» del hub),
> **D-192** (like en móvil: reproductor, mini, `⋯`), **D-193** (seguir artistas
> del catálogo), **D-194** (seguir/guardar no hace nada más), **D-195**
> (optimista con vuelta atrás; relectura al abrir), **D-196** (Liked Songs en
> «Recently played»), **D-197** (cifra del perfil = likes reales), **D-198**
> (vacío del móvil también en escritorio); y las anteriores que cita
> `docs/discovery/m10-saves-discovery.md` §1 y §3.4 (D-03, D-12, D-18, D-38,
> D-99, D-165, D-166, ADR-0001 §9, ADR-0003 L73/L88, ADR-0004 L67, ADR-0011 §8,
> §10.4, §10.6).
> ADR: **ADR-0024** (`docs/decisions/0024-saves-likes-follows.md`, propuesto),
> que enmienda ADR-0011 §10.6 (`like` en todos los estados), ADR-0011 §8
> (significado de `user_state`) y ADR-0001 §9 (merge con likes únicos).
> Depende de: M6 (catálogo y fila común), M8 (historial, cursor y «Recently
> played»), M9 (playlists, `is_track_addable_by_user`, sondeo,
> `PlaylistViewSortStore`, contexto `playlist`), M17/M18 (reproducción).
> Fuentes que **no se redescubren**: el discovery de M10,
> `docs/discovery/library-saves-research.md` y D-185 a D-198.

## 1. Lo que se midió al escribir el plan

Hechos con cita, para que los encargos no los re-deriven.

### 1.1 Servidor

- **Última migración: `0026_playlist_idx_and_checks`**
  (`src/melora/migrations/versions/`). Las de M10 son **`0027_library_saves`**
  y **`0028_listen_liked_songs_context`**.
- `interfaces/http/track_row.py`:
  - `SERVED_ACTIONS = {download, cancel_own_request, play, add_to_playlist}`
    (L170-172), **sin `like`**. Regla del comentario L149-153: no se anuncia
    una acción sin endpoint.
  - `_ACTIONS_BY_AVAILABILITY` (L183-191): `like` **sólo** en `AVAILABLE`
    (L190); `add_to_playlist` ya en los siete estados (M9 S6).
  - `_ACTION_REQUIRED_PERMISSION["like"] = LIBRARY_MANAGE_OWN` (L227).
  - `track_list_item_body` (L359-384) emite `user_state` **literal**
    `{"is_liked": False, "in_library": False, "added_at": None}` (L377).
- **Quién construye filas de pista** (`grep track_list_item_body(` y
  `local_track_row(`): `routes/catalog.py` `_track_list_item_body` (L238, L265;
  página de álbum, L296), `routes/search.py` `local_track_row` (L140-173),
  que usan `routes/history.py` (L151), `routes/playlists.py` (L326) y
  `routes/external_pages.py` (L153). **`GET /me/recently-played` no emite
  filas de pista** (no llama a ninguna de las dos). La cola es del cliente.
- `routes/search.py` `_local_track_rows` (L176-197) **descarta en silencio**
  una pista sin `LocalTrackMetadata` (`if track is None: continue`). Si el
  cargador de metadatos que use Liked aplica el filtro D-150, una pista likeada
  que dejó de ser visible desaparecería de Liked sin error. La playlist de M9
  (`routes/playlists.py` L326) ya muestra filas sin mirar la visibilidad actual:
  Liked usa **ese** cargador (pieza S6).
- `interfaces/http/listen_visibility.py`: `TRACK_ADDABLE_TO_PLAYLIST_SQL`
  (L40-51) = no fusionada y (en tu servidor, D-150 **o** con `album_track`
  **o** en una playlist tuya **o** en una escucha tuya);
  `is_track_addable_by_user` (L63-69). Invariante escrito en L36-39: «se puede
  añadir exactamente lo que puede salir como fila de catálogo para el
  usuario». La ingesta de `listen` **no** lo usa (H1 de M8).
- **Visibilidad de las páginas de catálogo** (`catalog/queries.py`):
  - artista: `_SELECT_ARTIST_SQL` (L233-235) filtra con `artist_visible_sql`
    (`catalog/artist_visibility.py` L49-67, «único sitio de la regla»); oculto
    ⇒ 404 igual que inexistente.
  - álbum: `_SELECT_ALBUM_SQL` (L248-253) **sólo comprueba existencia** (sin
    filtro de visibilidad); inexistente ⇒ `UnknownAlbumError` ⇒ 404
    (`routes/catalog.py` L402-406).
  - álbumes de un artista: `_SELECT_ALBUMS_BY_ARTIST_SQL` (L237-241), por
    `primary_artist_id`. Es lo que pinta la página del artista, así que «N
    albums» de la tarjeta (D-193) se cuenta igual.
- **Quién crea álbumes (Q4):** `melora_app` sólo tiene `SELECT` sobre `album`
  (`0006_catalog.py` `_APP_READABLE_TABLES`, L137-138); `0022` concede `INSERT`
  sólo sobre `artist, track, track_artist` (`0022_catalog_materialization_insert.py`
  L25). El único `INSERT INTO album` de `src/` es `catalog/demo_seed.py` L508.
  O sea: **ninguna navegación de un usuario crea álbumes**; la materialización
  de la búsqueda crea pistas sin `album_track` (ADR-0020 §1.1).
- Cursor de `/me/history`: `encode_cursor` vive en
  **`melora/playback/history_store.py`** (importado en `routes/history.py`
  L47-52; uso L124-125: `encode_cursor(started_at, listen_id)`; cursor
  inválido ⇒ error de validación L107). Forma de respuesta
  `{"items": [...], "next_cursor": ...}` (L129), como ADR-0011 L83.
- ADR-0011 L42: evolución **sólo aditiva** dentro de `/api/v1` ⇒ retirar
  `user_state.in_library` sería un cambio incompatible.
- `listen._LISTEN_CONTEXT_KINDS` (tras `0025`): `album, artist, search, genre,
  playlist, other`. **No** hay `liked_songs`. La AT
  `tests/architecture/test_enums_match_check_constraints.py` lee la tupla
  literal de la **última** migración que la define y M9 dejó una prueba que
  afirma **exactamente** los seis (forma de M9 §1.1/§2.3).
- `routes/recently_played.py`: `ContextKey = tuple[str, UUID]` (L51);
  `_ID_CONTEXT_KINDS = ("album", "artist", "playlist")` (L53); `_context_key`
  (L82-88) manda **todo** lo que no esté en esa tupla **al álbum de la
  pista**. Un contexto `liked_songs` sin tratar caería ahí: saldría el álbum,
  no Liked.
- No existen: tablas de likes/guardados/seguidos, rutas `/me/library/*`,
  endpoint de resumen (M9 §5 lo deja a M10).
- Regla de rutas de M9 §2.2: **nunca `track_id` en la ruta**; la query string
  se tapa entera en los logs (M8 §1.1). M10 la cumple poniendo el id en la
  query (§2.2).

### 1.2 Cliente

Lo inventaría el discovery §3.1; aquí sólo lo que cambia el encargo:

- `state/library_controller.dart`: `LibraryState` con `likedTrackIds`,
  `savedAlbumIds`, `followedArtistIds` (L16-24) en memoria y sin semilla;
  `toggleLike` L83, `toggleSavedAlbum` L91, `toggleFollowedArtist` L99.
- **77 referencias en 19 ficheros** a esos mutadores, sets y contadores
  (`grep -c` sobre `lib/`, 2026-10-17): `catalog_controller.dart` 6,
  `library_controller.dart` 35, `queue_screen.dart` 6,
  `library_index_screens.dart` 4, `library_hub_screen.dart` 3,
  `desktop_library_screen.dart` 3, y 1-2 en `downloads_screen`, `home_screen`,
  `track_items`, `player_screen`, `desktop_home_screen`, `profile_screen`,
  `desktop_playback_bar`, `desktop_now_playing_panel`,
  `desktop_settings_screen`, `detail_scaffold`, `mobile_shell`,
  `artist_screen`, `album_screen`.
- **El reproductor guarda un `Track` sin `userState`**
  (`state/playback_controller.dart` L135 `currentTrackId`, L144 `Track? track`).
  Por eso el corazón del reproductor/mini/barra/panel no puede leer el like de
  la fila de origen: necesita la consulta de §2.2.3.
- `domain/user_state.dart` L10-23: `TrackUserState` sólo con `isLiked`; el
  cliente **no lee** `in_library` ni `added_at` (`grep inLibrary` vacío).
- `domain/track_list.dart` L408: añade `like`/`unlike` según
  `userState.isLiked` **sin mirar `available_actions`**.
- `ui/track_table_row.dart` L328-350: corazón de escritorio por
  `userState.isLiked`; `ui/track_row.dart` L211: punto rosa del móvil.
- `state/playlists_controller.dart` L177-209, L340-450: sondeo de la playlist
  abierta (rampa, pausa, generación) — patrón a copiar en Liked (C7).
- `state/playlist_view_sort.dart` L91-95: `PlaylistViewSortController`, tope
  `maxRemembered = 500`, con `PlaylistViewSortStore` (D-184).
- `PlaybackContextKind` y `RecentContextKind` ganaron `playlist` en M9 (C1 de
  M9); `liked_songs` sigue la misma forma (C5).
- **T1 (inferido, no ejecutado):** el corazón del reproductor escribe
  `toggleLike(track.id)` en el set local para una pista **real**
  (`mobile_shell.dart` L285-358, `player_screen.dart` L87-221,
  `desktop_playback_bar.dart` L54/L453-475, `desktop_now_playing_panel.dart`
  L44/L100). La prueba roja de C3 lo confirma o lo desmiente.

## 2. Decisiones

### 2.1 Modelo de datos

Vive en el **módulo 6, Library** (ADR-0003 L73, L88): paquete `melora/library/`
existente (M9). No importa `playback` ni `catalog`; las rutas componen.

**Migración `0027_library_saves`** (pieza S1), tres tablas con la misma forma:

| Tabla | Clave primaria | Columna de fecha | FK de la entidad |
|---|---|---|---|
| `track_like` | `(user_id, track_id)` | `liked_at timestamptz NOT NULL DEFAULT now()` | `track(id)` **`ON DELETE RESTRICT`** |
| `saved_album` | `(user_id, album_id)` | `saved_at timestamptz NOT NULL DEFAULT now()` | `album(id)` **`ON DELETE RESTRICT`** |
| `followed_artist` | `(user_id, artist_id)` | `followed_at timestamptz NOT NULL DEFAULT now()` | `artist(id)` **`ON DELETE RESTRICT`** |

- `user_id` UUID NOT NULL, FK `app_user(id)` **`ON DELETE CASCADE`** en las tres.
- **La unicidad es la clave primaria** (ADR-0001 L284: los likes son relación
  única; la excepción de ADR-0023 es sólo para playlists).
- Índices: `ix_track_like_user_liked ON track_like (user_id, liked_at DESC,
  track_id DESC)` (keyset del listado); `ix_track_like_track ON track_like
  (track_id)` (lo necesita el `RESTRICT` y el merge de M24, como
  `ix_playlist_item_track`). Ídem `ix_saved_album_user_saved`,
  `ix_saved_album_album`, `ix_followed_artist_user_followed`,
  `ix_followed_artist_artist`.
- **Por qué `RESTRICT` hacia la entidad y no `CASCADE`:** perder un like en
  silencio al borrar o fusionar una pista no es aceptable, igual que con
  `listen` (`0023`) y `playlist_item` (M9 §2.1). M24 tiene que reescribir los
  likes de A a B **explícitamente** con la regla del merge (§2.7); con
  `CASCADE`, un merge mal ordenado que borre A antes de reescribir se llevaría
  los likes sin error. `RESTRICT` convierte ese fallo en una excepción visible.
  Hoy ningún camino borra filas de `track`, `album` ni `artist` sin fallar ya
  por `listen`/`playlist_item`.
- **Sin columna de origen** para Last.fm (M21/M22): ADR-0012 L235 pone el
  estado de sincronización (`local_state`, `last_known_remote_state`,
  `origin`, `revision`) en **su propia tabla** por `(user_id, identidad)`, así
  que `track_like` no necesita nada. Lo que M21 sí necesitará (y M10 no
  impide): insertar con un `liked_at` explícito (la fecha de loved) y registrar
  el momento de un unlike local, que un borrado físico no conserva; lo hará su
  tabla de sincronización. Anotado en ADR-0024 como riesgo.
- **Privilegios de `melora_app`:** `SELECT, INSERT, DELETE` en las tres; **sin
  `UPDATE`** (el `PUT` idempotente es `INSERT … ON CONFLICT DO NOTHING`; volver
  a dar like no cambia la fecha). M24 concederá `UPDATE` con su migración si su
  merge lo necesita. El worker: nada.
- **Registro y bootstrap:** `"track_like"`, `"saved_album"` y
  `"followed_artist"` → `"user_id"` en `USER_SCOPED_TABLES`
  (`data/user_scoped_tables.py`); las tres en el `TRUNCATE` de
  `tests/integration/test_owner_bootstrap.py`. Si ese `TRUNCATE` incluye
  `track`/`album`/`artist`, las FK `RESTRICT` lo hacen fallar sin las tablas
  nuevas en la **misma** sentencia (el motivo por el que M9 añadió
  `playlist_item`). La pieza corre la batería de integración **entera**
  (`server.md`).
- Sin topes de cantidad (Spotify retiró el de 10 000 en 2020, research §8);
  cada respuesta está acotada por la paginación (§2.2.2).

### 2.2 Contratos `/api/v1/me/library…`

Reglas comunes (las de M9 §2.2 que aplican):

- **Lectura** (`GET`): basta la sesión (como `/me/history` y `/me/playlists`).
- **Escritura** (`PUT`, `DELETE`): **`library.manage.own`** para las tres
  relaciones (ya mapeado a `like`, `track_row.py` L227). **No se crean
  permisos** (ADR-0006 §1: catálogo congelado). Sin él ⇒ 403.
- El `user_id` sale del token, nunca del cuerpo, la ruta ni la query.
- **El id de la entidad va en la query** (`?id=<uuid>`), no en la ruta ni en el
  cuerpo: la regla de M9 prohíbe `track_id` en la ruta porque la ruta sale en
  los logs junto a la petición, y la query se tapa entera (M8 §1.1). Es además
  la forma de Spotify desde 2026 (`PUT/DELETE /me/library?uris=`, research §7).
  Una entidad por petición: M10 no tiene acciones en lote.
- Las escrituras **no leen cuerpo**; uno no vacío se rechaza con el mismo
  mecanismo acotado de M9 (413 sin parsear).
- `id` ausente o mal formado ⇒ el mismo error de validación que el cursor
  inválido de `routes/history.py` L107 (la pieza mide cuál es y lo reutiliza).
- **Idempotencia** (sin `If-Match`, sin `Idempotency-Key`: no hay orden ni
  versión que proteger, y repetir es inocuo):
  - `PUT` de algo que ya está ⇒ **200 con la fecha original**, sin escribir.
    Volver a dar like **no** sube la pista en Liked.
  - `DELETE` de algo que no está ⇒ **204** igualmente.
- **Visibilidad al escribir, no al leer** (como M9 §2.2.2): lo que ya es mío
  se sigue listando y consultando aunque su visibilidad cambie. Un `PUT` sobre
  una relación **que ya existe** responde 200 sin volver a comprobar
  visibilidad (es mía y ya la vi). `DELETE` nunca comprueba visibilidad.
- **404 uniforme sin oráculo** (`library.track_not_found`,
  `library.album_not_found`, `library.artist_not_found`) para inexistente,
  no visible o fusionada: mismo código y mismo cuerpo, una sola consulta.
- **Límite de ritmo de escritura** por usuario: el limitador de M9
  (`routes/playlists.py`) con su propio cubo y el mismo valor por defecto
  (120/min, ajuste). Lleno ⇒ 429 con `Retry-After`.
- **Sin `audit_event`** (ADR-0006 L403: `UserPrivateState`) y ningún log propio
  con ids de pista, álbum o artista junto al usuario.

#### 2.2.1 Resumen de biblioteca (D-03, D-197)

```
GET /api/v1/me/library/summary
-> 200 {"liked_tracks": 12, "playlists": 3, "saved_albums": 5, "followed_artists": 2}
```
- Cuenta **del solicitante**. `liked_tracks` incluye las pistas sin audio
  (D-38/D-186) y las que hoy no serían visibles (son suyas). `playlists`
  cuenta **sólo las vivas** (`deleted_at IS NULL`, D-180). Sin historial.
- Cuatro `count(*)` por `user_id` sobre índices; una petición.
- El cliente deja de derivar contadores de sets locales (hub, sidebar y
  **perfil**: «Listener since … · N» = `liked_tracks`, D-197).

#### 2.2.2 Listados (keyset, D-187)

```
GET /api/v1/me/library/tracks?limit=&cursor=
-> 200 {"track_list": {"kind": "liked_songs", "id": null,
                       "supports_bulk_download": false, "revision": null},
        "items": [{"added_at": "…", "row": { /* TrackListItem */ }}],
        "next_cursor": null | "…"}

GET /api/v1/me/library/albums?limit=&cursor=
-> 200 {"items": [{"saved_at": "…", "album": {"id", "title", "release_date",
          "release_type", "total_tracks", "artwork": null,
          "primary_artist": {"id", "name"}}}], "next_cursor": …}

GET /api/v1/me/library/artists?limit=&cursor=
-> 200 {"items": [{"followed_at": "…", "artist": {"id", "name", "artwork": null},
          "album_count": 4}], "next_cursor": …}
```
- **Orden fijo del servidor:** fecha de la relación **descendente**, desempate
  por id de la entidad descendente (D-187: lo último arriba; research §1: la
  única clave de orden de Spotify es la fecha). Keyset
  `(fecha, id) < (:cursor_fecha, :cursor_id)` sobre el índice de §2.1. Sin
  reordenar a mano.
- `limit` por defecto 50, máximo **200** (filas pesadas, ADR-0011 L585);
  fuera de rango ⇒ error de validación.
- **Cursor opaco** con el formato de `/me/history`. `encode_cursor`/su
  decodificador **se mueven** de `playback/history_store.py` a
  **`melora/platform/pagination.py`** sin cambiar el formato, y los importan
  `playback` y `library` (M9 §2.1: `library` no importa `playback`). Un cursor
  de otro listado o manipulado sólo puede desplazar la página **dentro de los
  datos del propio usuario** (la consulta filtra por `user_id`), así que la
  falta de firma (ADR-0011 «abierto» 9) no expone nada ajeno.
- **Fila de Liked:** la fila común (`local_track_row` + `derive_row_availability`)
  con **disponibilidad por usuario** (D-83). Una pista sin audio sale con su
  estado y `download` (D-186: tocarla ofrece la descarga). Los metadatos se
  cargan con el cargador que usa la playlist de M9, **sin** filtro de
  visibilidad actual (§1.1: el de la búsqueda descartaría en silencio una
  pista likeada que dejó de verse).
  - `row.item_id = "liked-" + track_id`. ADR-0011 §10.1 y `catalog.py`
    L266-279 prohíben `item_id == track_id` **porque una lista puede contener
    dos veces la misma pista**; en Liked eso es imposible por la clave
    primaria, así que un id derivado del `track_id` es estable y único. El
    prefijo lo mantiene distinto del `track_id` para que ningún cliente los
    confunda.
  - `row.position`: índice dentro de la página; no es identidad ni se
    garantiza continuo entre páginas.
  - `added_at` del sobre = `liked_at` (precedente: `GET /me/history` y la
    playlist de M9).
- **`album_count`** = álbumes con `primary_artist_id` = el artista (la misma
  regla que la página del artista, §1.1). Una consulta agregada por página.
- Listados de álbumes y artistas: se muestran **aunque** la entidad haya dejado
  de ser visible (es mía). Abrir un artista que ya no es visible da el 404 de su
  página; el cliente pinta su estado de no disponible.
- **Sin `download_summary`** en Liked hasta M14 (`supports_bulk_download:
  false`).

#### 2.2.3 Escrituras y consulta de like

```
PUT    /api/v1/me/library/tracks?id=<track_uuid>    -> 200 {"liked_at": "…"}
DELETE /api/v1/me/library/tracks?id=<track_uuid>    -> 204
PUT    /api/v1/me/library/albums?id=<album_uuid>    -> 200 {"saved_at": "…"}
DELETE /api/v1/me/library/albums?id=<album_uuid>    -> 204
PUT    /api/v1/me/library/artists?id=<artist_uuid>  -> 200 {"followed_at": "…"}
DELETE /api/v1/me/library/artists?id=<artist_uuid>  -> 204

GET    /api/v1/me/library/tracks/contains?ids=<uuid>,<uuid>…   (máx. 50)
-> 200 {"liked": {"<uuid>": true, "<uuid>": false}}
```
- **Quién se puede likear (D-186, D-188):** exactamente el criterio de
  `is_track_addable_by_user`, que **gana una cláusula**: `OR EXISTS
  (track_like propio)`. Motivo: el invariante de `listen_visibility.py` L36-39
  («se puede añadir lo que puede salir como fila para el usuario») ahora
  incluye las filas de Liked, que anuncian `add_to_playlist`; sin la cláusula,
  «Add to playlist» desde Liked fallaría con 422 para una pista likeada que dejó
  de ser visible. Se conserva el nombre y el aviso del docstring: **la ingesta
  de `listen` no usa este predicado** (H1 de M8). Nunca externas: un resultado
  de YouTube Music no tiene `track` del catálogo.
- **Quién se puede seguir (D-193):** lo que tiene página en el servidor para
  ese usuario: `artist_visible_sql` (oculto ⇒ 404 igual que inexistente).
- **Quién se puede guardar — conclusión de Q4:** la misma comprobación que
  `GET /albums/{id}`: **que el álbum exista**. Medido (§1.1): `melora_app` no
  puede insertar en `album` y ningún camino de usuario crea álbumes (el único
  `INSERT INTO album` es la semilla de demo), así que **no hay álbumes
  «materializados por la navegación de otro usuario»**: todo álbum es catálogo
  compartido, y `GET /albums/{id}` ya lo enseña a cualquiera que tenga su UUID.
  Guardar no expone nada que ver no exponga. Es coherente con la nota 6 de
  `docs/improvements.md` §25 (las páginas de álbum no aplican
  `ON_YOUR_SERVER`, comportamiento de M7 que convive con D-150). Por eso
  **no** se extrae un `album_visible_sql` (sería un predicado `TRUE` sin
  variación real): la ruta de guardar reutiliza la consulta de existencia del
  álbum de `catalog/queries.py`; si algún día la página de álbum gana filtro,
  ese mismo cambio debe llegar a guardar, y lo dice un comentario en los dos
  sitios.
- **`contains`** es una **adición** a la lista de rutas del orquestador, no una
  decisión reabierta: el reproductor guarda un `Track` sin `userState` (§1.2),
  así que el corazón del reproductor, mini, barra y panel necesita preguntar
  por la pista que suena. Es la forma de Spotify (`/me/library/contains`,
  research §7). **Sólo consulta `track_like` del solicitante, sin comprobar
  visibilidad**: una pista likeada que dejó de verse responde `true` (es suya,
  igual que sigue en Liked); un id inexistente responde `false` porque
  trivialmente no está. No hay oráculo: sólo revela los likes del propio
  solicitante. `ids` repetidos, más de 50 o mal formados ⇒ error de validación.

#### 2.2.4 `user_state` en las filas comunes (punto 5)

**Significado** (enmienda de ADR-0011 §8, ADR-0024 §4), propiedad del par
`(usuario, pista)` y **no** de la lista donde sale la fila:

| Campo | Valor |
|---|---|
| `is_liked` | existe `track_like (user, track)` |
| `added_at` | `liked_at` si `is_liked`, si no `null`. La fecha de alta en una playlist ya viaja en el sobre de la playlist (M9 §2.2.2); duplicarla aquí con otro significado según la lista haría el campo ambiguo |
| `in_library` | `is_liked` **o** la pista está en alguna playlist **viva** del usuario (Q8(a) del discovery). Se conserva porque ADR-0011 L42 sólo permite evolución aditiva; se define en vez de dejarlo en un `false` que mentiría. Hoy ningún cliente lo lee |

- **Se compone en todas las listas** que emiten filas de catálogo (§1.1):
  página de álbum, búsqueda local, historial, playlist, página externa con
  filas locales, y Liked. `recently-played` no emite filas.
- **Sin N+1:** una consulta por página en `melora/library/`:
  ```sql
  SELECT ids.id AS track_id, tl.liked_at,
         EXISTS (SELECT 1 FROM playlist_item pi JOIN playlist p ON p.id = pi.playlist_id
                 WHERE pi.track_id = ids.id AND p.user_id = :user_id
                   AND p.deleted_at IS NULL) AS in_playlist
  FROM unnest(CAST(:track_ids AS uuid[])) AS ids(id)
  LEFT JOIN track_like tl ON tl.track_id = ids.id AND tl.user_id = :user_id
  ```
  Usa `track_like` por PK e `ix_playlist_item_track`. No une con tablas del
  catálogo (frontera 2 de ADR-0003: la API compone llamando a Library).
- **`track_list_item_body` recibe `user_state` como argumento obligatorio** y
  el literal de L377 desaparece: una lista nueva que se olvide de componerlo
  **falla** en vez de emitir `false`. Lo mismo para `local_track_row`.
- La fila compartida no gana nada que revele likes ajenos: el estado es
  siempre del solicitante; ningún contador global de likes.

#### 2.2.5 Acciones (D-186, D-188, enmienda de ADR-0011 §10.6)

- **Filas de pista:** `like` en los **siete** estados de una pista del catálogo
  y en **`SERVED_ACTIONS`**, en una pieza **posterior** a la que crea el `PUT`
  (S7 tras S5; regla de `track_row.py` L149-153). Atada a
  `library.manage.own`. **Una sola acción `like`** significa «puede dar y
  quitar like»; el cliente decide el sentido con `user_state.is_liked` (ya
  existe `TrackAction.unlike` en el cliente, `track_list.dart` L408). Dos ids
  (`like`/`unlike`) obligarían al servidor a duplicar la decisión que ya viaja
  en `user_state`. **Ninguna fila externa** la anuncia.
- **Página de álbum** (`GET /albums/{id}`) gana, en el objeto de cabecera:
  `"user_state": {"is_saved": bool, "saved_at": … | null}` y
  `"available_actions": ["save_album"]` si el solicitante tiene
  `library.manage.own` (vacío si no). **Página de artista**: `"user_state":
  {"is_followed": bool, "followed_at": …}` y `["follow_artist"]`. Una acción
  significa las dos direcciones, como `like`. Aditivo (ADR-0011 L42); el
  cliente obedece la lista y deja de calcular el botón (D-99 se levanta).
- Seguir o guardar **no** toca likes, Home ni descargas (D-194, D-18).

### 2.3 Liked Songs como contexto de escucha y en «Recently played» (D-196)

Como Spotify: «Playing from Liked Songs» y Liked Songs como tarjeta de
recientes. Misma forma que el contexto `playlist` de M9 §2.3, más simple
porque Liked **no tiene id** (hay una por usuario).

**Migración `0028_listen_liked_songs_context`** (pieza S12):

- `_LISTEN_CONTEXT_KINDS = ("album", "artist", "search", "genre", "playlist",
  "liked_songs", "other")` redefinida como **tupla literal** con ese nombre
  (la AT lee la última migración que la define).
- **Sin columna nueva**: `liked_songs` no referencia nada (la Liked del oyente
  es la del `user_id` de la propia escucha).
- `DROP` + `CREATE` de `ck_listen_context_kind` y de
  `ck_listen_context_coherence`: `liked_songs` ⇒ **todas** las columnas de
  contexto con id (`context_album_id`, `context_artist_id`,
  `context_playlist_id`, y las que haya) `IS NULL`.
- `downgrade`: vuelve a los seis (falla si hay escuchas `liked_songs`; se dice
  en el docstring).
- **Orden dentro de la pieza:** migración primero, enum después
  (`ListenContextKind.LIKED_SONGS`). La prueba AT que afirma los seis
  contextos **se pone roja** y se actualiza a los siete: ésa es la prueba vista
  en rojo, más la de coherencia.

**Ingesta (`POST /me/listens`):** `parse_context` acepta
`{"kind": "liked_songs"}` **sin `id`**; con `id` ⇒ el mismo tratamiento que
un contexto mal formado hoy (S12 mide cuál es; nunca un oráculo). No hay
comprobación de propiedad: no hay nada ajeno a lo que apuntar.

**`GET /me/history`:** `context = {"kind": "liked_songs", "id": null}`.

**`GET /me/recently-played`** (pieza S13) gana el `kind`:

```json
{"kind": "liked_songs", "liked_songs": {"track_count": 12}, "last_played_at": "…"}
```
- `_context_key` trata `liked_songs` **explícitamente**: hoy todo lo que no
  está en `_ID_CONTEXT_KINDS` cae al álbum de la pista (§1.1, L82-88), y
  `liked_songs` **no** debe caer ahí (sería un contexto que el usuario no
  eligió, misma regla que M9 §2.3). Clave de unicidad propia (una sola tarjeta
  Liked); `ContextKey` deja de poder asumir un `UUID` siempre, y la pieza
  decide la forma mínima (p. ej. `UUID | None`).
- `track_count` = `liked_tracks` del resumen (§2.2.1), leído con la misma
  consulta. Con 0 likes la tarjeta **sale igual** (lo que se reprodujo fue
  Liked); abrirla enseña el vacío.
- Resto de reglas de M8 §2.4.2 y M9 §2.3 intactas.

**Cliente:** `PlaybackContextKind.likedSongs` y `RecentContextKind.likedSongs`
(dominio + outbox, pieza C5); Liked Songs reproduce con ese contexto y «Playing
from Liked Songs» (C6); «Open» de la tarjeta de la cola y la tarjeta de
«Recently played» de Home (las dos shells) abren **Liked Songs real** (C15).
Hasta que S12 esté desplegado, una escucha `liked_songs` no se acepta:
C5 y S12 se verifican juntas en R.

### 2.4 Sincronización (D-195)

- **Optimista con vuelta atrás y aviso:** el cliente aplica el cambio al
  momento; si la respuesta falla (red, 403, 404, 429, 5xx), deshace **sólo ese
  cambio** y muestra un aviso. Texto propio, revisable: «Couldn't update your
  library. Try again.»
- **Relectura al abrir:** Liked, los índices de álbumes y artistas, el hub
  (resumen), las páginas de álbum/artista y el corazón del reproductor piden al
  servidor al abrirse / al cambiar de pista. Tiempo real: M19 (`library.changed`
  con `scope` `likes|saved_albums|follows`, ADR-0009 L247).
- **Escrituras pendientes ganan a lecturas:** una relectura que llega con una
  escritura propia en vuelo no pisa el valor optimista (mismo criterio que el
  sondeo de M9: «GET que no pisa escrituras pendientes»).
- Sin escrituras sin conexión: falla con el error de red habitual y se deshace.

### 2.5 Cliente

**Estado real, un controlador:** `LibrarySavesController` (nombre propuesto)
en `lib/state/`, respaldado por `LibrarySavesRepository` (HTTP de §2.2):

- Superposición optimista por entidad: `Map<id, bool>` para likes, guardados y
  seguidos, con las escrituras en vuelo; la verdad de cada fila es
  `override ?? row.userState` (o `contains` para la pista que suena).
- Resumen (§2.2.1) y su relectura; los contadores se ajustan en optimista y se
  corrigen con la relectura.
- Se invalida al cerrar sesión con el resto del estado por usuario
  (`SessionController._clearUserScopedState`).

**Lo que cambia por superficie:**

- **Corazón del reproductor, mini, barra y panel (T1, D-192):** leen
  `isLiked(trackId)` del controlador (con `contains` al cambiar de pista) y
  escriben con él. El mini **gana el aviso** del prototipo (hoy no lo muestra,
  `mobile_shell.dart` L347-358). Textos tal cual por shell (discovery P4:
  «Added to your Liked Songs» / «Removed from Liked Songs» en móvil, «Added to
  your liked songs» / «Removed from liked songs» en escritorio). Un `Track`
  sin id de catálogo (externo) **no** muestra corazón activo.
- **Filas:** `track_list.dart` ofrece like/unlike **sólo si**
  `available_actions` trae `like`; el corazón de escritorio
  (`track_table_row.dart`) igual, en lugar de `showLikeHeart`; el punto rosa
  del móvil por `override ?? userState.isLiked`. «Like» en el menú `⋯` de la
  fila móvil (D-192). `detail_scaffold.dart` L846-850 pasa al controlador.
- **Liked Songs** (pantalla móvil, pestaña de escritorio): datos de
  `/me/library/tracks`; carga **todas las páginas** al abrir, pintando la
  primera en cuanto llega (las vistas locales, Play y Shuffle necesitan la lista
  entera); vistas locales título / artista / álbum / fecha de like, invertibles,
  **recordadas en el dispositivo** (D-187, D-184) con el almacén de
  `PlaylistViewSortStore` bajo una clave reservada (`liked_songs`, que no
  colisiona con un UUID) o uno propio igual; sin dependencia nueva ni claves
  libres en el almacén de credenciales (ADR-0017). Filas sin audio con su
  estado y «Download» (D-186). Play y Shuffle sobre lo reproducible,
  `nothingToPlayYet` si nada lo es (D-187, como M9), con contexto
  `liked_songs` (§2.3). **Vacío del prototipo móvil** (M L439-446) en las dos
  shells (D-198).
- **Descarga en vivo en Liked:** Download actualiza al momento las entradas de
  la pista (D-161 extendido) y la lista abierta se sondea con el contrato de M9
  (rampa 2/4/8 s y luego 10 s, backoff, sin filas vivas no hay temporizador,
  pausa con el ciclo de vida, GET que no pisa escrituras pendientes, reinicio al
  cerrar sesión). Como la lista va paginada, **el sondeo vuelve a pedir sólo las
  páginas que contienen filas vivas, con el mismo cursor con que se pidieron**,
  y sólo actualiza el estado de las filas que ya tiene (por `item_id`); altas y
  bajas se ven al reabrir (D-195).
- **Save album y Follow** sobre entidades reales (`catalog_album_screen.dart`
  L161-167, `catalog_artist_screen.dart` L117-123): habilitados si la página
  trae la acción (D-99 se levanta); estado por `user_state` + override; textos
  «Save» / «Saved» y «Follow» / «Following» (research §3-4; revisables).
- **Índices Albums y Artists** (móvil) y **pestañas Albums/Artists**
  (escritorio): de los listados de §2.2.2, cargando todas las páginas; vistas
  locales **recientes / A-Z / por artista** para álbumes (D-18, T11) y
  **recientes / A-Z** para artistas; recordadas como Liked. Tarjeta de artista
  con nombre y «N albums» (D-193), sin oyentes. Vacíos con 0 (D-166).
- **Hub móvil:** contadores del resumen; **«Recently added»** (D-191) =
  mezcla de álbumes guardados, artistas seguidos y playlists **creadas**, por
  fecha (`saved_at`, `followed_at`, `created_at`), primeras 4, sin pistas
  sueltas; se compone en el cliente con la primera página de cada listado y la
  lista de playlists (sin endpoint nuevo). Vacío ⇒ la sección no se pinta.
- **Home de escritorio (D-190):** accesos «Liked songs» (con el contador del
  resumen) + playlists reales + álbumes guardados reales. Home móvil sin
  secciones nuevas (la tarjeta Liked de «Recently played» no es una sección:
  es un `kind` más del estante que ya existe, D-196).
- **«Catalogue» fuera (D-189)** en las dos shells: fila del hub, entrada de
  navegación de escritorio y su ruta; se explora por búsqueda y por las páginas
  de artista y álbum.
- **Perfil (D-197):** «Listener since … · N» = `liked_tracks` del resumen (hoy
  usa `likedTrackCount` local), en el perfil móvil y en el de ajustes de
  escritorio.
- **Se retira el atrezo** (T9/T10): `toggleLike`, `toggleSavedAlbum`,
  `toggleFollowedArtist`, los tres sets y sus contadores de `LibraryState`, y
  sus 19 lectores (§1.2). Regla de M8 §2.1/M9 §2.4: `grep` antes; si las
  pantallas simuladas (`album_screen.dart`, `artist_screen.dart`, D-100) son
  alcanzables tras retirar Catalogue, sus botones Save/Follow se ocultan (nada
  simulado); si no lo son, se borran.

### 2.6 Privacidad y aislamiento

- Toda consulta filtra por el `user_id` del token; ningún endpoint acepta un
  `user_id`. 404 uniforme para inexistente/no visible/fusionada.
- **Ningún `/api/v1/admin/*` lee** `track_like`, `saved_album` ni
  `followed_artist`, ni cuenta likes de nadie (D-46, D-23).
- Sin auditoría; sin logs con ids junto al usuario; ids sólo en la query.
- La fila y las páginas de catálogo compartidas sólo llevan el estado del
  solicitante; ninguna cifra global de likes/guardados/seguidores.
- `contains` sólo lee los likes del solicitante: no revela nada de otros ni la
  existencia de una pista.
- El contexto `liked_songs` de una escucha no lleva id: no puede apuntar a la
  Liked de otro.
- Borrado con la cuenta: `CASCADE` desde `app_user` y `_delete_private_state`
  por el registro (ADR-0006 L156).

### 2.7 Merge de pistas (ADR-0001 §9, M24)

Si A y B tienen like del mismo usuario, **se conserva uno con la fecha más
antigua**, en la misma transacción del merge:

```sql
INSERT INTO track_like (user_id, track_id, liked_at)
SELECT user_id, :b, liked_at FROM track_like WHERE track_id = :a
ON CONFLICT (user_id, track_id) DO UPDATE
  SET liked_at = LEAST(track_like.liked_at, EXCLUDED.liked_at);
DELETE FROM track_like WHERE track_id = :a;
```

M10 **no** implementa el merge (no existe); fija la regla en ADR-0024 §5 y la
enmienda de ADR-0001. ADR-0001 no define merge de álbumes ni artistas: si M24
lo trae, la misma regla vale para `saved_album` y `followed_artist`.

## 3. Piezas, una por encargo

**Lado:** S = `server-engineer`, C = `flutter-client-engineer`, T =
`test-verifier`. Cada S y C lleva **sus pruebas unitarias** (servidor:
`tests/unit` + `tests/architecture` juntos); las de integración contra
`melora_ci` son **pieza T aparte**. **Toda prueba nueva se entrega vista en
rojo** con la salida pegada y la mutación **revertida antes de informar**; si
se queda sin turnos, lo dice en la primera línea (`agent-boundaries.md` 6 y 7).
Sin `git stash`. Informe como **primera** obligación.

**Paralelismo** (`model-policy.md` regla 7): carril servidor y carril cliente
**a la vez**; dentro de cada carril, en secuencia; **nunca dos S a la vez**; las
T no se solapan con ningún agente de código. Las C trabajan contra el contrato
de §2 con un doble del repositorio mientras la S correspondiente no exista;
la verificación extremo a extremo es de R. Ninguna pieza espera a nada de §6.

| # | Pieza | Lado | Depende de | Prueba vista en rojo (mínimo) |
|---|---|---|---|---|
| **S1** | Migración `0027_library_saves` (§2.1: tres tablas, PK, FK `CASCADE`/`RESTRICT`, seis índices, `GRANT SELECT, INSERT, DELETE`), tres entradas en `USER_SCOPED_TABLES`, tres tablas en el `TRUNCATE`. Batería de integración **entera** | S | — | prueba de registro roja sin una de las entradas |
| **S2** | Mover `encode_cursor` y su decodificador a `melora/platform/pagination.py` sin cambiar el formato; `history_store`/`routes/history.py` lo importan de ahí | S | S1 | cursor de history idéntico byte a byte antes y después; AT de que `library` no importa `playback` |
| **S3** | Store de likes en `melora/library/`: `put` idempotente (`ON CONFLICT DO NOTHING` + lectura de la fecha), `delete`, página keyset, `contains`, `count`, y el cargador de `user_state` por lote (§2.2.4) | S | S2 | unitaria del orden `(fecha, id)` con empate de fecha; `put` repetido devuelve la fecha original |
| **S4** | `user_state` real: `track_list_item_body` y `local_track_row` con `user_state` **obligatorio**, fuera el literal de L377; las cinco rutas de §1.1 componen con **una** consulta por página | S | S3 | fila de álbum de una pista likeada por el solicitante sale `is_liked: true` (roja con el literal); la de otro usuario sigue `false` |
| **S5** | `PUT`/`DELETE /me/library/tracks?id=` (idempotentes, 404 uniforme, `library.manage.own`, limitador, sin cuerpo); `is_track_addable_by_user` gana la cláusula de likes (conservando el aviso H1) | S | S4 | `DELETE` de algo ausente ⇒ 204; pista inexistente y no visible dan el mismo 404; sin permiso ⇒ 403 |
| **S6** | `GET /me/library/tracks` (sobre, `item_id` `liked-…`, cursor, `limit`, metadatos **con el cargador de la playlist de M9**, §1.1) y `GET …/tracks/contains` (sólo likes propios, sin visibilidad) | S | S5 | pista likeada que deja de ser visible **sigue** en la página; `contains` de un id inexistente ⇒ `false` y de una likeada invisible ⇒ `true` |
| **S7** | `like` en `SERVED_ACTIONS` y en los siete estados de `_ACTIONS_BY_AVAILABILITY` (§2.2.5) | S | S6 | fila `not_available` anuncia `like`; **fila externa no**; sin `library.manage.own` no se anuncia |
| **T1** | Integración S1-S7: aislamiento (B no ve ni borra nada de A); sin `library.manage.own` se lee pero no se escribe; **borrar un usuario con el rol `app` se lleva sus likes**; `RESTRICT` impide borrar una pista likeada; dos `PUT` concurrentes del mismo par ⇒ una fila y la misma fecha; paginación estable con un like nuevo entre páginas (sin duplicar ni saltar); `user_state` en álbum, búsqueda, historial y playlist con **una** consulta (contador de sentencias); pista likeada que deja de ser visible sigue en Liked y se puede quitar; «Add to playlist» desde Liked de esa pista no da 422 | T | S7 | las indicadas |
| **S8** | Store de álbumes guardados y artistas seguidos (misma forma que S3, SQL literal por relación, sin identificadores dinámicos) con `album_count` agregado por página | S | T1 | unitaria de orden con empate; `album_count` por `primary_artist_id` |
| **S9** | Rutas `GET/PUT/DELETE /me/library/albums` y `/me/library/artists` (§2.2.2-2.2.3); guardar reutiliza la consulta de existencia del álbum (Q4, con el comentario en los dos sitios); seguir con `artist_visible_sql` | S | S8 | seguir un artista oculto ⇒ 404 con el mismo cuerpo que uno inexistente; guardar un álbum inexistente ⇒ 404; guardar dos veces ⇒ misma fecha |
| **S10** | Página de álbum y de artista con `user_state` (`is_saved`/`is_followed`) y `available_actions` (`save_album`/`follow_artist`) según permiso | S | S9 | sin `library.manage.own` la lista va vacía; guardado por el solicitante ⇒ `is_saved: true` |
| **S11** | `GET /me/library/summary` (§2.2.1) | S | S10 | playlist borrada no cuenta; pista sin audio likeada sí |
| **T2** | Integración S8-S11: aislamiento de álbumes y artistas; borrar usuario con rol `app`; `RESTRICT` en álbum y artista; resumen de A no cambia con escrituras de B; página de álbum de A no refleja el guardado de B | T | S11 | las indicadas |
| **S12** | Migración `0028_listen_liked_songs_context` (§2.3: tupla literal de siete, `DROP`+`CREATE` de los dos CHECK, sin columna) + `ListenContextKind.LIKED_SONGS` + `parse_context` sin id + `history_store._context_id`. Batería de integración entera | S | T2 | la AT de los seis contextos **roja** y actualizada a siete; `liked_songs` con `context_album_id` rechazado por el CHECK |
| **S13** | `GET /me/recently-played` con `kind: liked_songs` (`_context_key` explícito, clave propia, `track_count`) | S | S12 | escucha `liked_songs` sale como tarjeta Liked y **no** como el álbum de la pista (roja con el `_context_key` actual) |
| **T3** | Integración S12-S13: escucha con `liked_songs` se guarda y se lee en el historial con `id: null`; con `id` se trata como mal formado; dos escuchas de Liked dan **una** tarjeta; la tarjeta de A no aparece a B; con 0 likes la tarjeta sale con `track_count: 0` | T | S13 | las indicadas |
| **C1** | `LibrarySavesRepository` HTTP de §2.2 (resumen, tres listados con cursor, `PUT`/`DELETE`, `contains`), errores tipados (403/404/429/red) + doble para pruebas | C | — | 404 de `PUT` y error de red se distinguen; el `id` viaja en la query, nunca en la ruta |
| **C2** | `LibrarySavesController`: superposición optimista por entidad, vuelta atrás con aviso **sólo del cambio fallido**, resumen con ajuste optimista, escrituras en vuelo ganan a relecturas, invalidación al cerrar sesión | C | C1 | like con fallo del servidor restaura `false` y muestra el aviso; relectura con escritura en vuelo no la pisa; logout vacía |
| **C3** | **T1:** corazón del reproductor, mini, barra y panel sobre C2 + `contains` al cambiar de pista; aviso en el mini; sin corazón activo para un `Track` externo | C | C2 | widget: pulsar el corazón con una pista real llama al repositorio (roja hoy: escribe en el set local — **es la confirmación de T1**) |
| **C4** | Filas: `like`/`unlike` y corazón de escritorio sólo con `like` en `available_actions`; punto móvil por override/`userState`; «Like» en el `⋯` móvil; `detail_scaffold` al controlador | C | C2 | fila sin `like` no ofrece la acción ni pinta corazón |
| **C5** | `PlaybackContextKind.likedSongs` y `RecentContextKind.likedSongs` (dominio + envío en el outbox, sin id) | C | — | el outbox serializa `{"kind":"liked_songs"}` sin `id` |
| **C6** | Liked Songs (móvil y pestaña de escritorio): todas las páginas, vistas locales recordadas, Play/Shuffle con contexto `liked_songs` («Playing from Liked Songs»), filas sin audio con Download, vacío del móvil en las dos shells (D-198) | C | C4, C5 | ordenar por título no cambia el orden recibido; `playTrack` recibe contexto `liked_songs`; vista recordada tras reiniciar el controlador; la pestaña de escritorio vacía pinta el vacío |
| **C7** | Sondeo de descargas en Liked (§2.5: sólo páginas con filas vivas, mismo cursor, actualiza por `item_id`) | C | C6 | fila `downloading` pasa a `available` tras el sondeo; sin filas vivas no hay temporizador |
| **C8** | Save album real en la página de álbum (dos shells) por `available_actions`/`user_state` | C | C2 | sin `save_album` el botón no aparece; fallo ⇒ vuelve a «Save» |
| **C9** | Follow real en la página de artista (dos shells) | C | C8 | ídem con `follow_artist` |
| **C10** | Índice Albums (móvil) y pestaña Albums (escritorio): listado real, vistas recientes / A-Z / por artista recordadas, vacío | C | C2 | «por artista» ordena por `primary_artist.name` y luego título |
| **C11** | Índice Artists (móvil) y pestaña Artists (escritorio): tarjeta nombre + «N albums» | C | C10 | tarjeta muestra `album_count` del servidor |
| **C12** | Hub móvil: contadores del resumen y «Recently added» (D-191); perfil móvil y de escritorio con `liked_tracks` (D-197) | C | C11 | la mezcla ordena por fecha entre tipos y no incluye pistas sueltas; el perfil muestra la cifra del resumen, no la del set local |
| **C13** | Retirar «Catalogue» (D-189) en las dos shells: fila del hub, navegación de escritorio, ruta | C | C12 | la ruta de Catalogue ya no existe en el enrutador |
| **C14** | Home de escritorio (D-190): accesos Liked (contador real) + playlists + álbumes guardados reales | C | C13 | sin guardados no hay tarjetas de álbum simuladas |
| **C15** | Tarjeta Liked Songs en «Recently played» de Home (dos shells) y «Open» de la cola con contexto Liked: abren Liked Songs real (D-196) | C | C6, C14 | tarjeta `liked_songs` abre la pantalla/pestaña Liked; un `kind` desconocido se ignora sin romper el estante |
| **C16** | Retirar el atrezo (§2.5): mutadores, sets y contadores de `LibraryState` y sus lectores restantes (cola, descargas, Home móvil, `track_items`, ajustes de escritorio, pantallas simuladas según su regla) | C | C15 | `grep` de `toggleLike|likedTrackIds|savedAlbumIds|followedArtistIds` en `lib/` vacío; batería entera verde |
| **R** | Revisión + auditoría sobre el diff (§4.1), reconstruir `api` y `worker` en Docker, verificación extremo a extremo y paquete de prueba con las desviaciones de §6.2 | — | todo | `milestone-gates.md` |

**Orden** (ajustado por el orquestador, 2026-10-18). Servidor: S1 → **S12 →
S13** → S2 → S3 → **S4a → S4b** → S5 → S6 → S7 → **T1** → S8 → S9 → S10 → S11
→ **T2** → **T3**. Cliente: C1 → C2 → **C3** → C4 → C5 → C6 → C7 → C8 → C9 →
C10 → C11 → C12 → C13 → C14 → C15 → C16. Los dos carriles van **a la vez**;
las T son pausas en los dos. C3 va pronto porque T1 es el defecto que el owner
ya puede ver hoy. **S12 y S13 van justo después de S1** (la `0028` sólo
depende de la `0027`, y `track_count` se cuenta directamente sobre la tabla
de likes): así C5 y C6 no esperan al final del carril del servidor. **C5 no se
comita antes que S12**: S12 mide qué responde hoy `POST /me/listens` a un
`kind` desconocido (por ítem `rejected` o 422 del lote entero); si fuera 422
del lote, un cliente con C5 contra un servidor sin S12 dejaría el outbox
reintentando para siempre y bloquearía todas las escuchas detrás. C8/C9
esperan a S10, y C15 a S13, sólo para la verificación de R.

**S4 partida en dos** (presupuesto de turnos, `agent-boundaries.md`): **S4a**
= cargador de `user_state` (una consulta por página con `ANY(:ids)`), firma de
la fila con `user_state` obligatorio y la ruta de catálogo (álbum) con su tabla
unitaria; **S4b** = las otras cuatro rutas (búsqueda, playlist, historial,
recently-played). Prueba de cada una: la fila de una pista likeada por el
solicitante sale `is_liked: true` y la de otro usuario `false`.

**S6, hecho ya medido:** el cargador de metadatos de la playlist de M9
**descarta en silencio** una pista que dejó de ser visible; en Liked eso
haría desaparecer un like. El encargo de S6 debe decidir y probar qué muestra
la fila de una pista likeada que dejó de verse (la spec dice que **sigue** en
la página).

**Las delicadas:** S4 (el argumento obligatorio y una consulta por página: un
`user_state` olvidado o un N+1 son silenciosos), S5 (idempotencia sin oráculo
y la cláusula nueva del predicado de M9, que cambia también qué se puede añadir
a una playlist), S6 (el cargador de metadatos: el de la búsqueda descarta en
silencio lo invisible), S13 (`_context_key` manda hoy lo desconocido al álbum),
C2 (la superposición optimista frente a relecturas y sondeos: un GET que pisa
una escritura en vuelo hace parpadear el corazón) y C7 (sondeo de una lista
paginada).

**Nota para T1/T2/T3:** las FK hacia `track`/`album`/`artist` son `RESTRICT`:
los fixtures limpian con el rol propietario o con el `TRUNCATE` del bootstrap.

## 4. Lo que cierra M10

- El owner da like a una canción desde el reproductor, el mini, la barra y el
  panel (aviso en todos) y desde el `⋯` del móvil y el corazón de la fila de
  escritorio; la ve arriba de Liked Songs en las dos shells, y sigue ahí tras
  reiniciar la app y en el otro dispositivo al abrir Liked.
- Da like a una canción del servidor **sin audio**: sale en Liked con su estado;
  tocarla ofrece la descarga; al descargar, la fila pasa a disponible **sin
  salir de Liked**. Un resultado de YouTube Music **no** tiene corazón.
- Ordena Liked por título, artista, álbum y fecha; la vista se recuerda; Play y
  Shuffle funcionan, con «Playing from Liked Songs»; Liked Songs aparece en
  «Recently played» y la tarjeta la abre.
- La pestaña Liked vacía de escritorio enseña el mismo vacío que el móvil.
- Guarda y quita un álbum, y sigue y deja de seguir a un artista; aparecen en
  los índices/pestañas con sus órdenes y en «Recently added»; el Home de
  escritorio muestra Liked y los álbumes guardados.
- Guardar un álbum no da like a sus canciones, ni un like guarda el álbum.
- Los contadores del hub y la cifra del perfil son los del servidor;
  «Catalogue» no aparece en ninguna shell.
- Con el servidor caído, el corazón vuelve atrás y avisa.
- Un segundo usuario no ve nada del primero, ni el administrador; borrar un
  usuario se lleva sus likes, guardados y seguidos.
- Todas las piezas con su prueba vista en rojo; revisión y auditoría sobre el
  diff entregado **antes** del paquete.

### 4.1 Lista que la revisión y la auditoría deben nombrar

1. **Privilegios**: `SELECT, INSERT, DELETE` sin `UPDATE` en las tres tablas;
   la prueba de T1/T2 que borra un usuario con el rol `app`.
2. **Permisos**: lectura con sesión; escritura con `library.manage.own`; ningún
   permiso nuevo; acciones `like`/`save_album`/`follow_artist` atadas a él.
3. **404 uniforme** para inexistente, no visible y fusionada (código, cuerpo,
   una consulta); `contains` sólo lee likes propios.
4. **Ids sólo en la query**, nunca en la ruta ni en logs propios.
5. **Idempotencia**: `PUT` repetido no cambia la fecha; `DELETE` ausente 204;
   concurrencia del mismo par sin error ni duplicado.
6. **Visibilidad al escribir** (D-186/D-188/D-193): mismo predicado que
   `is_track_addable_by_user` (con la cláusula nueva y el aviso H1),
   `artist_visible_sql` y la existencia del álbum (Q4, §2.2.3); ninguna fila
   externa anuncia `like`. **Nunca al leer**: Liked, los listados y `contains`
   muestran lo propio aunque haya dejado de verse.
7. **`user_state`**: argumento obligatorio, una consulta por página, siempre del
   solicitante; semántica de `added_at` e `in_library` como §2.2.4.
8. **Cursor**: movido a `platform` sin cambio de formato; sólo desplaza dentro
   de los datos propios.
9. **`RESTRICT`** hacia la entidad y la regla del merge de §2.7, anotada para M24.
10. **Admin, auditoría y logs**: nada lee ni cuenta las tres tablas.
11. **Registro**: las tres tablas en `USER_SCOPED_TABLES` y en el `TRUNCATE`.
12. **Contexto `liked_songs`**: tupla literal y CHECK de coherencia (sin ids);
    `parse_context` rechaza un `id`; `recently-played` no lo manda al álbum.
13. **Cliente**: estado invalidado al cerrar sesión; vuelta atrás sólo del
    cambio fallido; relecturas y sondeo no pisan escrituras en vuelo; el
    cliente obedece `available_actions` (filas y páginas); ninguna clave libre
    nueva en el almacén de credenciales; ni rastro del atrezo (C16).
14. **Aplazamientos explícitos**: `download_summary` y Download all en Liked
    (M14), tiempo real (M19).

## 5. Fuera, y por qué

- Sincronización con loved de Last.fm: M21/M22 (D-44, ADR-0012); su tabla de
  estado de sincronización va aparte (§2.1).
- «Auto-download liked songs» y «Keep liked songs on the phone»: D-38, D-04.
- Descargar Liked en lote, `download_summary`: M14.
- Avisos/novedades de artistas seguidos y su uso como señal: M23 (D-12, D-194).
- Tiempo real entre dispositivos: M19 (`library.changed`).
- Acciones en lote («Like all songs» de un álbum): Spotify las retiró
  (research §2); ninguna pantalla las pide.
- Filtros por género/estado de ánimo y «Make this a playlist» de Spotify
  (research §1): ninguna pantalla los pide.
- Merge de pistas: M24 (regla en §2.7).
- Filtro de visibilidad en la página de álbum: no hace falta hoy (Q4, §2.2.3).

## 6. Preguntas y desviaciones

### 6.1 Respuestas del owner (2026-10-17)

- **Q1 ⇒ D-196**: Liked Songs sale en «Recently played». Contexto de escucha
  `liked_songs` (§2.3); piezas **S12**, **S13**, **T3**, **C5** y **C15**.
- **Q2 ⇒ D-197**: la cifra del perfil es la de likes reales del resumen
  (§2.2.1); va en **C12**.
- **Q3 ⇒ D-198**: el vacío de Liked del móvil también en la pestaña de
  escritorio; va en **C6**.
- **Q4 (técnica, cerrada aquí):** no existen álbumes materializados por la
  navegación de un usuario; guardar comprueba lo mismo que la página (§2.2.3).

No quedan preguntas abiertas para el owner.

**Nota para el paquete (orquestador):** sin «Catalogue» (D-189), el camino a
un álbum del catálogo con canciones sin audio —necesario para probar D-186 y
Save album— es la página del álbum de una canción escuchada (Recently played,
History o «Go to album»), o la búsqueda. Un álbum sembrado sin ninguna
descarga sólo se alcanza buscando. El paquete debe guiar al owner por ahí y
comprobar que la tarjeta de Recently played abre la página real
(`CatalogController.albumRoute`, lección de M8).

### 6.2 Desviaciones y propuestas propias a enseñar en el paquete

1. Play y Shuffle en Liked (D-187; el prototipo no los tiene).
2. Orden de Liked: lo último arriba (D-187; el prototipo añade al final).
3. Corazón en vez del «+» de Spotify (D-185).
4. Aviso de vuelta atrás: «Couldn't update your library. Try again.» (propio).
5. Textos «Save»/«Saved» y «Follow»/«Following» (convención de Spotify,
   revisables).
6. «Recently added» con artistas y playlists, no sólo álbumes (D-191).
7. «Catalogue» retirado sin sustituto hasta el Home real (D-189; riesgo del
   usuario nuevo).
8. Liked Songs en «Recently played», aunque se tenga 0 likes (D-196; propio lo
   de los 0 likes).
9. Vacío de Liked del móvil también en escritorio (D-198; el prototipo de
   escritorio no tiene).
10. Volver a dar like no sube la canción en Liked (idempotencia; Spotify lo
    hace igual con `added_at`).

## 7. Externos en biblioteca (D-199, D-200)

Añadido al probar M10 (D-201). Diseño completo en
[`m10-external-library.md`](m10-external-library.md): seguir a un artista de
YouTube Music como acceso directo vivo y guardar un álbum de YouTube Music
importándolo al catálogo. Follow/Save sólo en la cabecera de la página (D-203).
La identidad de artista (id exacto de YouTube Music y MBID de MusicBrainz) está en ADR-0025; la investigación, en
(`docs/discovery/artist-identity-research.md`).

**M10 APROBADO por el owner el 2026-10-19** sobre `f8dfee4` (cierre en `docs/quality/milestones.md`).
