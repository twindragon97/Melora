# Carátulas: ADR-0007 frente al código de hoy (análisis de huecos, 2026-10-25)

**Para qué sirve:** que la especificación del milestone de carátulas se pueda escribir sin volver a
leer el código. Todo lo de aquí está medido sobre `main` en `7be557c`, salvo lo marcado como
*propuesta* o *por verificar*. No toca código.

Fuentes de decisión: ADR-0007 (septiembre), ADR-0006 §9, ADR-0011 §7/§7.1, ADR-0009 (catálogo de
eventos), `docs/specifications/m19-realtime.md`, **D-245**, **D-246** y
`docs/discovery/artwork-loading-proposal.md`.

---

## 1. Dónde tiene que aparecer una carátula

### 1.1 Servidor: lo que hoy emite `"artwork": None`

| Payload | Fichero:línea | Qué es |
|---|---|---|
| `track` compartido (ADR-0011 §8) | `interfaces/http/track_row.py:537` (`track_object_body`) | Lo usan catálogo, búsqueda local, biblioteca, playlists e historial: **un solo sitio** para toda fila de TrackList del catálogo |
| `track.album` | `interfaces/http/track_row.py:504` (`_album_object`) | Álbum embebido en la pista |
| Fila de TrackList del catálogo | vía `local_track_row` (`routes/search.py:149`), usada en `catalog_rows.py:85`, `routes/library.py:181`, `routes/playlists.py:349`, `routes/history.py:167`, `routes/search.py:209` | Hereda de `track_object_body` |
| Resumen de artista del catálogo | `routes/catalog.py:185` (`artist_summary_body`) | Lista de artistas, «escuchado recientemente» (`recently_played.py:85`) |
| Resumen de álbum del catálogo | `routes/catalog.py:199` (`album_summary_body`) | Lista de álbumes, «escuchado recientemente» (`recently_played.py:73`) |
| Detalle de álbum del catálogo | `routes/catalog.py:388` (`_album_detail_body`) | Cabecera de la página de álbum |
| Búsqueda: artista local | `routes/search.py:129` | |
| Búsqueda: álbum local | `routes/search.py:141` | |
| Biblioteca: álbum guardado | `routes/library.py:242` (`saved_albums_body`) | |
| Biblioteca: artista seguido | `routes/library.py:264` (`followed_artists_body`) | |
| Resumen de playlist | `routes/playlists.py:286` (`playlist_summary_body`) | Será **mosaico** (ADR-0007 §6) |

### 1.2 Servidor: payloads que **no tienen** el campo y lo necesitan

| Payload | Fichero:línea | Nota |
|---|---|---|
| Búsqueda externa: pistas, artistas, álbumes | `routes/search.py:226-250` (`_external_bodies`) | Ni `artwork` ni `thumbnail` |
| Página externa de álbum: cabecera | `routes/external_pages.py:620-625` | |
| Página externa de álbum: filas | `routes/external_pages.py:152-167` (`_external_track_body`) | **Nunca lleva la clave `track`** (discriminador del cliente, ver §3.7) |
| Página externa de artista: cabecera, álbumes, singles, relacionados | `routes/external_pages.py:679-688`, `_external_album_body` `:170-176` | |
| Biblioteca externa: artistas seguidos / álbumes guardados | `routes/external_library.py:108-109`, `:132-134` | Sólo `browse_id`, `name`/`title`, `artist_name` |
| Fila de descargas: `display_snapshot.thumbnail` | `routes/downloads.py:202-211` (interna), `routes/bulk_downloads.py:159-167` (externa) | Existe la clave `thumbnail`, siempre `None`. Se persiste en `bulk_download_item.display_snapshot` (jsonb, `0032`) y viaja tal cual en `downloads.snapshot/changed` (m19 §2) |

**Reproductor / «sonando ahora» / cola:** no hay payload propio. Pintan la carátula del `Track` que
ya tiene el cliente. El trabajo es sólo de cliente (§1.3).

### 1.3 Cliente: widgets que dibujan portadas

