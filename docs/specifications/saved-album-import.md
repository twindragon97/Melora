# Guardar un álbum de YouTube Music: copia en el catálogo del servidor (D-257, D-258)

> **Nota (2026-10-28, D-263):** la página de álbum ya no es `GET /api/v1/external/albums/{browse_id}`, retirada; es
> `GET /api/v1/albums/ytm:{browse_id}` (o el UUID), según `docs/specifications/unified-album-view.md`. Donde esta
> especificación nombra la ruta vieja, léase la nueva; el comportamiento de la copia (§3.2) no cambia.

Estado: **especificación revisada**, 2026-10-27. Corrección de M10, no parte de M27. Sustituye a D-207 y
a `m10-external-library.md` §7.13 (522-565); parte del diseño nunca implementado de §7.4 (267-328) y lo
actualiza con D-257 puntos 2, 3 y 8. D-199 (artista seguido = enlace vivo) no cambia.

Revisión de diseño **PASS con cambios** (`docs/quality/saved-album-import-design-review.md`, hallazgos
R1-R14) y auditoría de diseño **PASS con condiciones** (`docs/quality/saved-album-import-design-audit.md`,
A1-A8). Todo lo que sigue ya los incorpora y es vinculante; las marcas `[Rn]`/`[An]` dicen de dónde sale
cada cambio. Única pregunta abierta: A8 (§9).

Entradas: `docs/discovery/open-questions.md` D-200 (3746), D-207 (3798), D-209 (3815), D-210 (3826),
D-214 (3854), D-215 (3860), D-162 (3494), D-255 (4240), D-257 (4251), D-258 (4272);
`docs/discovery/saved-album-refresh-research.md` (investigación de Spotify, 2026-10-27).

## 0. Hechos medidos en el código (no re-derivar)

| hecho | dónde |
|---|---|
| Guardar hoy escribe sólo la tabla privada `saved_external_album` (título, artista, carátula), nunca el catálogo | `library/saved_external_album_store.py:1-11,29-34`; ruta `interfaces/http/routes/external_library.py:427-479` |
| La página externa llama a `fetch_album` **en cada apertura** y compone filas por `video_id` | `routes/external_pages.py:701-788` (proveedor en 715) |
| Las filas se componen por `video_id`: con grabación ⇒ fila del catálogo (`catalog_row`, lleva `video_id`), sin ella ⇒ fila externa | `external_pages.py:385-436` |
| `track_list`, `active_bulk` y `download_summary` de la página van por `browse_id` (`kind: external_album`) | `external_pages.py:604-632` |
| `fetch_album` ya llama a `_with_audio_versions`, que cambia OMV por ATV cuando hay `audio_playlist_id` | `interfaces/http/external_search.py:228-265` |
| `fetch_album` devuelve `UNAVAILABLE` tanto si el álbum no existe como ante `ProviderError` | `external_search.py:240-245` |
| `_with_audio_versions` se traga el `ProviderError` y devuelve los ids OMV sin avisar | `external_search.py:228-265` |
| El cupo del `ExternalSearchService` es **por usuario** | `external_search.py:235` |
| «Download all» de un álbum externo vuelve a pedir el álbum al proveedor y mapea por `video_id`; una posición sin grabación pasa a `ExternalBulkTrack` y se rechaza de forma permanente (`VideoNotAudioError`) si es OMV | `routes/bulk_downloads.py:178-203`, `acquisition/bulk_service.py:140,588-598`, `acquisition/bulk_drainer.py:106-112` |
| Recently played toma la carátula del álbum externo de `saved_external_album`; el janitor de carátulas lee esa tabla | `routes/recently_played.py:212-232`, `media/artwork_janitor.py:89` |
| El matching, ante un `video_id` ocupado por otra pista, captura `VideoIdTakenByOtherTrackError` en SAVEPOINT, excluye el id y vuelve a decidir; tras dos choques pregunta al usuario. No reutiliza la otra pista | `matching/service.py:446-493,718` |
| El alta de una pista desde búsqueda: plan puro + transacción sin red, SAVEPOINT y `ON CONFLICT (video_id) DO NOTHING RETURNING` ante carrera de `track_recording` | `catalog/search_result_materialization.py:72-76,164-209,196-200,243-295` |
| Ese plan **rechaza el videoclip** (OMV) por D-162 | `catalog/materialization.py:120-127` |
| `AlbumDetail` trae `title`, `artists` (con id), `year` (int), `tracks` (`CandidateTrack` con `video_type`, `duration_s`, `track_number`), `audio_playlist_id`, `images` | `providers/catalog.py:101-113,167-179` |
| `album`: `release_date date NULL`, `release_type`/`edition` con CHECK, `total_tracks NULL`; `album_track` PK `(album_id, track_id)` y UNIQUE `(album_id, disc_no, track_no)` | `migrations/versions/0006_catalog.py:154-184,230-247` |
| `melora_app` sólo tiene `INSERT` en `artist, track, track_artist` (no en `album`, `album_track`) | `0022_catalog_materialization_insert.py:25-30` |
| `artwork_id` en `album` y `saved_external_album`, `UPDATE (artwork_id)` concedido | `0039_artwork.py:53-56,142-156` |
| Relleno de carátula: álbum desde sus pistas con preferencia ATV (D-255) y barrido de arranque que incluye `saved_external_album` | `media/artwork_backfill.py:55-166` |
| Id virtual `V` = HMAC sobre `(kind, entity_id)`; valores del enum **congelados** | `media/artwork_virtual.py:26-63` |
| Escuchas con contexto `external_album` llevan `browse_id` + foto del título | `0031_listen_external_album.py:1-20,71-73` |
| `audit_event.action` es texto libre, **sin CHECK** (por diseño) | revisión R11 |
| Bloqueo consultivo por usuario | `data/advisory_lock.py` |
| La API es **un proceso**: `ENTRYPOINT ["melora", "api"]` arranca un único `ShutdownAwareServer` de Uvicorn, sin `workers`; el worker es otro contenedor (`melora worker`) | `MeloraServer/Dockerfile:99,156`, `entrypoints/api_entrypoint.py:153-155` |
| El cliente distingue fila del catálogo por la clave `track` | `MeloraClient/lib/data/api/search_responses.dart:416-427` |
| Ruta cliente `/external/album/:id` (móvil y escritorio) y Recently played abre esa ruta | `MeloraClient/lib/app/routing/routes.dart:49-50`, `mobile_router.dart:67`, `desktop_router.dart:179`, `features/home/recent_context_route.dart:16` |
| El resumen del cliente ya trata `saved_external_albums` como opcional (`?? 0`) | `MeloraClient/lib/data/api/library_saves_repository.dart:44` |

