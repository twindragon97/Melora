# Guardar un álbum de YouTube Music: copia en el catálogo del servidor (D-257)

Estado: **especificación**, 2026-10-27. Corrección de M10, no parte de M27. Sustituye a D-207 y a
`m10-external-library.md` §7.13 (522-565); parte del diseño nunca implementado de §7.4 (267-328) y lo
actualiza con D-257 puntos 2, 3 y 8. D-199 (artista seguido = enlace vivo) no cambia.

Entradas: `docs/discovery/open-questions.md` D-200 (3746), D-207 (3798), D-209 (3815), D-210 (3826),
D-214 (3854), D-215 (3860), D-162 (3494), D-255 (4240), D-257 (4251);
`docs/discovery/saved-album-refresh-research.md` (investigación de Spotify, 2026-10-27).

## 0. Hechos medidos en el código (no re-derivar)

| hecho | dónde |
|---|---|
| Guardar hoy escribe sólo la tabla privada `saved_external_album` (título, artista, carátula), nunca el catálogo | `library/saved_external_album_store.py:1-11,29-34`; ruta `interfaces/http/routes/external_library.py:427-479` |
| La página externa llama a `fetch_album` **en cada apertura** y compone filas por `video_id` | `routes/external_pages.py:701-788` (proveedor en 715) |
| Las filas se componen por `video_id`: con grabación ⇒ fila del catálogo (`catalog_row`, lleva `video_id`), sin ella ⇒ fila externa | `external_pages.py:385-436` |
| `track_list`, `active_bulk` y `download_summary` de la página van por `browse_id` (`kind: external_album`) | `external_pages.py:604-632` |
| «Download all» de un álbum externo vuelve a pedir el álbum al proveedor | `routes/bulk_downloads.py:178-203` |
| El alta de una pista desde búsqueda: plan puro + transacción sin red, SAVEPOINT ante carrera de `track_recording` | `catalog/search_result_materialization.py:164-209,243-295` |
| Ese plan **rechaza el videoclip** (OMV) por D-162 | `catalog/materialization.py:120-127` |
| `AlbumDetail` trae `title`, `artists` (con id), `year` (int), `tracks` (`CandidateTrack` con `video_type`, `duration_s`, `track_number`), `audio_playlist_id`, `images` | `providers/catalog.py:101-113,167-179` |
| `album`: `release_date date NULL`, `release_type`/`edition` con CHECK, `total_tracks NULL`; `album_track` PK `(album_id, track_id)` y UNIQUE `(album_id, disc_no, track_no)` | `migrations/versions/0006_catalog.py:154-184,230-247` |
| `melora_app` sólo tiene `INSERT` en `artist, track, track_artist` (no en `album`, `album_track`) | `0022_catalog_materialization_insert.py:25-30` |
| `artwork_id` en `album` y `saved_external_album`, `UPDATE (artwork_id)` concedido | `0039_artwork.py:53-56,142-156` |
| Relleno de carátula: álbum desde sus pistas con preferencia ATV (D-255) y barrido de arranque que incluye `saved_external_album` | `media/artwork_backfill.py:55-166` |
| Id virtual `V` = HMAC sobre `(kind, entity_id)`; valores del enum **congelados** | `media/artwork_virtual.py:26-63` |
| Escuchas con contexto `external_album` llevan `browse_id` + foto del título | `0031_listen_external_album.py:1-20,71-73` |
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
| `fetched_at` | timestamptz NULL | última lectura buena del proveedor; NULL = falta la lista |
| `refresh_claimed_until` | timestamptz NULL | reserva del refresco (§3.3) |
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
  `album_track` y no en `track` porque la pista es compartida y puede estar en varios álbumes.
- **`album_track.provider_video_id text NULL`**: el `video_id` de esa posición en YouTube Music (ATV u
  OMV). Hace falta porque una posición OMV no tiene `track_recording` (§1.3) y la página, el lote y las
  escuchas se identifican por `video_id` (`external_pages.py:617-619`).
- **Permisos** `melora_app`: `SELECT, INSERT, UPDATE (fetched_at, refresh_claimed_until,
  last_failure_refresh_at)` en `album_provider_ref`; `INSERT` en `album`, `album_track`; `UPDATE (title,
  title_normalized, release_year, total_tracks, primary_artist_id)` en `album`; `UPDATE (track_no,
  upstream_missing_since, provider_video_id)` e `INSERT` en `album_track`. Sin `DELETE` en ninguna.
