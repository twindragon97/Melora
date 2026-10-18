# M10 §7 — Externos en biblioteca (D-199, D-200, D-203 a D-206)

Anexo de `m10-saves.md` (se lee como su §7; va en fichero aparte porque el
diseño se escribió sin herramienta de edición y reescribir el original entero
era arriesgar su contenido). Decisiones del owner: D-199 a D-206 en
`docs/discovery/open-questions.md`. Enmienda ADR-0024 (§7.9), propone
**ADR-0025** (identidad de artista y MusicBrainz) y se apoya en ADR-0020
§1.2/§4.2 y ADR-0021 §1. Investigación de identidad:
`docs/discovery/artist-identity-research.md`.

## 7.1 Lo que se midió al escribir el anexo

- **No existe ningún mapeo proveedor ↔ catálogo para álbumes ni artistas.** La
  única identidad de proveedor guardada es `track_recording.video_id`
  (`0011_matching.py`, `ON CONFLICT (video_id)` en
  `catalog/search_result_materialization.py` L63-67). `ArtistRef.provider_id`
  existe pero, por ADR-0001, hoy no decide nada (`providers/catalog.py` L66-69).
- **El catálogo reutiliza artistas sólo por nombre normalizado**
  (`find_reusable_artist`, llamado en `search_result_materialization.py`
  L124-126). D-206 lo prohíbe.
- **`melora_app` sólo puede insertar en `artist`, `track` y `track_artist`**
  (`0022_catalog_materialization_insert.py`). `album` y `album_track` sólo
  tienen `SELECT` (`0006_catalog.py` L331-333).
- `album`: `release_date date NULL`, `release_type` ∈ `album|single|ep|compilation`,
  `edition` ∈ `standard|…`, `total_tracks int NULL`, `primary_artist_id`
  `RESTRICT`. `album_track (album_id, track_id)` PK, `ux_album_track_position
  (album_id, disc_no, track_no)`, `CASCADE` a los dos lados.
- `track.duration_ms_canonical` es `NOT NULL`; `CandidateTrack.duration_s` puede
  ser `None` (`providers/catalog.py` L79-83).
- `AlbumDetail` trae `browse_id`, `title`, `artists: ArtistRef[]` (con
  `provider_id`), `year`, `tracks: CandidateTrack[]` (con `artists`,
  `video_type`, `duration_s`, `track_number`) y `audio_playlist_id`. Por
  ADR-0021 §1, `fetch_album` ya sustituye los OMV por su ATV cuando existe.
- `ALLOWED_VIDEO_TYPES = {ATV, OMV}`, pero `plan_materialization` rechaza OMV
  (`VideoNotAudioError`, D-162): al clic sólo llega ATV.
- **Ids de artista medidos** (research §1.3b): el `browseId` que se sigue =
  `artists[].id` de filas de canción (8/8) y videoclip oficial (3/3) =
  `get_song(video_id).videoDetails.channelId` **sólo en ATV** (8/8; OMV 0/3,
  que necesita una llamada a `get_watch_playlist`). UGC no mapea.
  `get_artist(browseId).channelId` nunca coincide (0/8): no se usa.
- Base de desarrollo: AC/DC 6/6 pistas con `video_id`, Avantasia 6/7, Led
  Zeppelin 1/3, Queen 0/1, «Artista Que No Existe» 0/1: el relleno sirve para
  tres artistas.
- `ArtistPage` / `ExternalArtistRef`: **sin artwork** (Q8).
- `materialize_search_result` exige `SongDetails`, aplica el tope diario de
  **descargas desde búsqueda** y audita «el usuario confirmó una descarga». No
  sirve tal cual para importar un álbum.
- `POST /me/downloads/search-result` exige `downloads.request`
  (`search_result_download.py` L89). Las escrituras de M10, `library.manage.own`.
- El cursor de `platform/pagination.py` codifica `(datetime, uuid)`.
- `_CONFIDENCE = ("asserted", "matched_auto", "matched_manual")` (`0011` L81).
- Las páginas externas validan `browse_id` con `is_album_browse_id` /
  `is_artist_browse_id` antes de llamar al proveedor y comparten el limitador
  de `ExternalSearchService`.
- Cliente: `ExternalAlbumScreen`, `ExternalArtistScreen` (`features/search/`),
  rutas `Routes.externalAlbum/externalArtist` en los dos routers.

## 7.2 Modelo de datos

### 7.2.1 Migración `0029_external_library` (pieza S14)

**`followed_external_artist`** (estado privado, módulo Library):

