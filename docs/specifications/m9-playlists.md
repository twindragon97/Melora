# M9 — Playlists

> Estado: **plan escrito para revisión del orquestador**, 2026-10-17. Sin código.
> Decisiones que lo fijan: **D-175** (duplicados permitidos, con aviso),
> **D-176** (al final; orden manual compartido, orden de vista local; `added_at`),
> **D-177** (se añade una pista del servidor sin audio), **D-178** (los
> resultados externos no se añaden en M9), **D-179** (crear y editar como
> Spotify), **D-180** (borrado blando, 90 días), **D-181** (contexto `playlist`
> en historial y «Recently played»), **D-182** (recarga al abrir, aviso en
> edición concurrente); y las anteriores que cita
> `docs/discovery/m9-playlists-discovery.md` §3 (D-10, D-11, D-18, D-21, D-24,
> D-41, D-46, D-82, D-150, ADR-0003 módulo 6, ADR-0004 L67, ADR-0011 L55/L63/
> L84/L105/L386 y §10.6).
> ADR: **ADR-0023** (`docs/decisions/0023-playlists-model-and-concurrency.md`),
> que enmienda ADR-0001 §9 (merge con duplicados) y ADR-0011 §10.6 (acción
> `add_to_playlist` en filas sin audio) y aplaza `Idempotency-Key` (ADR-0011 L105).
> Depende de: M6 (catálogo y fila común), M8 (`listen`, historial,
> «Recently played»), M17/M18 (reproducción y contexto).
> Fuentes que **no se redescubren**: el discovery de M9 (con su nota de
> correcciones), `docs/discovery/playlists-research.md` y D-175 a D-182.

## 1. Lo que se midió al escribir el plan

Hechos con cita, para que los encargos no los re-deriven.

### 1.1 Servidor

- **Última migración: `0023_listen`** (`migrations/versions/0023_listen.py`,
  `revision = "0023_listen"`). Las de M9 son **`0024`** y **`0025`**.
- `data/user_scoped_tables.py` L31-53: `session`, `user_permission_grant`,
  `job_requester`, `recent_search`, `listen`. Formato `tabla -> columna user_id`;
  la cadena de propiedad está prevista en el comentario pero **no** implementada.
- `identity/user_deletion.py` L94-111 `_delete_private_state` recorre ese
  registro con `DELETE FROM "<t>" WHERE "<col>" = :user_id`, con el rol
  `melora_owner` (L117-130). Una tabla registrada se borra sin tocar ese código.
- `interfaces/http/track_row.py`: `SERVED_ACTIONS = {download,
  cancel_own_request, play}` (L168); `_ACTIONS_BY_AVAILABILITY` pone
  `add_to_playlist` **sólo** en `AVAILABLE` (L186); el permiso ya está mapeado a
  `PLAYLISTS_MANAGE_OWN` (L224); `track_list_item_body` emite `user_state` fijo
  `false/false/null` (L373).
- `routes/catalog.py` L266-279: el `item_id` de una fila de álbum es la
  posición `disc-track`, **no** el `track_id`, porque «una playlist sí puede
  contener dos veces la misma pista». M9 lo cumple con un id propio por ítem
  (§2.1).
- `0023_listen.py`: `_LISTEN_CONTEXT_KINDS = ("album", "artist", "search",
  "genre", "other")` (L41), `ck_listen_context_kind` (L108-110),
  `ck_listen_context_coherence` (L57-63, L115), FK de contexto
  `ON DELETE SET NULL`, `track_id` `ON DELETE RESTRICT` (L77-82), `GRANT SELECT,
  INSERT` (L123).
- `tests/architecture/test_enums_match_check_constraints.py`: `_PINNED` ata
  `ListenContextKind` a `_LISTEN_CONTEXT_KINDS` comparando **subconjunto**
  (L134-148: el esquema puede admitir más de lo que produce Python, no al
  revés); `_literal_tuple` lee la **última** migración que define la tupla
  (L98-126); y `test_listen_context_kinds_es_tupla_literal_con_los_cinco_contextos`
  (L173-186) afirma **exactamente** los cinco. Esa prueba se pone roja en S7.
- Postgres de despliegue: **16** (`MeloraServer/docker-compose.yml` L44).
- `routes/search.py` L167 llama a `available_actions` para filas de búsqueda;
  **no verificado** si alguna fila externa pasa por ahí con una
  `RowAvailability`. Lo comprueba la pieza S6 (§3).
- No existe: tabla ni ruta de playlists, `If-Match`, `Idempotency-Key`, SSE.
- M8 resolvió el cuerpo acotado antes de leer (64 KiB, 413) en
  `POST /me/listens`; M9 reutiliza el mismo mecanismo.

### 1.2 Cliente

Lo inventaría el discovery §4 «Cliente»; aquí sólo lo que cambia el encargo:

- `state/library_controller.dart`: mutadores locales de playlists (`createPlaylist`
  L108, `renamePlaylist` L128, `updateDescription` L136, `deletePlaylist` L144,
  `addTrackToPlaylist` L152 **que deduplica**, `removeTrackFromPlaylist` L165
  **que quita todas las apariciones**, `reorderPlaylistTracks` L177,
  `saveMixAsPlaylist` L221). Ids `playlist-custom-N` generados en cliente.
- `domain/playlist.dart`: `trackIds: List<String>` (no admite ítems con
  identidad propia), `customArtworkId` (contra D-10).
- `features/playlists/playlist_editor_screen.dart` L258: filas con
  `ValueKey(trackId)` — **rompe con duplicados**.
- `track_list.dart` L391-407: ofrece «Add to playlist» en **todas** las filas,
  externas incluidas, sin mirar `available_actions`.
- `detail_scaffold.dart` L1273-1280: «New playlist» de la hoja abre el
  formulario **sin** la pista; L855-856: toast de `reprioritise`.
- `domain/playback_context.dart` L9: `PlaybackContextKind` sin `playlist`;
  `domain/recent_context.dart` L6: `RecentContextKind {album, artist}`.

## 2. Decisiones

### 2.1 Modelo de datos (punto 1)

Vive en el **módulo 6, Library** (ADR-0003 L73, L88): paquete nuevo
`melora/library/` (store y servicio de playlists). No importa `playback` ni al
revés; las rutas componen (patrón de M8 §2.4.1).