- Sin referencia a `app_user`: no entra en el `TRUNCATE` de `test_owner_bootstrap.py`, pero la pieza
  corre la batería de integración **entera** (`.claude/rules/server.md`).
- Si `audit_event.action` tiene CHECK por tupla, los valores nuevos (§5) entran como **tupla literal**
  con el nombre que busca la prueba de arquitectura.

### 1.2 Lo que se guarda (D-257.2)

Todo menos audio. Álbum: `title`, artista principal, `release_year`, `total_tracks` = nº de posiciones,
`release_type 'album'`, `edition 'standard'`, `artwork_id` = portada del proveedor. Lista completa: una
fila `album_track` por posición, `disc_no 1`, `track_no` = orden del proveedor, `provider_video_id`. Las
pistas quedan sin audio y la página las muestra «no están en tu servidor» como cualquier pista del
catálogo sin `track_asset` (D-186).

**Artista**: con la resolución que ya usa el código, `resolve_artist_for_insert`
(`search_result_materialization.py:247-253`, ADR-0025): por id de canal de YouTube Music si lo hay,
nunca sólo por nombre (D-206). El del álbum sale de `AlbumDetail.artists[0]` con su id; el de cada
pista, de `CandidateTrack.artists[0]`.

### 1.3 Pistas: ATV y OMV (D-257.8 frente a D-162)

Por posición, en orden, deduplicando por `video_id` y luego por `track_id` resuelto (dos `video_id` que
llevan a la misma pista violarían la PK de `album_track`, §7.4 paso 7.4):

- **ATV** (`MUSIC_VIDEO_TYPE_ATV`): `track_recording.video_id` ya existe ⇒ reutilizar
  (`resolve_live_track_id`). Si no ⇒ `track` (`is_official_audio = true`), `track_artist`,
  `track_recording` (`matched_manual`, sin `resolution_id`, como RS de ADR-0020 §1).
- **OMV** (sólo videoclip): `track` con `is_official_audio = false` y **sin `track_recording`**. El id
  del videoclip **nunca** se escribe en `track_recording`: D-162 lo rechazaría al descargar y bloquearía
  el `UNIQUE (video_id)` (0020). Sólo queda en `album_track.provider_video_id`.
- **Descarga**: una pista OMV es una pista del catálogo sin grabación, así que «Download» sigue el
  camino normal de matching, que prefiere ATV (`matching/resolver.py:552`) y rechaza el videoclip
  (D-162). Así se cumple «al descargar se prefiere la versión de audio». La importación **no** pide la
  lista `OLAK5uy_` (`audio_playlist_id`): sería una segunda llamada por álbum.
- **Riesgo a verificar en la pieza S2** (no es pregunta al owner): si el matching de una pista OMV
  acaba en un `video_id` ATV que ya tiene grabación de **otra** pista, comprobar que la adquisición
  reutiliza esa pista (`resolve_live_track_id`) en vez de fallar contra el `UNIQUE`. Si falla, es un
  hallazgo que se anota antes de seguir.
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

## 2. Guardar y quitar (D-257.1, .5, .6)

Se conservan las rutas que ya usa el cliente, `PUT/DELETE /api/v1/me/library/external-albums?browse_id=`
(`external_library.py:427-500`), con otro interior. Así el cliente no cambia de contrato.

**PUT**, cortando sin escribir hasta el paso 6:

1. `browse_id` no es de álbum ⇒ 422, sin proveedor (`_reject_write`, 438).
2. Limitador de escritura ⇒ 429 (el de hoy).
3. `album_provider_ref` ya tiene el `browse_id` ⇒ paso 7. Sin proveedor, sin tope, sólo
   `library.manage.own`.
4. Crear exige además **`downloads.request`** (ADR-0020: es el permiso que protege la otra escritura de
   usuario sobre el catálogo compartido; §7.13 lo quitó porque entonces no se escribía nada compartido).
   Sin él ⇒ 403. Tope diario por usuario **20 álbumes creados**
   (`album_import_daily_cap`, ajuste) contado sobre sus `catalog.album_import.created` ⇒ 429
   `catalog.album_import_daily_cap`, forma de `SearchResultDailyCapReachedError`.