| Columna | Tipo |
|---|---|
| `id` | `uuid NOT NULL UNIQUE` (generado por la aplicación; desempate del cursor, para reutilizar `encode_cursor` sin cambiar su formato) |
| `user_id` | `uuid NOT NULL` → `app_user(id)` **`ON DELETE CASCADE`** |
| `provider` | `text NOT NULL`, `CHECK (provider IN ('youtube_music'))` — tupla literal `_EXTERNAL_PROVIDERS` |
| `browse_id` | `text NOT NULL`, `CHECK (char_length(browse_id) BETWEEN 1 AND 64)` (la forma la valida la aplicación con `is_artist_browse_id`) |
| `name` | `text NOT NULL`, `CHECK (char_length(name) BETWEEN 1 AND 500)` — foto del nombre al seguir |
| `followed_at` | `timestamptz NOT NULL DEFAULT now()` |

- PK `(user_id, provider, browse_id)`. Índice
  `ix_followed_external_artist_user_followed (user_id, followed_at DESC, id DESC)`.
- Sin artwork (Q8). Sin `UPDATE`. `melora_app`: `SELECT, INSERT, DELETE`.
  Worker: nada (no lee estado privado).
- `USER_SCOPED_TABLES` y el `TRUNCATE` de `test_owner_bootstrap.py`.

**`album_provider_ref`** (catálogo compartido): `album_id uuid PRIMARY KEY` →
`album(id)` `ON DELETE CASCADE` (precedente `track_recording`), `provider`,
`browse_id`, `first_seen_at`; `UNIQUE (provider, browse_id)` = clave de
deduplicación. Sin `user_id`. `melora_app`: `SELECT, INSERT`.

**`GRANT INSERT ON album, album_track TO melora_app`** (sólo `INSERT`, razón de
`0022`). `downgrade` lo retira y borra las dos tablas. Batería entera.

### 7.2.2 Migración `0030_artist_identity` (pieza S21, ADR-0025)

**`artist_provider_ref`** (catálogo compartido, módulo Catalog):

| Columna | Tipo |
|---|---|
| `artist_id` | `uuid NOT NULL` → `artist(id)` `ON DELETE CASCADE` |
| `provider` | `text NOT NULL`, `CHECK (provider IN ('youtube_music', 'musicbrainz'))` — tupla literal `_ARTIST_REF_PROVIDERS` |
| `external_id` | `text NOT NULL`, `CHECK (char_length(external_id) BETWEEN 1 AND 64)` |
| `confidence` | `text NOT NULL`, `CHECK IN ('provider_declared', 'musicbrainz_url', 'musicbrainz_search', 'matched_manual')` — tupla literal |
| `first_seen_at` | `timestamptz NOT NULL DEFAULT now()` |

- PK `(provider, external_id)`: un canal o un MBID es de **un** artista; un
  artista puede tener varios canales (Topic, OAC, Vevo: research §1.3).
- `ux_artist_provider_ref_one_mbid ON (artist_id) WHERE provider = 'musicbrainz'`.
- Índice `(artist_id)`.
- `melora_app` y `melora_worker`: `SELECT, INSERT`; nadie `UPDATE`/`DELETE`.

**Por qué tabla y no `artist.mbid`:** la columna exigiría `UPDATE` sobre
`artist` (hoy el rol de la API sólo inserta) para rellenarla después, no expresa
varios canales por artista y obligaría al worker a escribir en `artist`. La
tabla es sólo inserción y tiene la misma forma que `album_provider_ref`.

**`musicbrainz_lookup`** (cola y caché pública, sin usuario):

| Columna | Tipo |
|---|---|
| `channel_id` | `text PRIMARY KEY` (un `browse_id`/`channelId` de YTM) |
| `status` | `text NOT NULL`, `CHECK IN ('pending', 'resolved', 'none', 'failed')` |
| `mbid` | `uuid NULL` (sólo con `resolved`) |
| `attempts` | `int NOT NULL DEFAULT 0` |
| `next_attempt_at` | `timestamptz NOT NULL DEFAULT now()` |
| `checked_at` | `timestamptz NULL` |

- `melora_app`: `SELECT, INSERT` (encola con `ON CONFLICT DO NOTHING`).
  `melora_worker`: `SELECT, UPDATE`.
- Índice `(status, next_attempt_at)` para el sondeo.

`downgrade` borra las dos tablas. Batería entera.

## 7.3 Seguir a un artista externo (D-199)

**Dos listados, mezcla en el cliente.** Un cursor común exigiría cambiar el
formato de S2 y `GET /me/library/artists` tendría filas con `artist.id` nulo.

```
PUT    /api/v1/me/library/external-artists?browse_id=<id>   -> 200 {"followed_at": "…"}
DELETE /api/v1/me/library/external-artists?browse_id=<id>   -> 204
GET    /api/v1/me/library/external-artists?limit=&cursor=
-> 200 {"items": [{"followed_at": "…",
                   "artist": {"provider": "youtube_music", "browse_id": "…", "name": "…",
                              "catalog_artist_id": null | "<uuid>"}}],
        "next_cursor": null | "…"}
```