**Tabla `playlist`**, migración **`0024_playlist`** (pieza S1):

| Columna | Tipo | Notas |
|---|---|---|
| `id` | UUID PK | UUIDv4 del servidor |
| `user_id` | UUID NOT NULL | FK `app_user(id)` **`ON DELETE CASCADE`** (D-24) |
| `name` | text NOT NULL | CHECK `char_length(name) BETWEEN 1 AND 100` |
| `description` | text NULL | CHECK `description IS NULL OR char_length(description) BETWEEN 1 AND 300` |
| `revision` | bigint NOT NULL | `DEFAULT 1`; sube en **toda** mutación (§2.2.3) |
| `created_at` | timestamptz NOT NULL | `DEFAULT now()` |
| `updated_at` | timestamptz NOT NULL | `DEFAULT now()`; se fija con `revision` |
| `deleted_at` | timestamptz NULL | borrado blando (D-180) |

- **Sin columnas de importación en M9.** ADR-0004 L67 prevé origen de
  importación y estado de resincronización: los añade M20 con su migración
  (columnas nulas, aditivas). Nada del modelo de M9 lo impide.
- Índice `ix_playlist_user_updated ON playlist (user_id, updated_at DESC, id DESC) WHERE deleted_at IS NULL`.
- **Sin unicidad de nombre** (D-179).

**Tabla `playlist_item`**, misma migración:

| Columna | Tipo | Notas |
|---|---|---|
| `id` | UUID PK | **el `item_id` del contrato**; estable ante reorden y renombrado |
| `playlist_id` | UUID NOT NULL | FK `playlist(id)` **`ON DELETE CASCADE`** |
| `track_id` | UUID NOT NULL | FK `track(id)` **`ON DELETE RESTRICT`** (como `listen`, `0023` L77-82) |
| `position` | integer NOT NULL | 0-based, **denso** (0..n-1) |
| `added_at` | timestamptz NOT NULL | `DEFAULT now()` (D-176) |

- `UNIQUE (playlist_id, position) DEFERRABLE INITIALLY DEFERRED`: renumerar
  dentro de una transacción no choca a mitad. **Sin** `UNIQUE (playlist_id,
  track_id)`: D-175.
- Índice `ix_playlist_item_track ON playlist_item (track_id)` (lo necesita el
  `RESTRICT` y el merge de M24).
- **Por qué un UUID y no la posición como `item_id`**: en un álbum la posición
  es la identidad porque un álbum no se reordena (`catalog.py` L266-279). En una
  playlist la posición cambia al mover, así que no puede ser identidad. Esto
  **refina** aquel comentario, no lo contradice: lo que prohibía era
  `item_id == track_id`.
- **Sin `user_id`** en `playlist_item`: la propiedad llega por `playlist_id`.
  El registro es `tabla -> columna` y la prueba de registro sólo salta sobre
  tablas **con** columna `user_id`; no se construye la «cadena de propiedad» en
  M9. El borrado con la cuenta llega por la cascada `app_user -> playlist ->
  playlist_item`. Toda consulta de ítems se hace **a través de** `playlist` con
  `playlist.user_id = :user_id` (nunca por `playlist_item.id` suelto).
- **Representación del orden: entero denso renumerado.** Mover un ítem en una
  playlist de 10 000 reescribe como mucho 10 000 enteros en una transacción;
  es ocasional y mucho más simple que huecos o fraccionales. Toda mutación de
  una playlist toma **`SELECT … FROM playlist WHERE id = :id AND user_id =
  :user AND deleted_at IS NULL FOR UPDATE`** antes de tocar ítems: serializa
  las escrituras de **esa** playlist y nada más.
- **Topes propios** (dichos como propios, no de Spotify; ajustes de entorno con
  estos valores por defecto): **10 000 ítems por playlist** (cifra que Spotify
  tuvo hasta 2020 según un tercero; `playlists-research.md` Enlaces) y **1 000
  playlists vivas por usuario**. Pasarlos ⇒ `409 playlist.limit_reached`. No
  son límites de lote (D-82 §10 prohíbe esos, no éstos): son cota de recorrido.

**Política de pistas borradas o fusionadas.** `track_id` `RESTRICT`: perder
ítems de playlist en silencio al borrar o fusionar una pista no es aceptable,
igual que con el historial. M24 (merge/rebind) reescribe
`playlist_item.track_id` de A a B **conservando todos los ítems, sus `id`, sus
posiciones y su `added_at`**: con D-175 no hay colisión de unicidad que
resolver. Es la enmienda de ADR-0001 §9 (ADR-0023 §3). Si algún camino actual
borra filas de `track`, ya fallaba con `listen`; T1 lo nombra.

**Privilegios de `melora_app`:**
- `playlist`: **`SELECT, INSERT, UPDATE`**. Sin `DELETE`: el borrado es blando
  (`UPDATE deleted_at`), y el borrado con la cuenta llega por la cascada, que
  ejecutan los disparadores de integridad referencial con permisos del dueño
  (mismo razonamiento que `listen`, M8 §2.2; lo comprueba T1).
- `playlist_item`: **`SELECT, INSERT, UPDATE, DELETE`** (quitar un ítem es un
  borrado real; mover es `UPDATE position`).
- El worker: nada.

**Registro y bootstrap:** `"playlist": "user_id"` en `USER_SCOPED_TABLES`;
`playlist_item` **y** `playlist` en el `TRUNCATE` de
`tests/integration/test_owner_bootstrap.py` (si falta `playlist_item`, el
`TRUNCATE` de `playlist` falla por la FK). La pieza corre la batería de
integración **entera** (`server.md`).

**Retención (D-180):** `deleted_at` y nada más. **M9 no incluye ni la purga a
los 90 días ni la pantalla de recuperar**: sólo garantiza que el dato no se
pierde. El milestone que traiga «Recover playlists» añade la restauración
(filtrando `deleted_at > now() − 90 días`) y la purga. Se enseña como
desviación.

### 2.2 Contratos `/api/v1/me/playlists…` (punto 2)

Reglas comunes:

- **Lectura** (`GET`): basta la sesión, como `GET /me/history` en M8. **No** se
  exige `playlists.manage.own` para leer: no existe un permiso de lectura de
  playlists (el catálogo de 25 está congelado, ADR-0006 §1) y exigir el de
  gestión haría que retirarlo **escondiera** las playlists propias del usuario.