Todos pasan por **`ArtworkImage`** (`lib/ui/artwork_image.dart:28`), que hoy pinta degradado, brillo
e iniciales y nunca una imagen. Es el único sitio que hay que cambiar para el dibujo. El modelo
`Artwork` (`lib/domain/artwork.dart:6`) es de la fase de maqueta: tiene `sourceUrl`, `localReference`
y `hash`, sin `state`, `blurhash` ni `url` firmada. Hay que rehacerlo.

Lugares que lo usan, con su tamaño lógico. Es el inventario de D-78:

| Contexto | Fichero:línea | Lado (px lógicos) |
|---|---|---|
| Fila de pista (móvil) | `ui/track_row.dart:165` | 48 |
| Fila de tabla (escritorio) | `ui/track_table_row.dart:199` | 40 / 42 |
| Filas de búsqueda de entidad | `ui/search_entity_rows.dart:140` | variable |
| Tarjeta de álbum / artista | `ui/album_card.dart:78`, `ui/artist_card.dart:43` | `side` (de la rejilla) |
| Tarjeta de playlist | `ui/playlist_card.dart:130` | 48 |
| Acceso rápido | `ui/quick_shortcut_card.dart:41` | altura del acceso |
| Inicio móvil | `features/home/home_screen.dart:409-428` | 132 |
| Inicio escritorio | `features/home/desktop_home_screen.dart:275/294/663` | 48 / ancho de celda |
| Baldosas de escritorio | `features/common/desktop_tiles.dart:39/93` | 108 / ancho de celda |
| Cabecera de detalle (móvil) | `features/detail/detail_scaffold.dart:330` | 128 |
| Cabecera de detalle (escritorio) | `features/detail/detail_desktop.dart:188` | 196 |
| Secciones de artista | `features/detail/artist_sections.dart:84`, `features/search/external_artist_on_server_section.dart:145` | 126 |
| Fila en detalle | `features/detail/detail_scaffold.dart:1536` | 44 |
| Biblioteca escritorio | `features/library/desktop_library_screen.dart:312/348/366` | variable |
| Biblioteca móvil | `features/library/library_hub_screen.dart:393` | ancho de celda |
| **Reproductor grande (móvil)** | `features/player/player_screen.dart:176` | `size` (casi el ancho de pantalla) |
| **Panel «sonando» (escritorio)** | `features/shell/desktop_now_playing_panel.dart:61` | ancho del panel |
| Miniplayer móvil | `features/shell/mobile_shell.dart:320` | 42 |
| Barra de reproducción (escritorio) | `features/shell/desktop_playback_bar.dart:76` | 52 |
| Cola | `features/player/queue_screen.dart:499`, `features/shell/desktop_queue_panel.dart:79/281` | — / 42 / 36 |
| Barra lateral | `features/shell/desktop_sidebar.dart:272` | 30 |
| Descargas | `features/downloads/downloads_screen.dart:298`, `desktop_downloads_screen.dart:371` | 48 / 42 |
| Elegir versión | `features/downloads/needs_pick_screen.dart:232/467` | 44 |
| Importar de Spotify, Last.fm | `features/spotify_import/spotify_import_screen.dart:277`, `features/lastfm/lastfm_screen.dart:250` | 72 / — |

Conclusión para D-78: hay tres familias. Miniatura de fila (30–52), tarjeta y cabecera (108–196) y
reproductor o panel (ancho de pantalla). Con densidad ×3 en móvil, el derivado mayor ronda
1000–1200 px físicos en el reproductor. La cifra exacta sale de medir en la especificación.

Parsers del cliente que hoy leen `artwork` **como cadena**:
`data/api/catalog_responses.dart:130/243/348/713` (`_optionalString`, `:824`),
`data/api/library_saves_repository.dart:144/452` (`_optionalString`, `:776`) y
`data/api/downloads_responses.dart:409` (`thumbnail`). Los tres son tolerantes: si llega un objeto,
dan `null` sin romper. Así que el cambio de forma **no rompe el cliente instalado**, pero hay que
reescribir todos estos parsers.

---

## 2. De dónde salen hoy las URLs de imagen

