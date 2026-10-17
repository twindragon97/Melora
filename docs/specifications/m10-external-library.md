# M10 §7 — Externos en biblioteca (D-199, D-200)

Anexo de `m10-saves.md` (se lee como su §7; va en fichero aparte porque el
diseño se escribió sin herramienta de edición y reescribir el original entero
era arriesgar su contenido). Decisiones del owner: D-199, D-200, D-201 en
`docs/discovery/open-questions.md`. Enmienda ADR-0024 (§7.9) y se apoya en
ADR-0020 §1.2/§4.2 y ADR-0021 §1 sin cambiarlos.

## 7.1 Lo que se midió al escribir el anexo

- **No existe ningún mapeo proveedor ↔ catálogo para álbumes ni artistas.** La
  única identidad de proveedor guardada es `track_recording.video_id`
  (`0011_matching.py`, `ON CONFLICT (video_id)` en
  `catalog/search_result_materialization.py` L63-67). `ArtistRef.provider_id`
  existe pero, por ADR-0001, no decide nada (`providers/catalog.py` L66-69).
- **`melora_app` sólo puede insertar en `artist`, `track` y `track_artist`**
  (`0022_catalog_materialization_insert.py`). `album` y `album_track` sólo
  tienen `SELECT` (`0006_catalog.py` L331-333).
- `album`: `release_date date NULL`, `release_type` ∈ `album|single|ep|compilation`,
  `edition` ∈ `standard|…`, `total_tracks int NULL`, `primary_artist_id`
  `RESTRICT`. `album_track (album_id, track_id)` PK, `ux_album_track_position
  (album_id, disc_no, track_no)`, `CASCADE` a los dos lados.
- `track.duration_ms_canonical` es `NOT NULL`; `CandidateTrack.duration_s` puede
  ser `None` (`providers/catalog.py` L79-83).
- `AlbumDetail` trae `browse_id`, `title`, `artists: ArtistRef[]`, `year`,
  `tracks: CandidateTrack[]` (con `video_type`, `duration_s`, `track_number`) y
  `audio_playlist_id`. Por ADR-0021 §1, `fetch_album` ya sustituye los OMV por su
  ATV del `OLAK5uy_…` cuando existe; pueden quedar OMV si no.
- `ArtistPage` / `ExternalArtistRef`: **sin artwork** (Q8). Sólo `browse_id` y
  `name` sirven para la fila de biblioteca.
- `materialize_search_result` exige `SongDetails` (un `get_song_details` por
  vídeo), aplica el tope diario de **descargas desde búsqueda** y escribe
  `catalog.search_result.confirmed/reused`: su significado es «el usuario
  confirmó una descarga». No sirve tal cual para importar un álbum.
- `POST /me/downloads/search-result` exige `downloads.request`
  (`search_result_download.py` L89). Las escrituras de M10, `library.manage.own`.
- El cursor de `platform/pagination.py` codifica `(datetime, uuid)`; un
  `browse_id` no es UUID.
- `_CONFIDENCE = ("asserted", "matched_auto", "matched_manual")` (`0011` L81).
- Las páginas externas (`routes/external_pages.py`) validan `browse_id` con
  `is_album_browse_id`/`is_artist_browse_id` antes de llamar al proveedor (422
  sin gastar cupo) y comparten el limitador de `ExternalSearchService`.
- Cliente: `ExternalAlbumScreen`, `ExternalArtistScreen`
  (`features/search/`), rutas `Routes.externalAlbum/externalArtist` en los dos
  routers; filas de búsqueda externas en `search_screen.dart` L483-526 y
  `desktop_search_screen.dart` L433-462 (sólo `onTap`, sin acciones).

## 7.2 Modelo de datos — migración `0029_external_library`

Una pieza (S14). Nombre y `revision` = `0029_external_library` (21 caracteres).
No se toca ninguna migración aplicada.

**`followed_external_artist`** (estado privado, módulo Library):

