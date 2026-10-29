# M20 · Importar de Spotify

Fecha: 2026-10-28. Origen: **D-280..D-283**. Entradas (hechos con `fichero:línea`, no se repiten aquí):
ADR-0032 (modelo de datos, migración 0042; enmienda de ADR-0023 §2 aceptada por el orquestador),
`docs/discovery/m20-spotify-import-inventory.md`, `docs/specifications/integrations/spotify-import.md` (mecanismo y
taxonomía de errores §3), `docs/research/spotify-import-2026-10.md` §6 (sonda medida hoy).

Marcas: **[DM-n]** decisión del arquitecto en esta spec; **[a verificar en la pieza]** dato no leído al escribirla
que la pieza comprueba al empezar (no es una decisión abierta: si el dato contradice la spec, la pieza para y avisa).

## 0. Decidido y lo que esta spec añade

Del owner (literal, no se reabre): copia, no sync (D-31); todas las posiciones en el orden de Spotify, las no
resueltas como filas con estado que no se reproducen (D-281.4); **mixes personalizados se importan avisando** de que
llega la versión genérica (D-281.3); **progreso mixto**: pantalla de espera/progreso con botón para pasar a segundo
plano (D-281.5); **tres tipos de enlace**: playlist, álbum ⇒ guardado como álbum (D-282.1/D-257), canción ⇒ se abre
o «Needs your pick» (D-282.2); reimportar ⇒ aviso con abrir / copia aparte (D-282.3); sin `downloads.request` ⇒
importa con «Descargar» desactivada (D-282.4); entra entera hasta 10 000, descargas sobrantes «en espera» (D-283.1);
resync fuera, origen guardado (D-283.2); marca «Imported from Spotify» con enlace (D-283.3); portada = mosaico M28,
nunca la de Spotify (D-283.4); lectura cortada ⇒ falla entera (D-283.5); locales/episodios omitidos y contados
(D-283.6); al terminar «Open playlist» + «Needs your pick», y aviso igual en segundo plano (D-283.7); P11: recortar.

Decisiones de esta spec:
- **[DM-1] Forma del cable de las filas no resueltas:** clave hermana `unresolved_items` en el detalle; `items` no
  cambia de significado (§1.5). Motivo: el cliente instalado parsea cada `items[].row` con
  `TrackListItemResponse.fromJson`, que **exige** `track`, `user_state`, `availability`…
  (`catalog_responses.dart:507-527`, vía `playlists_repository.dart:543`): una fila sin pista dentro de `items`
  lanzaría `FormatException` y tiraría el detalle entero. Con la clave hermana el instalado no se rompe al leer.
- **[DM-2] `track_count` cuenta sólo filas con pista**; las otras van en `unresolved_count` (nuevo). Así el
  instalado sigue viendo `track_count == items.length` y el `total_duration_ms` sigue cuadrando.
- **[DM-3] Dónde corre lectura y resolución:** un `PlaylistImportRunner` con `run_turn`/`run_forever`, arrancado en el
  *lifespan* del proceso `api` bajo advisory lock de sesión **clave 12** (`data/advisory_lock.py:57-71`: la 10 es SQL,
  la 11 de álbumes, la 12 libre). Precedente exacto: el drenador de M14 (`acquisition/bulk_drainer.py:1-20`,
  arrancado en `app.py:305,382,853`), que ya usa `ResolutionService` (`matching/service.py:220-277`, proveedor
  perezoso porque `ytmusicapi` sólo está en la imagen) y la materialización. El `worker`
  (`worker/main.py:205-223`) no construye hoy `ResolutionService` ni la materialización: moverlo allí es una pieza
  más sin beneficio medido. Si el orquestador prefiere el `worker`, el cambio es sólo dónde se arranca `run_forever`;
  el resto de la spec no cambia.
- **[DM-4] Progreso en tiempo real = aviso, no datos:** evento SSE nuevo `playlist_import.changed` con
  `{import_id, playlist_id, state}`; el cliente relee `GET /me/spotify-imports/{id}`. El cliente instalado
  descarta eventos desconocidos (`realtime_events.dart:209-210`, `default: return null`), así que es aditivo seguro.
- **[DM-5] Vista previa sin portada de Spotify:** la vista previa pinta el degradado con iniciales de M28 caso 0
  (lo que la playlist mostrará hasta tener carátulas). D-30 pide «portada» y D-283.4 prohíbe bajar la de Spotify;
  enlazarla desde el cliente filtraría su IP a Spotify. Propia, dicha como propia.
- **[DM-6] Detección de mixes personalizados:** heurística por id, `37i9dQZF1E…` (Daily Mix, On Repeat…) y
  `37i9dQZEVX…` (Discover Weekly, Release Radar), **sin verificar** (conocimiento general). Un falso negativo sólo
  quita el aviso; nunca bloquea. La lista de prefijos es una constante con nombre en el proveedor.
- **[DM-7] Tipos de ítem:** se clasifica primero por `uri` y después por `__typename` (§2.3). Un ítem que no encaja
  en ninguno ⇒ la lectura **falla** con `provider_changed` (nunca omitirlo en silencio, D-40).
- **[DM-8] El lote de descarga se crea perezosamente** con la primera fila resuelta (reutilizada o resuelta luego),
  no vacío al crear la importación.
- **[DM-9] Los picks de importación salen en Descargas** («Needs your pick» de `/me/downloads`) como filas sin pista
  con `display_snapshot` (ADR-0032 §3.4). El parser instalado ya tolera `track_id` nulo y `display_snapshot`
  (`downloads_responses.dart:454-473`); que el *tap* con `trackId == null` y sin `external_video_id` abra la hoja por
  `resolution_id` (`needs_pick_screen.dart:73-87` ya lo admite) es **[a verificar en la pieza C6]**.
- **[DM-10] Topes propios** (configurables, defaults): vista previa 20/min por usuario; 1 importación en `reading`
  por usuario; 5 sin terminar (`reading`+`resolving`) por usuario; ritmo de resolución 1 búsqueda/s global con
  reparto por turnos entre usuarios (D-56). Nombres en `platform/config.py` junto a los de M14.