- **Escritura** (`POST`, `PATCH`, `DELETE`): **`playlists.manage.own`**
  (Listener por defecto, `identity/permissions.py` L54, L95); sin él, 403.
- El `user_id` sale del token, nunca del cuerpo ni de la ruta.
- **404 uniforme** `playlist.not_found` para una playlist inexistente, **ajena**
  o **borrada**: ni el código ni el cuerpo deben distinguirlas (una sola
  consulta con `user_id` y `deleted_at IS NULL`).
- **Ids en la ruta**: sólo UUID opacos de playlist e ítem; **nunca** `track_id`,
  nombres ni texto en la ruta (la query ya se tapa entera en logs, M8 §1.1; un
  UUID opaco en la ruta no dice nada de contenido). Lo nombra §4.1.
- **Cuerpo acotado antes de leer**: **8 KiB** en toda escritura (el mayor cuerpo
  válido es un nombre de 100 + descripción de 300 caracteres), 413 sin parsear,
  con el mecanismo de `POST /me/listens`.
- **Límite de ritmo de escritura por usuario**: 120 peticiones/min (ajuste); un
  arrastre manda una petición por suelta, no por fotograma. Lleno ⇒ 429 con
  `Retry-After`.
- **Validación de texto (propia)**: `name` se recorta (`strip`); vacío tras
  recortar ⇒ 422; 1-100 caracteres. `description` se recorta; vacía ⇒ `null`;
  ≤ 300. Ningún carácter de control (categoría Unicode `Cc`, incluido el salto
  de línea) en ninguno de los dos ⇒ 422. Los límites son ajustes, no literales,
  y coinciden con los CHECK de la tabla.
- **Sin `audit_event`** (ADR-0006 L403: una playlist es `UserPrivateState`) y
  **ningún log propio** con nombre, descripción ni `track_id` junto al usuario.

#### 2.2.1 Forma resumida de una playlist

```json
{"id": "<uuid>", "name": "Gym", "description": null, "track_count": 24,
 "created_at": "…", "updated_at": "…", "revision": 7, "artwork": null}
```

- `track_count` es barato (`count` por `playlist_id`) y es lo que pintan el
  sidebar, el índice y la hoja («24 · private»).
- **La duración total no va en el resumen**: sumar duraciones de pistas de
  hasta 1 000 playlists en cada carga del sidebar es un join que nadie muestra.
  Va sólo en el detalle (`total_duration_ms`, §2.2.2).
- `artwork: null` en M9 (el mosaico de D-41 llega con las carátulas, D-182
  propuestas); el cliente pinta el degradado con iniciales actual.

#### 2.2.2 Rutas

```
GET    /api/v1/me/playlists
-> 200 {"items": [<resumen>, …]}
```
- **Sin paginación**: cabe entera por el tope de 1 000 playlists (§2.1).
- Orden por defecto **«recientes» = `updated_at DESC, id DESC`** (propuesta
  propia, D-182: no hace join con `listen`; «reproducida recientemente» como
  Spotify queda para cuando haga falta). Las vistas «Recently added»
  (`created_at DESC`) y alfabética las ordena **el cliente** con los campos que
  ya recibe. El contador del hub y del sidebar es la longitud de la lista: **no
  nace endpoint de resumen de biblioteca en M9** (`m8-library.md` §2.1 lo dejaba
  a M9 o M10; nace en M10 con los likes).

```
POST   /api/v1/me/playlists
{"name": "Gym", "description": null, "initial_track_id": "<uuid>" | null}
-> 201 <resumen>   + ETag: "<revision>"
```
- Nombre obligatorio, vacía permitida (D-179). `initial_track_id` es el «New
  playlist» de la hoja de «Add to playlist» (D-179): la crea **con esa pista
  dentro**, en la misma transacción. La pista sigue las reglas de añadir; si es
  inexistente o no visible ⇒ 422 `playlist.unknown_track` y **no se crea nada**
  (rollback de la transacción entera).
- **Sin `Idempotency-Key` en M9** (aplazado, ADR-0023 §4): un reintento tras
  perder la respuesta puede crear una segunda playlist con el mismo nombre. Se
  acepta porque es visible y barato de borrar.

```
GET    /api/v1/me/playlists/{playlist_id}
-> 200 {"playlist": <resumen> + "total_duration_ms",
        "track_list": {"kind": "playlist", "id": "<uuid>",
                       "supports_bulk_download": false, "revision": 7},
        "items": [
          {"item_id": "<uuid>", "added_at": "…", "row": { /* TrackListItem */ }}
        ]}
   + ETag: "<revision>"
```
- **Sin paginación**: devuelve la playlist entera, acotada por el tope de
  10 000 ítems. El editor necesita la lista completa para reordenar. **Riesgo
  medido en T1**: tiempo de respuesta de una playlist de 2 000 ítems; si supera
  1 s en la máquina de desarrollo, la paginación por cursor (ADR-0011 §3) entra
  como deuda anotada, no se improvisa.
- La envoltura `{item_id, added_at, row}` sigue el precedente de
  `GET /me/history` (M8 §2.4.1). `row` es la fila común
  (`track_list_item_body` + `derive_row_availability`) con **disponibilidad por
  usuario** (D-83); `row.item_id = playlist_item.id`; `row.position` = índice.
  Una pista sin audio sale con su estado (D-177, D-82 §1-3).
- **Visibilidad (D-150)**: se comprueba **al añadir**, no al leer. Una pista
  que estuvo en mi playlist se sigue mostrando aunque su visibilidad cambie:
  la pertenencia es mía y los metadatos ya los vi.
- `supports_bulk_download: false` hasta M14.

```
PATCH  /api/v1/me/playlists/{playlist_id}          If-Match: "<revision>"  (obligatorio)
{"name": "Gym 2", "description": "…" | null}       (al menos uno)
-> 200 <resumen> + ETag
```
- Es el «Save» del editor (D-179).

```
DELETE /api/v1/me/playlists/{playlist_id}
-> 204
```
- Borrado blando (`deleted_at = now()`, `revision` sube). **Sin `If-Match`**:
  es recuperable (D-180) y no depende de lo que vio el cliente. Borrar una ya
  borrada ⇒ 404. No toca audio, jobs ni historial.

