# M20 — Inventario de la importación de playlists de Spotify

Fecha: 2026-10-28. Autor: `product-discovery` (read-only). Alcance: qué piden los prototipos, qué existe ya en
cliente y servidor, qué está decidido y qué falta decidir. **No** propone implementación. La re-verificación del
mecanismo (embed + GraphQL) la hace otro agente; aquí se cita `docs/specifications/integrations/spotify-import.md`
tal cual (verificado el 2026-09-12).

Notación: `M:L` = `Melora UI-UX Design/Melora App.dc.html` (móvil), `D:L` = `Melora App Desktop.dc.html`.
Etiquetas de certeza: **[obs]** observado en fichero, **[inf]** inferido, **[desc]** desconocido.

---

## 1. Prototipos: qué dibujan

**[obs] Ninguno de los dos prototipos tiene UI de importación.** `grep Spotify|Import|paste` en ambos HTML: cero
coincidencias de producto (en móvil solo salen los `<dc-import name="TrackRow">`, M:L177…805, que son inclusión de
componentes). Ya estaba registrado como CAP-117 `unsupported/unknown` (`feature-matrix.md:202`, `:225`) y como
UI-Q38 "ningún prototipo tiene un punto de entrada" (`open-questions.md:1104`).

Piezas del prototipo que la importación **reutilizaría** (no son de importación, pero D-30/D-33 las implican):

| Pieza | Evidencia | Uso implícito en M20 |
|---|---|---|
| Campo de búsqueda; placeholder "Songs, artists, albums" / "Search songs, artists, albums…" | M:L224, M:L922; D:L865 | Vía 1 de D-30: pegar la URL aquí |
| "+" New playlist en el sidebar, toast "Playlist created on your server" | D:L85, D:L1155 | Candidato a punto de entrada en escritorio [inf]; D-30 no lo eligió |
| Vocabulario de estados: On your server / Downloading / Queued / Failed / Not on your server / **Needs your pick** (ES "Elige una versión") | M:L913, M:L978, M:L1121 | Estados por pista durante y tras importar |
| Selector de versiones: "We found several versions" / "Pick the one you want on your server. Melora downloads only that one." | D:L883; M:L1347 | "Needs your pick" de pistas importadas |
| Detalle de playlist con cápsulas "4 On your server · 1 Downloading · 1 Queued", meta "joel · 6 songs · 38 min" y botón "Download all" | M:L1179-1185, M:L342-349 | Cómo se vería la playlist importada mientras se llena [inf] |
| Grupos de Downloads (Downloading / Queued / Failed) | M:L1454 | Dónde se ven las descargas que lance la importación |
| Botón "Find music" y texto vacío de Downloads | M:L302, M:L926 | Sin relación directa |

**[obs] No hay en el HTML:** pantalla de pegar enlace, vista previa, barra de progreso de importación, resumen,
"no encontrada", "importación no disponible", marca de "playlist importada" ni botón "Re-sync". Todo lo que exista
de eso es diseño propio a partir de D-30/D-31/D-40, no del prototipo.

---

## 2. Decisiones previas (no se re-deciden)