**Respuesta: el proveedor sí las da, y el traductor del adaptador las pierde. Ningún objeto del
dominio tiene dónde guardarlas.**

- Los tipos del dominio en `providers/catalog.py` **no tienen ningún campo de imagen**:
  `CandidateTrack` (:85-112), `AlbumRef` (:116-135), `ExternalArtistRef` (:139-148), `AlbumDetail`
  (:152-162), `ArtistPage` (:166-183, dice «sin artwork (Q8)») y `SongDetails` (:187-205). El
  docstring del módulo (`:13`) ya anticipa «sólo referencias (URL y dimensiones), nunca bytes».
- Dónde se pierden, en `providers/youtube_music.py`. Ninguno lee `thumbnails`:
  - `_track_from_row` :682-708. Pistas de búsqueda, de álbum, *top tracks* y la lista de audio del álbum.
  - `_genre_track_from_row` :767-792. Pistas de género.
  - `_album_ref_from_row` :872-894. El comentario de :883 confirma que la fila **trae** `thumbnails`.
  - `_external_artist_from_row` :897-910 y `_related_artist_from_row` :863-869.
  - `get_album` :406-413. `raw["thumbnails"]` del álbum no se lee.
  - `get_artist` :516-533. `raw["thumbnails"]` del artista no se lee.
  - `get_song_details` :339-347. `videoDetails.thumbnail.thumbnails` no se lee. Es la única fuente
    para una pista dada de alta desde la búsqueda, que no tiene `album_track` (`track_row.py:499`).
- **Los elementos externos no guardan nada.** `ExternalSearchService`
  (`interfaces/http/external_search.py:170`) no tiene caché: cada página vuelve a llamar al
  proveedor. Las tablas privadas de externos (`0029_external_library.py:57-59`:
  `followed_external_artist`, `saved_external_album`) guardan sólo nombre o título. Y
  `bulk_download_item.display_snapshot` guarda `thumbnail: null`.
- **Catálogo:** `artist`, `album` y `track` (`0006_catalog.py:143-229`) no tienen `artwork_id` ni URL
  de origen. La materialización (M11) tampoco las copia, porque el dominio no las trae.

**Consecuencia:** la primera pieza del servidor es llevar `thumbnails` hasta el dominio, como
referencia normalizada `{url, width, height}`. Hay que hacerlo en los siete traductores, porque es
el insumo de la miniatura (D-245) y del paso «se conoce la URL» de la propuesta §1. No tiene
dependencias.

---

## 3. ADR-0007 frente al código y a D-245/D-246

### 3.1 Secciones que hay que enmendar