- **[DM-11] Retención:** `playlist_import` terminado o fallido se purga a los **30 días** de `finished_at`
  (alineado con D-58). La playlist, su origen y sus filas no se tocan.

## 1. Contrato HTTP

Todas bajo sesión; errores en el formato `problem` existente con `code`. Ninguna respuesta lleva token, cabeceras ni
URLs internas de Spotify. Prefijo: `/api/v1/me/spotify-imports` (privado del usuario; `me` como el resto de rutas
privadas).

### 1.1 Validación de la URL (servidor; el cliente aplica la misma regla para detectar, §4.1)

Acepta, tras recortar espacios: `https://open.spotify.com/[intl-xx/]{playlist|album|track}/<id>[?…]` (`intl-xx` =
`intl-` + 2-5 letras/guion; host exacto `open.spotify.com`, esquema `https` o sin esquema) y
`spotify:{playlist|album|track}:<id>`. `<id>` = `^[0-9A-Za-z]{22}$`. Se ignoran query y fragmento. Longitud de la
entrada ≤ 512. Cualquier otra cosa (incluidos `artist`, `show`, `episode`, otros hosts, `spotify.link` acortado)
⇒ `422 spotify_import.url_unsupported`. **La URL pegada no se persiste ni se registra en logs**; sólo el id.

### 1.2 `POST /me/spotify-imports/preview`

Cuerpo `{ "url": "…" }`. Lee cabecera + primera página (≤100) y **no persiste nada**.

```json
{ "kind": "playlist",
  "spotify_id": "37i9dQZF1DX4UtSsGT1Sbe",
  "name": "All Out 80s", "name_truncated": false,
  "description": "…|null", "description_truncated": false,
  "owner_name": "Spotify|null",
  "total": 150, "skipped_local": 0, "skipped_episode": 0,
  "is_personalized_mix": false,
  "sample": [ {"title":"…","artists":["…"],"duration_ms":215000}, … ],   // ≤ 10
  "already_imported": [ {"playlist_id":"…","name":"…","imported_at":"…"} ],  // del mismo usuario, no borradas
  "can_download": true }
```

- `total` = `content.totalCount`; `skipped_*` cuentan sólo lo visto en la primera página (texto del cliente:
  «at least»; el definitivo sale en el resumen).
- `name` recortado a 100 y `description` a 300 **por puntos de código**, sin cortar un par sustituto; el flag lo
  dice para que el cliente avise (P11).
- `already_imported` ⇒ el cliente muestra D-282.3 (abrir / importar otra vez como copia).
- `can_download` = permiso `downloads.request` (D-282.4).
- `kind: "album"` y `kind: "track"` **no** pasan por aquí: ver §1.6/§1.7. El cliente llama a `preview` sólo con
  enlaces de playlist; si recibe uno de álbum/canción, `preview` responde `422 spotify_import.wrong_kind` con
  `{"kind": "album"}` para que el cliente redirija.

Errores (todos de §1.8): `url_unsupported`, `not_found`, `unavailable`, `rate_limited`, `upstream_timeout`,
`too_many_requests` (tope propio [DM-10]).

### 1.3 `POST /me/spotify-imports`

Cuerpo `{ "url": "…", "download": true, "allow_duplicate": false }`.

- `download: true` sin `downloads.request` ⇒ `403 spotify_import.download_forbidden`.
- Si ya existe una importada viva del mismo origen y `allow_duplicate` es `false` ⇒
  `409 spotify_import.already_imported` con `already_imported` como en §1.2 (carrera entre vista previa y crear).
- Topes: `429 spotify_import.too_many_active` (`Retry-After`) si hay una en `reading` o 5 sin terminar.
- Límite de playlists del usuario (`MAX_PLAYLISTS_PER_USER`) ya alcanzado ⇒ `409 playlist.limit_reached` (código
  existente) **antes** de leer.
- Éxito ⇒ `202` con el cuerpo de §1.4 (`state: "reading"`) y `Location`. **La lectura no ocurre dentro de la
  petición**: la hace el runner [DM-3]. El cliente no espera a Spotify con la conexión abierta.

### 1.4 `GET /me/spotify-imports/{import_id}` y `GET /me/spotify-imports?active=true`

```json
{ "id": "…", "state": "reading|resolving|finished|failed",
  "failure_class": null,
  "spotify_id": "…", "spotify_url": "https://open.spotify.com/playlist/<id>",
  "playlist_id": "…|null", "name": "…|null",
  "download_requested": true, "bulk_id": "…|null",
  "is_personalized_mix": false,
  "counts": { "total": 150, "skipped_local": 0, "skipped_episode": 0,
              "matched": 120, "already_on_server": 40, "downloaded": 30,
              "pending": 12, "needs_pick": 10, "not_found": 8, "download_failed": 2 },
  "paused_until": null,
  "created_at": "…", "finished_at": null }
```

- `counts` **se derivan** al leer (ADR-0032 §4): filas de la playlist + estado de su expediente + ítems del lote.
  Las seis cifras de D-30 son `matched` (encontradas), `downloaded`, `already_on_server` (ya existentes), `pending`,
  `needs_pick`, `download_failed` (fallidas); `not_found` es la séptima y el resumen la muestra aparte. En `reading`
  todas a 0 salvo `total` (desconocido ⇒ `null`).
- `paused_until`: instante de `next_search_result_slot_at` si el usuario agotó el tope diario de materialización y
  quedan filas `queued`; si no, `null` (§2.5).
- La lista (`?active=true` ⇒ `reading`/`resolving`; sin filtro ⇒ las de 30 días) sirve al cliente para reconstruir
  el estado al arrancar o reconectar. Ajena o inexistente ⇒ `404 spotify_import.not_found` uniforme.

`state` y `failure_class` (tuplas literales `_PLAYLIST_IMPORT_STATES`, `_PLAYLIST_IMPORT_FAILURES` en 0042):

