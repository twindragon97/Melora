# M9 — Playlists: discovery

> **Correcciones del orquestador (2026-10-17), por encima de lo que diga el cuerpo:**
> 1. La cita de privacidad de las playlists es **D-18 (L226)**, no D-17 (que trata de navegación).
> 2. **Q1 no es una pregunta nueva sino una contradicción que zanjar:** el contrato de M6
>    (`MeloraServer/src/melora/interfaces/http/routes/catalog.py` L271-278) dice que una playlist
>    **sí** puede contener dos veces la misma pista (por eso `item_id` es una posición y no
>    `track_id`), mientras ADR-0001 L333 da por hecha la unicidad y el cliente de atrezo deduplica
>    (`addToPlaylist`, `ValueKey(trackId)`). La recomendación (a) «pistas únicas» contradice ese
>    contrato de M6.
> 3. Sin comprobar en el cuerpo: el servidor sólo ofrece `add_to_playlist` en filas `AVAILABLE`
>    (`track_row.py` L186) mientras el cliente lo ofrece en todas (`track_list.dart` L407); hay que
>    decidir si se puede añadir una pista del catálogo **sin audio** (D-38 por analogía dice que sí).
>    Q2(b) sería una enmienda de ADR-0020, no un ADR nuevo. T3: `identity/user_deletion.py` recorre
>    `USER_SCOPED_TABLES`, así que no hace falta tocarlo.


Fecha: 2026-10-16. Autor: `product-discovery` (Opus 5.5). Sin código.
Convención: **O** = observado (con cita) · **I** = inferido · **?** = desconocido.
Bloqueante = cambia navegación, datos, permisos o comportamiento.
Formato de referencia: `docs/discovery/m8-library-discovery.md`.

> **Sin acceso web en esta sesión.** Todo lo que se dice de Spotify en §5 es
> **conocimiento general, a verificar** salvo que cite un documento del
> repositorio. Ninguna pregunta marcada «a investigar» debe decidirse sin un
> documento de investigación con fuentes (regla `look-at-spotify-first.md`;
> modelo: `docs/discovery/listening-history-research.md`).

---

## 1. Qué es M9 según el plan, y qué no

**O.** `docs/implementation-plan.md` §5 L121: «**M9** | Playlists | Slice | M8». No
existe especificación de M9. El alcance funcional lo fijan las decisiones:

| Fuente | Qué atribuye a M9 |
|---|---|
| **D-10** (open-questions L135-139) | Crear **con nombre**, renombrar, borrar, añadir y quitar canciones, **reordenar a mano**, descripción. Portada **automática** (mosaico) |
| **D-21** (L249-254) | Escritorio: pestaña **Playlists** en Your Library + lista rápida del sidebar; **mismos datos** |
| **D-18** (L222-224) | Índice móvil de Playlists con orden recientes / alfabético |
| **D-11** (L141-152) | «Add to playlist» es acción estándar por pista (móvil `⋯`/pulsación larga; escritorio clic derecho/`⋯`) |
| `m8-library.md` L100-105 | El endpoint de **contadores/resumen** de biblioteca «nace con su primer productor (M9 playlists o M10 likes)» |
| `m8-library.md` L381-382 | `GET /me/recently-played`: «Playlists se añaden en M9 con su `kind`» |
| `m8-library.md` L126, D-166 | La fila/pestaña Your playlists sale vacía de verdad en M8; su contenido es M9 |

**O. Lo que queda fuera de M9:**

| Fuera | Por qué (cita) |
|---|---|
| **Portadas personalizadas y playlists colaborativas** | D-10 L138: fuera de v1 |
| **Likes, álbumes guardados, follows** | M10 (`implementation-plan.md` L122; D-38, D-18, D-12) |
| **«Download all» de la playlist** y su `BulkDownloadRequest` | M14 (L126); D-82 §6-7 |
| **«Drag to reprioritise»** (orden de descarga del lote) | M14/M15 (L126-127); D-82 §8-9; ADR-0005 §16 |
| **Importar de Spotify** y «Volver a sincronizar» | M20 (L132); D-30, D-31, D-40, D-53 |
| **Mixes** y «Guardar como playlist» desde un mix | M23 (L135); D-13 L169. El cliente ya tiene `saveMixAsPlaylist` (`library_controller.dart` L221-235); `m8-library.md` L135-139 dice que esos mutadores se quedan mientras alguien los use |
| Playlists de otros usuarios / públicas / compartir | D-46 (nada social en v1), D-03, CAP-072 |