| § | Qué dice | Qué exige ahora el código o una decisión | Enmienda propuesta |
|---|---|---|---|
| §1 modelo | `artwork` sin BlurHash. `state` sin un estado de «sólo BlurHash» | D-245: BlurHash guardado junto a la fila y nunca recalculado | «`artwork` añade `blurhash` (texto, nullable, ~20–30 caracteres) y `blurhash_computed_at`. Se rellena en el paso 1 (miniatura en memoria). Puede existir con `state = pending`». |
| §1 identidad | `content_hash` **único** y obligatorio, porque la fila nace tras descargar | La fila tiene que existir **antes** de la portada buena, para guardar el BlurHash y para que el cliente reciba un `id` | «`content_hash` es nullable mientras `state ∈ {pending, failed}` y único cuando no es nulo. La identidad previa a la descarga es `(provider, source_url_canonical)` de §1 `artwork_source`». Es lo que ya insinuaba el alias de colapso del §1; ahora se dice explícitamente. |
| §2/§3 ingesta | Una sola descarga, la del perfil de ingesta | D-245: **dos** descargas. Una miniatura (~32 px) sólo en memoria y luego la portada buena | «La ingesta tiene dos pasos. (1) Miniatura reescribiendo el sufijo: mismas defensas del §3 con un tope de tamaño de decenas de KB; se decodifica en memoria, se calcula el BlurHash y se descarta sin tocar disco. (2) Original al perfil de ingesta». |
| §7 promoción | Es persistente toda entidad del catálogo referenciada | **D-246.2**: el catálogo que nadie sigue es **temporal** | Quitar el primer bullet de la promoción. «Persistente sólo si algún usuario tiene algo suyo que la referencia (ver §3.3 de este análisis) o si es componente de un mosaico vigente. El resto es `temporary_ttl` con 7 días desde `last_accessed_at` (D-59)». |
| §8.1 limpieza | La fila temporal caducada se puede borrar «si tampoco aporta deduplicación» | **D-246.2**: la fila y el BlurHash no se borran nunca | «Al caducar se borran el original y los derivados. La fila, su `artwork_source` y su `blurhash` se conservan siempre; `state` vuelve a `pending` (o a un `evicted`, a decidir en la especificación) para que la siguiente petición vuelva a bajar sólo la portada buena». |
| §9 forma JSON | `{id, kind, inherited, state, profiles, url ?t=}` | **Choca con ADR-0011 §7:182** `{artwork_id, url ?ticket=, width, height, expires_at}`. El audio usa `?prf=&ticket=` (`media_tickets.py:78-81`) | Fijar **una** forma en la especificación y enmendar el otro ADR. Propuesta: `{"artwork_id","state","blurhash","inherited","url","expires_at"}`, con `url` = `/api/v1/media/artwork/{id}/{profile}?ticket=…` y `profiles` publicados una vez en `/api/v1/server`, no por fila. |
| §9 caché del cliente | Nada | D-245: la caché va por `(artwork_id, profile)`, nunca por URL, porque `?ticket=` rota cada 24 h | Una línea en §9: «el cliente indexa por `artwork_id`+`profile`; el ticket no forma parte de la clave». |
| §10 regla base | «Ninguna petición de catálogo o de biblioteca espera a la red del proveedor» | **D-246.1 opción c**: espera **acotada** a las miniaturas antes de contestar | Excepción explícita: «salvo la espera acotada de D-246.1 (tope corto, a fijar en la especificación; nunca más que el presupuesto de clic de ADR-0020 §6.1) para las miniaturas de las filas de la respuesta. Lo que no llegue se envía por tiempo real». El fetch-through de 3 s en `GET` de bytes se mantiene. |
| §10 cliente | Si `pending`, el cliente mantiene las iniciales | D-246.3: con BlurHash se queda el **BlurHash quieto**, no las iniciales | Las iniciales sólo cuando no hay `blurhash`. |
| §5 cadena | `Track → Album → Artist → null` | La pista dada de alta desde la búsqueda no tiene álbum (`track_row.py:499-504`) | Sin cambio de regla, pero `Track.artwork_id` es la única fuente real para esas pistas, y sale de `get_song_details` (§2). |
| §6/§6.1 mosaicos | Diseño completo | Ninguna tabla de playlist tiene `mosaic_key_current` | **Fuera de este milestone** (§6 de este análisis). La playlist sigue con `artwork: null` y las iniciales. |

### 3.2 Entidades que necesitan `artwork_id`

- **Catálogo compartido:** `artist.artwork_id`, `album.artwork_id` y `track.artwork_id`, nullable y con
  FK a `artwork`. Las tres tablas son de `0006_catalog.py`.
- **`playlist.artwork_id`** (`0024_playlist.py:41`): reservado para la portada subida, que está fuera
  de v1 por D-10. **No** se añade ahora; el mosaico usará `mosaic_key_current` cuando llegue.
- **Externos privados** (`followed_external_artist`, `saved_external_album`, de `0029`): necesitan
  `artwork_id`. Sin él, un artista externo seguido no tiene de dónde promocionar su carátula (§3.3).
- **`bulk_download_item.display_snapshot`:** guardar ahí `artwork_id`, en vez de `thumbnail`, dentro
  del jsonb existente. No hace falta columna nueva.

### 3.3 Cómo referencian la carátula los elementos externos

Los externos no tienen fila de catálogo, pero **la fila `artwork` es compartida y no depende de
ellos**. Su identidad previa a la descarga es `(provider, source_url_canonical)`. Propuesta:

1. Al traducir una respuesta del proveedor, el servidor hace *upsert* de `artwork_source`/`artwork`
   para cada URL normalizada. Es idempotente y no revela actividad, porque la fila es compartida y
   no tiene dueño.
2. El payload externo lleva el mismo objeto `artwork` que el catálogo, con su `artwork_id`.
3. Al seguir un artista externo, guardar un álbum externo o lanzar una descarga masiva externa, se
   copia el `artwork_id` en la fila privada (§3.2). Es lo que permite la promoción.
4. **Riesgo de volumen:** una búsqueda crea hasta `results_per_type × 3` filas `artwork` y, con
   D-246.2, las filas no se borran nunca. Es el coste que la propuesta §2.2 ya acepta (cientos de
   bytes por carátula vista).

### 3.4 Qué promociona a persistente, con las tablas de hoy (D-246.2)

| Relación del usuario | Tabla de hoy | Carátula que promociona |
|---|---|---|
| Like | `track_like` (`0027:41`) | la de la pista resuelta por §5 (pista → álbum → artista) |
| Álbum guardado | `saved_album` (`0027:42`) | `album.artwork_id` |
| Artista seguido | `followed_artist` (`0027:43`) | `artist.artwork_id` |
| Álbum externo guardado | `saved_external_album` (`0029`) | su `artwork_id` nuevo (§3.2) |
| Artista externo seguido | `followed_external_artist` (`0029`) | su `artwork_id` nuevo (§3.2) |
| Ítem de playlist | `playlist_item` (`0024:71`) | la de la pista resuelta por §5 |
| Historial | `listen` (`0023:68`) | la de la pista resuelta por §5 |
| Canción descargada | `track_asset` + `audio_asset` (`0006:272/300`) | la de la pista resuelta por §5 |
| Componente de mosaico | — (no existe) | aplazado con los mosaicos |

**Problema de diseño que la especificación tiene que resolver.** ADR-0007 §7 promociona «en la misma
transacción que crea la referencia», y es de un solo sentido. Eso obliga a tocar **seis caminos de
escritura** de cuatro módulos (Library, Playlists, History, Acquisition), y algunos son del worker,
que tiene permisos de base de datos limitados (`0038_*worker_grants`). Hay dos alternativas, y las
decide el arquitecto en la especificación:

- **(a) Promoción en la escritura**, como dice el ADR. Correcta al instante, pero invasiva.
- **(b) Promoción en la pasada de limpieza.** Antes de borrar el fichero de una carátula temporal
  caducada, una consulta comprueba si alguna de las tablas de arriba la referencia. Si la referencia,
  la promociona en vez de borrarla. Es una sola consulta y sólo afecta al módulo Media. **Propuesta:
  (b)**, porque D-246.2 conserva siempre la fila y el BlurHash, así que el peor caso es volver a
  bajar la portada buena. Exige enmendar la frase «en la misma transacción» de §7.

Por la invariante del §7, la promoción se queda de un solo sentido. Aunque el usuario quite el like,
la carátula no vuelve a ser temporal.

### 3.5 Reutilizar `MediaTicket` para imágenes

Lo que ya existe y sirve tal cual:
- `MediaResource.ARTWORK` y `MOSAIC` ya están en el enum (`media/ticket.py:62-64`). El formato, la
  firma HMAC, `verify_media_ticket` (:160-206) y sus motivos de rechazo valen para cualquier `res`.
- `MediaSessionLiveness` comprueba que la sesión sigue viva y no depende del recurso.

Lo que tiene forma de audio y hay que generalizar:
- `mint_audio_ticket` (`ticket.py:126-157`) fija `res=AUDIO` y un TTL de 6 h. Hace falta un
  `mint_artwork_ticket` con `res=artwork` y **24 h** (ADR-0006 §9 punto 3), o una función con
  `resource` y `ttl` como parámetros.
- `POST /api/v1/media/tickets` (`routes/media_tickets.py:57-75`) sólo acepta `kind: Literal["audio"]`
  y exige `playback.use`. Para artwork, ADR-0011 §7 dice que **la URL firmada viaja en la fila**:
  el ticket se firma al construir la respuesta, no por este POST. El POST se amplía sólo para
  **renovar** (`kind: "artwork"`). Una carátula no exige `playback.use`, sino sesión (ADR-0011 línea 173).