## 1. Modelo

### 1.1 Identidad proveedor → catálogo (migración 0040)

Tabla nueva **`album_provider_ref`**, catálogo compartido, **sin ninguna columna de usuario**:

| columna | tipo | nota |
|---|---|---|
| `provider` | text | CHECK `= 'youtube_music'` |
| `external_id` | text | CHECK `~ '^MPREb_[A-Za-z0-9_-]{1,32}$'` (mismo que `0031:91`) |
| `album_id` | uuid UNIQUE → `album.id` ON DELETE CASCADE | |
| `fetched_at` | timestamptz NULL | última lectura buena **aplicada**; NULL = falta la lista |
| `refresh_claimed_until` | timestamptz NULL | reserva y espera tras fallo (§3.3) |
| `upstream_suspect_since` | timestamptz NULL | primera lectura sospechosa sin confirmar (§3.3, A2) |
| `last_failure_refresh_at` | timestamptz NULL | §3.4 |
| `created_at` | timestamptz | |

PK `(provider, external_id)`. Deduplicación a prueba de carreras: `INSERT … ON CONFLICT DO NOTHING
RETURNING`; si vuelve vacío, se deshace el alta propia (SAVEPOINT, como
`search_result_materialization.py:196-200`) y se reutiliza la fila ganadora.

Otras columnas de 0040:

- **`album.release_year smallint NULL`**, CHECK `BETWEEN 1000 AND 9999`. El proveedor sólo da el año
  (`catalog.py:174`) y `release_date` es una fecha: inventar `YYYY-01-01` sería un dato falso. La página
  muestra `release_year` si `release_date` es NULL.
- **`album_track.upstream_missing_since timestamptz NULL`**: «no disponible en origen». Va en
  `album_track` y no en `track` porque la pista es compartida y puede estar en varios álbumes. **Nunca
  sale del servidor** (A3).
- **`album_track.provider_video_id text NULL`**: el `video_id` de esa posición en YouTube Music (ATV, o
  OMV si no hubo ATV, §1.3). Hace falta porque una posición OMV no tiene `track_recording` y la página,
  el lote y las escuchas se identifican por `video_id` (`external_pages.py:617-619`).
- **Permisos** `melora_app`: `SELECT, INSERT, UPDATE (fetched_at, refresh_claimed_until,
  upstream_suspect_since, last_failure_refresh_at)` en `album_provider_ref`; `INSERT` en `album`,
  `album_track`; `UPDATE (title, title_normalized, release_year, total_tracks, primary_artist_id)` en
  `album`; `UPDATE (track_no, upstream_missing_since, provider_video_id)` e `INSERT` en `album_track`.
  Sin `DELETE` en ninguna. El rol del worker necesita los suyos para S7 (§3.4) [R14].
- **Hipótesis a comprobar en S1** (auditoría): si algún trabajo existente de fusión o deduplicación
  reescribe `album_track.track_id` como `melora_app`. Si lo hace, necesita `UPDATE (track_id)` en
  `album_track` y S1 lo concede; si no, se dice en el informe de S1.
- Sin referencia a `app_user`: no entra en el `TRUNCATE` de `test_owner_bootstrap.py`, pero la pieza
  corre la batería de integración **entera** (`.claude/rules/server.md`).
- Los valores nuevos de `AuditAction` (§5) no necesitan migración: `audit_event.action` es texto libre
  [R11].

### 1.2 Lo que se guarda (D-257.2)

Todo menos audio. Álbum: `id` = **`uuid4`**, `title`, `title_normalized` y `normalizer_version` (con el
normalizador vigente), `created_at`, artista principal, `release_year`, `total_tracks` = nº de
posiciones, `release_type 'album'`, `edition 'standard'`, `artwork_id` = portada del proveedor. Lista
completa: una fila `album_track` por posición, `disc_no 1`, `track_no` = orden del proveedor,
`provider_video_id`. Las pistas quedan sin audio y la página las muestra «no están en tu servidor» como
cualquier pista del catálogo sin `track_asset` (D-186).

**Artista**: con la resolución que ya usa el código, `resolve_artist_for_insert`
(`search_result_materialization.py:247-253`, ADR-0025): por id de canal de YouTube Music si lo hay,
nunca sólo por nombre (D-206). El del álbum sale de `AlbumDetail.artists[0]` con su id; el de cada
pista, de `CandidateTrack.artists[0]`. **La copia guarda sólo el artista principal** del álbum: un
álbum con varios artistas en YouTube Music muestra uno en la copia. Se acepta [R12].