| ID | Qué fija | Evidencia |
|---|---|---|
| D-01 | Downtify es referencia; no se copia código GPL | `open-questions.md:19-27` |
| D-30 | Dos entradas: pegar URL en la búsqueda global (abre el flujo **en lugar de** buscar) y botón "Importar playlist" en la sección de playlists. Vista previa (portada, nombre, autor si lo hay, nº de canciones). Flujo URL → metadatos → vista previa → confirmar → resolver contra YouTube Music → importar → descargas / Needs your pick / errores → resumen. Resumen: encontradas, descargadas, ya existentes, pendientes, Needs your pick, fallidas | `:325-330` |
| D-31 | **Copia**, no sync. Conserva el origen para un "Volver a sincronizar" **manual**; sync automática, más adelante. Casilla "Descargar las canciones que falten" **activada por defecto**. Resync detecta nuevas, eliminadas y reordenadas y muestra los cambios antes de lo destructivo | `:332-338` |
| D-32 | Spotify **solo** para importar playlists por URL; nunca buscador. `PlaylistImportProvider` → `SpotifyScraperImportProvider` | `:340-347` |
| D-33 | Matching automático con confianza alta; si no, "Needs your pick" sin bloquear el resto; Alta/Media/Baja, nunca %; ante duda, preguntar | `:349-358` |
| D-40 | Sin credenciales (embed + endpoints internos). Todo tras `PlaylistImportProvider`; nada de Spotify fuera del proveedor. Nunca fallo silencioso ni playlist incompleta presentada como buena. Texto: "La importación desde Spotify está temporalmente no disponible" | `:398-411` |
| D-53 | Importación parcial de **metadatos** permitida: owner, descripción y artwork opcionales; mínimos: id, título, tracks y su orden | `:516-521` |
| D-57 | Límite de solicitudes activas por usuario, configurable; "que un solo usuario no pueda importar miles de canciones y monopolizar la cola" | `:541-546` |
| D-34/D-35/D-56 | Cada usuario ve solo sus solicitudes; un job por pista compartido; fair scheduling | `:360-371`, `:533-539` |
| D-206 / D-212 | Spotify solo da **nombres** de artista: nunca unir artistas solo por nombre; sin canal conocido → página mínima de reserva | `:3789-3796`, `:3841-3846` |
| §tensión 3 | La casilla de D-31 es **la única vía de descarga masiva automática** en v1 | `:1017` |
| §residuo | Qué pasa al resincronizar una importada que el usuario reordenó/editó (choca con D-10) — **abierto** | `:1029` |
| DT-Q9 | Monitor periódico, import CSV, export M3U: no bloqueante, sin fase | `:1109` |
| D-280 | M20 elegido; primero inventario y re-verificación | `:4445-4450` |
| Roadmap | Gate: "repeated import does not duplicate shared canonical media incorrectly" | `docs/roadmap.md:50-54` |
| Spec | Taxonomía de errores (`URL_UNSUPPORTED`, `NOT_FOUND`, `EMBED_SHAPE_CHANGED`, `TOKEN_*`, `PERSISTED_QUERY_NOT_FOUND`, `RATE_LIMITED`, `UPSTREAM_UNAVAILABLE`, **`INCOMPLETE_RESULT`**); sin ISRC; artistas por pista solo estructurados vía GraphQL; tipos `track`/`album`/`playlist` soportados por la referencia; prefijo `intl-xx/` opcional | `spotify-import.md:24-28`, `:91-95`, `:99-119` |
| ADR-0002 | `PlaylistImportProvider` es "la frontera más dura del sistema" | `docs/decisions/0002-provider-architecture.md:46`, `:73` |
| ADR-0005 | `origin=playlist_import` es etiqueta de procedencia, **nunca rama de comportamiento** | `docs/decisions/0005-jobs-and-downloads.md:92`, `:687` |

---

## 3. Lo que ya existe

### 3.1 Cliente (`MeloraClient/lib`) — mock de M0, sin servidor