```
POST   /api/v1/me/playlists/{playlist_id}/items     If-Match opcional
{"track_id": "<uuid>", "allow_duplicate": false}
-> 201 {"item_id": "<uuid>", "position": 24, "revision": 8} + ETag
-> 409 {"error": {"code": "playlist.track_already_present", …}}   (sin escribir)
```
- **Al final** (D-176). Una pista por petición: M9 sólo tiene añadidos de una
  en una (la hoja y la creación con pista). Los añadidos en bloque (M20
  importar, M23 guardar mix) añadirán su ruta **sin aviso**, como Spotify
  (`playlists-research.md` §1).
- **El aviso de duplicado lo decide el servidor (D-175).** El cliente no tiene
  los ítems de todas sus playlists al abrir la hoja, y lo que tenga puede estar
  viejo (D-182). Con `allow_duplicate: false` y la pista ya presente, 409 sin
  escribir; el cliente pregunta «Add anyway / Don't add» y, si se elige añadir,
  repite con `allow_duplicate: true`.
- `track_id` inexistente **o no añadible para este usuario** ⇒ **422
  `playlist.unknown_track`**, idéntico en los dos casos. «Añadible» =
  `is_track_addable_by_user` (`listen_visibility.py`): no fusionada y, o bien
  en tu servidor (D-150), o bien con fila en una página de álbum
  (`album_track`), o bien ya en una playlist tuya (viva o borrada), o bien en
  una escucha tuya; es decir, exactamente lo que puede salir como fila de
  catálogo que anuncia `add_to_playlist`. **No** es la función de la ingesta de
  `listen` (H1 de M8, `814446a`), que sigue exigiendo audio o solicitud propia. Sólo pistas del catálogo (D-178); con o sin audio (D-177).

```
DELETE /api/v1/me/playlists/{playlist_id}/items/{item_id}     If-Match opcional
-> 204 + ETag
```
- Quita **ese** ítem, no todas las apariciones de la pista. Renumera los de
  detrás. Un `item_id` que ya no está en esa playlist ⇒ **204 igualmente**
  (idempotente: un reintento no falla), sin subir `revision`.

```
POST   /api/v1/me/playlists/{playlist_id}/items/{item_id}/move     If-Match obligatorio
{"to_index": 3}
-> 200 {"revision": 9} + ETag
```
- `to_index` es la posición final del ítem, 0-based, en `[0, n-1]`; fuera de
  rango ⇒ 422. `item_id` ajeno a esa playlist ⇒ 404 `playlist.item_not_found`
  (la playlist ya es mía; no revela nada de otro usuario).

#### 2.2.3 Concurrencia (D-182, ADR-0011 L63)

- **`ETag: "<revision>"`** (fuerte) en `GET` de detalle y en toda respuesta de
  escritura. **El ETag es la revisión del contenido propio de la playlist**
  (nombre, descripción, ítems y su orden), **no** un hash de la respuesta
  compuesta: las filas llevan disponibilidad por usuario que cambia sin que la
  playlist cambie. Por eso **no** se usa para `If-None-Match`/304 en M9; sólo
  como precondición de escritura.
- `revision` sube en **toda** mutación que cambie algo, y `updated_at = now()`
  con ella.
- **`If-Match` obligatorio en `PATCH` y en `move`**: los dos dependen de lo que
  el cliente vio (pisar un renombrado de otro dispositivo; un índice calculado
  sobre otra versión). Falta ⇒ **428** `precondition.if_match_required`; no
  coincide ⇒ **409** `conflict.playlist_revision` (409 y no 412 porque así lo
  fija ADR-0011 L63). `*` no se acepta.
- **Opcional en añadir y quitar**: apuntan a una pista al final o a un `item_id`
  estable, no a una posición que el cliente calculó. Si llega, se comprueba.
- **El cliente adopta la revisión de cada respuesta de escritura** (`ETag` o
  `revision` del cuerpo). Sin eso, el flujo normal del editor —arrastrar (la
  revisión pasa a 8) y luego Save— mandaría el `If-Match` viejo y el owner vería
  un conflicto falso dentro de su propia sesión.
- **El cliente ante un 409 de revisión**: aviso «This playlist changed on
  another device» (texto propio, revisable) y **recarga** el detalle; no
  reintenta solo. Es D-182. Tras la prueba del owner (2026-10-17): el aviso
  se ve sobre cualquier pantalla en móvil (`MobileToastHost` en la raíz), y
  el editor, cuando llega el detalle recargado tras un conflicto **de su
  playlist**, rellena nombre y descripción con la versión del servidor (lo no
  guardado se descarta; si el usuario escribe tras el aviso, se respeta).
- **Descarga en vivo dentro de una playlist** (D-161 extendido, prueba del
  owner): Download actualiza al momento todas las entradas de la pista, y la
  playlist abierta se sondea con el contrato del álbum (rampa 2/4/8 s y luego
  10 s, backoff, sin filas vivas no hay temporizador, pausa con el ciclo de
  vida, GET que no pisa escrituras pendientes, 404 lo corta, reinicio al
  cerrar sesión). Hueco conocido: ese sondeo puede adoptar la revisión con el
  editor encima (`docs/improvements.md` §25.13).
- **Recarga al abrir** (D-182, precedente M8 `4ab9c6a`): índice, hoja, detalle
  y editor piden al servidor cada vez que se abren. Tiempo real: M19 (SSE).
- **Sin edición sin conexión** en M9: una escritura sin red falla con el error
  de red habitual y no se encola.

#### 2.2.4 La acción `add_to_playlist` en la fila (D-177, D-178)

- `add_to_playlist` entra en **`SERVED_ACTIONS`**.
- En `_ACTIONS_BY_AVAILABILITY` se añade a **todos** los estados de una pista
  del catálogo (`not_available`, `matching`, `needs_pick`, `queued`,
  `downloading`, `failed`, `available`): pertenecer a una playlist no depende
  del audio (D-177, ADR-0011 L425). Enmienda ADR-0011 §10.6 (ADR-0023 §5).
- **Invariante: ninguna fila externa** (resultado de YouTube Music sin `track`
  del catálogo, ni pista ajena sin audio que la búsqueda presenta como externa,
  D-150) **anuncia `add_to_playlist`** (D-178). La pieza S6 comprueba cómo
  emite `search.py` L167 las externas y lo prueba en rojo.
- La acción sigue atada a `playlists.manage.own` (`track_row.py` L224): sin el
  permiso, la fila no la anuncia.