5. `fetch_album` fuera de transacción: limitado ⇒ 429 `external.rate_limited`; caído ⇒ 503
   `provider_unavailable`; inexistente ⇒ 404. Carátula registrada aquí con
   `ArtworkServing.register_source(album.images, "cover")`, como `bulk_downloads.py:194-198`.
6. Una transacción sin red: repetir el tope, importar (§1.3), `album_provider_ref`, auditoría.
   Carrera perdida ⇒ SAVEPOINT deshecho y reutilizar el ganador sin volver a contar tope.
7. `put_saved_album` en su transacción. Respuesta 200 `{"saved_at", "album_id"}` (`album_id` es aditivo;
   el cliente lee sólo `saved_at`).

**Guardar no descarga** (D-257.6): ningún paso crea solicitudes. «Download all» sigue igual (D-09,
D-210, `bulk_downloads.py:178-203`).

**DELETE**: borra sólo la fila `saved_album` del usuario resuelta por `album_provider_ref`; la copia se
queda (D-257.5). Sin copia o sin guardado ⇒ 204 igualmente.

`GET /me/library/external-albums` y el campo `saved_external_albums` del resumen
(`routes/library.py:357-360`) quedan devolviendo vacío / 0 tras la conversión (§6), y se retiran en el
milestone siguiente; el cliente ya tolera su ausencia.

## 3. Abrir el álbum (D-257.3, .4)

### 3.1 Diseño propio, no el de Spotify

**Esto no es como lo hace Spotify, y se dice como propio** (`.claude/rules/look-at-spotify-first.md`):
en Spotify el guardado es un id que apunta al catálogo **vivo** y nunca está desfasado [O,
`saved-album-refresh-research.md` §1]. Melora guarda una **copia** que se sirve al instante y se
refresca en segundo plano: un caché del catálogo vivo. Lo que sí imita a Spotify es lo que ve el
usuario: los cambios se aplican **sin aviso** (§1 de la investigación: «ninguna señal»), las pistas
retiradas se quedan en su sitio marcadas, y una reedición con id nuevo no migra.

### 3.2 `GET /api/v1/external/albums/{browse_id}` con copia

Mismo cuerpo, misma ruta: **no hay redirección**. El cliente instalado parsea `ExternalAlbumPage`
estrictamente; cambiar la forma o mandar un 3xx rompería la página (memoria «aditivo no basta si el
parser discrimina»). Flujo:

1. Buscar `album_provider_ref` antes de `fetch_album` (`external_pages.py:715`).
2. **Sin copia** ⇒ como hoy (página viva del proveedor). Nadie crea una copia por abrir.
3. **Con copia y `fetched_at` no NULL** ⇒ sin proveedor. Filas desde `album_track` en orden de
   `track_no`, todas con `catalog_row(..., video_id=provider_video_id)` (todas llevan `track`, que el
   cliente ya discrimina, `search_responses.dart:424`). Cabecera: `title`, artistas, `year =
   release_year`, carátula del álbum (cadena del catálogo, `V` de `VirtualArtworkKind.ALBUM` si falta).
   `track_list.kind` **sigue siendo `external_album` con `id = browse_id`**: así el lote de
   «Download all», el recuadro de estado (D-209/D-214) y el contexto de escucha D-215 no cambian.
   Campos aditivos: `album.album_id` y, por fila, `upstream: {"available": false, "missing_since": …}`
   sólo en las marcadas.
4. **Con copia y `fetched_at` NULL** (convertida sin lista, §6) ⇒ como el paso 2, y en segundo plano se
   completa la lista (§3.3) sin esperar a que caduque.
5. `user_state.is_saved` sale de `saved_album` del usuario sobre ese `album_id`;
   `available_actions: ["save_album"]` con `library.manage.own` si hay copia, y con los dos permisos si
   no la hay.

Abrir desde la búsqueda, la página del artista o Recently played lleva ya a esta ruta
(`routes.dart:49-50`, `recent_context_route.dart:16`), así que «quien lo abra, desde donde lo abra»
(D-257.4) se cumple **sin tocar las filas** de búsqueda ni de artista. La única entrada que no pasa por
aquí es Library → Albums (§7, C1).