**I. Restricción para el esquema aunque M20 quede fuera:** el modelo de M9 no
puede cerrar la puerta a la importación: ADR-0004 L67 ya prevé «`playlist_item`
con orden, origen de importación y estado de resincronización», y F5 (L144) dice
que el origen de importación es `UserPrivateState`. El dominio del cliente ya lo
lleva (`domain/playlist.dart`: `PlaylistOrigin.importedFromSpotify`,
`ImportOrigin`) y la pantalla pinta un **Re-sync deshabilitado**
(`playlist_screen.dart` L86-91). No se pregunta al owner; es restricción técnica (§6).

---

## 2. Inventario de lo que la UI de playlists implica

Fuentes: `Melora App.dc.html` (M), `Melora App Desktop.dc.html` (D), `feature-matrix.md` §G-I.

| # | Elemento | Plat. | Observado (cita) | Clasificación | Milestone |
|---|---|---|---|---|---|
| P1 | Página de playlist: hero «Playlist», título, `joel · 6 songs · 38 min`, Play, Shuffle, Download all | M+D | M:L326-343, L1179-1185; D:L1084-1086 (CAP-056, CAP-057) | `clear` en forma / `missing backend contract` (no hay `GET` de playlist) | M9 (Download all → M14) |
| P2 | Tarjeta de estado agregado «4 on your server · 1 downloading · 1 queued» | M+D | M:L346-357, L1183; D:L445-456 (CAP-056) | `clear` (D-82 §5, ADR-0011 `TrackListDownloadSummary`); el cliente ya la pinta cuando `available < total` (`detail_scaffold.dart` L334-337) | M9 la lectura (sale de `track_row`); acciones de lote M14 |
| P3 | Nota «Tracks download in the order you see them. Drag to reprioritise» (D: «…the server queue») | M+D | M:L931 (es L996); D:L886 (es L913) (CAP-059) | `future` (M14/M15, D-82 §8). Las filas del detalle no tienen asa (CAP-059). **Desviación del cliente:** la acción `reprioritise` muestra el toast «Drag tracks in Downloads to reprioritise them» (`detail_scaffold.dart` L855-856, `app_strings.dart` L1376) | M14/M15 → Q11 |
| P4 | Mezcla de pistas disponibles y no disponibles en la misma playlist | M+D | M:L1184 (`thunder` está downloading/queued); CAP-056 | `clear` (D-82 §1-3, D-38 por analogía, D-09 al tocar) | M9 → Q4 confirma |
| P5 | Meta «joel · …»: nombre del dueño | M+D | M:L1182; D:L1086; tarjeta de cola «Playlist · joel» (M:L818) | `clear` (siempre el propio usuario: D-03, D-46) | M9 |
| P6 | Sidebar «Your playlists» + lista (título + «28 songs») | D | D:L82-98, L1150-1154 (CAP-017) | `clear` (D-21) / `missing backend contract`. Orden de la lista: `ambiguous` (D-21: «relevantes, recientes o seleccionadas») → Q10 | M9 |
| P7 | «+» New playlist en el sidebar: toast «Playlist created on your server» **sin pedir nombre** | D | D:L85, L1155 (CAP-069) | `ambiguous` frente a D-10 («crear con nombre»). El cliente abre un formulario con nombre obligatorio (`desktop_sidebar.dart` L125-127 → `Routes.playlistNew`; `playlist_editor_screen.dart` L59-63) → Q8 (confirmar) | M9 |
| P8 | Entrada fija «Playlist» del sidebar | D | D:L1143 (CAP-012) | `clear`: **se elimina** (D-21). El cliente ya no la tiene (`desktop_sidebar.dart` L30-34) | — |
| P9 | Carrusel «Your playlists» en Home | M | M:L203-216, L1399-1403 (CAP-028) | `missing backend contract`; orden `ambiguous` → Q10 | M9 |
| P10 | Fila «Your playlists · 3 playlists» del hub → índice | M | M:L1460 (CAP-061, CAP-067) | `clear` (D-18 índice; D-166 vacío en M8) | M9 |
| P11 | Pestaña Playlists en Your Library | D | No está en el prototipo (D:L1092); la exige D-21. El cliente la tiene (`desktop_router.dart` L147-151) | `clear` por decisión | M9 |
| P12 | Hoja «Add to playlist»: «Your playlists are private. Nobody else on the server sees them.», filas con `24 · private` y `+`; toast «Added to X» | M | M:L756, L1354-1362, L1434 (CAP-070, CAP-072) | `clear` / `missing backend contract`. El prototipo **no** ofrece «New playlist»; el cliente la añadió al final de la hoja (`detail_scaffold.dart` L1273-1280) — desviación autorizada por D-10. **?** qué pasa si la pista ya está → Q1 | M9 |
| P13 | «Add to playlist» en escritorio | D | No existe en el prototipo (CAP-091, CAP-119, UI-Q6) | `clear` por D-11 (clic derecho / `⋯`). El cliente lo ofrece en todas las filas (`track_list.dart` L407, sin condición de estado) | M9 |
| P14 | «Add to playlist» sobre un **resultado externo** (YouTube Music, sin `Track` en el catálogo) | M+D | El cliente lo ofrece igual (`track_list.dart` L391-407: «siempre disponible»); el servidor lo **mapea a permiso** pero **no lo sirve**: `SERVED_ACTIONS = {download, cancel_own_request, play}` (`track_row.py` L168, L224) | `unsupported/unknown` → **Q2 (bloqueante)** | M9 |
| P15 | Crear, renombrar, descripción, borrar, quitar pista, reordenar | M+D | **No están en ningún prototipo** (CAP-071, UI-Q5); D-10 los incluye. El cliente los diseñó: `PlaylistCreateScreen`, `PlaylistEditScreen` con `SliverReorderableList`, «✕», «Delete playlist» con confirmación (`playlist_editor_screen.dart` L1-11, L251-308) | `clear` en alcance (D-10) / diseño = desviación del cliente ya hecha en M0 / `missing backend contract` | M9 → Q3, Q5, Q6 |
| P16 | Portada de playlist | M+D | Prototipo: bloque de iniciales con degradado (M:L329-331). D-41 L429: mosaico de las 4 primeras con artwork; ADR-0007; ADR-0009 L248 `playlist.artwork_changed` | `clear` en semántica / `missing backend contract` (no hay mosaicos) → Q12 (alcance) | M9 o posterior |
| P17 | Estado vacío de playlist | M+D | No está en el prototipo. El cliente: «This playlist has no tracks yet» (`app_strings.dart` L457) | `ambiguous` → Q7 | M9 |
| P18 | «Playing from Rock Classics» + Open (cola); tarjeta «Playlist · joel» | M+D | M:L812-822; D:L748-755 (CAP-087) | `clear` en UI / **`missing backend contract`**: el servidor no conoce el contexto `playlist` (`0023_listen.py` L41; cliente `PlaybackContextKind` sin `playlist`, `domain/playback_context.dart` L9) → **Q9** | M9 |
| P19 | «Melora will keep playing from Rock Classics when this track ends» | M+D | M:L921; D:L878 (CAP-088) | Ya decidido para el contexto (ADR-0019, D-138); qué pasa al acabar la playlist: UI-Q11 no bloqueante | — |
| P20 | Cabecera de tabla `# / Title / Album / State / Time` | D | D:L459-461 (CAP-060) | `clear`; **no** hay columna «Date added» ni orden por columnas → Q5 menciona `added_at` | M9 |
| P21 | Contadores de playlists en hub y sidebar («3», «28 songs») | M+D | M:L1460; D:L1151-1153 | `clear` (D-03: del usuario); total barato y propio permitido (ADR-0011 L84) | M9 |
| P22 | Inconsistencias del atrezo (Rock Classics «6 songs» en el detalle y «28» en sidebar/hoja) | M+D | M:L1182 vs L1359; D:L1086 vs L1151 | `unsupported/unknown` como dato; **irrelevante** (atrezo del prototipo) | — |
| P23 | Privacidad «Only yours» / «private» en cada fila de la hoja | M | M:L1356-1360 (CAP-068, CAP-072) | `clear` (D-03, D-46). **I.** No existe visibilidad pública/privada por playlist: todas son privadas | M9 |
| P24 | Importar playlist / Re-sync | — | No está en prototipos (CAP-117); cliente con botón deshabilitado | `future` (M20, D-30/D-31) | M20 |