| Columna | Tipo |
|---|---|
| `id` | `uuid NOT NULL UNIQUE` (generado por la aplicación; sólo sirve de desempate del cursor, para reutilizar `encode_cursor` sin cambiar su formato) |
| `user_id` | `uuid NOT NULL` → `app_user(id)` **`ON DELETE CASCADE`** |
| `provider` | `text NOT NULL`, `CHECK (provider IN ('youtube_music'))` — tupla literal `_EXTERNAL_PROVIDERS` |
| `browse_id` | `text NOT NULL`, `CHECK (char_length(browse_id) BETWEEN 1 AND 64)` (la forma exacta la valida la aplicación con `is_artist_browse_id`) |
| `name` | `text NOT NULL`, `CHECK (char_length(name) BETWEEN 1 AND 500)` — foto del nombre al seguir |
| `followed_at` | `timestamptz NOT NULL DEFAULT now()` |

- PK `(user_id, provider, browse_id)`: seguir es único, como en §2.1.
- Índice `ix_followed_external_artist_user_followed (user_id, followed_at DESC, id DESC)`.
- Sin artwork (el proveedor no lo da, Q8). Sin `UPDATE`: el nombre es una foto
  fija; la página viva muestra el actual.
- `melora_app`: `SELECT, INSERT, DELETE`. Worker: nada.
- `USER_SCOPED_TABLES` gana `"followed_external_artist": "user_id"`, y la
  tabla entra en el `TRUNCATE` de `tests/integration/test_owner_bootstrap.py`.

**`album_provider_ref`** (catálogo compartido, módulo Catalog): la identidad
`browse_id → album`, homóloga de `track_recording`.

| Columna | Tipo |
|---|---|
| `album_id` | `uuid PRIMARY KEY` → `album(id)` `ON DELETE CASCADE` (precedente: `track_recording` → `track`; es un mapeo, no estado del usuario) |
| `provider` | `text NOT NULL`, mismo `CHECK` |
| `browse_id` | `text NOT NULL` |
| `first_seen_at` | `timestamptz NOT NULL DEFAULT now()` |

- `UNIQUE (provider, browse_id)`: la clave de deduplicación. Un álbum tiene un
  solo origen (PK por `album_id`), como `ux_track_recording_one_per_track`.
- **Sin `user_id` ni `created_by`**: el catálogo no dice quién importó.
- `melora_app`: `SELECT, INSERT` (sin `UPDATE`/`DELETE`, como
  `track_recording` y la razón de `0022`). Si el `TRUNCATE` del bootstrap
  incluye `album`, incluye también esta tabla.

**Privilegios nuevos sobre el catálogo:** `GRANT INSERT ON album, album_track
TO melora_app` (sólo `INSERT`, misma razón que `0022`: el rol alcanzable desde
HTTP no reescribe ni borra catálogo). `downgrade` retira exactamente eso y
borra las dos tablas.

La pieza corre la batería de integración **entera** (`server.md`).

## 7.3 Seguir a un artista externo (D-199)

**Decisión: dos listados, mezcla en el cliente.** Un cursor común exigiría
cambiar el formato que S2 acaba de mover (`(fecha, uuid)` frente a
`browse_id`), y `GET /me/library/artists` mantendría filas con `artist.id`
nulo, que rompen su contrato. El cliente **ya** carga todas las páginas y ordena
en local (§2.5), así que mezclar le cuesta nada.

```
PUT    /api/v1/me/library/external-artists?browse_id=<id>   -> 200 {"followed_at": "…"}
DELETE /api/v1/me/library/external-artists?browse_id=<id>   -> 204
GET    /api/v1/me/library/external-artists?limit=&cursor=
-> 200 {"items": [{"followed_at": "…",
                   "artist": {"provider": "youtube_music", "browse_id": "…", "name": "…"}}],
        "next_cursor": null | "…"}
```

- Reglas comunes de §2.2 tal cual: lectura con sesión; escritura con
  `library.manage.own`; `user_id` del token; **el `browse_id` en la query**
  (se tapa en el log de acceso), sin cuerpo (413 si viene); limitador de
  escritura de la biblioteca (429 + `Retry-After`); sin `audit_event`; sin logs
  con el `browse_id`.