### 3.3 Refresco en segundo plano

- **Cuándo**: tras servir una copia con `fetched_at` más antiguo que **30 días**
  (`album_refresh_max_age`, ajuste), o NULL. Se encola como tarea de fondo de la respuesta (el
  mecanismo de `touch_task_of`); la respuesta no espera.
- **Reserva**: `UPDATE album_provider_ref SET refresh_claimed_until = now() + 5 min WHERE … AND
  (refresh_claimed_until IS NULL OR refresh_claimed_until < now()) RETURNING`; sin fila ⇒ otro lo hace.
- **Presupuesto de proveedor**: global, **30 refrescos/hora** (`album_refresh_hourly_budget`), contado
  con el cupo del `ExternalSearchService` (una instancia, `external_pages.py:693`). Agotado o proveedor
  limitando ⇒ se suelta la reserva y se reintenta en la siguiente apertura. Nunca reintentos en bucle.
- **Aplicar** (una transacción, sin red):
  - Metadatos del álbum (`title`, `release_year`, `total_tracks`, artista) y portada nueva: se aplican.
  - Posición nueva (`video_id` que no estaba): pista como en §1.3, nueva fila `album_track`.
  - `video_id` que ya no viene: **se queda** con `upstream_missing_since = now()` (si era NULL). Nunca
    se borra ni se oculta. Si vuelve en otro refresco, se limpia a NULL.
  - Orden: el del proveedor para lo presente; cada ausente queda tras su predecesor anterior (mezcla
    estable). Para no chocar con `ux_album_track_position` se desplaza primero todo a
    `track_no + 10000` y después se numera.
  - Las pistas existentes no se reescriben (son compartidas, §1.3).
  - `fetched_at = now()`, reserva a NULL.
- **Reedición con id nuevo**: es otro `browse_id` y otra copia; el guardado no migra (Spotify igual,
  investigación §1, [C]).
- **Álbum que desaparece** (proveedor responde «no existe»): la copia se queda, todas sus posiciones
  marcadas, `fetched_at = now()`. Una pista descargada sigue sonando.

### 3.4 Refresco por fallo (idea propia, última prioridad)

**Propuesta propia**, no de Spotify (investigación §3.4): si una descarga de una pista de un álbum con
copia falla contra YouTube por «no disponible», se pide un refresco de **ese** álbum aunque no tenga 30
días, como mucho **una vez cada 24 h por álbum** (`last_failure_refresh_at`) y dentro del presupuesto
global. Así una retirada se marca cuando importa sin bajar el intervalo general. Es pieza aparte (S7) y
puede quedarse fuera sin afectar al resto.

## 4. Carátulas y M27

- **Álbum**: `artwork_id` de la portada del proveedor al importar (paso 5 de §2), que es la oficial. La
  preferencia ATV de D-255 (`artwork_backfill.py:72-110`) sólo entra si ese registro falló; entonces las
  ATV con grabación rellenan el álbum como cualquier álbum del catálogo, y las OMV (sin grabación,
  `is_official_audio = false`) nunca bloquean ni ganan.
- **Pistas ATV**: se les pone `artwork_id` = el de la portada del álbum si no tenían. YouTube Music no
  da imagen por pista en un álbum (`external_pages.py:765-768`) y la del ATV es la portada; así el
  barrido de arranque (`_SWEEP_PAGE_SQL[TRACK]`, 139-143) no hace una llamada por pista. Pistas OMV:
  NULL; heredan del álbum por la cadena pista → álbum.
- **Ids virtuales (D-252)**: el álbum sin portada se sirve con `V(ALBUM, album_id)`; cuando llega la
  imagen, el alias y el aviso en tiempo real funcionan como en cualquier álbum del catálogo. Los `V` de
  `SAVED_EXTERNAL_ALBUM` ya servidos se quedan como alias válidos; el valor del enum **no se borra**
  (está congelado, `artwork_virtual.py:36`).
- **Backfill**: tras la conversión (§6) `SAVED_EXTERNAL_ALBUM` sale de `_SWEEP_ORDER` y del encolado de
  `GET /me/library/external-albums` (`external_library.py:413-417`); el valor de `BackfillEntity` se
  retira con la tabla.

## 5. Permisos, límites, auditoría y seguridad