| `failure_class` | Origen (spec de integración §3) | Texto del cliente |
|---|---|---|
| `not_found` | `NOT_FOUND` (404 del embed: privada, inexistente o retirada) | «We couldn't find that playlist, or it isn't public.» |
| `unavailable` | `EMBED_SHAPE_CHANGED`, `TOKEN_NOT_FOUND`, `TOKEN_REJECTED` tras reintento, `PERSISTED_QUERY_NOT_FOUND` | «Importing from Spotify is temporarily unavailable.» (D-40) |
| `provider_changed` | ítem de tipo desconocido [DM-7], esquema de `playlistV2` irreconocible | igual que `unavailable` (log operativo distinto) |
| `incomplete` | `INCOMPLETE_RESULT` | «Spotify stopped answering halfway. Nothing was imported — try again.» |
| `rate_limited` | 429 agotado el *backoff* | «Spotify is limiting requests. Try again in a few minutes.» |
| `upstream_timeout` | 5xx/timeout agotados | «Spotify isn't responding. Try again.» |
| `too_large` | `totalCount` > `MAX_ITEMS_PER_PLAYLIST` | «This playlist has more than 10,000 songs.» |
| `interrupted` | el proceso se reinició en `reading` (ADR-0032 §4.4) | «The import was interrupted. Try again.» |

### 1.5 Detalle de playlist (`GET /me/playlists/{id}`): origen, filas no resueltas, importación activa

Aditivo sobre `playlist_detail_body` (`routes/playlists.py:301-355`) y `playlist_summary_body` (`:284-298`):

```json
"playlist": { …, "track_count": 120, "unresolved_count": 30,
  "origin": { "provider": "spotify", "url": "https://open.spotify.com/playlist/<id>",
              "imported_at": "…" } | null },
"items": [ …solo filas con pista, forma de hoy; row.position sigue siendo la posición real 1-based… ],
"unresolved_items": [
  { "item_id": "…", "added_at": "…", "position": 3,          // 1-based, mismo espacio que row.position
    "resolution_id": "…",
    "status": "pending|needs_pick|not_found",
    "title": "…", "artists": ["…"], "album": "…|null", "duration_ms": 215000 } ],
"active_import": { "id": "…", "state": "resolving", "pending": 12, "total": 150 } | null
```

- `origin` y `unresolved_count` en **todo** resumen (lista, detalle, `PATCH`, recientes), siempre presentes.
  `PlaylistSummary.fromJson` lee claves concretas (m28 §1, `playlists_repository.dart:29-38`): aditivo seguro.
- Mapeo de estado (ADR-0032 «queda para la spec»): con `track_id` ⇒ va en `items`; sin pista y
  `queued`/`transient_failure` ⇒ `pending`; `needs_choice` ⇒ `needs_pick`; `no_candidates`/
  `insufficient_metadata`/`dismissed`/`expired` ⇒ `not_found`. Cualquier otro estado sin pista ⇒ `not_found` y log
  (no 500).
- Datos de la fila salen del expediente (`target_*`, `0011_matching.py:105-108`); `duration_ms` =
  `target_duration_s × 1000`. **Sin carátula** (sin identidad no hay cadena; el cliente pinta el hueco neutro).
- **Mutaciones sobre filas no resueltas:** `DELETE` del ítem funciona igual y sube `revision`; `move` usa el mismo
  `to_index` 0-based sobre **todas** las filas (no cambia el contrato). Añadir a mano nunca crea filas sin pista.
- `track_count` [DM-2] y `total_duration_ms` sólo con pista. `download_summary`, lotes («Download all»), mosaico
  (M28), cola, encadenado, `recently_played` y `like_store` **sólo filas con `track_id`**.
- **Cliente instalado (medido):** lee el detalle sin romperse y ve sólo las filas con pista. Riesgo aceptado y
  anotado: si **mueve** una fila de una playlist importada con huecos, su `to_index` se cuenta sin los huecos y el
  servidor la coloca desplazada (no corrompe: el orden sigue siendo denso y el `If-Match` vale). Mitigación: el
  paquete del owner instala el cliente nuevo antes de probar; ninguna playlist con huecos existe hasta que el
  cliente nuevo importa una.

### 1.6 Enlace de álbum: `POST /me/spotify-imports/album`

Cuerpo `{ "url": "…" }`. Lee nombre, artista y nº de pistas del embed de álbum **[a verificar en la pieza S7: la
sonda sólo midió playlists]**, busca en YouTube Music y puntúa con el mismo `scoring` de álbum que use hoy el
buscador **[a verificar en la pieza]**:

- Candidata de confianza alta ⇒ guarda por el camino de D-257 (el mismo servicio que `PUT
  /me/library/external-albums?browse_id=…`, `external_library.py:389-411`, incluido «copia ya hecha») y responde
  `200 {"outcome":"saved","album_ref":"ytm:MPREb_…"}`; el cliente abre `/albums/{ref}` (página única, ADR-0031).
- Si no ⇒ `200 {"outcome":"choose","candidates":[{browse_id,title,artists,year,track_count,artwork}…≤5]}`; el
  usuario elige y el cliente llama a la ruta `PUT` existente. Sin candidatas ⇒ `404 spotify_import.album_not_found`.
- Permiso: `library.manage.own` (el de la ruta reutilizada). Topes del guardado de D-257 sin cambios. No crea
  `playlist_import` ni origen (ADR-0032 §5).

### 1.7 Enlace de canción: `POST /me/spotify-imports/track`

Cuerpo `{ "url": "…" }`. No descarga (D-282.2).

- Mapeo ya resuelto para `spotify:track:<id>` (índice de 0042) ⇒ `200 {"outcome":"open","row":{fila de pista de
  catálogo, misma forma que una fila de `/search`}}`, sin llamar a Spotify.
- Si no: lee el embed de pista **[a verificar en S8]**, crea/reutiliza el expediente abierto del usuario
  (`request_kind='import'`, `source_reference='spotify:track:<id>'`, único parcial de 0042) y lo resuelve en la
  propia petición con `ResolutionService` (una sola búsqueda, como hace hoy M12 `routes/matching.py:236`):
  confianza alta ⇒ materializa (tope diario incluido) y responde `open`; dudosa ⇒
  `200 {"outcome":"pick","resolution_id":"…"}` y el cliente abre la hoja de versiones existente; sin candidatas ⇒
  `404 spotify_import.track_not_found`. Tope diario agotado ⇒ `429` con el código del tope existente.