- `authorize_audio_request` (`interfaces/http/media_authorization.py:45-88`) lee `asset_id` de
  `path_params` y exige `playback.use` por Bearer. Hace falta un `authorize_artwork_request`, que lea
  `artwork_id` y `profile` del camino y pida sólo sesión.
- **Puertas de arquitectura:** `session_enforcement.py:120` acepta como equivalente a sesión
  **sólo** `authorize_audio_request` (identidad de función). Igual `capability.py:115-123` y
  `permission_enforcement.py:87`. La nueva guarda hay que registrarla en los tres, y en
  `tests/architecture/test_session_enforcement.py:270-288`. Si no, AT-6 falla, y falla cerrado (bien).
- **Firmar una fila no es gratis:** son unos 200 tickets HMAC en una página de 200 filas. Es barato,
  pero ADR-0011 línea 603 ya avisa de que engorda la respuesta. Sólo se firma si `state` tiene bytes
  servibles.
- **Ruta de bytes:** `GET /api/v1/media/artwork/{artwork_id}/{profile}`, como `media_audio.py`, con
  ETag `content_hash+profile` y `Cache-Control: private, max-age=86400, immutable`. Ojo: ADR-0007 §9
  dice 604800 (7 días), más que el ticket. El audio limita `max-age` a la vida del ticket
  (`media_audio.py:49-53`). Hay que hacer lo mismo y enmendar §9.

### 3.6 Otras discrepancias menores

- ADR-0011 §7:189 pone el mosaico **sin** `{profile}`; ADR-0007 §9 lo pone con él. Se resuelve
  cuando lleguen los mosaicos.
- `artwork_url_normalizer_version` e `ingest_profile_version` (§2): no existe nada que los registre.
  Columnas nuevas en `artwork_source`.

### 3.7 Compatibilidad del cliente instalado

Memoria del proyecto: «aditivo no basta si el parser discrimina». Medido:
- Las filas externas se distinguen por la **ausencia de la clave `track`**
  (`external_pages.py:155-157`). Añadir `artwork` no la toca.
- Los parsers de `artwork` y `thumbnail` son tolerantes (§1.3): un objeto da `null`.
- **Por verificar en la pieza:** que ningún parser de búsqueda externa elige tipo por la presencia
  de `artwork`.

---

## 4. Tiempo real: qué evento lleva «carátula lista / BlurHash listo»

Cómo funciona M19 hoy:
- Dos canales de `NOTIFY`: `melora_downloads`, con payload **vacío** a propósito
  (`realtime/listener.py:34,68`), y `melora_progress`.
- Un `UserHub` **por usuario** (`realtime/hub.py:1-40`) relee con un `DownloadsReader` y emite
  `downloads.snapshot`, `downloads.changed` y `download.progress` (`hub.py:70-72`).
- Regla m19 §147/§456: **`NOTIFY` no está autenticado**; sus datos nunca deciden visibilidad.
- Tope del cliente: 64 KiB para los eventos que no son `downloads.*` (m19 §267).
- ADR-0009:248 ya reserva `playlist.artwork_changed` (mosaicos, por usuario).

**Propuesta:**
1. **Evento nuevo `artwork.changed`**, del catálogo y no de descargas. Payload
   `{"items":[{"artwork_id","state","blurhash","url","expires_at"}]}`, en lotes de como mucho N.
   Va con la familia de nombres de ADR-0009. **No** se mete en `downloads.changed`: ese delta lo
   calcula el hub comparando filas de descarga, y casi ninguna carátula pertenece a una descarga.
2. **Canal `melora_artwork`** con `artwork_id` en el payload. Es seguro porque la fila es compartida
   y no tiene datos privados. Aun así, la escucha **relee** la fila y no se fía del payload, que es
   la regla m19 §147.