| Pieza | Evidencia | Estado |
|---|---|---|
| Regla de URL: `open.spotify.com/playlist/<id>` o `spotify:playlist:<id>` | `domain/spotify_import.dart:12-19` | [obs] **No acepta `open.spotify.com/intl-xx/playlist/…`**, que la spec manda aceptar (`spotify-import.md:27`). Defecto, no pregunta |
| Fases `idle, fetching, preview, importing, done, providerUnavailable` | `domain/spotify_import.dart:22-29` | [obs] No hay fase/estado para `NOT_FOUND`, `URL_UNSUPPORTED`, `RATE_LIMITED` ni `INCOMPLETE_RESULT` |
| Modelos `SpotifyImportPreview` (url, nombre, owner **obligatorio**, nº, artwork, pistas título+artista) y `SpotifyImportSummary` (6 cifras de D-30) | `domain/spotify_import.dart:69-84`, `:135-150` | [obs] `ownerName` no anulable choca con D-53 |
| `ImportController`: temporizadores simulados, vista previa de `mock_spotify_import`, URL de demo `PROVIDERDOWN…` para el estado caído | `state/import_controller.dart:16`, `:33-46`, `:144-258` | [obs] Andamiaje "se retira en su propio milestone" (`:39-40`). Todo ocurre **dentro de la pantalla**: no hay trabajo en segundo plano |
| `SpotifyImportScreen`: formulario, vista previa + interruptor "Download missing tracks" + Import/Cancel, progreso "resolving n/total", resumen con 6 cifras, botón Close | `features/spotify_import/spotify_import_screen.dart:80-207` | [obs] El resumen **no abre la playlist creada** ni lleva a Needs your pick; solo cierra (`:198-205`) |
| Shell | `spotify_import_screen.dart:110`, `:126`, `:141`, `:147`, `:199`; `desktop_router.dart:179-180` | [obs] Fija `MeloraShell.mobile` y se monta también en escritorio: **en desktop se ve con estilo móvil** |
| Ruta `/import/spotify` | `app/routing/routes.dart:95`; `mobile_router.dart:133`; `desktop_router.dart:179` | [obs] |
| Entrada "Import playlist" en Library → Playlists | `features/library/library_index_screens.dart:253-256`; `desktop_library_screen.dart:281-282` | [obs] Cumple la vía 2 de D-30 |
| Detección de URL en búsqueda: tarjeta "This looks like a Spotify playlist link. Import it instead?" | `search_screen.dart:82-93`, `:760-770`; `desktop_search_screen.dart:89`, `:741-757`; `app_strings.dart:374-376` | [obs] Navega a `/import/spotify` **sin pasar la URL**: el usuario tiene que pegarla otra vez. Además **pide confirmar** en vez de abrir el flujo directamente como dice D-30 |
| Textos `detailKindImportedPlaylist`, `playlistResync`, `playlistResyncDisabledHint` | `app_strings.dart:430`, `:477-478` | [obs] **Sin uso** en `features/`. La variante "Importada de Spotify" de `playlist_screen.dart:7-9` es solo comentario; el modelo de playlist del cliente no tiene origen |
| Needs your pick (M12) | `features/downloads/needs_pick_screen.dart` (rutas en `mobile_router.dart:19`, `desktop_router.dart:23`) | [inf] Reutilizable si el servidor ofrece expedientes elegibles para pistas importadas (ver 3.2) |
| Download all / lotes (M14), canal en tiempo real (M19), cápsulas de estado de playlist | — | [inf] Reutilizables tal cual para el seguimiento posterior |

### 3.2 Servidor (`MeloraServer/src`)