- El cliente **obedece** `available_actions[]` en vez de calcular la acción
  (`track_list.dart` L407).

### 2.3 Historial y «Recently played» (punto 3)

**Migración `0025_listen_playlist_context`** (pieza S7):

- Columna `listen.context_playlist_id` UUID NULL, FK `playlist(id)`
  **`ON DELETE SET NULL`**.
- `_LISTEN_CONTEXT_KINDS = ("album", "artist", "search", "genre", "playlist", "other")`
  redefinida como **tupla literal** con ese nombre en la migración nueva
  (`_literal_tuple` lee la última).
- **`DROP` + `CREATE`** de `ck_listen_context_kind` y de
  `ck_listen_context_coherence`: `playlist` ⇒ sólo `context_playlist_id` puede
  ir no nulo; todos los demás casos exigen además `context_playlist_id IS NULL`.
- **Sin índice nuevo**: «Recently played» recorre las últimas 500 escuchas con
  `ix_listen_user_started` (M8 §2.4.2) y el orden de la lista de playlists no
  mira `listen` (§2.2.2). Si un consumidor futuro lo necesita, lo añade él.
- `downgrade`: vuelve a los cinco y quita la columna (falla si hay escuchas con
  `playlist`; se dice en el docstring).
- **Orden dentro de la pieza**: migración primero, enum después
  (`ListenContextKind` gana `playlist`). La prueba AT de L173-186 que afirma los
  cinco **se pone roja** y se actualiza a los seis: ésa es la prueba vista en
  rojo de S7, más la de coherencia.

**Ingesta (`POST /me/listens`):**
- `parse_context` (`playback/rules.py`) acepta `{"kind": "playlist", "id": "<uuid>"}`.
- **Propiedad del `context.id`**: `_resolved_context`
  (`playback/listen_store.py`) comprueba que la playlist existe **y es del
  mismo usuario** (borrada o no: puede borrarse mientras suena). Si no, degrada
  a `other` y responde `recorded` igual: **nunca** 422 ni `invalid_context`
  por un id ajeno, para no revelar existencia. Es el caso de un álbum
  inexistente de M8 §2.3.2.
- Defensa en profundidad que **no** se pide en M9: FK compuesta
  `(context_playlist_id, user_id)` (Postgres 16 admite `ON DELETE SET NULL
  (context_playlist_id)`); la propiedad la garantiza el servicio y la prueba T2.

**`GET /me/history`:** el `context` de una escucha desde playlist es
`{"kind": "playlist", "id": "<uuid>"}` **aunque la playlist esté borrada** (lo
más barato y coherente con los 90 días recuperables); `history_store._context_id`
gana el caso. El cliente, al abrir un contexto que ya no existe, recibe 404 y
pinta «This playlist no longer exists» (§2.4). Si la purga futura borra la fila,
`SET NULL` deja `id: null`.

**`GET /me/recently-played`** gana el `kind`:

```json
{"kind": "playlist", "playlist": { /* resumen de §2.2.1 */ }, "last_played_at": "…"}
```
- Contexto `playlist` con playlist **viva** del usuario ⇒ esa playlist, con su
  **nombre actual** (se lee por id, no se copia: renombrar se ve, D-181).
- **Borrada ⇒ fuera** (D-181): filtro `deleted_at IS NULL` en la derivación;
  con borrado blando el `SET NULL` sólo actuará con la purga.
- Contexto `playlist` con id nulo o playlist ajena (no debería existir por la
  ingesta) ⇒ se salta; **no** cae al álbum de la pista (sería otro contexto que
  el usuario no eligió). Distintos por `(kind, id)`; resto de reglas de M8
  §2.4.2 intactas.

### 2.4 Cliente (punto 4)

**Se retira el atrezo:**
- De `library_controller.dart`: `createPlaylist`, `renamePlaylist`,
  `updateDescription`, `deletePlaylist`, `addTrackToPlaylist`,
  `removeTrackFromPlaylist`, `reorderPlaylistTracks`, `playlistById`,
  `playlistCount` y el campo `playlists` de `LibraryState`. Los sustituye un
  `PlaylistsController` respaldado por el servidor.
- `saveMixAsPlaylist`: regla de M8 §2.1 — `grep` de sus llamadas; si el botón
  «Save as playlist» del mix es alcanzable, se **oculta hasta M23** (plan §8:
  nada simulado) y el método se borra; si no lo es, se borra sin más.
- `domain/playlist.dart`: fuera `customArtworkId` (D-10) y `trackIds`; los ids
  vienen del servidor. `PlaylistOrigin`/`ImportOrigin` se quedan si no estorban
  (M20), sin datos.
- `playlist_screen.dart` y `playlist_editor_screen.dart` dejan de leer
  `catalogControllerProvider` y `mock_catalog`.

**Pantallas:**
- **Playlist** (las dos shells): detalle desde `GET …/{id}` al abrir; filas de
  `row` con su estado y acciones; meta «<usuario> · N songs · M min» (M de
  `total_duration_ms`); Play y Shuffle sobre lo reproducible,
  `nothingToPlayYet` si nada lo es (Q4 del discovery); vacío «This playlist has
  no tracks yet»; 404 ⇒ «This playlist no longer exists» (texto propio).
  Tarjeta de estado agregado (es lectura) sí; **la nota «Drag to reprioritise»
  se oculta hasta M14** en las dos shells y la acción `reprioritise` de
  `detail_scaffold.dart` L855-856 también. Download all sigue como esté hasta
  M14 (no se toca en M9).
- **Crear** (`/playlist/new`): nombre obligatorio, descripción opcional
  (D-179); acepta una pista inicial (`/playlist/new?add=<trackId>`) que viaja
  como `initial_track_id`. Desde el «+» del sidebar de escritorio abre el mismo
  formulario (D-10/D-179; el prototipo creaba sin nombre — desviación ya
  aprobada).
- **Editar** (`/playlist/:id/edit`): nombre y descripción con **Save**
  (`PATCH` con `If-Match`); quitar y reordenar **al momento** (D-179), filas con
  **`ValueKey(itemId)`**; actualización optimista y, si la respuesta falla,
  vuelta al estado del servidor con recarga; **adopta la revisión de cada
  respuesta** (§2.2.3); 409 ⇒ aviso y recarga. Borrar con confirmación y vuelta
  al índice.