- `browse_id` fuera de `is_artist_browse_id` ⇒ el 422 de validación **sin
  llamar al proveedor**.
- **`PUT` ya seguido ⇒ 200 con la fecha original sin llamar al proveedor.**
- **`PUT` nuevo ⇒ el servidor lee el nombre del proveedor**
  (`external_search.fetch_artist`, mismo limitador y cupo que la página). Así el
  servidor nunca guarda texto que manda el cliente y una biblioteca no acaba con
  un acceso directo a un artista que no existe. Respuestas sin escribir nada:
  proveedor limitado ⇒ **429** `external.rate_limited` con `Retry-After`;
  inexistente, caído o respuesta rota (la página los iguala en `unavailable`) ⇒
  **503** `provider_unavailable` (código de `search_result_click.py`).
  Alternativa descartada: nombre en el cuerpo (texto no confiable en una tabla,
  y rompe la regla «las escrituras no leen cuerpo»).
- `DELETE` ausente ⇒ 204. Nunca llama al proveedor.
- Listado: orden `(followed_at DESC, id DESC)`, `limit` 50 por defecto y máximo
  200, cursor de `platform/pagination.py` sin cambios. Sin `album_count`: no se
  sabe sin una llamada al proveedor por fila.
- **Resumen** (`/me/library/summary`): campo **aditivo**
  `"followed_external_artists": N`; `followed_artists` conserva su significado.
  El cliente suma los dos para el contador de Artists.
- **Página externa de artista** (`GET /external/artists/{browse_id}`) gana, en
  el objeto `artist`, `"user_state": {"is_followed": bool, "followed_at": … | null}`
  y `"available_actions": ["follow_artist"]` si hay `library.manage.own`
  (aditivo, misma forma que la página de catálogo §2.2.5). Una consulta por PK
  en la conexión corta que ya abre; si el proveedor no devuelve artista, el
  cuerpo vacío no cambia.
- **Artista externo que también está en el catálogo: no se deduplica.** No hay
  identidad que los una (ADR-0001: los nombres no son identidad). Si la búsqueda
  lo enseña como externo, se sigue como externo. Puede salir dos veces en
  Library → Artists (uno abre la página viva, otro la del servidor). **Pregunta
  al owner (P1).**

## 7.4 Guardar un álbum externo: importación (D-200)

```
PUT /api/v1/me/library/albums/external?browse_id=<id>
-> 200 {"album_id": "<uuid>", "saved_at": "…"}
```

Ruta propia y no `PUT /me/library/albums?id=`: errores, limitadores y
permisos distintos, y el contrato existente queda intacto. **Quitar** el
guardado es el `DELETE /me/library/albums?id=<album_id>` de siempre; el álbum y
sus pistas se quedan en el catálogo (foto compartida).

**Permisos:** `library.manage.own` **y** `downloads.request`. El segundo es el
que ya protege la otra escritura de usuario sobre el catálogo compartido (el
clic de descarga desde búsqueda, ADR-0020); importar crea catálogo igual que
aquél. No se crean permisos (ADR-0006 §1).

**Síncrono, sin job.** Una llamada al proveedor (`fetch_album`, la misma que la
página, con su sustitución ATV de ADR-0021) y una transacción acotada por el
tope de pistas. Latencia esperada ≈ la de abrir la página externa más unos
milisegundos de inserción. Un job añadiría estado, sondeo y un tercer
significado de «pendiente» sin necesidad.

**Flujo, cortando sin escribir hasta el paso 7:**

1. `browse_id` fuera de `is_album_browse_id` ⇒ 422 de validación, sin proveedor.
2. Limitador de escritura de la biblioteca ⇒ 429.
3. **Si `album_provider_ref` ya tiene el `browse_id`**: guardar ese `album_id`
   (saltar a 8). Sin proveedor y sin tope: guardar dos veces el mismo álbum
   externo, o uno que otro usuario ya importó, devuelve el mismo `album_id`.