| Pieza | Evidencia | Lectura |
|---|---|---|
| **No hay** proveedor, ruta ni tabla de importación | lista de rutas en `interfaces/http/routes/*` (ninguna de import); `grep -i spotify src` solo da comentarios y migraciones | [obs] Todo el backend de M20 está por hacer |
| `RequestKind.IMPORT = "import"` y CHECK `request_kind ∈ (user_play, import, loved_sync, admin)` | `matching/models.py:79`; `migrations/versions/0011_matching.py:78` | [obs] Etiqueta preparada |
| `match_resolution.source_reference` texto opaco (`spotify:track:…`) | `0011_matching.py:110` | [obs] Sitio previsto para el id de Spotify |
| El resolvedor no conoce Spotify | `matching/resolver.py:3`; `matching/__init__.py:3` | [obs] Encaja con D-40 |
| `match_resolution.track_id` **nullable** para importación; "**esos van sin `track_id` y no se pueden elegir**" | `0014_resolution_track.py:20-25` | [obs] **Needs your pick (M12) no sirve hoy para pistas importadas aún no materializadas.** La elección de M12 cuelga de `/api/v1/tracks/{track_id}/resolution` y `/api/v1/resolutions/{id}/choice` (`routes/matching.py:236`, `:318`) |
| Materialización de un resultado: parte siempre de un `video_id` | `catalog/search_result_materialization.py:94`, `:191-208`, `:321-339`; tope diario (`:4`) | [obs] No hay camino para crear pista desde metadatos de Spotify sin vídeo. Si `track` puede existir sin `track_recording`: [inf] sí (tabla aparte), [desc] si está permitido por las reglas actuales |
| `playlist`: `name` 1-100, `description` ≤300, **sin columnas de origen** | `0024_playlist.py:40-64` | [obs] D-31 ("conserva su origen") no se puede guardar hoy |
| `playlist_item.track_id NOT NULL`, `ON DELETE RESTRICT` | `0024_playlist.py:79-84` | [obs] **Una pista no encontrada o pendiente de elegir no puede ser item de playlist** |
| Límites: `MAX_ITEMS_PER_PLAYLIST = 10_000`, `MAX_PLAYLISTS_PER_USER = 1_000`, configurables | `library/rules.py:16-17`; `platform/config.py:1652`; `interfaces/http/app.py:695-696` | [obs] |
| `bulk_download_request.source_kind` incluye `playlist_import`; ítems con estados `deferred/active/needs_pick/failed/fulfilled/cancelled`, motivos `quota/identity/materialization/daily_cap`, fallos `no_match/pick_dismissed/…`; unión a lote activo (D-217); `MAX_BULK_ITEMS = MAX_ITEMS_PER_PLAYLIST` | `0032_bulk_download.py:12-19`, `:49-72`; `acquisition/bulk_service.py:63-69`; `acquisition/models.py:77`, `:251` | [obs] El modelo de estados por ítem cubre casi todo el resumen de D-30. Pero cada ítem necesita `track_id` **o** `external_video_id` (`0032:16-19`): una pista de Spotify sin resolver no cabe [obs] |
| Rutas de lotes `/api/v1/me/bulk-downloads[/preview|/{id}|/{id}/cancel]` | `routes/bulk_downloads.py:266-426` | [obs] Reutilizables para la fase "descargar las que falten" |

---

## 4. Inventario de capacidades y clasificación

| # | Capacidad | Clase | Base |
|---|---|---|---|
| C1 | Pegar URL en Search → flujo de importación | clear | D-30; cliente existe con dos defectos (no pasa URL; pide confirmar) |
| C2 | Botón "Import playlist" en Library → Playlists | clear | D-30; existe |
| C3 | Aceptar URLs `intl-xx/` y `?si=` | clear | spec §1.1; defecto del regex del cliente |
| C4 | Aceptar enlaces de **álbum** o **pista** de Spotify | ambiguous | D-30/D-32 dicen "playlist"; la referencia soporta los tres (`spotify-import.md:28`) → P3 |
| C5 | Vista previa (portada, nombre, autor si hay, nº, pistas) | clear (UI) / missing backend contract | D-30, D-53; no hay endpoint |
| C6 | Interruptor "Download missing tracks", activo por defecto | clear | D-31 |
| C7 | Resolución contra YouTube Music con matching existente | missing backend contract | resolvedor listo; falta crear expedientes `import` y la materialización desde metadatos |
| C8 | Crear la playlist privada con las pistas resueltas, en orden | missing backend contract | `playlist`/`playlist_item` existen; falta origen y el sitio de las no resueltas |
| C9 | Pistas no encontradas / Needs your pick / fallidas visibles y elegibles | **ambiguous + missing backend contract** | `playlist_item` exige `track_id`; expedientes sin `track_id` no elegibles → P1 |
| C10 | Progreso y resumen (6 cifras) | ambiguous | ¿trabajo de fondo o en pantalla? → P2 |
| C11 | Proveedor caído: "temporalmente no disponible" | clear | D-40; mock existe |
| C12 | Errores específicos: no encontrada/privada, URL no soportada, límite de tasa | clear (qué) / ambiguous (textos) | spec §3; el cliente solo tiene `providerUnavailable` |
| C13 | Playlist incompleta (`INCOMPLETE_RESULT`) | ambiguous | spec §9 P2 sigue abierta → P8 |
| C14 | Marca "Importada de Spotify" + origen en la ficha | ambiguous | D-31 manda conservar origen; no dice si se muestra → P6 |
| C15 | "Volver a sincronizar" manual con diff | ambiguous / future | D-31 lo pide; residuo de `:1029` abierto; ¿entra en M20? → P5 |
| C16 | Sync automática periódica | future | D-31, DT-Q9 |
| C17 | Reimportar la misma URL | ambiguous | gate del roadmap; D-217 como precedente → P4 |
| C18 | Límites (tamaño de importación, cupo de descargas, tope diario) | ambiguous | 10 000 ítems, `MAX_BULK_ITEMS`, D-57, `daily_cap` → P7 |
| C19 | Permisos: importar sin `downloads.request` | ambiguous | D-35 → P9 |
| C20 | Artistas por nombre (D-206/D-212) | clear | decisión vigente; consecuencia: páginas de reserva |
| C21 | Portada: la de Spotify o el mosaico de M28 | ambiguous | → P10 |
| C22 | Nombre/descripción > 100/300 caracteres | ambiguous (menor) | `0024:59-63` → P11 |
| C23 | Pantalla en escritorio con estilo propio | clear (defecto) | hoy fija shell móvil |
| C24 | Proveedor oficial de Spotify como alternativa | future | D-40; spec §9 P3 |
| C25 | Import CSV / export M3U | future / unsupported | DT-Q9 |
| C26 | Privacidad: la playlist, la URL y el lote son del usuario | clear | D-24/D-34; `bulk_download_request` es privado (`0032:9-10`) |