### 1.3 Pistas: ATV y OMV (D-257.8 frente a D-162)

La importación **y** el refresco leen con `fetch_album` [R1], que ya sustituye OMV por ATV mediante
`audio_playlist_id` (`external_search.py:228-265`). La pieza S0 hace que `FetchedAlbum` diga dos cosas
que hoy pierde [R2, R3]:

- **estado `NOT_FOUND`** distinto de `UNAVAILABLE`: `NOT_FOUND` = el proveedor contestó que el álbum no
  existe; `UNAVAILABLE` = `ProviderError` o limitación. **Sólo `NOT_FOUND` autoriza lo destructivo**
  (marcar todas las posiciones, §3.3; copia mínima, §6). Con `UNAVAILABLE`: nada cambia, se suelta la
  reserva y no se borra nada.
- **bandera de sustitución** (`audio_versions_resolved`): falsa cuando `_with_audio_versions` se tragó
  un `ProviderError`. El proveedor la expone y `fetch_album` la propaga.
- **Medido en S0 (2026-10-27, ytmusicapi 1.12.3, red real):** un `MPREb_` inexistente **no** da 404: da
  un `200` cuyo cuerpo hace fallar `nav` con `KeyError`, indistinguible de un cambio del upstream. S0 sólo
  traduce a `NOT_FOUND` un HTTP 404 explícito, así que **hoy `NOT_FOUND` no se dispara en la práctica**: un
  álbum retirado se trata como `UNAVAILABLE` (nada se marca, nada se borra, la copia se queda tal cual), y
  la copia mínima de §6 no llega a crearse. Es la dirección segura. Distinguir el «no existe» real dentro
  del cuerpo `200` queda en `improvements.md` §31.

«Sólo videoclip» significa **«sin ATV después de la sustitución»**. Por posición, en orden,
deduplicando por `video_id` y luego por `track_id` resuelto (dos `video_id` que llevan a la misma pista
violarían la PK de `album_track`, §7.4 paso 7.4):

- **ATV** (`MUSIC_VIDEO_TYPE_ATV`): `track_recording.video_id` ya existe ⇒ reutilizar
  (`resolve_live_track_id`). Si no ⇒ `track` (`is_official_audio = true`), `track_artist`,
  `track_recording` (`matched_manual`, sin `resolution_id`, como RS de ADR-0020 §1). El `INSERT` de
  cada grabación es `ON CONFLICT (video_id) DO NOTHING RETURNING`; vacío ⇒ se deshace la pista propia
  en su SAVEPOINT y se relee la ganadora, como `search_result_materialization.py:72-76,196-200`. Así dos
  importaciones de **álbumes distintos** que comparten una ATV nueva no chocan con el `UNIQUE` [R8].
- **OMV sin ATV** tras la sustitución: `track` con `is_official_audio = false` y **sin
  `track_recording`**. El id del videoclip **nunca** se escribe en `track_recording`: D-162 lo
  rechazaría al descargar y bloquearía el `UNIQUE (video_id)` (0020). Sólo queda en
  `album_track.provider_video_id`.
- **Sustitución fallida** (`audio_versions_resolved = false`) con alguna OMV: la importación **no
  escribe** y responde como proveedor caído (503, §2 paso 5), porque guardaría como OMV posiciones que
  sí tienen ATV. Sin OMV, la bandera no importa.
- **Descarga de una pista OMV**: es una pista del catálogo sin grabación, así que «Download» sigue el
  camino normal de matching, que prefiere ATV (`matching/resolver.py:552`) y rechaza el videoclip
  (D-162). El lote también, por S4c (§2).
- **Riesgo aceptado** [R6]: si el matching de una pista OMV acaba en un `video_id` ATV que ya tiene
  grabación de **otra** pista, `matching/service.py:446-493,718` captura
  `VideoIdTakenByOtherTrackError`, excluye el id y vuelve a decidir; tras dos choques pregunta al
  usuario. No rompe por `UNIQUE`, pero **no** reutiliza la otra pista: queda una pista canónica
  duplicada hasta una fusión (M24). Con la sustitución de R1 pasa a ser raro. Se acepta y se anota como
  mejora en `docs/improvements.md` al cerrar S2.
- Posición sin `video_id`, sin título o con duración fuera de `(0, MAX_DURATION_SECONDS]` ⇒ se omite
  (álbum parcial). Ninguna importable, sin artista de álbum o más de **200** posiciones ⇒ 422
  `library.album_not_importable`.
- Una pista ya existente **no se reescribe** (título, duración): es compartida. Sólo recibe carátula si
  no tenía (`_FILL_TRACK_ARTWORK_SQL`, `search_result_materialization.py:65-67`).

Importador nuevo `melora/catalog/album_import.py`: plan puro (sin red) + una función que escribe sobre
la conexión del llamador, sin `COMMIT` ni E/S, como `materialize_planned_on`
(`search_result_materialization.py:164-209`). Reutiliza `resolve_artist_for_insert`,
`resolve_live_track_id` y los `INSERT` de pista; **no** reutiliza `materialize_planned_on` entera porque
aplica el tope de búsqueda y audita por pista.

### 1.4 Relación del usuario

La de siempre: `saved_album (user_id, album_id, saved_at)` (`0027_library_saves.py:42`,
`library/saved_album_store.py`). Library → Albums sólo muestra lo que cada usuario guardó (D-257.1).

## 2. Guardar, quitar y descargar (D-257.1, .5, .6)

Se conservan las rutas que ya usa el cliente, `PUT/DELETE /api/v1/me/library/external-albums?browse_id=`
(`external_library.py:427-500`), con otro interior. Así el cliente no cambia de contrato.