---

## 3. Decisiones ya tomadas que aplican (citar, no rediscutir)

| D-NN / ADR | Qué fija para M9 |
|---|---|
| **D-10** | Alcance funcional (crear con nombre, renombrar, borrar, añadir/quitar, reordenar a mano, descripción); portada automática; sin portadas propias ni colaborativas |
| **D-21** | Pestaña Playlists + sidebar; mismos datos privados |
| **D-18** | Índice móvil con orden recientes/alfabético |
| **D-11** | «Add to playlist» en el menú estándar de pista, móvil y escritorio |
| **D-03, D-17 (privado), D-46, CAP-072** | Las playlists son **privadas**; nadie más del servidor las ve; nada social. **D-46 L471**: un usuario no puede consultar las playlists de otro. Restricción: ni `/admin/*` las expone |
| **D-24, ADR-0006 L156** | Al borrar un usuario se borran sus playlists **e ítems** en la misma transacción |
| **D-38 (análogo), D-82 §1-3, D-83** | Una pista sin audio puede estar en la playlist; disponibilidad ≠ pertenencia; la fila muestra su estado proyectado por usuario |
| **D-09** | Tocar una pista no disponible → confirmación de descarga; ya en curso → progreso, sin duplicar |
| **D-82 §8-9, ADR-0005 §16.3-§16.6** | El orden visible de la playlist define el **orden relativo del lote** de «Download all» (M14); la misma pista en dos playlists = un job y dos relaciones. **El lote nunca escribe en Library** (ADR-0005 L702) |
| **D-164** | Pedir una descarga no mete nada en la biblioteca → tampoco en una playlist |
| **D-41, ADR-0007** | Portada = mosaico determinista de las 4 primeras pistas con artwork; regenerable; evento `playlist.artwork_changed` (ADR-0009 L248) |
| **ADR-0003** módulo 6 (L73, L88) | **Library** posee playlists, sus ítems y su orden; no hay tabla común de «listas» |
| **ADR-0004** L67, L111, F5 L144 | `playlist`, `playlist_item` con orden, origen de importación: `UserPrivateState` |
| **ADR-0006** L95, L111 | Permiso `playlists.manage.own` en Listener por defecto (implementado: `identity/permissions.py` L54, L95) |
| **ADR-0011** L55 | Lo privado vive en `/me/…` (playlists incluidas) |
| **ADR-0011** L63 | Playlists con `revision` + `If-Match`/`ETag`; un reordenado que compite con una resync falla con `409` |
| **ADR-0011** L105 | `Idempotency-Key` obligatorio al **crear playlist** |
| **ADR-0011** L84, L386 | `total` permitido en la playlist propia; `track_list {kind: "playlist", id, supports_bulk_download, revision}` |
| **ADR-0009** L247 | Evento `library.changed` con `scope: playlists` entre dispositivos |
| **ADR-0001** L284, L333 | Un merge de `Track A → B` reescribe ítems de playlist «respetando restricciones de unicidad»; **asume** que una pista no puede estar dos veces → Q1 |
| **ADR-0019, D-138** | Cola en dos listas; el **contexto** (álbum/playlist) es lo que sigue sonando y lo que baraja el aleatorio |
| **D-167, D-174, D-170/D-173** | Una escucha desde una playlist cuenta igual que cualquier otra; la sesión privada no envía nada |
| **D-168** + `m8-library.md` §2.4.2 | «Recently played» de Home muestra **contextos**; las playlists se añaden en M9 |
| **D-100** | Los mocks mueren pantalla a pantalla |
| **D-142, D-149, D-150** | Un resultado externo no tiene identidad hasta que un clic de Download la confirma; lo que otro dio de alta sin audio sale como externo |