- **Hoja «Add to playlist»** (móvil y escritorio, D-11): lista del servidor al
  abrirse; tocar una playlist ⇒ `POST …/items`; 409
  `track_already_present` ⇒ diálogo «Already added» con «Add anyway» / «Don't
  add» (textos de foros, revisables, `playlists-research.md` §1); éxito ⇒ toast
  «Added to X». «New playlist» al final abre crear **con la pista**. La acción
  sólo aparece en filas cuyo `available_actions` la trae.
- **Índice móvil** (`LibraryPlaylistsScreen`): recientes / Recently added /
  alfabético como **vistas locales** (D-18, D-182 propuestas); contador del hub.
- **Escritorio** (D-21): lista rápida del sidebar con título y «N songs» y
  pestaña Playlists de Your Library, **mismos datos** (un único controlador).
- **Home «Your playlists»** (carrusel móvil; equivalente de escritorio si
  existe): primeras por recientes; vacío ⇒ no se pinta.
- **Orden de vista dentro de una playlist (D-176)**: por título, álbum, fecha
  de añadido o duración, invertible, sin tocar el orden guardado. Escritorio:
  clic en la cabecera de la tabla; móvil: selector en la cabecera de la
  playlist. Preferencia **recordada en el dispositivo** por usuario y playlist
  (D-184, pieza C12: `PlaylistViewSortStore` propio junto a
  `ListenOutboxStore`, sin dependencia nueva ni claves libres en el almacén de
  credenciales; tope de 500 playlists). Con una vista
  que no sea la personalizada, el editor sigue mostrando y moviendo el orden
  guardado.
- **Reproducción**: `PlaybackContextKind.playlist` con `id`; la pantalla de
  playlist llama a `playTrack` con ese contexto y «Playing from <nombre>»; la
  escucha sale con `{"kind": "playlist", "id"}`. «Open» en la tarjeta de la cola
  navega a la playlist (si ya no existe, la pantalla muestra el 404 de arriba).
  `RecentContextKind.playlist` para «Recently played» de Home (tarjeta que abre
  la playlist).
- **Cierre de sesión**: el estado de playlists se invalida con el resto del
  estado por usuario (`SessionController._clearUserScopedState`).

### 2.5 Privacidad y aislamiento (punto 5, D-18, D-46)

- Toda consulta filtra por el `user_id` del token; ningún endpoint acepta un
  `user_id`. 404 uniforme para ajena / borrada / inexistente.
- **Ningún `/api/v1/admin/*` lee `playlist` ni `playlist_item`**, ni cuenta
  playlists de nadie (D-46, D-23).
- Sin auditoría, sin logs con nombres, descripciones o pistas.
- La fila de catálogo compartida **no** gana nada que revele en qué playlists
  está una pista ni de quién: `user_state` sigue siendo del solicitante (y en
  M9 sigue fijo; `in_library`/`is_liked` son de M10).
- `track_id` en el cuerpo de añadir: 422 idéntico para inexistente y no visible.
- El contexto `playlist` de una escucha sólo se guarda si la playlist es del
  mismo usuario.
- **Borrado con la cuenta**: cascada `app_user -> playlist -> playlist_item`
  y `_delete_private_state` por el registro; `listen.context_playlist_id` se va
  con la escucha.

## 3. Piezas, una por encargo

**Lado:** S = `server-engineer`, C = `flutter-client-engineer`, T =
`test-verifier`. Cada S y C lleva **sus pruebas unitarias** (servidor:
`tests/unit` + `tests/architecture` juntos); las de integración contra
`melora_ci` son **pieza T aparte**. **Toda prueba nueva se entrega vista en
rojo** con la salida pegada y la mutación **revertida antes de informar**; si
se queda sin turnos, lo dice en la primera línea (`agent-boundaries.md` 6 y 7).
Sin `git stash`.

**Paralelismo** (`model-policy.md` regla 7): carril servidor y carril cliente
**a la vez**; dentro de cada carril, en secuencia; **nunca dos S a la vez**; las
T no se solapan con ningún agente de código. Las C sólo esperan al contrato de
§2 (con doble mientras la S no exista). Ninguna pieza espera a las preguntas de
§6.