**PUT**, cortando sin escribir hasta el paso 6:

1. `browse_id` no es de álbum ⇒ 422, sin proveedor (`_reject_write`, 438).
2. Limitador de escritura ⇒ 429 (el de hoy).
3. `album_provider_ref` ya tiene el `browse_id` ⇒ paso 7. Sin proveedor, sin tope, sólo
   `library.manage.own`.
4. Crear exige además **`downloads.request`** (ADR-0020: es el permiso que protege la otra escritura de
   usuario sobre el catálogo compartido; §7.13 lo quitó porque entonces no se escribía nada compartido).
   Sin él ⇒ 403. Tope diario por usuario **20 álbumes creados** (`album_import_daily_cap`, ajuste)
   contado sobre sus `catalog.album_import.created` ⇒ 429 `catalog.album_import_daily_cap`, forma de
   `SearchResultDailyCapReachedError`.
5. `fetch_album` fuera de transacción: limitado ⇒ 429 `external.rate_limited`; `UNAVAILABLE` o
   sustitución fallida con OMV (§1.3) ⇒ 503 `provider_unavailable`; `NOT_FOUND` ⇒ 404. Carátula
   registrada aquí con `ArtworkServing.register_source(album.images, "cover")`, como
   `bulk_downloads.py:194-198`.
6. Una transacción sin red: **`pg_advisory_xact_lock` por usuario** (`data/advisory_lock.py`) y
   **después** contar el tope [A6], importar (§1.3), `album_provider_ref`, auditoría. Carrera perdida ⇒
   SAVEPOINT deshecho y reutilizar el ganador sin volver a contar tope.
7. `put_saved_album` en su transacción. Respuesta 200 `{"saved_at", "album_id"}` (`album_id` es aditivo;
   el cliente lee sólo `saved_at`).

**Guardar no descarga** (D-257.6): ningún paso crea solicitudes.

**DELETE**: borra la fila `saved_album` del usuario resuelta por `album_provider_ref`; la copia se queda
(D-257.5, D-258). **Mientras la conversión (§6) no haya terminado**, borra además la fila
`saved_external_album` de ese usuario y `browse_id` [R9]. Sin copia o sin guardado ⇒ 204 igualmente.

`GET /me/library/external-albums` y el campo `saved_external_albums` del resumen
(`routes/library.py:357-360`) **siguen devolviendo las filas aún no convertidas** [R9]; tras la
conversión quedan vacío / 0 y se retiran con 0041 (§6.3). El cliente ya tolera su ausencia.

**«Download all» con copia** [R4]: si el `browse_id` tiene `album_provider_ref`, los `source_arguments`
del lote (`routes/bulk_downloads.py:186-203`, `acquisition/bulk_service.py:140,588-598`) construyen la
instantánea **desde `album_track`** en orden de `track_no`, con `track_id` del catálogo y **sin llamar
al proveedor**. Así una posición OMV entra como pista del catálogo (matching con preferencia ATV) y no
como `ExternalBulkTrack` rechazada por `VideoNotAudioError` (`bulk_drainer.py:106-112`). Las posiciones
marcadas sin audio no entran (D-258). Sin copia, igual que hoy (D-09, D-210). Es lo que hace cumplir
D-257.2 y D-257.8 en el lote. Pieza S4c.

## 3. Abrir el álbum (D-257.3, .4)

### 3.1 Diseño propio, no el de Spotify

**Esto no es como lo hace Spotify, y se dice como propio** (`.claude/rules/look-at-spotify-first.md`):
en Spotify el guardado es un id que apunta al catálogo **vivo** y nunca está desfasado [O,
`saved-album-refresh-research.md` §1]. Melora guarda una **copia** que se sirve al instante y se
refresca en segundo plano: un caché del catálogo vivo. Lo que sí imita a Spotify es lo que ve el
usuario: los cambios se aplican **sin aviso** (§1 de la investigación: «ninguna señal»), las pistas
retiradas se quedan en su sitio en gris (D-258), y una reedición con id nuevo no migra.

### 3.2 `GET /api/v1/external/albums/{browse_id}` con copia

Mismo cuerpo, misma ruta: **no hay redirección**. El cliente instalado parsea `ExternalAlbumPage`
estrictamente; cambiar la forma o mandar un 3xx rompería la página (memoria «aditivo no basta si el
parser discrimina»). Flujo:

1. Buscar `album_provider_ref` antes de `fetch_album` (`external_pages.py:715`).
2. **Sin copia** ⇒ como hoy (página viva del proveedor). Nadie crea una copia por abrir.
3. **Con copia y `fetched_at` no NULL** ⇒ sin proveedor, `external.status = "ok"` [R12]. Filas desde
   `album_track` en orden de `track_no`, todas con `catalog_row(..., video_id=provider_video_id)` (todas
   llevan `track`, que el cliente ya discrimina, `search_responses.dart:424`). Cabecera: `title`, el
   artista principal (§1.2), `year = release_year`, carátula del álbum (cadena del catálogo, `V` de
   `VirtualArtworkKind.ALBUM` si falta). `track_list.kind` **sigue siendo `external_album` con
   `id = browse_id`**: así el lote de «Download all» (que con copia lee la copia, §2), el recuadro de
   estado (D-209/D-214) y el contexto de escucha D-215 no cambian. Campos aditivos: `album.album_id` y,
   sólo en las filas marcadas, **`upstream: {"available": false}`**. La fecha `upstream_missing_since`
   **no se manda**: revelaría cuándo alguien abrió el álbum [A3]. Una fila marcada sin audio no ofrece
   descarga (D-258). `download_summary` (y las claves de `cancelled`) no cuentan las filas marcadas
   con `availability = not_available`, igual que el lote; una marcada con audio cuenta como disponible.