- Reglas de §2.2: lectura con sesión; escritura con `library.manage.own`;
  `user_id` del token; `browse_id` **en la query**; sin cuerpo (413); limitador
  de escritura (429); sin `audit_event`; sin logs con el `browse_id`.
- `browse_id` fuera de `is_artist_browse_id` ⇒ 422 **sin proveedor**.
- `PUT` ya seguido ⇒ 200 con la fecha original, sin proveedor.
- `PUT` nuevo ⇒ el servidor lee el nombre del proveedor (`fetch_artist`, mismo
  limitador y cupo). Limitado ⇒ **429** `external.rate_limited` con
  `Retry-After`; inexistente/caído/roto ⇒ **503** `provider_unavailable`. Nada
  escrito. Tras insertar, **encola** el `browse_id` en `musicbrainz_lookup`
  (sólo el id público; la cola no sabe quién sigue a quién).
- Listado `(followed_at DESC, id DESC)`, `limit` 50/200, cursor sin cambios.
  `catalog_artist_id` = identidad resuelta (§7.3b), una consulta por página.
- **Página externa de artista** gana `user_state {is_followed, followed_at}` y
  `available_actions: ["follow_artist"]` (con `library.manage.own`).
  `is_followed` es **por identidad** (§7.3b).

## 7.3b Identidad de artista (D-204, D-205, D-206; ADR-0025)

**Regla: id exacto primero, MBID segundo, nunca el nombre solo ni el parecido.
Lo no confirmado es un artista nuevo.**

**Reutilizar un artista al crear catálogo (sustituye a `find_reusable_artist`).**
Una función del módulo Catalog, `resolve_artist_for_insert(connection,
youtube_music_id, name)`:

1. Con id de YTM: el artista de `artist_provider_ref ('youtube_music', id)`. Si
   no existe: **artista nuevo** + su referencia (`provider_declared`) en la
   misma transacción, con el `ON CONFLICT … RETURNING` + «perdí la carrera ⇒
   deshacer y repetir» que ya usa la materialización. Encola el id en
   `musicbrainz_lookup`.
2. Sin id: **artista nuevo** sin referencia. Nunca se reutiliza por nombre.
3. `find_reusable_artist` desaparece (un `grep` lo confirma); la AT nueva
   prohíbe una consulta por `name_normalized` en el camino de alta.

**De dónde sale el id:**

- **Clic de descarga:** sólo llega ATV, así que el id es
  `get_song.videoDetails.channelId`: el adaptador lo traduce en
  `SongDetails.channel_id` (`None` si falta o no pasa `is_artist_browse_id`;
  nunca inventado). Si algún día se admite OMV en el clic, el id sale de una
  llamada a `get_watch_playlist(video_id)` (`artists[0].id`), fuera de la
  transacción; un UGC no da id. Hoy no aplica (D-162) y no se construye.
- **Importación de álbum (§7.4):** `AlbumDetail.artists[0].provider_id` para el
  artista del álbum; `CandidateTrack.artists[0].provider_id` por pista. Mismas
  validaciones.
- **Relleno de lo existente:** orden `melora artists backfill-provider-ids
  [--limit N] [--dry-run]`. Para cada artista **sin** referencia de YTM y con
  alguna pista con `track_recording`: una llamada `get_song` sobre una de sus
  grabaciones ATV (si no tiene ATV, `get_watch_playlist`), inserta la
  referencia (`provider_declared`) y encola el MBID. Idempotente, acotada por
  `--limit`, con el ritmo del proveedor; informa cuántos rellenó, cuántos sin
  grabación y cuántos conflictos (un canal ya de otro artista: no se toca).
  En desarrollo resuelve AC/DC, Avantasia y Led Zeppelin. **Se ejecuta antes**
  de desplegar el cambio de `find_reusable_artist`, para que las descargas
  siguientes reutilicen en vez de duplicar.

**MusicBrainz: en el worker, nunca en la petición.** Motivo: ~1 petición/s
**por IP**, compartida por todos los usuarios, y 503 a todo si se supera; en
la petición, una ráfaga de clics la bloquearía.

- **Adaptador** `providers/musicbrainz.py` detrás de un `Protocol`, como el de
  YTM: `artist_for_channel(channel_id) -> MbidResult` con
  `GET https://musicbrainz.org/ws/2/url?resource=https://music.youtube.com/channel/<id>&resource=https://www.youtube.com/channel/<id>&inc=artist-rels&fmt=json`.
  Un único MBID distinto entre las relaciones artista→URL ⇒ `resolved`; cero ⇒
  `none`; varios ⇒ `none` (ambiguo, no se elige). Respuesta rota ⇒ error de
  proveedor, nunca «vacío».
- **`User-Agent`** `Melora/<versión> ( <contacto> )`, contacto en el ajuste del
  operador `musicbrainz_contact`. **Sin ajuste, la capa está apagada**: nadie
  llama a MusicBrainz, la cola queda `pending` y el arranque lo avisa una vez.
  Nunca un contacto fijo en el repositorio.