### 1.8 Errores comunes

| HTTP | `code` | Cuándo |
|---|---|---|
| 422 | `spotify_import.url_unsupported` | §1.1 |
| 422 | `spotify_import.wrong_kind` | §1.2 |
| 404 | `spotify_import.not_found` | playlist/álbum/pista inexistente o privada en Spotify; o trabajo ajeno/inexistente |
| 503 | `spotify_import.unavailable` | familia `unavailable`/`provider_changed` de §1.4 |
| 503 | `spotify_import.rate_limited` | 429 de Spotify (`Retry-After` si lo dio) |
| 504 | `spotify_import.upstream_timeout` | 5xx/timeout de Spotify |
| 429 | `spotify_import.too_many_requests` / `too_many_active` | [DM-10] |
| 403 | `spotify_import.download_forbidden` | §1.3 |
| 409 | `spotify_import.already_imported` | §1.3 |

### 1.9 Tiempo real

`playlist_import.changed` `{import_id, playlist_id|null, state}` por: creación, paso a `resolving`, cada **lote de
filas resueltas** (como mucho uno cada 2 s por importación, agregado en el runner) y fin. Viaja por un canal
`NOTIFY melora_imports` con `{user_id, import_id}` y el *hub* lo entrega sólo a las sesiones de ese usuario;
`NOTIFY` no está autenticado (`realtime/listener.py:7`), así que el payload sólo provoca una relectura autenticada,
nunca transporta datos. Además, la llegada de una pista resuelta que entra al lote dispara los `downloads.*` de M14
como hoy. Al reconectar (`hello`) el cliente relee `?active=true`.

## 2. Servidor

### 2.1 Proveedor (`providers/spotify_import.py`, detrás de `PlaylistImportProvider`)

- Interfaz (D-32, ADR-0002): `read_playlist_head(id) -> PlaylistHead`, `read_playlist(id) -> PlaylistImportResult`,
  `read_album(id)`, `read_track(id)`. Modelo normalizado de la spec de integración §4 (con `completeness`,
  `retrieval_path`, `duration_ms` sin truncar). **Nada de Spotify sale de este módulo**; prueba de arquitectura: ningún
  módulo fuera de `providers/spotify_import*.py` contiene `spotify.com`, `pathfinder` ni `__NEXT_DATA__`.
- **Sin código de Downtify** (GPL-3.0, D-01): se implementa desde la spec de integración, que describe el
  comportamiento; el encargo lo repite.
- **Hosts fijos** (SSRF): `https://open.spotify.com/embed/{playlist|album|track}/<id>` y
  `https://api-partner.spotify.com/pathfinder/v1/query`. La URL se **construye** desde el id validado; nunca se
  sigue una URL que venga del usuario ni de una respuesta (sin redirecciones a otros hosts: `follow_redirects=False`
  o, si hace falta, sólo a esos dos hosts). Sin bajar imágenes. TLS normal (`security.md`).
- `httpx.AsyncClient` propio: timeout 10 s por petición (conexión 5 s), tamaño máximo de respuesta 5 MB (embed) /
  2 MB (página GraphQL) leído en *streaming* y cortado; UA de Chrome y `Accept-Language` como la spec §1.2.
- **Token:** se saca del embed (ruta de la spec §1.3; si falta ⇒ `TOKEN_NOT_FOUND`), vive en una variable local de
  la lectura, **nunca** en logs, excepciones, base ni caché. Antes de cada página: si `now ≥ expiración − 60 s`
  (`accessTokenExpirationTimestampMs`, sonda §6), se renueva releyendo el embed. 401/403 ⇒ una renovación y un
  reintento de **esa** página; el segundo ⇒ `TOKEN_REJECTED`.
- **Paginación:** `limit=100`, `offset += len(items)`, hasta `offset ≥ totalCount` o página vacía. Al final,
  `len(leídos) + skipped < totalCount` ⇒ `INCOMPLETE_RESULT`. `totalCount > MAX_ITEMS_PER_PLAYLIST` ⇒ `too_large`
  **antes** de paginar.
- **Fallback del embed:** sólo si `pathfinder` falla con `PERSISTED_QUERY_NOT_FOUND`/`TOKEN_*` **y** el embed trae
  **menos de 100** filas (100 exactas = posiblemente cortado, sonda §6 ⇒ `INCOMPLETE_RESULT`). `retrieval_path =
  embed_fallback` en el log; los artistas salen de `subtitle` (más débil para el *matching*, no para la identidad:
  D-206 no se toca).
- **Reintentos:** 429 ⇒ respeta `Retry-After` hasta 30 s, máx. 3; 5xx/timeout ⇒ *backoff* 1-2-4 s, máx. 3. Agotados
  ⇒ la lectura entera falla (D-283.5).
- Log por lectura: id, `retrieval_path`, nº de páginas, `totalCount`, clase de error. Nunca token, nunca URL pegada,
  nunca títulos (son datos del usuario).

### 2.2 Clasificación de ítems [DM-7]

Por `uri` primero: `spotify:track:` ⇒ pista (exige `name`; sin nombre ⇒ `provider_changed`); `spotify:local:` ⇒
`skipped_local`; `spotify:episode:` ⇒ `skipped_episode`. Si falta `uri`: `__typename` `Track` ⇒ pista,
`LocalTrack`/`Episode` ⇒ el contador correspondiente. Cualquier otra combinación ⇒ `provider_changed`. **La forma
real de locales/episodios está sin medir (sonda §6.5)**: se cubre con fixtures sintéticos de ambas formas y con una
grabación real en F0 (§6).

### 2.3 Creación (ADR-0032 §4, una transacción)