4. **Con copia y `fetched_at` NULL** (convertida sin lista, §6) ⇒ como el paso 2, y en segundo plano se
   completa la lista (§3.3) sin esperar a que caduque.
5. `user_state.is_saved` sale de `saved_album` del usuario sobre ese `album_id`;
   `available_actions: ["save_album"]` con `library.manage.own` si hay copia, y con los dos permisos si
   no la hay.

Abrir desde la búsqueda, la página del artista o Recently played lleva ya a esta ruta
(`routes.dart:49-50`, `recent_context_route.dart:16`), así que «quien lo abra, desde donde lo abra»
(D-257.4) se cumple **sin tocar las filas** de búsqueda ni de artista. Las entradas que no pasan por
aquí son Library → Albums (§7, C1) y la carátula de Recently played (§6.2, S4b).

### 3.3 Refresco en segundo plano

- **Lectura**: `fetch_album`, la misma de la importación [R1].
- **Cuándo**: tras servir una copia con `fetched_at` más antiguo que **30 días**
  (`album_refresh_max_age`, ajuste), o NULL. Se encola como tarea de fondo de la respuesta (el
  mecanismo de `touch_task_of`); la respuesta no espera.
- **Reserva**: `UPDATE album_provider_ref SET refresh_claimed_until = now() + 5 min WHERE … AND
  (refresh_claimed_until IS NULL OR refresh_claimed_until < now()) RETURNING refresh_claimed_until`; sin
  fila ⇒ otro lo hace. El valor devuelto es la ficha de la reserva (`:mine`).
- **Presupuesto de proveedor** [R7, A4]: **limitador propio**, global para el refresco, **30 llamadas
  /hora** (`album_refresh_hourly_budget`), **nunca** el cupo por usuario del `ExternalSearchService`
  (`external_search.py:235`). Cuenta **toda lectura intentada**, fallos incluidos. La unidad es una lectura de álbum: con videoclips son dos peticiones (`get_album` y `get_album_audio_tracks`), así que el techo en peticiones puede ser el doble (revisión C-SF2, 2026-10-27). Vive en memoria
  **por proceso**: el techo real es 30/h × procesos que refrescan. Hoy son la API, que es un solo
  proceso (§0, `api_entrypoint.py:153-155`), y el worker si llega S7. Si algún día la API corre con
  varios procesos, el límite tiene que pasar a la base de datos; S5 lo deja dicho en el código.
  Presupuesto agotado ⇒ sin llamada, reserva a NULL, se reintenta en la siguiente apertura. Nunca
  reintentos en bucle.
- **Resultado de la lectura**:
  - `UNAVAILABLE` o limitado ⇒ nada cambia, nada se borra; espera `refresh_claimed_until = now() +
    15 min` (no NULL) [R2, A4].
  - Sustitución fallida (`audio_versions_resolved = false`) con alguna OMV ⇒ se aplican **sólo los
    metadatos del álbum**; posiciones intactas, `fetched_at` sin cambiar, espera de 15 min [R3].
  - **Sospechosa** [A2]: `NOT_FOUND`, o respuesta válida que pierde **más del 50 %** de las posiciones
    presentes. Primera vez (`upstream_suspect_since` NULL) ⇒ no se marca nada,
    `upstream_suspect_since = now()`, `fetched_at` sin cambiar, reserva hasta `now() + 24 h`. Sólo si
    vuelve a ser sospechosa en un refresco **al menos 24 h después** de `upstream_suspect_since` se
    aplica (marcado incluido) y `upstream_suspect_since = NULL`. Una sola lectura fallida nunca pone
    `fetched_at = now()` con todo marcado.
  - Normal (respuesta validada y no vacía) ⇒ aplicar, `upstream_suspect_since = NULL`.
- **Carátula nueva**: sólo con `ArtworkServing.register_source(images, "cover")`, fuera de la
  transacción y con la misma lista de permitidos; nunca un `artwork_id` escrito desde una URL cruda
  [A5].
- **Aplicar** (una transacción, sin red):
  - **Vallado** [R10]: primero `SELECT … FOR UPDATE` de la fila de `album_provider_ref` y comprobar
    `refresh_claimed_until = :mine`; si no es suya, se deshace sin escribir.
  - **Unión obligatoria** [A7]: todo `UPDATE` de `album` y `album_track` lleva el `album_id` obtenido de
    esa fila de `album_provider_ref` (join o subconsulta); un álbum que no es copia nunca se toca.
  - **Tope** [A1]: presentes + ausentes conservadas ≤ **200**. Si lo nuevo lo superara, no se aplica
    nada de posiciones, se audita `catalog.album_import.refresh_skipped` y se pone la espera de 24 h (determinista: releer antes da lo mismo).
  - Metadatos del álbum (`title`, `title_normalized`, `release_year`, `total_tracks`, artista principal)
    y la portada registrada: se aplican.
  - Posición nueva (`video_id` que no estaba): pista como en §1.3, nueva fila `album_track`.
  - `video_id` que ya no viene: **se queda** con `upstream_missing_since = now()` (si era NULL). Nunca
    se borra ni se oculta. Si vuelve en otro refresco, se limpia a NULL y la fila se reactiva sola
    (D-258).
  - Orden: el del proveedor para lo presente; cada ausente queda tras su predecesor anterior (mezcla
    estable). Para no chocar con `ux_album_track_position` se desplaza primero todo a
    `track_no + 10000` y después se numera.
  - Las pistas existentes no se reescriben (son compartidas, §1.3).
  - `fetched_at = now()`, reserva a NULL. Auditoría `catalog.album_import.refreshed`.