3. **A quién se envía.** La propuesta: a cada stream que, en los últimos minutos, haya recibido una
   respuesta con esa carátula en estado `pending`. Es un registro en memoria por stream, de vida
   corta. Enviarlo a todos funcionaría, pero filtraría qué carátulas se están cargando. Es poco,
   pero es actividad (D-47). El `url` firmado se genera **por stream**, con su usuario y su sesión,
   nunca en el `NOTIFY`.
4. La fila de descargas, cuando pase a llevar `artwork_id` dentro de `display_snapshot`, **no**
   necesita reenviarse: el cliente resuelve la carátula por `artwork_id` en su caché.
5. **Sin canal:** se mantiene el fetch-through de 3 s (ADR-0007 §10) y el sondeo de respaldo de la
   lista. El cliente no sondea imagen por imagen (propuesta §2.4).

Esto es una **ampliación de ADR-0027/ADR-0009** y necesita su enmienda, aunque no añade tecnología.

---

## 5. Dependencias nuevas, cada una con su ADR

Hoy `MeloraServer/pyproject.toml:14-32` no tiene ninguna biblioteca de imagen, y
`MeloraClient/pubspec.yaml:9-18` tampoco (ni `cached_network_image`).

| Lado | Necesidad | Candidatos (**por verificar** en el ADR: licencia, mantenimiento, ruedas para la imagen del worker) |
|---|---|---|
| Servidor | Decodificar JPEG/PNG/WebP, validar dimensiones (defensa frente a bombas de descompresión), redimensionar y codificar derivados **WebP** | **Pillow**. Hay que comprobar que la imagen de Docker trae `libwebp` y fijar `Image.MAX_IMAGE_PIXELS`. Recordatorio de memoria: la imagen no recoge commits; hay que reconstruir `api` y `worker` |
| Servidor | Codificar BlurHash | Paquete `blurhash` o `blurhash-python`, o una implementación propia de ~80 líneas (el algoritmo es público y corto). El ADR decide entre dependencia y código propio |
| Servidor | HTTP saliente con control de DNS y de redirecciones (anti-SSRF, ADR-0007 §3) | `httpx` **ya está** (`pyproject.toml:32`). Falta el transporte con resolución comprobada; no hace falta una dependencia nueva |
| Cliente | Decodificar BlurHash a imagen | Paquete `flutter_blurhash` o `blurhash_dart`, o código propio. Hay que comprobar que funciona en Windows y Android |
| Cliente | Caché de imágenes por `(artwork_id, profile)` y no por URL (D-245) | Se puede hacer sin dependencias con un `ImageProvider` propio cuya clave ignore `?ticket=`. Para la caché en disco, `cached_network_image` admite `cacheKey`. Se decide en el ADR |
| Cliente | Brillo sobre el BlurHash | **Sin dependencia** (propuesta §3.1: las bibliotecas de *shimmer* borran el BlurHash) |

---

## 6. Propuesta de troceado (una pieza por encargo)

Leyenda: **R** = `integration-researcher` o `system-architect` (Opus, sin código);
**S** = `server-engineer`; **C** = `flutter-client-engineer`; **T** = `test-verifier` (integración).
Según `agent-boundaries.md`, la prueba de integración va siempre en pieza aparte.