| decisión | valor | por qué |
|---|---|---|
| Crear copia | `library.manage.own` **y** `downloads.request` | escribe el catálogo compartido (ADR-0020) |
| Guardar copia existente, quitar | `library.manage.own` | sólo toca `saved_album` del usuario |
| Tope diario de creación | 20 álbumes/usuario (ajuste) | cota de basura: 20 × 200 = 4000 pistas/día como máximo |
| Tamaño | 200 posiciones | cota por álbum; más ⇒ 422 |
| Presupuesto de refresco | 30/hora global + 1/24 h/álbum por fallo | el proveedor es compartido con la búsqueda |

**Auditoría** (valores nuevos de `AuditAction`): `catalog.album_import.created` (actor = usuario y
sesión, objetivo `album_id`, `browse_id`, nº de pistas creadas/reutilizadas) y
`catalog.album_import.refreshed` (actor sistema, sin usuario; cambios en cifras). Guardar/quitar no se
audita (tampoco hoy). Los eventos sólo los lee el administrador.

**Seguridad**:
- Ningún texto del cliente llega al catálogo: título, artista, año y lista salen siempre del proveedor;
  el cliente sólo manda un `browse_id` validado por regex.
- Anonimato: `album_provider_ref`, `album` y `album_track` no tienen columna de usuario; quién creó la
  copia sólo está en la auditoría. Las respuestas no dicen quién ni cuántos la guardaron.
- Lo que **sí** se puede deducir, y se acepta porque es el producto (D-257.4): que la copia existe
  («alguien en este servidor guardó o convirtió este álbum»), por la página sin proveedor y por
  `album_id`. Ni quién ni cuándo.
- Sin `DELETE` concedido; la limpieza de copias que nadie guarda queda fuera (pregunta 2).
- `str(SQLAlchemyError)` nunca a los logs (`external_pages.py:470-472`).

## 6. Conversión única de lo existente (D-257.7)

Una migración no puede llamar al proveedor ni a `resolve_artist_for_insert` con las reglas de hoy, así
que **0040 sólo añade esquema** y la conversión es un paso de arranque idempotente
(`melora/library/saved_album_conversion.py`), con el ritmo del presupuesto de §3.3:

1. Por cada fila de `saved_external_album` (4 en la base del owner):
   1. Con copia ya existente ⇒ ir a 3.
   2. Si no, importar como §2 pasos 5-6 **sin tope diario** (auditoría `created` con el usuario dueño
      de la fila). Proveedor limitado o caído ⇒ se deja para el siguiente arranque. Álbum inexistente ⇒
      copia mínima con título, artista (por nombre: crear artista nuevo, nunca unir, D-206), carátula
      de la fila y `fetched_at = NULL`; la lista se completa si el proveedor vuelve a darlo.
   3. Carátula: la de la fila (`saved_external_album.artwork_id`) pasa a `album.artwork_id` si éste es
      NULL.
   4. `saved_album` con el **`saved_at` original** (función nueva del store; `put_saved_album` pone
      `now()`), `ON CONFLICT DO NOTHING`.
   5. Borrar la fila de `saved_external_album`, en la misma transacción que 3-4.
2. **Escuchas D-215**: no se reescriben. Siguen con `context_kind = 'external_album'` y su `browse_id`,
   que sigue siendo la clave de la página (§3.2); con copia, Recently played resuelve título y
   carátula por `album_provider_ref`. Así no se toca el CHECK de `0031` ni hay migración de datos de
   escuchas.
3. **Tabla vieja**: queda vacía y sin escritores. Se borra en una migración posterior (0041) cuando el
   owner confirme `count(*) = 0` en su base, junto con las rutas y el campo del resumen de §2.

## 7. Cliente

Mínimo, porque el contrato se conserva:

- **C1 Library → Albums**: `saved_albums` del servidor gana `browse_id` (aditivo, sólo en álbumes con
  `album_provider_ref`); la tarjeta con `browse_id` abre `Routes.externalAlbum(browse_id)`, que es la
  página con Play/Shuffle/recuadro (D-209, D-214). Dejar de pedir y sumar `saved_external_albums`.