- **Trabajo** en el worker: un único consumidor global (bloqueo consultivo de
  Postgres) toma filas `pending|failed` con `next_attempt_at <= now()` (`FOR
  UPDATE SKIP LOCKED`), **≤ 1 petición/s**; 503/429/red ⇒ `failed`, espera
  exponencial respetando `Retry-After`, tope de intentos (después `none`).
  Caché: `resolved` permanente; `none` caduca a los 30 días (vuelve a
  `pending`).
- **Con un MBID resuelto** y el canal en `artist_provider_ref` de un artista A:
  `INSERT ('musicbrainz', mbid) → A` (`musicbrainz_url`, `ON CONFLICT DO
  NOTHING`). Si el MBID ya es de **otro** artista B, **no se fusiona** (no hay
  merge de artistas hasta M24): se cuenta en el log del trabajo **sin ids** y la
  lectura de abajo ya los trata como uno cuando hay un seguido externo por
  medio.

**Sin id de YTM: resolución por nombre con datos verificables** (D-206). Sólo
para la **importación de Spotify**, que da nombres y no ids, y que corre como
trabajo: allí, **antes** de crear el artista, búsqueda de artistas de
MusicBrainz por nombre o alias exacto normalizado y filtro por pruebas:
grabación o disco del candidato con el título de pista o álbum que trae la
importación (**propuesta propia**: es dato CC0 y lo único que la importación
seguro trae), y `type`, `area`, `life-span` y etiquetas frente a los géneros de
la fuente cuando la fuente los dé. Las **etiquetas y asociaciones de género son
CC BY-NC-SA 3.0**: se comparan **en memoria** y no se guardan ni se sirven. Se
acepta sólo si sobrevive **un** candidato con al menos una prueba distinta del
nombre; si su MBID ya es de un artista, se reutiliza; si no, artista nuevo (con
su MBID, `musicbrainz_search`). **M10 no lo construye**: no existe aún la
importación; queda fijado en ADR-0025 §6.

**Identidad al leer (D-205).** Un artista externo seguido (`browse_id`) **es**
el artista A del catálogo si:

1. `artist_provider_ref ('youtube_music', browse_id) → A`, o
2. `musicbrainz_lookup(browse_id).mbid = m` y `artist_provider_ref
   ('musicbrainz', m) → A`.

La consulta vive en el módulo Catalog (`resolve_catalog_artists(browse_ids) ->
{browse_id: artist_id}`), una por página; las rutas de Library componen
(Library no une con tablas del catálogo, §2.2.4).

**Seguir es por identidad:**

- `is_followed` (página externa o de catálogo) = existe `followed_artist` del
  artista resuelto **o** `followed_external_artist` de cualquiera de sus
  canales seguidos.
- Dejar de seguir desde cualquiera de las dos páginas borra **las dos**
  relaciones de esa identidad en la misma transacción; si no, la tarjeta
  «volvería» con la otra.
- **Resumen:** `followed_artists` = seguidos del catálogo;
  `followed_external_artists` = seguidos externos cuya identidad **no** es un
  artista que el usuario ya sigue en el catálogo (`NOT EXISTS`). El cliente
  suma los dos: no hay doble cuenta.

**MusicBrainz caído, apagado o sin datos:** no se resuelve nada nuevo, **nada
se fusiona** y se ven las dos tarjetas (la del catálogo y la externa con su
distintivo). La regla 1 (id exacto) sigue funcionando sin MusicBrainz.

## 7.4 Guardar un álbum externo: importación (D-200)

```
PUT /api/v1/me/library/albums/external?browse_id=<id>
-> 200 {"album_id": "<uuid>", "saved_at": "…"}
```

Ruta propia (errores, limitadores y permisos distintos; el contrato de §2.2
queda intacto). **Quitar** es el `DELETE /me/library/albums?id=` de siempre;
el álbum se queda en el catálogo.

**Permisos:** `library.manage.own` **y** `downloads.request` (el que ya protege
la otra escritura de usuario sobre el catálogo, ADR-0020). Sin permisos nuevos.

**Síncrono, sin job:** una llamada al proveedor y una transacción acotada.
(MusicBrainz no entra aquí: sólo se encola.)

**Flujo, cortando sin escribir hasta el paso 7:**

1. `browse_id` fuera de `is_album_browse_id` ⇒ 422, sin proveedor.
2. Limitador de escritura ⇒ 429.
3. `album_provider_ref` ya tiene el `browse_id` ⇒ guardar ese `album_id`
   (saltar a 8), sin proveedor ni tope.
4. Tope diario por usuario (leído; `album_import_daily_cap`, 20) sobre sus
   eventos `catalog.album_import.created` ⇒ forma de
   `SearchResultDailyCapReachedError`, código `catalog.album_import_daily_cap`.