- **Reedición con id nuevo**: es otro `browse_id` y otra copia; el guardado no migra (Spotify igual,
  investigación §1, [C]).
- **Álbum que desaparece**: sólo con `NOT_FOUND` confirmado dos veces (A2). La copia se queda, todas sus
  posiciones marcadas, `fetched_at = now()`. Una pista descargada sigue sonando.

### 3.4 Refresco por fallo (idea propia, última prioridad)

**Propuesta propia**, no de Spotify (investigación §3.4): si una descarga de una pista de un álbum con
copia falla contra YouTube por «no disponible», se pide un refresco de **ese** álbum aunque no tenga 30
días, como mucho **una vez cada 24 h por álbum** (`last_failure_refresh_at`) y dentro del presupuesto
del refresco (§3.3). Así una retirada se marca cuando importa sin bajar el intervalo general. **Corre en
el worker** [R14]: su rol de base de datos necesita los mismos permisos de §1.1 sobre
`album_provider_ref`, `album` y `album_track`, y el limitador es el del proceso del worker. Es pieza
aparte (S7) y puede quedarse fuera sin afectar al resto.

## 4. Carátulas y M27

- **Álbum**: `artwork_id` de la portada del proveedor al importar (paso 5 de §2) y al refrescar (§3.3),
  siempre por `register_source` [A5]. La preferencia ATV de D-255 (`artwork_backfill.py:72-110`) sólo
  entra si ese registro falló; entonces las ATV con grabación rellenan el álbum como cualquier álbum del
  catálogo, y las OMV (sin grabación, `is_official_audio = false`) nunca bloquean ni ganan.
- **Pistas ATV**: se les pone `artwork_id` = el de la portada del álbum si no tenían. YouTube Music no
  da imagen por pista en un álbum (`external_pages.py:765-768`) y la del ATV es la portada; así el
  barrido de arranque (`_SWEEP_PAGE_SQL[TRACK]`, 139-143) no hace una llamada por pista. Pistas OMV:
  NULL; heredan del álbum por la cadena pista → álbum.
- **Ids virtuales (D-252)**: el álbum sin portada se sirve con `V(ALBUM, album_id)`; cuando llega la
  imagen, el alias y el aviso en tiempo real funcionan como en cualquier álbum del catálogo. Los `V` de
  `SAVED_EXTERNAL_ALBUM` ya servidos se quedan como alias válidos; el valor del enum **no se borra**
  (está congelado, `artwork_virtual.py:36`).
- **Backfill y janitor**: tras la conversión (§6) `SAVED_EXTERNAL_ALBUM` sale de `_SWEEP_ORDER` y del
  encolado de `GET /me/library/external-albums` (`external_library.py:413-417`), y el janitor deja de
  leer `saved_external_album` (`artwork_janitor.py:89`); el valor de `BackfillEntity` se retira con la
  tabla.

## 5. Permisos, límites, auditoría y seguridad

| decisión | valor | por qué |
|---|---|---|
| Crear copia | `library.manage.own` **y** `downloads.request` | escribe el catálogo compartido (ADR-0020) |
| Guardar copia existente, quitar | `library.manage.own` | sólo toca `saved_album` del usuario |
| Tope diario de creación | 20 álbumes/usuario (ajuste), contado bajo bloqueo consultivo por usuario [A6] | cota de basura: 20 × 200 = 4000 pistas/día como máximo |
| Tamaño | 200 posiciones al importar; 200 presentes + ausentes al refrescar [A1] | cota por álbum; más ⇒ 422 / refresco omitido |
| Presupuesto de refresco | limitador propio, 30 llamadas intentadas/hora por proceso + 1/24 h/álbum por fallo; espera de 15 min tras fallo [R7, A4] | el proveedor es compartido con la búsqueda; nunca el cupo de un usuario |

**Auditoría** (valores nuevos de `AuditAction`, texto libre [R11]):
- `catalog.album_import.created`: actor = usuario y sesión, objetivo `album_id`, `browse_id`, nº de
  pistas creadas/reutilizadas. En la conversión (§6): **actor sistema, el usuario como sujeto** (no hay
  sesión al arrancar) y **no cuenta para el tope diario** [R13].
- `catalog.album_import.refreshed`: actor sistema, sin usuario; cambios en cifras.
- `catalog.album_import.refresh_skipped`: actor sistema; motivo (tope de 200 [A1]).

Guardar/quitar no se audita (tampoco hoy). Los eventos sólo los lee el administrador.

**Seguridad**:
- Ningún texto del cliente llega al catálogo: título, artista, año y lista salen siempre del proveedor;
  el cliente sólo manda un `browse_id` validado por regex.
- Anonimato: `album_provider_ref`, `album` y `album_track` no tienen columna de usuario; quién creó la
  copia sólo está en la auditoría. Las respuestas no dicen quién ni cuántos la guardaron, ni cuándo se
  refrescó o se marcó una pista [A3].
- Lo que **sí** se puede deducir, y se acepta porque es el producto (D-257.4): que la copia existe
  («alguien en este servidor guardó o convirtió este álbum»), por la página sin proveedor y por
  `album_id`. Ni quién ni cuándo. Para los 4 guardados ya existentes, ver §9 (A8).
- Lo destructivo sólo con `NOT_FOUND` confirmado (§1.3, §3.3); sin `DELETE` concedido; las copias que
  nadie guarda se quedan (D-258).