---

## 5. Preguntas para el owner

Regla del proyecto: primero Spotify, luego otras apps. **No se ha hecho búsqueda web** (otro agente investiga); las
referencias a otras herramientas son conocimiento general y van marcadas así. Las **[BLOQUEANTE]** cambian
navegación, datos o permisos.

**P1 [BLOQUEANTE · datos] Dónde viven las pistas que no se pudieron resolver (no encontradas, Needs your pick,
fallidas).** Hoy `playlist_item` exige una pista del catálogo.
- (a) La playlist importada muestra **todas** las posiciones; las no resueltas como filas con su estado (Needs your
  pick, Not found), en su sitio y sin reproducirse.
- (b) Solo entran las resueltas; las demás viven en el resumen/historial de la importación.
- (c) Se crea una pista de catálogo "sin audio" a partir de los metadatos de Spotify.
- **Recomendación: (a).** El detalle de playlist del prototipo ya dibuja filas con estado (M:L1183) y D-33 quiere
  que la elección no bloquee el resto; además conserva el orden de origen que D-53 da por mínimo. (b) pierde el orden
  y (c) mete identidades no verificadas en la pool global, que D-33 y D-206 intentan evitar. Herramientas de
  transferencia tipo Soundiiz/TuneMyMusic enseñan las no encontradas aparte [conocimiento general, sin verificar].

**P2 [BLOQUEANTE · navegación] ¿La importación es un trabajo en segundo plano?** El mock lo resuelve en la pantalla
en segundos; lo real (matching + descargas) dura minutos.
- (a) Trabajo de fondo: la playlist aparece enseguida en Library y se va llenando; el progreso se ve en la propia
  playlist y en Downloads, y el resumen queda accesible después.
- (b) Pantalla bloqueante hasta terminar la resolución; las descargas siguen en Downloads.
- **Recomendación: (a).** Es lo que ya hacen "Download all" (M14) y el tiempo real (M19); cerrar la app no debe
  perder la importación. (b) se rompe con playlists grandes.

**P3 [BLOQUEANTE · navegación] Qué enlaces se aceptan.** (a) Solo playlist; (b) playlist + álbum; (c) playlist +
álbum + pista.
- **Recomendación: (a) en M20.** Es lo que dicen D-30/D-32; un álbum ya tiene camino propio (guardado de álbumes,
  D-207/0040). Los demás tipos, con mensaje claro de "no soportado".