5. Proveedor fuera de transacción: limitado ⇒ 429 `external.rate_limited`; sin
   álbum ⇒ 503 `provider_unavailable`.
6. Plan puro: pista importable = ATV (no OMV, D-162), duración válida, título y
   artista; las demás **se omiten** (álbum parcial). `video_id` repetido una
   vez. Ninguna importable, sin artista o más de `album_import_max_tracks` (200)
   ⇒ 422 `library.album_not_importable`.
7. **Una transacción, sin red dentro**, importador nuevo
   `melora/catalog/album_import.py` (no `materialize_search_result`):
   1. Repetir el tope dentro.
   2. Artista del álbum con `resolve_artist_for_insert` (§7.3b) y su
      `provider_id`.
   3. `INSERT album` (`release_type 'album'`, `edition 'standard'`,
      `release_date NULL`, `total_tracks` del proveedor).
   4. Por pista: `track_recording` con su `video_id` ⇒ reutilizar
      (`resolve_live_track_id`); si no ⇒ artista con `resolve_artist_for_insert`,
      `track`, `track_artist`, `track_recording` (`matched_manual`, como RS de
      ADR-0020 §1). `album_track` con `disc_no 1`, `track_no` = posición del
      proveedor. Deduplicar también por **`track_id` resuelto** (dos `video_id`
      que llevan a la misma pista violarían la PK de `album_track`).
   5. `INSERT album_provider_ref … ON CONFLICT DO NOTHING RETURNING`.
   6. Auditoría `catalog.album_import.created` (valor nuevo de `AuditAction`).
   - **Carrera** (mapeo, grabación o referencia de artista con `RETURNING`
     vacío): deshacer todo y **repetir el paso 7 una vez** sin proveedor; la
     fila ganadora ya es visible y se reutiliza.
8. Guardar con el `PUT` idempotente de `saved_album`, en su propia transacción.

Las pistas quedan **sin audio** con `download` (D-186); `track_recording`
permite descargarlas después.

**Q4** («ningún camino de usuario crea álbumes») deja de ser cierta; su
conclusión sigue (la página de álbum no filtra; guardar comprueba existencia).

**Álbum ya importado:** la página externa de álbum gana `album_id` y
`available_actions: ["save_album"]` (con los dos permisos); las filas externas
de álbum (búsqueda y página de artista) ganan `album_id` con una consulta por
respuesta. No se filtran.

## 7.5 Cliente

> Desde M10 v2 las tarjetas de Library → Artists abren la página viva a través del resolutor de la ruta de artista del catálogo: `m10-v2-as-built.md` §7.

- **Repositorio/controlador:** métodos de §7.3/§7.4; errores
  `providerUnavailable`, `providerRateLimited`, `importCapReached`,
  `notImportable`; mapa optimista propio por `browse_id`; importar **no** es
  optimista («Saving…» deshabilitado, texto propio); resumen sumado; se invalida
  al cerrar sesión.
- **D-203: Follow/Save sólo en la cabecera de la página** externa (dos shells),
  según `available_actions`. Las filas de búsqueda no cambian, salvo que una
  fila de álbum con `album_id` abre la página del catálogo.