4. Tope diario de importaciones por usuario (**leído**, ajuste
   `album_import_daily_cap`, por defecto 20), contado sobre sus eventos
   `catalog.album_import.created` con el `now()` de la base (patrón de
   `search_result_audit.py`). Lleno ⇒ el mismo estado y forma que
   `SearchResultDailyCapReachedError`, código `catalog.album_import_daily_cap`,
   con `limit`.
5. Proveedor fuera de toda transacción. Limitado ⇒ 429 `external.rate_limited`;
   sin álbum (inexistente/caído/roto) ⇒ 503 `provider_unavailable`.
6. Plan puro (sin E/S) a partir del `AlbumDetail`:
   - **Pista importable** = `video_type` en `ALLOWED_VIDEO_TYPES` y no OMV
     (D-162), duración válida (mismas reglas que `plan_materialization`), título
     y al menos un artista (o el del álbum). Las demás **se omiten**: el álbum
     entra parcial. Motivo: `duration_ms_canonical` es `NOT NULL`, inventar una
     duración rompe la identidad (ADR-0001), y un OMV no se puede descargar.
   - `video_id` repetido en el álbum ⇒ cuenta una vez (el primero).
   - **Ninguna importable**, o sin artista del álbum ni de pistas ⇒ 422
     `library.album_not_importable`.
   - Más de `album_import_max_tracks` (por defecto 200) pistas ⇒ 422 con el
     mismo código (acota la transacción).
7. **Una transacción, sin red dentro** (ADR-0020 §4.2), con un **importador
   nuevo** en `melora/catalog/album_import.py` que **reutiliza las piezas** de
   la materialización y **no** `materialize_search_result` (que pide
   `SongDetails`, aplica otro tope y audita otro hecho):
   1. Repetir el tope diario dentro.
   2. Artista del álbum: `find_reusable_artist` por nombre normalizado, o
      `INSERT` (SQL de `search_result_materialization.py`).
   3. `INSERT album`: `title`/`title_normalized` con el mismo normalizador,
      `release_type 'album'`, `edition 'standard'`, `release_date NULL` (el
      proveedor sólo da el año), `total_tracks` = pistas que da el proveedor.
   4. Por pista, en orden: si `track_recording` ya tiene su `video_id` ⇒
      reutilizar la pista (`resolve_live_track_id`, sigue fusiones); si no ⇒
      artista (reutilizar o crear), `track`, `track_artist` primario y
      `track_recording` con `confidence 'matched_manual'` (la elección explícita
      de un usuario sobre datos del proveedor, como RS en ADR-0020 §1; sin
      tocar el `CHECK`). `INSERT album_track` con `disc_no 1` y `track_no` =
      posición en la lista del proveedor (respeta huecos de las omitidas).
      **Se deduplica también por el `track_id` resuelto**, no sólo por
      `video_id`: dos `video_id` del álbum que `resolve_live_track_id` lleve a
      la misma pista canónica violarían la PK de `album_track`; cuenta la
      primera.
   5. `INSERT album_provider_ref … ON CONFLICT (provider, browse_id) DO NOTHING
      RETURNING album_id`.
   6. Evento de auditoría `catalog.album_import.created` (valor nuevo de
      `AuditAction` en `audit/entry.py`) con usuario, sesión y `album_id`.
   - **Carrera** (otra importación ganó el `album_provider_ref`, o un clic de
     descarga u otra importación ganó un `track_recording`, con `RETURNING`
     vacío): excepción interna que **deshace toda la transacción** (patrón
     `_LostTheRace`) y **repite el paso 7 una vez**, sin volver a llamar al
     proveedor. Sea cual sea la fila perdida, la ganadora ya es visible: si era
     el mapeo, la segunda pasada lo encuentra y salta a guardar (8); si era una
     grabación, la consulta por `video_id` la encuentra y reutiliza la pista.
     Sin huérfanos y sin `DELETE`.
8. Guardar: el `PUT` idempotente de `saved_album` (§2.2.3), en **su propia
   transacción** del módulo Library (Library no importa Catalog; la ruta
   compone). Si falla tras importar, el álbum queda en el catálogo sin guardar,
   y reintentar entra por el paso 3: inocuo.