---

## 4. Qué existe hoy y M9 puede reutilizar

### Cliente (`MeloraClient/lib`) — **todo atrezo local, sin servidor**

- **O.** `domain/playlist.dart`: `Playlist {id, name, description, ownerId, trackIds: List<String>, createdAt, updatedAt, origin, customArtworkId?, importOrigin?}`. **I.** `customArtworkId` contradice D-10 (no hay portadas propias en v1): sobra.
- **O.** `state/library_controller.dart`: estado vacío desde M8 (L85-93, D-166). Mutadores locales: `createPlaylist` (L108), `renamePlaylist` (L128), `updateDescription` (L136), `deletePlaylist` (L144), `addTrackToPlaylist` (L152, **deduplica**: «Ya está: añadir no duplica», L154-156), `removeTrackFromPlaylist` (L165, **quita todas las apariciones** por `trackId`), `reorderPlaylistTracks` (L177), `saveMixAsPlaylist` (L221), `playlistById`, `playlistCount`. Ids `playlist-custom-N` generados en cliente.
- **O.** `features/detail/playlist_screen.dart`: construye el `TrackList` (`kind: playlist`) leyendo las pistas del **catálogo simulado** (`catalogControllerProvider`, L53-56) y el degradado de `mock_catalog` (L78); botón editar (L80-84), Re-sync deshabilitado (L86-91), vacío `playlistEmpty` (L93).
- **O.** `features/playlists/playlist_editor_screen.dart`: crear (nombre obligatorio, descripción opcional; L59-72) y editar. **Nombre y descripción se guardan con «Save»** (L221-233), pero **quitar y reordenar se aplican al momento** (L251-263): salir sin guardar no deshace un quitar. Filas con `ValueKey(trackId)` (L258): **asume pistas únicas**. Borrar con confirmación (L288-308) y vuelta al índice.
- **O.** «Add to playlist»: hoja `showAddToPlaylistSheet` (`detail_scaffold.dart` L1233-1283) desde el reproductor (`player_screen.dart` L238-239) y desde el menú de pista (`detail_scaffold.dart` L810-811). «New playlist» al final abre el formulario **sin llevar la pista** (L1273-1280): **I.** la pista no se añade a la playlist recién creada.
- **O.** Escritorio: sidebar con lista y «+» (`desktop_sidebar.dart` L53-55, L116-156, L254-300); pestaña Playlists (`desktop_router.dart` L147-151). Móvil: índice `LibraryPlaylistsScreen` (`library_index_screens.dart`; `LibrarySort {recent, alphabetical}`).
- **O.** Rutas (`routes.dart` L31-32, L61, L67-70): `/playlist/:id`, `/playlist/new`, `/playlist/:id/edit`, `/library/playlists`. `mobile_router.dart` L140-149 ya resuelve que `/playlist/new` no lo capture `/playlist/:id`.
- **O.** Reproducción: `playback_controller.dart` L153 guarda el texto de «Playing from»; `PlaybackContextKind {album, artist, search, genre, other}` (`domain/playback_context.dart` L9) — **sin `playlist`**; `RecentContextKind {album, artist}` (`domain/recent_context.dart` L6). El outbox de escuchas envía `context.kind.name` (`listen_outbox.dart` L59-103).
- **O.** Tarjeta de estado agregado y Download all ya genéricas por `TrackList` (`detail_scaffold.dart` L320, L334-337, L553-569, L746-761).