Tras lectura completa: `playlist` con origen (`origin_revision` = `revisionId`), nombre/descripción recortados,
**todas** las filas en el orden de Spotify; cada una: si existe expediente con `track_id` para su
`source_reference` ⇒ apunta a él y copia `track_id`; si no, reutiliza el expediente abierto del usuario (único
parcial) o crea uno `import`/`queued` con `requested_by_user_id` = dueño. Valida antes `MAX_PLAYLISTS_PER_USER` con
el lock de creación de playlists (clave 7, como hoy). `state = resolving` (o `finished` si nada quedó `queued`).
Nombre por defecto si viene vacío: «Imported playlist». Tras el commit: `NOTIFY`.

### 2.4 Resolución (runner [DM-3])

`run_turn`: (1) marca `failed/interrupted` las `reading` de un arranque anterior (sólo en el primer turno);
(2) toma las `reading` nuevas, de una en una por usuario, y lee (§2.1-§2.3); (3) toma hasta N expedientes
`queued` de importación (y `transient_failure` con `updated_at` > 10 min), en **turno rotatorio por usuario**
(D-56), y para cada uno llama a un método nuevo `ResolutionService.resolve_queued(resolution_id)` que busca con
`target_*` (sin pista previa) y escribe el resultado; confianza alta ⇒ materializa desde el `video_id`
(`catalog/search_result_materialization.py`, transacción sin red, ADR-0020 §4.2) y en la **misma transacción**
rellena `track_id` de todas las `playlist_item` con ese `resolution_id` **sin subir `revision`**, más el ítem de lote
(ADR-0032 §3.2, [DM-8]); (4) cierra a `finished` las importaciones sin filas `queued`. Cada expediente en su
transacción corta; un fallo de uno se registra y el turno sigue (patrón de `bulk_drainer.py:18-19`).

- La elección manual (`POST /resolutions/{id}/choice`, `routes/matching.py:318`) gana los mismos efectos
  (materializar si no hay pista, rellenar filas, lote): ADR-0032 §3.1.
- **Consumidores de `queued`** (resolvedor, rutas M12, `list_own_open_picks` `matching/store.py:580-603` con su
  `JOIN track` interno, vistas de administración, cualquier expiración): ninguno lo trata como resultado; la lista
  exacta la saca la pieza S1 con `grep` de `ResolutionState` y la deja en su informe.
- **Lectores de `playlist_item.track_id` nulo** (ADR-0032 Consecuencias): `library/playlist_store.py` (detalle:
  `LEFT JOIN` + rama sin pista; recuentos: con pista), `routes/playlists.py` (§1.5), `media/artwork_refs.py` y
  `media/artwork_janitor.py` (filtrar `IS NOT NULL`), `library/like_store.py`,
  `interfaces/http/listen_visibility.py`, `catalog/demo_seed.py`, `recently_played`, los productores de lotes con
  `source_kind='playlist'` **[a verificar en la pieza S2: tratamiento exacto por fichero, en su informe]**.

### 2.5 Tope diario y descargas

- Materializar consume el tope diario de resultados de búsqueda del **dueño** (`audit/search_result_audit.py`,
  mismo que M14 `daily_cap`). Agotado ⇒ el runner salta a ese usuario hasta `next_search_result_slot_at`; sus filas
  siguen `pending` y `GET` expone `paused_until` (derivado, nada persistido).
- `download_requested` ⇒ `bulk_download_request(source_kind='playlist_import', source_ref=<import.id>)` [DM-8]; el
  cupo D-57, «en espera» D-283.1 y el tiempo real son los de M14 sin cambios. Si el lote ya terminó cuando se
  resuelve una fila, descarga individual de siempre.

### 2.6 Privacidad y seguridad

- Todo es del usuario: `playlist_import`, origen, filas, expedientes abiertos; caen con él (`CASCADE`/`SET NULL`).
  Lo único compartido es el **mapeo resuelto** `spotify:track:<id>` → pista, que **no expone el solicitante**: la
  fila reutilizada no devuelve `requested_by_user_id` ni nada del expediente ajeno salvo `target_*`/`track_id`, y
  ninguna respuesta indica si la pista vino de otro usuario. `already_imported` mira sólo playlists propias.
- Toda consulta por `import_id`/`playlist_id` filtra por `user_id` en la propia sentencia; ajeno ⇒ 404 uniforme.
- SSRF y token: §2.1. Entrada: §1.1. Recortes por puntos de código; textos de Spotify se tratan como texto plano
  (el cliente nunca los interpreta como HTML/markdown).
- Auditoría: alta de importación y materializaciones por el camino existente (la materialización ya audita).

## 3. Migración 0042

La de ADR-0032 «Consecuencias», más: tuplas `_PLAYLIST_IMPORT_STATES = ('reading','resolving','finished','failed')`
y `_PLAYLIST_IMPORT_FAILURES` = las 8 de §1.4; `_STATES` de `match_resolution` completa con `queued`;
`playlist_import` al `TRUNCATE` de `tests/integration/test_owner_bootstrap.py` y a `USER_SCOPED_TABLES`. Comprobación
en base de que un expediente **sin pista** referenciado por una fila tiene `requested_by_user_id` = dueño: **no**
(regla del servicio, probada en T1); un *trigger* por fila costaría más de lo que protege.

## 4. Cliente

### 4.1 Corrección del mock de M0 (pieza C1, temprana; inventario §6)

1. Regex con `intl-xx/`, `?si=`, `album`, `track` (§1.1) en `domain/spotify_import.dart:12-19`.
2. Search: pegar un enlace válido **abre el flujo directamente** (D-30), pasando la URL
   (`search_screen.dart:760-770`, `desktop_search_screen.dart:741-757`); ya no la tarjeta de confirmación.
3. Shell: la pantalla deja de fijar `MeloraShell.mobile` (`spotify_import_screen.dart:110…199`); escritorio se monta
   como modal/página de escritorio (§4.3).
4. `ownerName` anulable (D-53). 5. Textos `playlistResync*` se borran (resync fuera, D-283.2);
   `detailKindImportedPlaylist` se reutiliza para la marca. 6. Fuera la URL demo `PROVIDERDOWN` y el mock
   (`import_controller.dart:33-46`): el controlador pasa a usar el repositorio real (C3).