| # | Pieza | Quién | Depende de |
|---|---|---|---|
| A0 | Medir con portadas reales: el sufijo de 32 px funciona, la miniatura llega antes, tamaños y hosts de `lh3/yt3.googleusercontent.com`, y si comparte el freno de 429 (propuesta §2.1/§2.5) | R | — |
| A1 | Especificación del milestone, enmienda de ADR-0007 (§3.1), forma JSON única ADR-0007/0011, enmienda de ADR-0027/0009 (§4), cifras de D-78 | R | A0 |
| A2 | ADR de dependencias (Pillow, BlurHash en servidor y en cliente, caché de imágenes) | R | A0 |
| S1 | Traductores: `thumbnails` → `ImageRef{url,width,height}` en los siete tipos de `providers/catalog.py` y `youtube_music.py`, con normalizador de URL versionado y pruebas unitarias con respuestas grabadas | S | A1 |
| S2 | Migración: `artwork`, `artwork_source` y `artwork_id` en `artist`/`album`/`track`/`followed_external_artist`/`saved_external_album`, con permisos de `melora_app` y del worker. Batería **completa** y `TRUNCATE` de `test_owner_bootstrap.py` si procede (`server.md`) | S | A1 |
| S3 | Cliente HTTP anti-SSRF de imágenes (lista de hosts, DNS, redirecciones, topes) y sus pruebas unitarias | S | A2 |
| S4 | Paso 1: miniatura en memoria → BlurHash → fila (`upsert` por `source_url_canonical`) | S | S2, S3 |
| S5 | Paso 2: portada buena → original en el layout de ADR-0004 §3, deduplicación por `content_hash` y estados `failed`/`permanently_unavailable` (ADR-0007 §10) | S | S4 |
| T1 | Integración de S4+S5 contra `melora_ci` con un servidor de imágenes falso | T | S5 |
| S6 | Ticket de artwork: `mint` con `res=artwork` y 24 h, `authorize_artwork_request`, registro en AT-6, `capability` y `permission_enforcement`, y renovación en `POST /media/tickets` | S | — (en paralelo con S2..S5) |
| S7 | Ruta de bytes `GET /api/v1/media/artwork/{id}/{profile}`: derivado perezoso WebP, ETag, `max-age` igual al ticket y fetch-through de 3 s con *single-flight* | S | S5, S6 |
| T2 | Integración de S6+S7 (ticket, `401`, `304`, `404` + `Retry-After`) | T | S7 |
| S8 | Objeto `artwork` en los payloads del catálogo (`track_row.py`, `catalog.py`, `library.py`, búsqueda local) con la cadena de §5 y la URL firmada | S | S7 |
| S9 | Objeto `artwork` en los externos (búsqueda, páginas, biblioteca externa y `display_snapshot`) con *upsert* de filas al traducir | S | S1, S8 |
| S10 | Espera acotada a miniaturas antes de contestar (D-246.1) | S | S9 |
| S11 | `artwork.changed`: canal `melora_artwork`, escucha y entrega por stream a quien la tenga pendiente | S | S10 |
| T3 | Integración de S10+S11 (primera vez: dentro del tope por respuesta y fuera por evento) | T | S11 |
| S12 | Limpieza: TTL del fichero, la fila nunca se borra, promoción en la pasada (§3.4 b) y presupuesto | S | S5 |
| T4 | Integración de S12 (temporal caduca, una referenciada se promociona y no se borra) | T | S12 |
| C1 | Modelo `Artwork` nuevo y parsers de los ocho sitios de §1.3 (sólo datos, sin dibujo) | C | A1 |
| C2 | `ImageProvider`/caché por `(artwork_id, profile)` y renovación del ticket | C | C1, A2 |
| C3 | `ArtworkImage`: iniciales → BlurHash → portada con fundido de 200 ms; movimiento reducido | C | C2 |
| C4 | Brillo propio (retraso de 300 ms, tope de 5 s y un solo reloj por lista) | C | C3 |
| C5 | Consumir `artwork.changed` en el almacén de carátulas | C | C1, S11 (contrato) |
| C6 | Elegir el perfil por tamaño lógico × densidad en los sitios de §1.3 | C | C3 |
| — | **Fuera de este milestone:** mosaicos (§6/§6.1), portada de playlist, precalentamiento masivo y administración (estadísticas, forzar limpieza) | — | — |

Cliente y servidor pueden solaparse (`model-policy.md` regla 7); dos piezas del servidor, no. El
camino crítico del servidor es S2 → S4 → S5 → S7 → S8 → S9 → S10 → S11. S6 y S12 pueden encajarse
entre medias. C1–C4 sólo necesitan el contrato de A1 y pueden ir con datos simulados hasta S8.

Antes del paquete de prueba del owner: revisión y auditoría de todo el diff (`milestone-gates.md`).
La auditoría tiene superficie nueva real: SSRF, decodificación de imágenes de terceros, una ruta de
bytes nueva y una guarda nueva en AT-6.