### Servidor (`MeloraServer/src/melora`)

- **O. No hay tablas de playlist.** `data/user_scoped_tables.py` L31-53 registra solo `session`, `user_permission_grant`, `job_requester`, `recent_search`, `listen`. Grep `playlist` en `src/melora`: ninguna tabla, ruta ni store; solo menciones en providers/catálogo y `track_row.py`.
- **O. Contexto `listen`:** `_LISTEN_CONTEXT_KINDS = ("album", "artist", "search", "genre", "other")` (`migrations/versions/0023_listen.py` L41), con FK `context_album_id`/`context_artist_id` `ON DELETE SET NULL` y `ck_listen_context_coherence` (L57-63, L86-115); `ListenContextKind` atado por la prueba de arquitectura AT-11 a esa tupla (`playback/models.py` L11-12); `parse_context` (`playback/rules.py` L55-75), `_resolved_context` degrada a `other` si la entidad no existe (`playback/listen_store.py` L42-54); `history_store._context_id` (L94-100).
- **O. `track_row.py`:** `user_state` fijo `false/false/null` (L369-371, M8); `add_to_playlist` mapeado a `playlists.manage.own` (L224) pero **fuera de `SERVED_ACTIONS`** (L168). **I.** M9 lo añade a `SERVED_ACTIONS` y es quien emite filas de playlist con la función común (ADR-0011 §10).
- **O. Permiso** `PLAYLISTS_MANAGE_OWN` existe y está en el rol Listener (`identity/permissions.py` L54, L95).
- **O. Infraestructura de ADR-0011/0009 que no existe todavía:** ni SSE (`event-stream` sin coincidencias), ni `Idempotency-Key`, ni `If-Match` (solo `ETag` en `media_audio.py`/`media/profiles.py` para audio).
- **I. Plantillas:** `recent_search` + `routes/recent_searches.py` y `listen` + `routes/history.py`/`recently_played.py` son el patrón de «tabla por usuario + store + `/me/...`». `recently_played.py` es el que gana `kind: playlist` (`m8-library.md` L381-382).
- **O.** El precedente de sincronización de M8 es **recargar al abrir** (commits `4ab9c6a`, `238067c`).

---

## 5. Preguntas de producto para el owner

Ordenadas por impacto en el modelo de datos. «Spotify» = conocimiento general,
**a verificar**, salvo cita.

### Q1 · ¿Una pista puede estar repetida en la misma playlist? — **BLOQUEANTE (datos)**
- **Por qué importa.** Decide la clave de `playlist_item` (`(playlist_id, track_id)` único, o un id propio por ítem con posición). Con repetición, quitar y reordenar tienen que apuntar a **un ítem**, no a una pista; el cliente hoy asume pistas únicas (`ValueKey(trackId)`, `removeTrackFromPlaylist` quita todas). Y ADR-0001 L284/L333 ya da por hecho la unicidad al fusionar pistas.
- **Spotify (a investigar).** Permite duplicados; al añadir una que ya está avisa («ya está en la playlist») y deja elegir «añadir igualmente» u omitir. Sin fuente en esta sesión.
- **Opciones.** (a) Únicas: añadir una repetida no hace nada y se avisa («Already in Gym»). (b) Duplicados permitidos con aviso y confirmación, como Spotify. (c) Duplicados en silencio.
- **Recomendación: (a) en v1**, salvo que la investigación confirme que Spotify permite duplicados y el owner lo quiera. Motivos: coincide con el cliente y con ADR-0001; simplifica el merge de pistas; la importación de M20 tendría que decidir qué hacer con duplicados de Spotify (anotarlo para M20). Si se elige (b), el ítem necesita id propio y ADR-0001 debe decir cómo se resuelven las colisiones del merge.