- **C2 Filas marcadas**: `upstream.available == false` ⇒ marca «Not available on YouTube Music» (texto
  propio, revisable) en gris, sin depender sólo del color (`docs/architecture/ui-feedback-guide.md`);
  si la pista tiene audio sigue sonando; si no, Download sigue ofrecido (puede fallar el matching).
- **C3 Save**: sigue optimista; errores nuevos `importCapReached` («You've reached today's limit for
  adding albums.») y `notImportable` («This album can't be added.») revierten con marca persistente
  (`ui-feedback.md` §3).

Comprobar antes de C2 que `TrackListItemResponse.fromJson` (`catalog_responses.dart:499`) ignora
claves desconocidas.

## 8. Piezas (una por encargo)

| # | rol | ficheros | criterio de aceptación | migración |
|---|---|---|---|---|
| S1 | servidor | `migrations/versions/0040_album_provider_ref.py`, `audit` (valores nuevos) | §1.1 completo; `downgrade` limpio; prueba de arquitectura verde; batería de integración **entera** verde | **sí, 0040** |
| S2 | servidor | `catalog/album_import.py` + unitarias | plan puro (ATV/OMV/omitidas/422) y escritura sin red; carrera ⇒ reutiliza ganador; OMV sin `track_recording`; pistas existentes intactas; ATV recibe portada si NULL; verificado el riesgo de §1.3 | no |
| T1 | prueba | `tests/integration/test_album_import.py` | dos importaciones concurrentes del mismo `browse_id` ⇒ una copia; reutilización de pista por `video_id`; PK de `album_track` con `track_id` repetido | no |
| S3 | servidor | `routes/external_library.py` (PUT/DELETE), `saved_album_store.py` + unitarias | §2: permisos por caso, tope, 422/429/503/404, `album_id` en la respuesta, DELETE sólo la relación | no |
| T2 | prueba | integración de S3 | dos usuarios: el segundo no ve al primero, no gasta tope y su Library sólo muestra lo suyo; quitar deja la copia | no |
| S4 | servidor | `routes/external_pages.py` (`get_external_album`), `routes/library.py` (`browse_id` en `saved_albums`) + unitarias | §3.2: con copia **cero** llamadas al proveedor; mismo cuerpo; `upstream` en marcadas; `track_list` sin cambios | no |
| S5 | servidor | `catalog/album_refresh.py` + unitarias | §3.3: caducidad, reserva, presupuesto, mezcla estable, marca/desmarca, nunca borra | no |
| T3 | prueba | integración de S5 | pista retirada queda marcada y su audio suena; vuelve ⇒ desmarcada; reordenación sin violar `ux_album_track_position` | no |
| S6 | servidor | `library/saved_album_conversion.py`, arranque, `artwork_backfill.py` (retirar del barrido) + unitarias | §6: idempotente, `saved_at` original, carátula conservada, filas borradas sólo al convertir | no |
| T4 | prueba | integración de S6 | base con filas `saved_external_album` de dos usuarios ⇒ convertidas una vez; segundo arranque no hace nada | no |
| S7 | servidor | gancho en la adquisición + unitarias | §3.4; **última prioridad**, opcional | no |
| C1 | cliente | repositorio de guardados, tarjeta de Library → Albums (dos shells) | §7 C1 | no |
| C2 | cliente | fila de pista en la página de álbum externo (dos shells) | §7 C2, lista de `ui-feedback-guide.md` §3 | no |
| C3 | cliente | controlador de Save | §7 C3 | no |

Orden: S1 → S2 → T1 → S3 → T2 → S4 → S5 → T3 → S6 → T4 → (S7). C1-C3 pueden solaparse con el
servidor (`model-policy.md` regla 7). Antes del paquete de prueba: revisión y auditoría del diff
(`milestone-gates.md`). Recordar al owner reconstruir la imagen de `api`+`worker`.

## 9. Preguntas para el owner (sólo producto)

1. **Pistas «no disponibles en origen» sin audio**: ¿se muestran en gris con la marca (como Spotify
   por defecto, recomendado) o se ocultan con un ajuste tipo «Show unavailable songs»? Con audio
   descargado se muestran siempre y suenan.
2. **Copias que ya nadie guarda**: ¿se quedan para siempre (recomendado: abrir el álbum sigue siendo
   instantáneo para cualquiera, y la cota de basura es de §5) o se borran tras un tiempo sin guardados
   ni descargas?