- Todo `UPDATE` del catálogo pasa por `album_provider_ref` [A7]; carátulas sólo por `register_source`
  [A5].
- `str(SQLAlchemyError)` nunca a los logs (`external_pages.py:470-472`).

## 6. Conversión única de lo existente (D-257.7)

**Bloqueada hasta que el owner responda A8 (§9).** Una migración no puede llamar al proveedor ni a
`resolve_artist_for_insert` con las reglas de hoy, así que **0040 sólo añade esquema** y la conversión
es un paso de arranque idempotente (`melora/library/saved_album_conversion.py`), con su propio presupuesto (30 lecturas/hora, constante, independiente del ajuste del refresco), no el de
§3.3:

1. Por cada fila de `saved_external_album` (4 en la base del owner):
   1. Con copia ya existente ⇒ ir a 3.
   2. Si no, importar como §2 pasos 5-6 **sin tope diario y sin contar para él**, auditoría `created`
      con actor sistema y el usuario dueño de la fila como sujeto [R13]. `UNAVAILABLE`, limitado o
      sustitución fallida con OMV ⇒ se deja para el siguiente arranque, nada se escribe ni se borra
      [R2]. **Sólo con `NOT_FOUND`** ⇒ copia mínima con título, artista (por nombre: crear artista
      nuevo, nunca unir, D-206), carátula de la fila y `fetched_at = NULL`; la lista se completa si el
      proveedor vuelve a darlo.
   3. Carátula: la de la fila (`saved_external_album.artwork_id`) pasa a `album.artwork_id` si éste es
      NULL.
   4. `saved_album` con el **`saved_at` original** (función nueva del store; `put_saved_album` pone
      `now()`), `ON CONFLICT DO NOTHING`.
   5. Borrar la fila de `saved_external_album`, en la misma transacción que 3-4.
2. **Escuchas D-215**: no se reescriben. Siguen con `context_kind = 'external_album'` y su `browse_id`,
   que sigue siendo la clave de la página (§3.2). Recently played resuelve título y carátula **por
   `album_provider_ref`** (`album.artwork_id`, o `V(ALBUM)` si falta) en vez de por
   `saved_external_album` (`routes/recently_played.py:212-232`) [R5]. Pieza S4b. No se toca el CHECK
   de `0031` ni hay migración de datos de escuchas.
3. **Tabla vieja**: queda vacía y sin escritores. Se borra en una migración posterior (0041) cuando el
   owner confirme `count(*) = 0` en su base, junto con las rutas y el campo del resumen de §2.
   **Requisitos previos de 0041** [R5]: `routes/recently_played.py` ya resuelto por
   `album_provider_ref` (S4b) y `media/artwork_janitor.py:89` sin leer `saved_external_album` (S6).
4. **Cambio de reparto (orquestador, 2026-10-27, en S6):** el janitor y el barrido de carátulas **no** dejan
   de leer `saved_external_album` en S6, sino con la 0041. Mientras quede una fila heredada sin convertir
   (por ejemplo, el proveedor caído en el arranque), el janitor tiene que seguir protegiendo su carátula.
   S6 es sólo la conversión; la retirada de §4 («Backfill y janitor») va junto al borrado de la tabla.

## 7. Cliente

Mínimo, porque el contrato se conserva:

- **C1 Library → Albums**: `saved_albums` del servidor gana `browse_id` (aditivo, sólo en álbumes con
  `album_provider_ref`); la tarjeta con `browse_id` abre `Routes.externalAlbum(browse_id)`, que es la
  página con Play/Shuffle/recuadro (D-209, D-214). Dejar de sumar `saved_external_albums` cuando el
  servidor ya no lo mande. Depende de S4b.
- **C2 Filas marcadas** (D-258): `upstream.available == false` ⇒ fila en gris con la marca **«Ya no
  disponible»** (D-258; en la interfaz inglesa, «No longer available», texto revisable), en su sitio y
  sin depender sólo del color (`docs/architecture/ui-feedback-guide.md`). Sin audio: **no se ofrece
  Download** mientras siga marcada. Con audio descargado: sigue sonando. Si en un refresco vuelve, la
  marca desaparece sola. Depende de S4a y S5.