Las pistas quedan **sin audio**: se ven con su estado y `download` como
cualquier pista sin audio (D-186); el `track_recording` es lo que permite que
`ensure_playable` las descargue luego sin `TrackIdentityNotConfirmedError`.

**Visibilidad del álbum importado para otros usuarios:** la de cualquier álbum
del catálogo (la página de álbum no filtra, Q4). La premisa de Q4 («ningún
camino de usuario crea álbumes») deja de ser cierta; su **conclusión** sigue:
todo álbum es catálogo compartido y guardarlo comprueba lo mismo que verlo.

**Encontrar un álbum ya importado desde lo externo** (para no ofrecer otra
importación ni enseñar dos páginas del mismo álbum):

- Página externa de álbum: el objeto `album` gana `"album_id": uuid | null`
  (de `album_provider_ref`) y `"available_actions": ["save_album"]` con los dos
  permisos. Una consulta por la clave única.
- Filas externas de álbum en la búsqueda y en `albums`/`singles` de la página
  externa de artista: ganan `"album_id": uuid | null` con **una** consulta por
  respuesta (`browse_id = ANY(:ids)`). No se filtran: si la búsqueda local no
  lo enseñara a este usuario, filtrarlo lo perdería.

## 7.5 Cliente

**Repositorio y controlador** (extensión de `LibrarySavesRepository` /
`LibrarySavesController`):

- Métodos HTTP de §7.3 y §7.4; errores tipados nuevos: `providerUnavailable`,
  `providerRateLimited`, `importCapReached`, `notImportable`.
- Superposición optimista de seguidos externos en un **mapa propio** clave
  `browse_id` (no se mezcla con el de UUID). Seguir un externo es optimista con
  vuelta atrás, como §2.4.
- **Importar no es optimista**: no hay `album_id` hasta la respuesta. El botón
  pasa a «Saving…» deshabilitado (texto propio, revisable); al 200 el
  controlador marca `album_id` guardado, sube el contador y relee el listado.
- Resumen: `followedArtists + followedExternalArtists` para el contador del hub.
- Se invalida al cerrar sesión con el resto.

**Página externa de artista (dos shells):** botón Follow/Following en la
cabecera, mismo widget y textos que la página de catálogo (§2.5), sólo si
`available_actions` trae `follow_artist`. Con el proveedor caído la página
enseña su error de siempre y no hay botón.

**Página externa de álbum (dos shells):**

- Si `album.album_id` llega no nulo ⇒ **sustituir la ruta** por la del álbum
  del catálogo (`context.replace(Routes.catalogAlbum(id))` o el equivalente del
  router de escritorio). Una sola página por álbum; allí Save/Saved sale de
  `user_state`.
- Si no, botón Save en la cabecera (con `save_album`). Al 200: aviso «Added to
  Your Library» (texto de Spotify, de foros; revisable) y **sustitución de la
  ruta por la del álbum del catálogo**, que ya enseña «Saved» y las pistas sin
  audio con Download. Atrás vuelve a la búsqueda, no a la página externa.
- Errores: el aviso genérico de §2.4, salvo tope diario («You've reached today's
  limit for adding albums.», propio) y no importable («This album can't be
  added.», propio).

**Búsqueda (dos shells) y estantes de la página externa de artista:** una fila
externa de álbum con `album_id` abre la página del catálogo en vez de la
externa. **Sin botón en la fila**: Follow y Save viven en la cabecera de la
página, como Spotify (las filas de su búsqueda no tienen botón de seguir).
YouTube Music sí pone «Subscribe» en la tarjeta del artista: **pregunta al
owner (P2)**.

**Library → Artists (índice móvil y pestaña de escritorio):** carga todas las
páginas de los dos listados y los mezcla. «Recientes» por `followed_at`; «A-Z»
por nombre. Tarjeta externa: nombre y subtítulo «Artist» (etiqueta de Spotify
en la biblioteca; no hay recuento sin el proveedor), sin avatar propio (el
mismo placeholder que la página externa). Tocarla abre
`Routes.externalArtist(browseId)`, que **se pide al proveedor cada vez** (D-199:
discos nuevos al día). **Recently added** (hub, D-191) incluye los seguidos
externos con su `followed_at`.