**P4 [BLOQUEANTE · datos] Reimportar la misma URL.** (a) Crea otra copia; (b) avisa "ya la importaste" y ofrece
abrirla o volver a sincronizar; (c) siempre actualiza la existente.
- **Recomendación: (b).** Evita duplicados accidentales sin prohibir copias; encaja con el gate del roadmap y con
  "unirse al lote activo" de D-217.

**P5 [no bloqueante · alcance] ¿"Volver a sincronizar" entra en M20?** (a) Sí, con diff previo (D-31); (b) se
guarda el origen y el botón se deja para un milestone siguiente.
- **Recomendación: (b)**, guardando el origen desde ya. Antes hay que cerrar el residuo de `open-questions.md:1029`
  (qué pasa si el usuario reordenó o editó).

**P6 [no bloqueante] ¿Se muestra el origen?** (a) Marca "Imported from Spotify" y enlace al original en la ficha;
(b) sin marca, origen solo interno.
- **Recomendación: (a) discreta**, porque el usuario necesita saber por qué existe "Re-sync". [propia]

**P7 [BLOQUEANTE · comportamiento] Límites de una importación.** Hoy: 10 000 ítems por playlist, lote = mismo tope,
cupo de solicitudes activas (D-57) y tope diario de materialización.
- (a) Se importa la estructura completa (hasta 10 000) y las descargas se difieren por cupo, visibles como
  "en espera"; (b) se rechaza la importación si supera el cupo de descargas.
- **Recomendación: (a).** Es el comportamiento de `deferred` ya existente; rechazar la estructura por un cupo de
  descargas castiga lo que no consume cola.

**P8 [no bloqueante · cita `spotify-import.md:228`] Paginación incompleta.** (a) Falla entera; (b) ofrecer importar
explícitamente la parte obtenida, marcada como parcial.
- **Recomendación: (a)**, la de la spec; D-40 prohíbe la playlist incompleta presentada como buena.

**P9 [BLOQUEANTE · permisos] Usuario sin `downloads.request`.** (a) Puede importar con la casilla desactivada y
bloqueada; (b) no puede importar.
- **Recomendación: (a).** La estructura es dato privado (D-31 permite importar sin descargar); el permiso solo debe
  cortar las descargas.

**P10 [no bloqueante] Portada.** (a) La de Spotify; (b) el mosaico de M28 con lo que haya; (c) Spotify hasta que el
usuario edite. **Recomendación: (b)**, coherente con M28 y sin depender de una URL externa (SSRF, spec §7.5). [propia]

**P11 [no bloqueante] Nombre > 100 o descripción > 300 caracteres.** Recortar con aviso o subir los límites.
**Recomendación:** recortar; los límites ya coinciden con los de Spotify al editar [conocimiento general, sin
verificar].

**P12 [no bloqueante] Al terminar, qué abre el resumen.** (a) Botón "Open playlist" + acceso a Needs your pick;
(b) solo cerrar (como el mock). **Recomendación: (a).** [propia]

Ya resueltas, no repreguntar: `spotify-import.md:227` (owner/descripción opcionales → D-53).

---

## 6. Defectos del mock que no son preguntas

1. Regex sin `intl-xx/` (`domain/spotify_import.dart:15`).
2. La tarjeta de Search no pasa la URL a la pantalla (`search_screen.dart:770`, `desktop_search_screen.dart:741`).
3. Pantalla con `MeloraShell.mobile` fijo, montada en escritorio (`spotify_import_screen.dart:110…199`).
4. `ownerName` obligatorio contra D-53 (`domain/spotify_import.dart:73`).
5. Textos huérfanos `playlistResync*` y `detailKindImportedPlaylist` (`app_strings.dart:430`, `:477-478`).
6. URL de demo `PROVIDERDOWN` a retirar (`import_controller.dart:36-45`).