### 4.2 Pantalla de importación — **montada con componentes existentes** (no hay prototipo: CAP-117)

La aprobación del owner del paquete cubre esta composición. Piezas reutilizadas, por nombre:

| Paso | Composición |
|---|---|
| Entrada | Campo de búsqueda existente (pegar en Search, D-30) o «Import playlist» de Library (`library_index_screens.dart:253-256`, `desktop_library_screen.dart:281-282`); en escritorio también «+» de la barra lateral ⇒ menú «New playlist / Import from Spotify». El formulario es el de hoy (`spotify_import_screen.dart:80-207`) |
| Vista previa | Cabecera de `DetailScaffold`/`detail_desktop` con `PlaylistCover` caso 0 [DM-5], nombre, «by {owner}» si hay, «{total} songs»; avisos en `StatusBanner` (`onboarding_widgets.dart:45`): mix personalizado («Spotify makes this mix for each listener. You'll get the generic version, not yours.»), recorte, locales/episodios («Local files and podcast episodes aren't imported»); muestra de pistas con `TrackRow` en modo deshabilitado; interruptor «Download missing songs» (activo por defecto, desactivado con texto si `can_download=false`); botones Import/Cancel |
| Ya importada | Hoja `MeloraSheet` con `SheetRow` «Open it» / «Import another copy» (D-282.3) |
| Progreso | Misma cabecera + `ProgressStrip` (`ui/progress_strip.dart`) con «Reading from Spotify…» (indeterminado) y después «Finding songs · 45 of 150» (determinado); `StateCountChip` (`detail_scaffold.dart:699`) con matched / needs pick / not found; botón secundario **«Continue in background»** siempre visible |
| Resumen | Las cifras de D-30 en `StateCountChip`; botones «Open playlist» y, si `needs_pick > 0`, «Review {n} picks» (abre la playlist filtrada en esas filas) |
| Error | `StatusBanner` con el texto de §1.4 y «Try again»; nunca playlist creada |

«Continue in background» (o salir con atrás) cierra la pantalla y la importación sigue (D-281.5): progreso en la
**cabecera de la playlist** (`ProgressStrip` + recuento, de `active_import`) y en **Descargas** (tarjeta por
importación activa con la caja de progreso de lote de M14 **[a verificar en C5 el widget exacto que pinta un lote en
`downloads_screen.dart`/`desktop_downloads_screen.dart`]**); al terminar, aviso con el sistema de avisos existente
(`ToastController`, `MobileToastHost`, `_Toast` de `desktop_shell.dart:321`) con «Open playlist» y, si hay
pendientes, «Needs your pick»; si falla, aviso con «Try again». Un aviso de terminado no se muestra si la pantalla de
progreso de esa importación está abierta (ya lo ve).

### 4.3 Móvil y escritorio

Móvil: página a pantalla completa en `MeloraShell.mobile` (ruta `/import/spotify?url=…`). Escritorio: página del
área de contenido con la cabecera de `detail_desktop` (no shell móvil); misma ruta en `desktop_router.dart:179`.

### 4.4 Playlist importada

- Marca bajo el título: «Imported from Spotify» (`detailKindImportedPlaylist`), pulsable ⇒ abre `origin.url` en el
  navegador del sistema (sólo `https://open.spotify.com/playlist/<id>` regenerado del id; nunca la URL del servidor
  tal cual sin validar).
- Fusión `items` + `unresolved_items` por `position`. Fila no resuelta = `TrackRow`/`TrackTableRow` atenuada, sin
  carátula, no reproducible (se salta en cola y encadenado, como una no disponible) con `_Pill`/`StateChip`:
  «Looking for it…» (pendiente, con animación de espera distinta de pausa), «Needs your pick» (pulsable ⇒
  `showNeedsPickSheetForResolution(resolutionId, trackId: null)`), «Not found» (menú: quitar de la playlist).
- Al resolverse una fila, la fila cambia **en su sitio** con fundido de 200 ms (en seco con `disableAnimations` o
  `reduceMotion`) y se anuncia («{title} found»), agrupado si llegan varias.
- Cabecera: «120 songs · 30 pending» con `unresolved_count`.

### 4.5 Álbum y canción

Pegar un enlace de álbum ⇒ pantalla de importación con «Finding the album on YouTube Music…» ⇒ `saved` abre la página
de álbum con aviso «Saved to your library»; `choose` muestra las candidatas como filas de álbum de búsqueda y al
elegir llama al `PUT` de D-257. Enlace de canción ⇒ `open` muestra la fila en Search como resultado único con sus
acciones; `pick` abre la hoja de versiones existente.

### 4.6 `ui-feedback-guide.md` §3

Cada botón responde en ≤ 100 ms en el propio control (Import pasa a «Starting…» deshabilitado); la espera de
Spotify es indeterminada y rotulada (no parece pausa); un fallo deja `StatusBanner` persistente, nunca sólo un aviso
efímero; nada optimista se revierte en silencio (si `POST` falla, la pantalla vuelve a la vista previa con el
error); estados con texto e icono, no sólo color; cambios anunciados; animaciones paradas con `disableAnimations`
**y** `reduceMotion`.

## 5. Pruebas

Sin red en ninguna: el proveedor recibe un `httpx.MockTransport` con **respuestas grabadas** de F0. Cada prueba exige
verla en rojo con su mutación, **pegar la salida, revertir** y comprobar `git diff` limpio de `src`/`lib`.