| # | Pieza | Lado | Depende de | Prueba vista en rojo (mínimo) |
|---|---|---|---|---|
| **S1** | Migración `0024_playlist` (§2.1: dos tablas, CHECK de longitudes, `UNIQUE (playlist_id, position) DEFERRABLE`, índices, `GRANT`), `"playlist"` en `USER_SCOPED_TABLES`, `playlist_item` y `playlist` en el `TRUNCATE`. Batería de integración **entera** | S | — | prueba de registro roja sin la entrada |
| **S2** | `melora/library/`: reglas puras (validación de nombre/descripción con recorte y `Cc`, `to_index` en rango, topes) + store (crear con pista inicial y rollback, listar, leer, añadir con comprobación de duplicado, quitar idempotente, mover con renumerado, `PATCH`, borrado blando, comprobación de `revision`; todo tras `FOR UPDATE` de la playlist) | S | S1 | mutar el renumerado (dejar un hueco) o el recorte pone roja la unitaria; `to_index = n` rechazado |
| **S3** | Rutas de lectura (sólo sesión): `GET /me/playlists` (orden recientes) y `GET /me/playlists/{id}` con filas comunes, envoltura, `track_list`, `total_duration_ms`, `ETag`, 404 uniforme | S | S2 | ajena ⇒ 404 con el mismo cuerpo que inexistente |
| **S4** | Rutas de playlist (`playlists.manage.own`): `POST` (con `initial_track_id`), `PATCH` (`If-Match` obligatorio: 428/409), `DELETE` blando; cuerpo acotado a 8 KiB antes de leer; limitador | S | S3 | `PATCH` sin `If-Match` ⇒ 428; con revisión vieja ⇒ 409; 413 sin parsear; `initial_track_id` desconocido ⇒ 422 y ninguna playlist creada |
| **S5** | Rutas de ítems: añadir (409 `track_already_present`, `allow_duplicate`, 422 `unknown_track` para inexistente y no visible), quitar (204 idempotente), mover (`If-Match` obligatorio) | S | S4 | segunda vez sin `allow_duplicate` ⇒ 409 sin escribir; con él ⇒ dos ítems |
| **T1** | Integración S1-S5: aislamiento (B recibe 404 en todo lo de A); sin `playlists.manage.own` se lee pero no se escribe; rol `app` sin `DELETE` sobre `playlist` y **borrar un usuario con el rol `app` se lleva playlists e ítems**; dos `move` concurrentes con la misma revisión ⇒ uno 409 (rojo sin la comprobación); renumerado denso tras quitar/mover; borrada ⇒ 404 y fuera de la lista; `RESTRICT` impide borrar una pista con ítems; mide el `GET` de 2 000 ítems | T | S5 | las indicadas |
| **S6** | `track_row`: `add_to_playlist` en `SERVED_ACTIONS` y en todos los estados de pista del catálogo (§2.2.4); comprobar cómo emite `search.py` las externas | S | S5 | fila `not_available` anuncia `add_to_playlist`; **fila externa no** |
| **S7** | Migración `0025_listen_playlist_context` (§2.3) + `ListenContextKind.playlist` + `parse_context` + `_resolved_context` con propiedad (ajena ⇒ `other`) + `history_store._context_id`. Batería de integración entera | S | S6 | la AT de los cinco contextos (L173-186) roja y actualizada; playlist ajena ⇒ `other` |
| **S8** | `GET /me/recently-played` con `kind: playlist` (viva, nombre actual, borrada fuera, no cae al álbum) | S | S7 | borrada no sale; renombrada sale con el nombre nuevo |
| **T2** | Integración S6-S8: escucha con playlist propia guarda el id; con ajena guarda `other` y responde `recorded`; el CHECK de coherencia rechaza `playlist` con `context_album_id`; recently-played con playlist borrada y renombrada; historial con playlist borrada conserva el id | T | S8 | las indicadas |
| **C1** | `PlaybackContextKind.playlist` y `RecentContextKind.playlist` (dominio + envío en el outbox) | C | — | el outbox serializa `{"kind":"playlist","id"}` |
| **C2** | `domain/playlist.dart` nuevo (sin `customArtworkId` ni `trackIds`, ítems con `itemId`/`addedAt`) + `PlaylistsRepository` HTTP de §2.2 (`ETag`/`If-Match`, errores 404/409/422/428 tipados) | C | — | 409 `track_already_present` y 409 de revisión se distinguen |
| **C3** | `PlaylistsController`: lista y detalle con recarga al abrir, mutaciones optimistas con vuelta atrás, **adopción de la revisión de cada respuesta**, 409 ⇒ recarga; invalidación al cerrar sesión. Retira los mutadores de `library_controller.dart` (§2.4; `grep` antes, `saveMixAsPlaylist` según su regla) | C | C2 | mover y luego `PATCH` manda el `If-Match` nuevo; quitar con fallo del servidor restaura el ítem; logout vacía |
| **C4** | Pantalla de playlist sobre C3, las dos shells: filas del servidor, Play/Shuffle con contexto `playlist`, vacío, 404, nota «Drag to reprioritise» y toast `reprioritise` ocultos | C | C1, C3 | `playTrack` recibe contexto `playlist` con el id |
| **C5** | Editor: crear (con `?add=`) y editar (Save con `If-Match`; quitar/mover al momento con `ValueKey(itemId)`; borrar con confirmación) | C | C4 | dos ítems de la misma pista: quitar uno deja el otro |
| **C6** | Hoja «Add to playlist»: lista del servidor, diálogo de duplicado, «New playlist» con la pista; `track_list.dart` obedece `available_actions` | C | C5 | fila sin `add_to_playlist` no ofrece la acción; 409 abre el diálogo |
| **C7** | Índice móvil + hub + Home «Your playlists» con vistas locales | C | C3 | orden alfabético y Recently added locales |
| **C8** | Sidebar y pestaña Playlists de escritorio sobre el mismo controlador | C | C7 | — (widget: crear en una se ve en la otra) |
| **C9** | «Recently played» de Home con tarjetas `playlist` (dos shells) | C | C1, C8 | tarjeta playlist abre `/playlist/:id` |
| **C10** | Orden de vista local dentro de la playlist (D-176), en memoria | C | C4 | ordenar por título no cambia lo que se envía al mover |
| **R** | Revisión + auditoría sobre el diff (§4.1), reconstruir `api` y `worker` en Docker, verificación extremo a extremo y paquete de prueba con las desviaciones de §6 | — | todo | `milestone-gates.md` |

**Orden.** Servidor: S1 → S2 → S3 → S4 → S5 → **T1** → S6 → S7 → S8 → **T2**.
Cliente: C1 → C2 → C3 → C4 → C5 → C6 → C7 → C8 → C9 → C10. Las T son pausas en
los dos carriles. S6 va después de S5 porque anunciar la acción sin endpoint
mentiría en el contrato (`track_row.py` L150-153).

**Las delicadas:** S2 (renumerado y `FOR UPDATE`: un error deja huecos o
posiciones repetidas y el `DEFERRABLE` lo esconde hasta el commit), S7 (la
propiedad del contexto: un id ajeno no puede guardarse ni revelar existencia),
C6 (la hoja tiene que obedecer `available_actions` y no calcularlo) y C3/C5
(claves por `itemId` y adopción de la revisión: con duplicados, una clave por
pista corrompe el reordenado; sin adoptar la revisión, el owner ve conflictos
falsos).

**Nota para T1/T2:** `playlist_item.track_id` es `RESTRICT` y `melora_app` no
tiene `DELETE` sobre `playlist`: los fixtures limpian con el rol propietario o
con el `TRUNCATE` del bootstrap.

**M9 APROBADO por el owner el 2026-10-17** sobre `bc08491` (cierre en `docs/quality/milestones.md`).

## 4. Lo que cierra M9

- El owner crea una playlist con nombre (móvil y escritorio, incluido el «+»
  del sidebar), le añade canciones desde el menú de pista y desde el
  reproductor, y la ve en el índice, el sidebar, la pestaña Playlists y Home.
- Añade una canción que ya está: aparece el aviso; «Add anyway» la deja dos
  veces, «Don't add» no cambia nada.
- «New playlist» desde la hoja crea la playlist **con** la canción dentro.
- Añade una canción del servidor **sin audio**: sale con su estado; tocarla
  ofrece la descarga (D-09). Un resultado de YouTube Music **no** ofrece «Add to
  playlist».