- **C3 Save**: sigue optimista; errores nuevos `importCapReached` («You've reached today's limit for
  adding albums.») y `notImportable` («This album can't be added.») revierten con marca persistente
  (`ui-feedback.md` §3). Depende de S3.

Comprobar antes de C2 que `TrackListItemResponse.fromJson` (`catalog_responses.dart:499`) ignora
claves desconocidas.

## 8. Piezas (una por encargo)

| # | rol | ficheros | criterio de aceptación | depende de | migración |
|---|---|---|---|---|---|
| S1 | servidor | `migrations/versions/0040_album_provider_ref.py`, `audit` (valores nuevos) | §1.1 completo (con `upstream_suspect_since`); `downgrade` limpio; prueba de arquitectura verde; hipótesis de fusión de `album_track.track_id` comprobada y dicha; batería de integración **entera** verde | — | **sí, 0040** |
| S0 | servidor | proveedor + `interfaces/http/external_search.py` (`FetchedAlbum`) + unitarias | estado `NOT_FOUND` distinto de `UNAVAILABLE`; bandera `audio_versions_resolved` falsa cuando la sustitución se traga el `ProviderError`; llamadores actuales sin cambio de comportamiento | — | no |
| S2 | servidor | `catalog/album_import.py` + unitarias | plan puro (ATV/OMV tras sustitución/omitidas/422/sustitución fallida) y escritura sin red; `album.id` `uuid4`; `title_normalized`, `normalizer_version`, `created_at`; carrera ⇒ reutiliza ganador; `ON CONFLICT (video_id)` por grabación; OMV sin `track_recording`; pistas existentes intactas; ATV recibe portada si NULL | S0, S1 | no |
| T1 | prueba | `tests/integration/test_album_import.py` | dos importaciones concurrentes del mismo `browse_id` ⇒ una copia; **dos álbumes distintos concurrentes con una ATV nueva compartida ⇒ una grabación, sin error**; reutilización de pista por `video_id`; PK de `album_track` con `track_id` repetido | S2 | no |
| S3 | servidor | `routes/external_library.py` (PUT/DELETE), `saved_album_store.py` + unitarias | §2: permisos por caso, bloqueo consultivo antes del tope, 422/429/503/404 (`NOT_FOUND`), `album_id` en la respuesta, DELETE de la relación **y** de la fila heredada no convertida | S2 | no |
| T2 | prueba | integración de S3 | dos usuarios: el segundo no ve al primero, no gasta tope y su Library sólo muestra lo suyo; quitar deja la copia; topes concurrentes del mismo usuario no se pasan | S3 | no |
| S4a | servidor | `routes/external_pages.py` (`get_external_album`) + unitarias | §3.2: con copia **cero** llamadas al proveedor; mismo cuerpo; `external.status = "ok"`; sólo `upstream: {"available": false}` (sin fecha); fila marcada sin audio sin descarga; `track_list` sin cambios | S1, S2 | no |
| S4b | servidor | `routes/library.py` (`browse_id` en `saved_albums`), `routes/recently_played.py` + unitarias | §6.2: carátula y título por `album_provider_ref` (`album.artwork_id` o `V(ALBUM)`); `GET`/resumen siguen mostrando filas no convertidas | S1 | no |
| S4c | servidor | `routes/bulk_downloads.py`, `acquisition/bulk_service.py` + unitarias | §2: con copia, instantánea desde `album_track` sin proveedor; OMV entra como pista del catálogo; marcadas sin audio excluidas; sin copia, igual que hoy | S1, S2 | no |
| S5 | servidor | `catalog/album_refresh.py` + unitarias | §3.3: caducidad, reserva y vallado, limitador propio por proceso que cuenta intentos, espera de 15 min, `NOT_FOUND`/caída > 50 % confirmada a las 24 h, sustitución fallida ⇒ sólo metadatos, tope 200 ⇒ omitido y auditado, `register_source`, unión con `album_provider_ref`, mezcla estable, marca/desmarca, nunca borra | S0, S2 | no |
| T3 | prueba | integración de S5 | pista retirada queda marcada y su audio suena; vuelve ⇒ desmarcada; reordenación sin violar `ux_album_track_position`; **sustitución fallida con OMV ⇒ posiciones intactas y reserva soltada**; `UNAVAILABLE` no cambia nada; `NOT_FOUND` una vez no marca, dos con 24 h sí; **un álbum no importado nunca se toca** [A7] | S5 | no |
| S6 | servidor | `library/saved_album_conversion.py`, arranque, `artwork_backfill.py` (retirar del barrido), `media/artwork_janitor.py` (dejar de leer `saved_external_album`) + unitarias | §6: idempotente, `saved_at` original, carátula conservada, filas borradas sólo al convertir, copia mínima sólo con `NOT_FOUND`, auditoría con actor sistema y sujeto usuario, fuera del tope; janitor sin la tabla vieja (§4). **No empieza sin la respuesta de A8** | S2, S3, S4b, A8 | no |
| T4 | prueba | integración de S6 | base con filas `saved_external_album` de dos usuarios ⇒ convertidas una vez; segundo arranque no hace nada; proveedor caído ⇒ nada borrado | S6 | no |
| S7 | servidor | gancho en la adquisición (worker), permisos del rol del worker + unitarias | §3.4; **última prioridad**, opcional | S5 | quizá (permisos del worker) |
| C1 | cliente | repositorio de guardados, tarjeta de Library → Albums (dos shells) | §7 C1 | S4b | no |
| C2 | cliente | fila de pista en la página de álbum externo (dos shells) | §7 C2 (D-258), lista de `ui-feedback-guide.md` §3 | S4a, S5 | no |
| C3 | cliente | controlador de Save | §7 C3 | S3 | no |

Orden: S1 → S0 → S2 → T1 → S3 → T2 → S4a → S4b → S4c → S5 → T3 → S6 → T4 → (S7). C1-C3 pueden
solaparse con el servidor (`model-policy.md` regla 7) en cuanto esté su dependencia. Antes del paquete
de prueba: revisión y auditoría del diff (`milestone-gates.md`). Recordar al owner reconstruir la imagen
de `api`+`worker`.

## 9. Decidido y pendiente

**Decidido (D-258, owner, 2026-10-27):**
- Una pista de un álbum guardado que desaparece de YouTube y no está descargada se muestra **en gris con
  «Ya no disponible»**, en su sitio; no se puede descargar mientras siga así y, si vuelve, se reactiva
  sola. Es lo que hace Spotify por defecto. Con audio descargado se muestra y suena (§3.3, §7 C2).
- Una copia de álbum que ya nadie tiene guardada **se queda siempre** en el servidor (§2, §5).

**Pregunta para el owner (A8, bloquea S6):** convertir los **4 guardados privados que ya existen**
publica «alguien en este servidor guardó X» para cada uno: cualquier usuario que abra ese álbum lo
verá servido desde la copia (§5). En un servidor doméstico con pocos usuarios eso puede acercarse a
revelar **quién**. ¿Lo aceptas para esos 4, o prefieres otra salida para lo existente?