### Q2 · ¿Se puede añadir a una playlist algo que todavía no está en el catálogo (resultado externo de YouTube Music)? — **BLOQUEANTE (datos, comportamiento)**
- **Por qué importa.** Un `playlist_item` apunta a un `track.id`. Un resultado externo no tiene: la identidad se confirma con el clic de Download (D-142). El cliente ofrece «Add to playlist» en **todas** las filas (`track_list.dart` L407). Si se permite, añadir **confirma una identidad en el catálogo compartido** (como D-142), con el mismo riesgo «un clic equivocado vale para todos»; y la pista quedaría «dada de alta sin audio», que para los demás sale como externa (D-150).
- **Spotify.** No aplica limpiamente: en Spotify todo está en el catálogo. Más cercano: D-38 (like sin audio) — pero allí la pista ya existe.
- **Opciones.** (a) Solo pistas del catálogo (on your server o dadas de alta); en una fila externa la acción no aparece. (b) Añadir confirma la identidad como D-142 y crea la pista sin audio, **sin descargar**. (c) Añadir confirma la identidad **y** pide la descarga (equivale a Download + añadir).
- **Recomendación: (b)**, alineada con D-38 («metadatos sí, audio no» es estado válido) y D-142 (la misma confirmación). Si el owner prefiere no ampliar quién confirma identidades, (a) para M9 y revisar en M20, que lo necesitará igualmente (D-53: pistas importadas sin audio). (c) contradice D-38/D-164: añadir no debe descargar.

### Q3 · Orden manual: ¿se reordena arrastrando, y el orden es el mismo en todos los dispositivos? ¿Y la posición al añadir? — **BLOQUEANTE (datos)**
- **Por qué importa.** D-10 decide «reordenar a mano»; falta: dónde entra lo añadido (al final / al principio) y si hay vistas ordenadas (título, artista, fecha) además del orden manual. El orden manual es además el orden del lote de M14 (D-82 §8).
- **Spotify (a investigar).** Lo añadido va **al final**; el orden «personalizado» es el de la playlist y se puede ver ordenado por título, artista, álbum o fecha de añadido sin cambiar el orden guardado.
- **Opciones.** (a) Al final; solo orden manual en v1. (b) Al final; orden manual + ordenar la vista sin guardar. (c) Al principio.
- **Recomendación: (a)**; (b) cabe después sin cambiar el modelo si se guarda `added_at` por ítem (Q5).

### Q4 · Pista sin audio en la playlist — **confirmación** (ya decidido)
- **Ya decidido:** D-82 §1-3, D-83, D-38 por analogía y D-09. La pista se queda con su estado (`not_available`, `failed`, `needs_pick`…), Play salta lo que no se puede reproducir según ADR-0019/D-140, y tocarla abre la confirmación de descarga.
- **Pregunta residual (no bloqueante):** ¿Play / Shuffle de la playlist cuando **ninguna** pista tiene audio? El cliente ya tiene `nothingToPlayYet` («Nothing here is on your server yet. Download something first.», `app_strings.dart` L1380). **Recomendación:** reutilizarlo.

### Q5 · ¿Se guarda y se muestra cuándo se añadió cada pista? — no bloqueante para el owner, sí para el esquema
- **Por qué importa.** `added_at` por ítem alimenta «Recently added» (D-18, D-47), `user_state.added_at` (ADR-0011 §8) y un futuro orden por fecha. La tabla de escritorio no tiene esa columna (D:L459-461).
- **Spotify (a investigar).** Muestra «Date added» en escritorio.
- **Recomendación:** guardarlo siempre; **no** añadir columna en M9 (fiel al prototipo).

### Q6 · Renombrar, descripción y borrar: ¿cómo? — **BLOQUEANTE (comportamiento)**
- **Por qué importa.** (1) ¿Nombres repetidos entre playlists del mismo usuario? (2) Longitud máxima de nombre y descripción. (3) Borrar: ¿definitivo o recuperable? (4) Edición: hoy el cliente guarda nombre/descripción con «Save» pero aplica quitar/reordenar al momento (`playlist_editor_screen.dart` L221-263) — ¿todo en vivo o todo con «Save»?
- **Spotify (a investigar).** Permite nombres repetidos; borrar se confirma y existe «Recuperar playlists» en la web de la cuenta (unos 90 días); los cambios de edición se aplican al momento.
- **Opciones de borrado.** (a) Definitivo con confirmación. (b) Papelera recuperable N días.
- **Recomendación:** nombres repetidos **sí**; límites razonables (p. ej. 100 / 300 caracteres, propuesta propia); borrado **(a)** en v1; edición: **todo al momento** salvo nombre/descripción, que se confirman al salir del campo o con Save (decidir con Spotify verificado). Borrar **no** toca audio ni jobs (ADR-0005 L702 por analogía).