- Renombra y cambia la descripción con Save; quita y reordena al momento;
  quitar una de dos copias deja la otra; reordenar y después guardar el nombre
  no da conflicto; el orden es el mismo en el otro dispositivo al abrir la
  playlist.
- Edita la misma playlist en dos dispositivos: el segundo en guardar recibe el
  aviso y ve la versión nueva.
- Borra una playlist con confirmación: desaparece de todas partes y de
  «Recently played».
- Reproduce desde una playlist: «Playing from <nombre>», la escucha aparece en
  History y la playlist en «Recently played»; al renombrarla, se ve el nombre
  nuevo.
- La nota «Drag to reprioritise» no aparece.
- Un segundo usuario no ve nada de las playlists del primero, ni el
  administrador. Borrar un usuario se lleva sus playlists.
- Todas las piezas con su prueba vista en rojo; revisión y auditoría sobre el
  diff entregado **antes** del paquete.

### 4.1 Lista que la revisión y la auditoría deben nombrar

1. **Privilegios**: `playlist` `SELECT, INSERT, UPDATE` (sin `DELETE`);
   `playlist_item` con `DELETE`; la prueba de T1 que borra un usuario con el
   rol `app`.
2. **Permisos**: lectura con sesión; escritura con `playlists.manage.own`.
3. **404 uniforme** para ajena, borrada e inexistente (código, cuerpo, una
   sola consulta); `item_not_found` sólo dentro de una playlist propia.
4. **Toda consulta de ítems pasa por `playlist.user_id`**; ningún acceso por
   `playlist_item.id` suelto.
5. **`FOR UPDATE` + renumerado denso** en cada mutación; `revision` y
   `updated_at` en la misma transacción; rollback completo de la creación con
   pista desconocida.
6. **`If-Match`**: obligatorio en `PATCH` y `move` (428/409), comprobado si
   llega en añadir y quitar; el ETag es la revisión, no un hash de la
   respuesta.
7. **Cuerpo acotado antes de leer** (8 KiB, 413) y limitador de escritura.
8. **D-150 al añadir**: 422 idéntico para pista inexistente y no añadible (§2.2.2);
   ninguna fila externa anuncia `add_to_playlist`.
9. **Propiedad del contexto `playlist`** en la ingesta (ajena ⇒ `other`, sin
   oráculo) y en recently-played.
10. **Logs, admin y auditoría**: ningún log con nombre/descripción/pista junto
    al usuario; ningún `/admin/*` ni `audit_event` toca las playlists; rutas
    sólo con UUID opacos.
11. **Validación de texto** (recorte, `Cc`, longitudes) igual en servicio y CHECK.
12. **`RESTRICT`** de `playlist_item.track_id` y `listen.track_id`: anotado
    para M24 con la enmienda de ADR-0001.
13. **Cliente**: estado de playlists invalidado al cerrar sesión; claves por
    `itemId`; revisión adoptada en cada respuesta; la hoja obedece
    `available_actions`.
14. **Aplazamientos explícitos**: `Idempotency-Key` (ADR-0023 §4), purga a 90
    días y restauración (§2.1).

## 5. Fuera, y por qué

- Recuperar playlists borradas y purga a los 90 días: con su pantalla (D-180).
- Mosaico de portada: con las carátulas (D-41, D-182 propuestas).
- `Idempotency-Key`: ADR-0023 §4.
- Download all y «Drag to reprioritise»: M14/M15.
- Importar de Spotify y resync: M20. Guardar mix como playlist: M23.
- Tiempo real entre dispositivos: M19 (SSE).
- Edición sin conexión, playlists colaborativas, públicas o compartidas, portadas
  propias (D-10, D-46).
- Columna «Date added» en la tabla de escritorio (fiel al prototipo; el dato
  existe y ordena la vista).
- «Reproducida recientemente» en el orden de recientes: §2.2.2.
- Endpoint de resumen de biblioteca: M10.
- `If-None-Match`/304 en el detalle: §2.2.3.

## 6. Preguntas y desviaciones

### 6.1 Preguntas para el owner (de producto, no bloquean ninguna pieza)

- **Q1. Reordenar en escritorio**: en M9 sólo en el editor (como hoy en las dos
  shells). Spotify en escritorio deja arrastrar directamente en la tabla de la
  playlist. ¿Basta el editor en M9, o se quiere arrastrar en la tabla? Si se
  quiere, es una pieza C más, sin cambio de servidor (`move` ya existe).
- **Q2. Preferencia de orden de vista**: en M9 vive en memoria y se pierde al
  cerrar la app. Spotify la guarda entre sesiones. ¿Se acepta en M9, o se
  persiste ya (en `flutter_secure_storage`, que es lo único que hay)?

### 6.2 Desviaciones y propuestas propias a enseñar en el paquete

1. Orden «recientes» = última modificación (no reproducción) (§2.2.2).
2. Topes propios: nombre 100, descripción 300, 10 000 ítems, 1 000 playlists.
3. Borrado blando sin pantalla de recuperar ni purga en M9 (D-180).
4. Portada con degradado e iniciales; mosaico después.
5. Nota «Drag to reprioritise» oculta hasta M14.
6. «+» del sidebar abre el formulario de nombre (el prototipo creaba al
   instante; D-10/D-179).
7. «New playlist» en la hoja (no está en el prototipo; D-179).
8. Textos propuestos: «Already added» / «Add anyway» / «Don't add» (foros),
   «This playlist changed on another device», «This playlist no longer exists».
9. Sin edición sin conexión.
10. Orden de vista en memoria (Q2).

### 6.3 Respuestas del owner (2026-10-17)

- **Q1 ⇒ D-183**: en escritorio se arrastra en la tabla de la playlist (el `move`
  del servidor ya existe). Pieza **C11**: arrastrar en la tabla de escritorio, con
  `If-Match` y la misma recarga ante 409 que el editor; prueba de widget vista en
  rojo.
- **Q2 ⇒ D-184**: el orden de vista se guarda en el dispositivo. Pieza **C12**:
  persistir la preferencia (por playlist o global, lo más simple que encaje con
  el patrón de preferencias del cliente). **Restricción:** no ampliar el almacén
  de credenciales con claves libres (auditoría de M8, ADR-0017): o un almacén
  específico como `ListenOutboxStore`, o una dependencia de preferencias no
  cifradas, que exige anotarla (no es dato sensible). La pieza propone y lo dice.