| Id | Lado | Qué | Mutación |
|---|---|---|---|
| U-P1 | servidor unit | URL: `intl-es/`, `?si=`, `spotify:` URI, 3 tipos; rechaza `artist`, otro host, id de 21/23, 513 caracteres | quitar `intl-` |
| U-P2 | servidor unit | paginación 150 = 100+50 (fixture All Out 80s); `totalCount` > leídos ⇒ `INCOMPLETE_RESULT`; embed de 100 exactas ⇒ incompleto; de 50 ⇒ válido | quitar la comparación con `totalCount` |
| U-P3 | servidor unit | token caducado a mitad ⇒ renueva y sigue; 401 dos veces ⇒ `TOKEN_REJECTED`; el token no aparece en `caplog` ni en `repr` de errores | no renovar |
| U-P4 | servidor unit | local/episodio por `uri` y por `__typename`; tipo desconocido ⇒ `provider_changed`; 429/5xx con reintentos acotados; redirección a otro host rechazada | contar el desconocido como local |
| U-P5 | servidor unit | recorte 100/300 por puntos de código (emoji en el borde); mix por prefijo | cortar por unidades UTF-16 |
| A-P | arquitectura | sólo `providers/spotify_import*` contiene hosts/claves de Spotify; tuplas literales de 0042 | meter `spotify.com` en otro módulo |
| U-S | servidor unit | mapeo estado → `pending/needs_pick/not_found`; `unresolved_items` y `items` no se solapan; `track_count` sólo con pista | mandar `queued` como `not_found` |
| T1 | integración | crear: todas las filas en orden, reutiliza mapeo de otro usuario sin exponerlo, expediente abierto propio y único; lectura fallida ⇒ sin playlist; resolver no sube `revision` y un `move` con el `If-Match` anterior sigue valiendo; quitar fila no resuelta sí la sube; otro usuario ⇒ 404 | subir `revision` al rellenar |
| T2 | integración | runner: reanuda `queued` tras reinicio, `reading` ⇒ `interrupted`; tope diario ⇒ `paused_until`; lote perezoso; elección manual rellena todas las filas del expediente y entra al lote | no rellenar en la elección |
| T3 | integración | lectores con `NULL`: mosaico, `download_summary`, «Download all», recientes, likes no ven ni rompen con filas sin pista | `JOIN` interno en el detalle (oculta filas) |
| T4 | integración | álbum (`saved`/`choose`) y canción (`open` reutilizado/`pick`) con proveedores falsos | — por pieza |
| U-C1 | cliente unit | regex (mismos casos que U-P1); parser de `unresolved_items`, `origin`, `active_import` tolerante; fusión por `position` | fusionar por índice |
| W-C2 | cliente widget | pantalla: vista previa con aviso de mix, casilla desactivada sin permiso, progreso, «Continue in background», resumen con «Open playlist»/«Review picks», error persistente; móvil y escritorio; sin animaciones con `reduceMotion` | fijar shell móvil |
| W-C3 | cliente widget | fila no resuelta no se reproduce y se salta en cola; «Needs your pick» abre la hoja por `resolution_id`; marca de origen | hacerla reproducible |
| U-C4 | cliente unit | `playlist_import.changed` ⇒ relee; `hello` ⇒ relee activas; aviso al terminar no duplicado con la pantalla abierta | no releer en `hello` |

## 6. Piezas (una por encargo; implementación + unitarias juntas, integración aparte)

Orden escalonable para el paquete: **playlist** (hasta S6/C6) ⇒ **álbum** (S7/C7) ⇒ **canción** (S8/C8).

| Pieza | Lado | Qué | Depende |
|---|---|---|---|
| F0 | `server-engineer` + owner | script `tools/record_spotify_fixtures.py` que graba embed/pathfinder **quitando el token** (y lo comprueba); el owner lo ejecuta (playlist ≤50, All Out 80s 150, una suya con un fichero local y un episodio, un álbum, una pista); se comitan las grabaciones saneadas | — |
| S1 | servidor | migración 0042 + modelos/tuplas + registro de tablas + inventario de consumidores de `queued` | — · **batería de integración completa** |
| S2 | servidor | lectores con `NULL` (§2.4 lista) + contrato §1.5 (`origin`, `unresolved_*`, `track_count`) + U-S | S1 |
| T-a | `test-verifier` | T3 | S2 |
| S3 | servidor | proveedor §2.1-§2.2 + U-P1..U-P5 + A-P | F0 |
| S4 | servidor | rutas §1.2-§1.4 + creación §2.3 (lectura todavía síncrona en prueba) | S2, S3 |
| S5 | servidor | runner §2.4-§2.5 (clave 12, `resolve_queued`, elección ampliada, lote perezoso, retención) | S4 |
| S6 | servidor | `NOTIFY melora_imports` + evento §1.9 + picks en `/me/downloads` [DM-9] | S5 |
| T-b | `test-verifier` | T1 + T2 | S6 |
| C1 | cliente | defectos del mock §4.1 + U-C1 (regex) | — (solapable) |
| C2 | cliente | repositorio + modelos (`unresolved_items`, `origin`, importaciones) + U-C1 | contrato fijado aquí |
| C3 | cliente | controlador real + pantalla §4.2 (playlist) + W-C2 | C1, C2 |
| C4 | cliente | playlist importada §4.4 + W-C3 | C2 |
| C5 | cliente | segundo plano: cabecera, Descargas, avisos + U-C4 | C3, C4 |
| C6 | cliente | tap de pick sin pista en Descargas [DM-9] (verificar y, si hace falta, arreglar) | C5 |
| S7 / C7 | servidor / cliente | álbum §1.6 / §4.5 | S6 / C6 |
| S8 / C8 | servidor / cliente | canción §1.7 / §4.5 | S7 / C7 |
| T-c | `test-verifier` | T4 | S8 |
| R / A | `code-reviewer` / `security-auditor` | diff completo antes del paquete (y re-cierre de lo que se arregle después) | todo |

Servidor en serie; cliente en serie y solapable con servidor (`model-policy.md` regla 7). Antes del paquete:
reconstruir `api` + `worker`.

## 7. Aceptación del owner (móvil y escritorio; red real sólo aquí)

1. Pegar en Search un enlace de playlist (con `intl-es/` y `?si=`) abre directamente la vista previa con nombre,
   autor y nº de canciones; desde Library «Import playlist» igual.
2. Una de >100 canciones (All Out 80s, 150) entra entera y en el orden de Spotify; las no resueltas aparecen en su
   sitio como «Looking for it…»/«Needs your pick»/«Not found» y no suenan.