### Q7 · Playlist vacía y crear desde «Add to playlist» — **BLOQUEANTE (comportamiento, pequeño)**
- **Por qué importa.** (1) ¿Puede existir una playlist vacía? El cliente lo permite. (2) «New playlist» desde la hoja de una pista: ¿la pista entra en la nueva? Hoy **no** (`detail_scaffold.dart` L1273-1280).
- **Spotify (a investigar).** Playlists vacías permitidas; «Añadir a playlist → Nueva playlist» la crea con esa pista dentro.
- **Recomendación:** vacías **sí**; crear desde la hoja **la incluye**.

### Q8 · Crear en escritorio: ¿con formulario de nombre o al instante? — confirmación de D-10, no bloqueante
- **Por qué importa.** El prototipo crea **sin pedir nombre** (D:L1155); D-10 dice «crear con nombre»; el cliente pide nombre. D-10 (2026-09-12) es anterior a la regla de mirar Spotify (2026-10-13).
- **Spotify (a investigar).** Crea al instante «My Playlist #N» y deja renombrar.
- **Recomendación:** mantener D-10 y el formulario actual salvo que el owner prefiera el patrón de Spotify; no reabrir sin pedirlo.

### Q9 · «Playing from» y el contexto `playlist` en el historial — **BLOQUEANTE (datos)**
- **Por qué importa.** Hoy una escucha desde una playlist se guarda como `other` (no existe `playlist` en `_LISTEN_CONTEXT_KINDS`). M8 prometió que «Recently played» de Home ganaría playlists en M9 (`m8-library.md` L381-382). Y la escucha es privada, la playlist también: el contexto apunta a un dato privado del mismo usuario.
- **Subpreguntas.** (a) ¿Las playlists entran en «Recently played» de Home? (b) Si la playlist se **borra**, ¿qué muestran History y «Recently played»? (c) Si se **renombra**, ¿se ve el nombre nuevo? (d) «Open» en la tarjeta de la cola cuando la playlist ya no existe.
- **Spotify.** `listening-history-research.md` L104: «Recently Played muestra **contextos** (álbumes, playlists, emisoras)» (ya investigado). Lo de borrar/renombrar: a investigar.
- **Recomendación:** (a) **sí**; (b) FK `ON DELETE SET NULL`: la escucha se conserva (D-168) y el contexto se degrada; en «Recently played» se salta (como hoy con un álbum borrado, `m8-library.md` L383); (c) se ve el nombre actual (se lee por id, no se copia); (d) «Open» no aparece.

### Q10 · Orden de la lista rápida del sidebar, del carrusel de Home y del índice — no bloqueante
- **Por qué importa.** D-21 deja el sidebar como «relevantes, recientes o seleccionadas» sin decidir; D-18 fija recientes/alfabético para el índice. ¿«Recientes» = creada, modificada o reproducida?
- **Spotify (a investigar).** Your Library ordena por «Recientes» (reproducidas o añadidas), «Añadido recientemente», alfabético o creador, y permite **fijar** playlists.
- **Recomendación:** sidebar y Home por **última modificación** (no depende de historial); fijar playlists fuera de v1.

### Q11 · ¿La nota «Drag to reprioritise» y la tarjeta de estado se ven en M9? — **BLOQUEANTE (navegación/UI)**
- **Por qué importa.** La nota promete arrastrar para priorizar descargas (M14/M15); en M9 no hay lote. Regla del plan §8: controles de una feature futura, visibles deshabilitados o fuera, sin simular. El «arrastrar» del editor (orden de la playlist) y el del lote (prioridad de descarga) son cosas distintas que el prototipo junta.
- **Spotify.** No aplica (descargas al servidor no existen en Spotify).
- **Opciones.** (a) Ocultar la nota hasta M14; la tarjeta de estado sí se ve (es lectura). (b) Mostrar ambas ya. (c) Ocultar ambas.
- **Recomendación: (a).** Y anotar para M14 la pregunta de fondo: ¿reordenar la playlist **es** reprioritizar su lote (D-82 §8 dice que el orden visible define el orden inicial del lote)?

### Q12 · ¿Portada en mosaico en M9? — no bloqueante (alcance)
- **Por qué importa.** D-41/ADR-0007 piden mosaico generado y cacheado; no existe generador. Precedentes: D-98/D-143 sacaron carátulas de milestones sin bloquearlos.
- **Opciones.** (a) M9 con degradado + iniciales (como hoy) y mosaico en un milestone de artwork. (b) Mosaico dentro de M9.
- **Recomendación: (a)**, como desviación anotada.