**Library → Albums:** nada nuevo: el importado es un `saved_album` normal.

## 7.6 Seguridad y privacidad

- `browse_id`: entrada no confiable que acaba en el proveedor; validada con la
  regla del proveedor **antes** de cualquier llamada o consulta; sólo en la
  query; nunca en logs propios. `CHECK` de longitud en la tabla como segunda
  barrera.
- Ningún texto del cliente se guarda: el nombre del artista y todo lo
  importado vienen del proveedor.
- **Lo importado no lleva dueño:** `album`, `album_track`, `track`,
  `album_provider_ref` sin `user_id`. Quién importó sólo vive en
  `catalog.album_import.created` (auditoría de administración, mismo
  precedente que `catalog.search_result.confirmed` de ADR-0020). Que un álbum
  reutilizado no audite evita que el log diga quién **guardó** un álbum ya
  existente (guardar es estado privado, §2.2: sin auditoría).
- Límites: limitador de escritura de la biblioteca en las cuatro escrituras;
  cupo del proveedor (el de la búsqueda) en el `PUT` de artista nuevo y en la
  importación; tope diario de importaciones; tope de pistas por álbum. Un
  usuario no puede inflar el catálogo más que `cap × max_tracks` pistas al día.
- Privilegios: `INSERT` sin `UPDATE`/`DELETE` en `album`, `album_track`,
  `album_provider_ref`; `SELECT, INSERT, DELETE` en la tabla privada.
- Ningún `/admin/*` lee `followed_external_artist`; borrar la cuenta la borra
  (`CASCADE` + registro). El catálogo importado se queda (es compartido).

## 7.7 Pruebas que hay que añadir

Servidor, unitarias (con la pieza): plan del importador (omite sin duración,
omite OMV, `video_id` repetido una vez, ninguna importable ⇒ error, tope de
pistas); validación de `browse_id` sin llamar al proveedor; `PUT` ya seguido
sin llamar al proveedor; resumen con el campo nuevo; AT: `_EXTERNAL_PROVIDERS`
literal; `library` no importa `catalog`.

Integración (piezas T):
- Dos importaciones **concurrentes** del mismo `browse_id` ⇒ un `album`, un
  `album_provider_ref`, ninguna pista huérfana, los dos con el mismo `album_id`.
- Importación concurrente con un clic de descarga de una de sus pistas ⇒ una
  sola pista para ese `video_id`, enlazada al álbum.
- Álbum con una pista ya en `track_recording` ⇒ reutilizada (sin pista nueva),
  enlazada en `album_track`; dos `video_id` que resuelven a la misma pista ⇒
  una fila en `album_track`.
- Fallo del proveedor y tope lleno ⇒ **cero filas** escritas en catálogo.
- Segundo usuario guarda el mismo álbum ⇒ sin llamada al proveedor, sin evento
  `created`, mismo `album_id`.
- Las pistas importadas salen sin audio con `download` y se pueden descargar
  (`ensure_playable` no da `TrackIdentityNotConfirmed`).
- Sin `downloads.request` ⇒ 403 y la página no anuncia `save_album`.
- B no ve ni borra los seguidos externos de A; borrar un usuario con el rol
  `app` se los lleva; `PUT` concurrente del mismo par ⇒ una fila.
- Página externa de álbum ya importado ⇒ `album_id` no nulo; fila de búsqueda
  ídem con una sola consulta.
- `melora_app` no puede `UPDATE`/`DELETE` `album` ni `album_provider_ref`.

Cliente: seguir externo optimista con vuelta atrás; importar no es optimista y
sustituye la ruta; `album_id` en la página externa redirige; mezcla y orden del
índice Artists; tarjeta externa abre la página externa; contador suma los dos.

## 7.8 Piezas (una por encargo; reglas de §3)