3. «Continue in background»: se puede navegar; el progreso se ve en la cabecera de la playlist y en Descargas; al
   terminar llega un aviso con «Open playlist» y «Needs your pick».
4. Elegir versión en una fila importada la convierte en reproducible en su sitio y, con «Download» marcado, la
   descarga.
5. Reimportar la misma: aviso con «Open it» / «Import another copy».
6. Un Daily Mix se importa con el aviso de versión genérica. Una playlist con fichero local/episodio los cuenta.
7. Enlace privado o inválido: mensaje claro, ninguna playlist creada. Cortar la red durante la lectura: «try again»
   y ninguna playlist a medias.
8. Usuario sin permiso de descarga: importa con la casilla desactivada.
9. Enlace de álbum ⇒ queda guardado en la Biblioteca y se abre su página; enlace de canción ⇒ se abre la canción o
   la hoja de versiones.
10. Marca «Imported from Spotify» abre la playlist original; la portada es el mosaico de M28.
11. Con «reducir movimiento»: sin animaciones; lector de pantalla anuncia progreso y filas encontradas.

## 8. Fuera de M20

Volver a sincronizar (D-283.2, residuo `open-questions.md:1029`); sync automática; API oficial de Spotify; import
CSV/M3U; check de salud previo del proveedor (spec de integración §5) — mejora, no bloqueante.

## 9. Precisiones del contrato (tras C2, 2026-10-29)

Cerradas por el orquestador sobre las ambigüedades que encontró C2; el servidor (S4-S8) las cumple tal cual:
1. **Una sola raíz de rutas:** `/me/spotify-imports…`. [DM-4] relee `GET /me/spotify-imports/{id}` (corregido en §0).
2. `GET /me/spotify-imports?active=true` ⇒ `200 {"items": [ … ]}`, como las listas de playlists.
3. Los campos propios de un error (`already_imported`, `kind` de `wrong_kind`) van **en la raíz** del `problem+json`
   vía `extra` de `problem_response` (ADR-0011 §2), no anidados.
4. Tope diario agotado en el enlace de canción ⇒ `429 spotify_import.daily_limit` (código propio, con
   `retry_after_s`). Un 429 o 422 sin código conocido lo trata el cliente como genérico.
5. `outcome: "open"` de §1.7 lleva en `row` **exactamente** la forma de `TrackListItemResponse` del cliente (incluidos
   `item_id` y `position`; en este contexto `item_id = "spotify-link"` —el parser del cliente exige una cadena— y `position = 0`), para reutilizar su parser. S8 lo prueba.
6. **Picks de importación en `/me/downloads` (S6, tras C6):** cada uno lleva `resolution_id`; el cliente los indexa
   por `resolution|<id>` cuando no hay `track_id` ni `external_video_id` (C6). Las entradas `removed` de un pick de
   importación **llevan también `resolution_id`**, para que casen con su fila. El cliente **instalado** (anterior a C6)
   colapsa varios picks de importación en una sola fila: el paquete del owner exige el cliente nuevo.
7. **Decisiones de S4 aceptadas por el orquestador:** `incomplete_result` ⇒ 503 `spotify_import.unavailable`
   (`failure_class` `incomplete`); `too_large` ⇒ 422 `spotify_import.too_large`; redirección rechazada ⇒ 503
   `unavailable`; cupo de playlists lleno durante la lectura ⇒ `failed`/`interrupted`. `counts.already_on_server` =
   filas con pista y audio disponible que no tienen ítem en el lote del trabajo; `downloaded`/`download_failed` salen
   de `bulk_download_item` (`fulfilled`/`failed`). `POST /me/spotify-imports` no lee: deja la fila en `reading` y la
   lectura la hace el runner (S5).
8. **Decisiones de S5a aceptadas por el orquestador:** migración **0043** (`GRANT UPDATE (track_id, failure_kind) ON
   match_resolution` a `melora_app`, nada más): resolver un expediente de importación escribe esas dos columnas, que
   §3 no previó. `needs_choice` **no** bloquea `finished` (D-283.7: el aviso ofrece «Needs your pick»); sólo
   bloquean `queued` y `transient_failure`. Un `transient_failure` se reintenta cada 10 min mientras el expediente tenga
   < 6 h; después pasa a `expired` («Not found»). Primer turno con la clave 12: toda `reading` con más edad que el plazo de lectura
   (`MELORA_SPOTIFY_IMPORT_READ_TIMEOUT_SECONDS`, 300 s) más 60 s de margen ⇒ `failed/interrupted`; una más reciente
   puede estar leyéndola otra réplica y se respeta. La lectura tiene plazo total: vencido ⇒ `failed/upstream_timeout`;
   cualquier otra excepción al leer ⇒ `failed/interrupted`. Un expediente que lanza una excepción inesperada al
   resolverse se aparta como `transient_failure` (reintento a 10 min, caducidad a 6 h) para no bloquear la cola.
9. **Lo que revela el enlace de canción (auditoría H1, aceptado).** `/track` consulta el mapeo resuelto **antes** de
   exigir `downloads.request`, así que responde `open` —sin llamar a Spotify— si alguien de este servidor ya resolvió
   esa pista. Revela, de forma agregada y **sin decir quién**, que esa canción de Spotify ya tiene mapeo; también a un
   usuario sin permiso de descarga. Se acepta porque el catálogo compartido ya es visible para cualquier sesión
   (ADR-0032 §2) y porque exigir el permiso antes impediría abrir pistas ya catalogadas. Acotado por el cupo compartido
   de Spotify (§9 SF5).
10. **Enlace de canción sobre un expediente compartido con una importación (revisión S2-N1, aceptado).** Si el usuario
    tiene en curso una importación de playlist con «Descargar» que espera la misma canción, el expediente es el mismo y
    resolverlo por `/track` dispara la descarga de **esa importación** (es su intención, no la del enlace). El enlace
    por sí solo no descarga nunca (D-282.2). El permiso se vuelve a comprobar al pedir la descarga (SF6).