### Q13 · ¿Los cambios de una playlist llegan a otro dispositivo al momento? — **BLOQUEANTE (comportamiento, alcance técnico)**
- **Por qué importa.** ADR-0009 prevé `library.changed` por SSE y ADR-0011 `revision`/`If-Match`; nada existe aún. Si el móvil y el escritorio editan la misma playlist, sin `revision` el último en escribir pisa al otro.
- **Spotify (a investigar).** Sincroniza casi al instante entre dispositivos.
- **Opciones.** (a) M9: recargar al abrir la pantalla (precedente de M8) + `revision` con `409` en escrituras que compiten; SSE en su milestone. (b) SSE en M9. (c) Sin `revision`, último gana.
- **Recomendación: (a).** (b) trae una infraestructura transversal (ADR-0009) dentro de un milestone de producto; (c) contradice ADR-0011 L63.

---

## 6. Preguntas técnicas abiertas

- **T1. Esquema.** `playlist (id, user_id, name, description, created_at, updated_at, revision, …origen de importación nullable para M20)` y `playlist_item (playlist_id, [id], track_id, position, added_at)`. La clave depende de Q1. FK `track_id → track` con qué `ON DELETE` (¿se borran pistas del catálogo alguna vez?) y cómo se aplica el merge de ADR-0001 L284 a `playlist_item`.
- **T2. Representación del orden.** Entero denso (renumerar en cada movimiento, transacción por playlist) vs huecos/fraccional. Coste de mover 1 en 500. Tamaño máximo de playlist (ADR-0005/D-82 §10 prohíben límites artificiales de **lote**, no de playlist; Spotify: a investigar).
- **T3. Registro y borrado.** `playlist` (y `playlist_item` si lleva `user_id`, o declarado por cadena de propiedad) en `user_scoped_tables.py`; `TRUNCATE` de `tests/integration/test_owner_bootstrap.py` (`.claude/rules/server.md`); borrado de usuario (D-24, `identity/user_deletion.py`, que hoy no menciona playlists); purgas de ADR-0003 frontera 13.
- **T4. Contexto `playlist` en `listen`** (si Q9 = sí): nueva columna `context_playlist_id` FK `ON DELETE SET NULL`; ampliar la **tupla literal** `_LISTEN_CONTEXT_KINDS` y `ck_listen_context_kind`/`ck_listen_context_coherence` en una migración nueva (AT-11 compara con `ListenContextKind`); `parse_context`, `_resolved_context` (comprobar además que la playlist es **del mismo usuario**: un id de playlist ajena no debe aceptarse ni revelar existencia), `history_store._context_id`; cliente `PlaybackContextKind`/`RecentContextKind`; `GET /me/recently-played` con `kind: playlist`.
- **T5. Composición de filas.** `GET /me/playlists/{id}` con filas de `track_row.py` (estado proyectado por usuario, D-83) y `track_list {kind: playlist, revision}`; `add_to_playlist` entra en `SERVED_ACTIONS`. Coste en playlists largas (ADR-0003 L193: read model, no duplicar estado). Paginación por cursor (ADR-0011 §3) vs devolver la playlist entera.
- **T6. `Idempotency-Key`** para crear playlist (ADR-0011 L105) no existe: ¿se construye en M9 (tabla `(user_id, endpoint, key)` con TTL 24 h) o se acepta un `POST` no idempotente con anotación?
- **T7. `revision`/`ETag`/`If-Match`** (ADR-0011 L63): primera implementación; qué escrituras lo exigen (reordenar, quitar, renombrar) y qué hace el cliente con un `409` (recargar y reintentar / avisar).
- **T8. Endpoint de resumen de biblioteca** (`m8-library.md` L100-105): nace en M9 con `playlists_count`; forma y si incluye ya los contadores de M10 en 0.
- **T9. Cliente: retirar el atrezo.** `playlist_screen.dart` y `playlist_editor_screen.dart` leen del **catálogo simulado** (`catalogControllerProvider`) y de `mock_catalog`; deben leer filas del servidor. Quitar `customArtworkId` (D-10). Ids generados en cliente → ids del servidor. El editor mezcla guardado diferido y en vivo (Q6). `addToPlaylist` en filas externas (Q2): el cliente debería obedecer `available_actions[]` del servidor en vez de calcularlo (`track_list.dart` L407).
- **T10. «New playlist» desde la hoja** (Q7): llevar el `trackId` a la ruta de creación (`/playlist/new?add=<id>`) o crear y añadir en un solo `POST`.
- **T11. Privacidad frente a admin y auditoría:** ningún `/admin/*` lista playlists ni su contenido (D-46); la auditoría no registra nombres de playlist (ADR-0006 L403 prohíbe guardar `UserPrivateState` en ella).
- **T12. Mosaico** (si Q12 = b): generador, caché `/data/media/generated/mosaic/` (ADR-0004 L175), invalidación al cambiar las 4 primeras portadas, evento `playlist.artwork_changed` sin SSE.