| # | Pieza | Lado | Depende de |
|---|---|---|---|
| **S14** | Migración `0029_external_library` (§7.2) + `USER_SCOPED_TABLES` + `TRUNCATE`; batería entera | S | — |
| **S15** | Store de seguidos externos en `melora/library/` (put idempotente, delete, página keyset, count, consulta por `browse_id`) | S | S14 |
| **S16** | Rutas `PUT/DELETE/GET /me/library/external-artists` (con lectura del nombre del proveedor) + campo del resumen | S | S15 |
| **S17** | Página externa de artista con `user_state`/`available_actions` | S | S16 |
| **T4** | Integración S14-S17 | T | S17 |
| **S18** | Importador `catalog/album_import.py` (plan puro + transacción + carrera + auditoría + tope) con sus unitarias | S | T4 |
| **S19** | Ruta `PUT /me/library/albums/external` (permisos, limitadores, errores, guardar) | S | S18 |
| **S20** | `album_id` en página externa de álbum, filas externas de álbum de búsqueda y de la página de artista; `save_album` en la página externa | S | S19 |
| **T5** | Integración S18-S20 (lista de §7.7) | T | S20 |
| **C17** | Repositorio: métodos y errores de §7.3/§7.4 + doble | C | — |
| **C18** | Controlador: mapa por `browse_id`, importación no optimista, resumen sumado | C | C17 |
| **C19** | Follow en la página externa de artista (dos shells) | C | C18 |
| **C20** | Save en la página externa de álbum + sustitución de ruta + redirección por `album_id` (página y filas) | C | C18 |
| **C21** | Library → Artists mezclado (dos shells) + Recently added + contador | C | C18 |
| **R'** | Re-cierre: revisión y auditoría **sobre este diff**, reconstruir `api`/`worker`, paquete actualizado | — | todo |

Carriles servidor y cliente a la vez, como §3.

## 7.9 Enmienda de ADR-0024 (texto a insertar como §9)

> ### 9. Externos en biblioteca (D-199, D-200; 2026-10-17)
>
> - **Seguir un artista de YouTube Music** es una cuarta relación privada,
>   `followed_external_artist (user_id, provider, browse_id, name, followed_at)`,
>   que **no** referencia el catálogo: es un acceso directo a la página viva.
>   Listado propio (`/me/library/external-artists`) que el cliente mezcla con
>   el de catálogo; sin deduplicar contra artistas del catálogo (no hay
>   identidad que los una, ADR-0001).
> - **Guardar un álbum de YouTube Music lo importa** al catálogo compartido
>   (álbum + pistas sin audio + `track_recording`) y lo guarda como
>   `saved_album`. Identidad `browse_id → album` en `album_provider_ref`
>   (única). `melora_app` gana `INSERT` en `album` y `album_track` (extiende
>   ADR-0020 §1.2); exige además `downloads.request`. Auditado como
>   `catalog.album_import.created` sólo al crear.
> - Cumple el «Revisar si» de este ADR: un camino de usuario crea álbumes. La
>   página de álbum sigue sin filtro, así que guardar sigue comprobando sólo la
>   existencia.
> - Migración `0029_external_library`. Detalle: `m10-external-library.md`.

## 7.10 Desviaciones a enseñar en el paquete

1. Álbum importado **parcial** si alguna pista no tiene duración o sólo existe
   como videoclip (propio).
2. Álbum importado sin fecha (`release_date` nula; el proveedor sólo da año) y
   siempre como `album` `standard` (propio).
3. Nombre del artista externo en la biblioteca: foto del momento de seguir.
4. Tarjeta externa con subtítulo «Artist», sin recuento ni foto.
5. Follow/Save sólo en la cabecera de la página, no en la fila (Spotify; D-203).
6. Textos «Saving…», «Added to Your Library» y los dos avisos de error (propios
   / foros, revisables).
7. Mismo artista dos veces si se sigue en el catálogo y como externo (P1).

## 7.11 Preguntas al owner (respondidas)

- **P1** → D-204: no aceptar el duplicado; investigar una identidad fiable.
- **P2** → D-203: sólo en la página.