- **Página externa de álbum:** con `album_id` ⇒ sustituir la ruta por la del
  catálogo. Si no, Save; al 200, aviso «Added to Your Library» (Spotify, foros;
  revisable) y sustitución de la ruta. Errores: aviso genérico de §2.4; tope
  («You've reached today's limit for adding albums.») y no importable («This
  album can't be added.»), propios.
- **Library → Artists (D-205), dos shells:** carga los dos listados enteros.
  Una fila externa con `catalog_artist_id` igual a un artista seguido del
  catálogo se funde con él en **una** tarjeta: nombre del catálogo, abre
  **la página viva de YTM** (`Routes.externalArtist(browseId)`); fecha para
  «Recientes» = la más reciente de las dos (propio). Externa sin pareja: nombre
  y «Artist», abre la página viva. Del catálogo sin pareja: como §2.5.
  «Recently added» usa la misma fusión.
- La página viva se pide al proveedor cada vez (D-199).

## 7.6 Seguridad y privacidad

- `browse_id` validado con la regla del proveedor antes de cualquier llamada o
  consulta; sólo en la query; nunca en logs propios; `CHECK` de longitud.
- Ningún texto del cliente se guarda: nombres e ids vienen del proveedor.
- **Lo importado y la identidad no llevan dueño:** `album`, `track`,
  `album_provider_ref`, `artist_provider_ref` y `musicbrainz_lookup` sin
  `user_id`. Encolar al seguir manda sólo el id público; el worker no lee
  `followed_external_artist`. Quién importó sólo vive en
  `catalog.album_import.created` (precedente de ADR-0020); guardar un álbum ya
  existente no audita.
- **Sólo salen ids públicos del servidor:** a MusicBrainz, el channel id de
  YTM (en forma de URL) y el `User-Agent` con el contacto del operador; nada del
  usuario. Contacto configurable, nunca en el repositorio.
- **Licencia:** MusicBrainz núcleo CC0 (MBID, relaciones, URL). Etiquetas y
  géneros de artista CC BY-NC-SA: sólo comparación en memoria, nada guardado.
  Servicio web libre para uso no comercial (servidor personal autoalojado).
- Límites: limitador de escritura; cupo del proveedor; tope diario de
  importaciones y de pistas por álbum; MusicBrainz ≤ 1/s con un consumidor.
- Privilegios: sólo `INSERT` en catálogo y referencias; el worker sólo
  `UPDATE` en `musicbrainz_lookup` e `INSERT` en `artist_provider_ref`.
- Ningún `/admin/*` lee `followed_external_artist`; borrar la cuenta la borra.

## 7.7 Pruebas que hay que añadir

Unitarias (con su pieza): plan del importador; `SongDetails.channel_id`
(`None` si falta o mal formado); `resolve_artist_for_insert` (id conocido ⇒
reutiliza; id nuevo ⇒ nuevo **aunque el nombre exista**; sin id ⇒ nuevo); AT
sin consulta por `name_normalized` en el alta; adaptador de MusicBrainz sobre
respuestas grabadas (uno, cero, varios MBID; respuesta rota ⇒ error; las dos
URL en una petición; `User-Agent` con el contacto del ajuste; sin ajuste no
llama); trabajo (ritmo, espera con `Retry-After`, caducidad del negativo,
conflicto de MBID sin fusionar); relleno (`--dry-run` no escribe, idempotente,
conflicto contado).

Integración (piezas T):
- Importaciones concurrentes del mismo álbum ⇒ un álbum, un mapeo; importación
  concurrente con un clic de una de sus pistas ⇒ una pista; dos `video_id` a la
  misma pista ⇒ una fila de `album_track`; fallo del proveedor o tope ⇒ cero
  filas; segundo usuario ⇒ mismo `album_id` sin proveedor ni evento.
- Dos homónimos con canales distintos ⇒ **dos** artistas; dos clics del mismo
  canal ⇒ uno.
- Seguir externo cuyo canal es de un artista seguido del catálogo ⇒ el listado
  trae `catalog_artist_id`, el resumen cuenta 1, dejar de seguir borra las dos.
- Identidad por MBID con MusicBrainz falso: canal externo y artista del
  catálogo con el mismo MBID ⇒ una identidad; MusicBrainz caído ⇒ dos.
- La cola no contiene ningún dato de usuario; B no ve ni borra lo de A; borrar
  un usuario con el rol `app` se lleva sus seguidos externos.
- `melora_app` no puede `UPDATE`/`DELETE` en `album`, `album_provider_ref` ni
  `artist_provider_ref`.

Cliente: seguir optimista con vuelta atrás; importar sustituye la ruta; fusión
de tarjetas por `catalog_artist_id` y que abre la página viva; contador sumado.

## 7.8 Piezas (una por encargo; reglas de §3)

| # | Pieza | Lado | Depende de |
|---|---|---|---|
| **S14** | Migración `0029_external_library` (§7.2.1) + registro + `TRUNCATE`; batería entera | S | — |
| **S21** | Migración `0030_artist_identity` (§7.2.2); batería entera | S | S14 |
| **S22** | Adaptador YTM: `SongDetails.channel_id` validado | S | S21 |
| **S23** | `resolve_artist_for_insert` + materialización del clic con referencia y encolado; fuera `find_reusable_artist` | S | S22 |
| **S24** | Orden de relleno `backfill-provider-ids` | S | S23 |
| **T6** | Integración S21-S24 (homónimos, carreras, relleno) | T | S24 |
| **S15** | Store de seguidos externos | S | T6 |
| **S16** | Rutas `external-artists` (nombre del proveedor, encolado) | S | S15 |
| **S25** | `resolve_catalog_artists` + seguir por identidad (unión, baja de las dos, resumen sin doble cuenta, `catalog_artist_id`, `is_followed` en las dos páginas) | S | S16 |
| **S17** | Página externa de artista con `user_state`/`available_actions` | S | S25 |
| **T4** | Integración S15-S17 + S25 | T | S17 |
| **S18** | Importador `album_import.py` (con `resolve_artist_for_insert`) | S | T4 |
| **S19** | Ruta `PUT /me/library/albums/external` | S | S18 |
| **S20** | `album_id` en página y filas externas de álbum; `save_album` | S | S19 |
| **T5** | Integración S18-S20 | T | S20 |
| **S26** | Adaptador MusicBrainz (`Protocol`, `User-Agent` del ajuste, apagado sin ajuste) | S | T5 |
| **S27** | Trabajo de resolución en el worker (consumidor único, ritmo, espera, caché, `INSERT` de MBID, conflicto sin fusionar) | S | S26 |
| **T7** | Integración S26-S27 con MusicBrainz falso (identidad por MBID, caído ⇒ dos tarjetas) | T | S27 |
| **C17** | Repositorio + doble | C | — |
| **C18** | Controlador | C | C17 |
| **C19** | Follow en la página externa de artista | C | C18 |
| **C20** | Save en la página externa de álbum + sustitución de ruta | C | C18 |
| **C21** | Library → Artists con fusión por identidad (D-205) + Recently added + contador | C | C18 |
| **R'** | Re-cierre: revisión y auditoría sobre este diff, reconstruir `api`/`worker`, ejecutar el relleno en desarrollo, paquete actualizado | — | todo |

Carriles servidor y cliente a la vez, como §3. S24 se ejecuta en desarrollo
antes de la primera descarga posterior a S23.

## 7.9 Enmienda de ADR-0024 (texto a insertar como §9)

> ### 9. Externos en biblioteca (D-199, D-200, D-203 a D-205; 2026-10-17)
>
> - **Seguir un artista de YouTube Music** es una cuarta relación privada,
>   `followed_external_artist (user_id, provider, browse_id, name, followed_at)`,
>   acceso directo a la página viva. Listado propio que el cliente mezcla con
>   el del catálogo. **Seguir es por identidad** (ADR-0025): si el canal es de
>   un artista del catálogo (id exacto de YTM o MBID común), hay una sola
>   tarjeta que abre la página viva, el estado es la unión de las dos
>   relaciones, dejar de seguir borra las dos y el resumen no cuenta dos veces.
>   Sin identidad confirmada se ven las dos.
> - **Guardar un álbum de YouTube Music lo importa** al catálogo compartido
>   (álbum + pistas sin audio + `track_recording`) y lo guarda como
>   `saved_album`. Identidad en `album_provider_ref`. `melora_app` gana
>   `INSERT` en `album` y `album_track` (extiende ADR-0020 §1.2); exige además
>   `downloads.request`. Auditado como `catalog.album_import.created` sólo al
>   crear.
> - Cumple el «Revisar si» de este ADR: un camino de usuario crea álbumes. La
>   página de álbum sigue sin filtro; guardar sigue comprobando existencia.
> - Migraciones `0029_external_library` y `0030_artist_identity`. Detalle:
>   `m10-external-library.md`.

## 7.10 Desviaciones a enseñar en el paquete

1. Álbum importado **parcial** si alguna pista no tiene duración o sólo existe
   como videoclip (propio).
2. Álbum importado sin fecha y siempre `album` `standard` (propio).
3. Nombre del artista externo: foto del momento de seguir; en la tarjeta
   fundida manda el nombre del catálogo.
4. Tarjeta externa sin pareja: «Artist», sin recuento ni foto.
5. Textos «Saving…», «Added to Your Library» y dos avisos de error (propios /
   foros, revisables).
6. Tarjeta fundida: fecha de «Recientes» = la más reciente de las dos (propio).
7. Puede haber **dos tarjetas** del mismo artista mientras MusicBrainz no lo
   confirme o si está apagado (sin `musicbrainz_contact`), y dos artistas del
   catálogo con el mismo nombre (homónimos, o uno antiguo sin grabación como
   Queen en desarrollo) hasta el merge de M24.

## 7.11 Preguntas al owner

- **P1 ⇒ D-204/D-205/D-206**: identidad por id exacto de YTM y MBID; una
  tarjeta que abre la página viva; nunca por nombre solo.
- **P2 ⇒ D-203**: Follow/Save sólo en la cabecera de la página.

Pendiente de confirmar por el owner (operador): **el contacto del
`User-Agent` de MusicBrainz** (`musicbrainz_contact`); sin él la capa MBID
queda apagada.

## 7.12 Enmienda (orquestador, 2026-10-17): una coincidencia confirmada también rellena la identidad

Hueco del diseño: §7 rellena `artist_provider_ref` en el clic de búsqueda, en la
importación de álbum y con la orden de relleno, pero **no** en el camino más
común, que es pulsar Download sobre una pista que ya estaba en el catálogo sin
audio. Ese camino confirma la grabación en
`matching/store.py:record_confirmed_match` (`INSERT INTO track_recording` con
precedencia por `confidence_rank`), y el candidato ya trae lo necesario
(`providers/catalog.py`: `TrackCandidate.artists[].provider_id` y `video_type`).
Sin esto, un artista sin grabaciones hoy (Queen en desarrollo) o cualquiera que
venga de una importación de Spotify no se identifica nunca salvo por un clic de
búsqueda.

Regla:

- Tras un `record_confirmed_match` que **quede en pie**, si el candidato es
  `MUSIC_VIDEO_TYPE_ATV` (§1.3b: sólo en ATV el id es fiable) y trae
  `artists[0].provider_id`, y el `primary_artist_id` de la pista **no** tiene
  aún referencia `youtube_music`, se inserta
  `(artist_id, 'youtube_music', provider_id)` con `ON CONFLICT DO NOTHING`.
- Si ese canal ya pertenece a **otro** artista, no se escribe nada y se cuenta
  en el log sin ids (no hay fusión de artistas hasta M24).
- Sólo con confianza `asserted`, `matched_manual` o `matched_auto` en banda
  Alta; nunca con una coincidencia de banda inferior.
- Encola la consulta de MusicBrainz del canal como en el clic (§7, worker).
- ADR-0001 sigue intacto: el id de artista **no** decide la coincidencia; sólo
  se apunta después de decidida.

Pieza nueva **S28** (servidor, tras S23, misma transacción que la grabación),
con sus unitarias; su integración va en T6.

## 7.13 Enmienda (owner, 2026-10-17): guardar un álbum externo NO toca el catálogo (D-207)

**Sustituye §7.4 entera y todo lo que en este anexo hable de importar álbumes**
(`album_provider_ref`, `GRANT INSERT ON album, album_track`, `catalog/album_import.py`,
`PUT /me/library/albums/external`, tope diario de importación, auditoría
`catalog.album_import.created`, `album_id` en filas externas, y las piezas S18,
S19 y S20 tal como estaban). Palabras del owner: guardar un álbum de YouTube
Music *«solo debería afectar al usuario que lo solicitó; solo hará que dicho
álbum aparezca en el apartado Albums de la librería del usuario»*.

Modelo nuevo, gemelo de seguir un artista externo (§7.3):

- **Tabla privada `saved_external_album`** en `0029_external_library`:
  `(user_id → app_user ON DELETE CASCADE, provider, browse_id, title,
  artist_name NULL, saved_at, id uuid para el cursor)`, PK
  `(user_id, provider, browse_id)`, mismos CHECK que `followed_external_artist`,
  `GRANT SELECT, INSERT, DELETE` (sin `UPDATE`), en `USER_SCOPED_TABLES` y en los
  `TRUNCATE`. Sin referencia al catálogo.
- **Rutas** `PUT/DELETE/GET /me/library/external-albums?browse_id=`, mismo
  contrato que `external-artists`: idempotentes, `library.manage.own` (**no**
  `downloads.request`: no escribe nada compartido), limitador de escritura,
  cuerpo vacío. En el primer guardado el servidor pide título y artista al
  proveedor (página externa de álbum); nunca guarda texto del cliente. Proveedor
  limitando ⇒ 429 `external.rate_limited`; caído ⇒ 503 `provider_unavailable`;
  álbum inexistente ⇒ 404.
- **Resumen**: campo `saved_external_albums`; el cliente lo suma a `saved_albums`.
- **Página externa de álbum**: gana `user_state.is_saved` y
  `available_actions: ["save_album"]` según el permiso, como la de artista.
- **Cliente**: Save en la cabecera de la página externa de álbum (D-203),
  **optimista** con vuelta atrás como el resto (ya no hay «Saving…»). Library →
  Albums mezcla guardados del catálogo y externos; la tarjeta externa abre la
  página **viva** del álbum en YouTube Music. Descargar canciones desde esa
  página sigue funcionando como hoy (eso sí materializa la pista, como siempre).
- **Sin deduplicar álbumes**: si el mismo disco está guardado del catálogo y
  como externo, salen dos tarjetas (no hay identidad de álbum guardada;
  desviación, revisable).
- La identidad de artista (ADR-0025) pierde la fuente «importación de álbum»;
  quedan clic de búsqueda, coincidencia confirmada (§7.12) y relleno.

Piezas que cambian: **S18'** store de álbumes externos guardados (+unitarias),
**S19'** rutas `external-albums` + campo del resumen, **S20'** estado y acción en
la página externa de álbum; **T5** su integración. Cliente: **C17b** (cambiar
`importAndSaveExternalAlbum` por guardar/quitar/listar álbumes externos y el
campo del resumen), y C20 pasa a optimista.

**Hueco conocido de S28 (2026-10-17):** sólo el camino automático
(`_write_auto`, banda Alta) apunta la referencia. La elección manual («Needs your
pick») no la apunta porque las filas de candidatos del expediente guardan sólo los
nombres de los artistas, no su `provider_id`; cubrirla pide guardar ese id (una
migración) o volver a preguntar al proveedor. La regla ya acepta `matched_manual`
si algún día llega el dato. Lo ejecuta la API (`ResolutionService` en
`interfaces/http/app.py`), con el rol que sí puede encolar en `musicbrainz_lookup`.

**Decisión tras la revisión (2026-10-17):** guardar un álbum o seguir un artista
que el proveedor no encuentra da **503** `provider_unavailable`, no 404, porque el
servicio de búsqueda externa no distingue «no existe» de «caído». El cliente lo
trata como cualquier fallo (vuelta atrás y aviso). Separarlo queda en
`docs/improvements.md` §26.1.
