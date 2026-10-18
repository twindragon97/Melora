# M7 — Búsqueda

> **Desde M10 v2 (2026-10-18), el bloque `artists` de la búsqueda, las filas `video_id` y la página externa de artista (`description`, `on_your_server`, `?language=`) están en `docs/specifications/m10-v2-as-built.md` §1-§2; donde difieran, manda ese.**

> Estado: **plan cerrado para implementación**, escrito el 2026-10-14 y puesto
> al día el mismo día con las decisiones del owner y ADR-0020. **Abre
> implementación**, con dos excepciones: las piezas de **búsquedas recientes**
> (S19, T9, C9) esperan a D-148 (§6), y los **huecos de producto** de §4.1 no se
> implementan hasta que alguien los decida.
> Decisiones que lo fijan: **D-32** (YouTube Music es la fuente de búsqueda y
> metadatos, detrás de un proveedor abstracto), **D-08** y **D-83** (la fila
> proyecta disponibilidad por usuario), **D-38** y **D-41** (metadatos y artwork
> sin audio), **D-09** (tocar una pista no disponible), **D-127** (la pantalla
> actual es atrezo), y las de M7: **D-141** a **D-154** (D-147 sustituida por
> **D-151**), al final de `docs/discovery/open-questions.md`.
> ADR: **ADR-0020** (`docs/decisions/0020-search-result-identity.md`), cerrado
> con PASS de revisión y de auditoría. Esta especificación **no lo copia**:
> remite a sus secciones y asigna cada condición a una pieza (§3.3).
> Depende de: M6 (catálogo, aprobado), M11 (proveedor de YouTube Music y
> matching, aprobado), M12 («Needs your pick», aprobado), M13 (descarga,
> aprobada).

## 1. Lo que el Discovery midió, y cambia el encargo

Hechos medidos al escribir el plan. Se conservan porque los encargos los usan;
donde había una pregunta, ahora apunta a la decisión que la cerró.

### 1.1 La pantalla ya existe; lo que no existe es su fuente

Inventario (`docs/discovery/feature-matrix.md`), usado tal cual:

| CAP | Elemento | Clasificación | Ahora |
|---|---|---|---|
| CAP-031 | Campo de búsqueda (hoy consulta fija «thunderstruck», no se escribe) | `missing backend contract` | al teclear, D-146 |
| CAP-032 | Chips All/Songs/Artists/Albums. **No hay diseño de resultados de artistas ni de álbumes**; en móvil no hacen nada | `ambiguous` | como Spotify, D-145 |
| CAP-033 | Recent searches | `missing backend contract` | entran, D-148; **qué guardan, abierto** (§6) |
| CAP-034 | Browse: Rock, Metal, Classics, Live, Acoustic, Your mix (abren `playlist`) | `ambiguous` | Rock, Metal, Classics abren su página de género, D-151 |
| CAP-035 | Sección «On your server» (tocar fila reproduce) | `missing backend contract` | D-149, D-150 |
| CAP-036 | Sección «Not on your server yet» + Download | `missing backend contract` | D-142, ADR-0020 |
| CAP-037 | ✕ limpiar, vuelve a reposo | `clear` | — |
| CAP-014 | Escritorio: búsqueda global en la barra de título, ⌘K da foco | `clear` | — |
| CAP-047 | Descargas vacía → «Find music» abre `search` | `clear` | — |

**D-127**: las filas de búsqueda salen hoy de `buildTrackListItems` sobre el
catálogo simulado de M0 (`MeloraClient/lib/state/catalog_controller.dart:344`).
Ningún número que enseña es contrato. Medido en
`MeloraClient/lib/features/search/search_screen.dart`: el reposo pinta
`mock_catalog.recentSearchQueries` y `mock_catalog.browseTiles`, y los
resultados ya vienen separados en `onYourServer` / `notOnYourServerYet`.
**Consecuencia:** la pantalla (móvil y `desktop_search_screen.dart`) se queda;
cambia la fuente de datos. La partición en dos secciones ya tiene forma en el
cliente.

### 1.2 La mitad externa ya habla con YouTube Music, pero no busca lo que la pantalla pide

D-32 fija que la búsqueda va por un proveedor abstracto. **Ya existe**, con otro
nombre: `MusicCatalogProvider` (`MeloraServer/src/melora/providers/catalog.py`,
un `Protocol`) implementado por `YouTubeMusicCatalogProvider`
(`providers/youtube_music.py`), y `ytmusicapi` sólo se importa en
`providers/factory.py` (vigilado por AT-10). Lo que expone hoy:

| método | estante de `ytmusicapi` | devuelve |
|---|---|---|
| `search_tracks(query, limit, kind)` | `kind` = `TOP` (sin filtro, incluye *Top result*), `SONGS`, `VIDEOS` | `CandidateTrack` (video_id, título, artistas, álbum, duración, explicit, available, video_type) |
| `search_albums(query, limit)` | `albums` | `AlbumRef` (browse_id, título, artistas, año) |
| `get_album(browse_id)` | — | `AlbumDetail` con pistas |
| `duration_of(video_id)` | — | duración (`get_song`, `videoDetails.lengthSeconds`) |

**No hay `search_artists`** (lo exige D-145: pieza S8), **ni consulta por
`video_id`** salvo `duration_of` (la exige ADR-0020 §1.1: pieza S6), **ni lector
de géneros** (D-151: pieza S9). Ningún tipo lleva artwork, y M7 no lo necesita
(D-143).

`CandidateTrack` es un **candidato, no una identidad** (D-84, docstring del
tipo).

### 1.3 Download no puede reutilizar M13 tal como está para un resultado externo

`POST /api/v1/me/downloads` (`interfaces/http/routes/downloads.py:284`) recibe
un **`track_id` de Melora** y `AcquisitionService.ensure_playable` rechaza con
`TrackIdentityNotConfirmedError` (`acquisition/service.py:90`) toda pista sin
mapeo confirmado en `track_recording`. Un resultado de «Not on your server yet»
es un `video_id` que no existe en el catálogo.

**Cerrado por D-142 y ADR-0020:** el clic confirma ese `video_id` (peldaño RS),
en un paso previo idempotente `materializeSearchResult` que devuelve un
`track_id`, y luego el `ensurePlayable` de siempre, por un endpoint nuevo
`POST /api/v1/me/downloads/search-result` (ADR-0020 §1, §4.2, §6).

### 1.4 La mitad local no tiene búsqueda de texto, pero sí las extensiones

M6 dejó lectura pura (`/api/v1/artists`, `/artists/{id}`, `/albums/{id}`;
`implementation-plan.md` §8 punto 2: «sin ranking ni consulta de texto»). Hay
columnas normalizadas (`name_normalized`, índice `ix_artist_name_normalized_id`
de la migración `0006`) y la normalización vive en Python
(`catalog/normalization.py`: `normalize_title`, `normalize_name`).

**`pg_trgm` y `unaccent` ya están instaladas** (migración `0001`) y decididas en
ADR-0004. **Decidido (D-144, decisión técnica del orquestador):** la búsqueda
local usa **`pg_trgm` con índice GIN** sobre las columnas normalizadas, sin ADR
nuevo. `tsvector` descartado. Ningún código las usa todavía; no hay índice GIN.

La proyección por usuario de la fila ya existe: `derive_row_availability` en
`routes/catalog.py`.

### 1.5 El artwork es `null` en todo el contrato

`routes/catalog.py` devuelve `"artwork": None` en todas las respuestas.
**Decidido (D-143):** M7 va sin carátula; el placeholder (degradado e
iniciales) es lo que dibuja el prototipo (CAP-123). El sistema de D-41 va en su
propio milestone.

## 2. Qué entra y qué no

**Entra:**

- **Consulta de texto real al teclear** (CAP-031, D-146), en móvil y
  escritorio, con ✕ (CAP-037), ⌘K (CAP-014) y «Find music» (CAP-047), que ya
  navegan. Resultados con cada pulsación, con una **espera breve invisible y
  configurable** en el cliente por debajo, y límite de ritmo por usuario en el
  servidor.
- **Chips como Spotify** (D-145): **«All»** con secciones por tipo, **sin
  resultado destacado** (D-159, fiel al prototipo); **Songs**, **Artists** y **Albums** acotan a un tipo. Los
  tres tipos en M7, lo que exige `search_artists` en el proveedor y **dos filas
  nuevas** (artista y álbum) dibujadas con los estilos que ya existen en la app,
  porque el HTML no las diseña.
- **Sin resultado destacado en M7** (D-159): el prototipo no lo tiene y el
  owner prefiere la fidelidad. La regla de D-156 queda escrita en §3.1 para
  cuando se diseñe; **no se implementa**.
- **«On your server»** (CAP-035): lo del catálogo compartido que coincide,
  buscado con `pg_trgm` (D-144), con la disponibilidad **proyectada por
  usuario** (D-08, D-83). Una pista sale aquí **solo si** es `AVAILABLE` o
  tiene relación propia viva del usuario (ADR-0020 §3.2). Orden **solo por
  relevancia** (ADR-0020 §3.4). Tocar reproduce o sigue D-09.
- **«Not on your server yet»** (CAP-036): resultados de YouTube Music vía
  `MusicCatalogProvider`. Se deduplica **por identidad confirmada** (D-149); lo
  que otro usuario dio de alta y aún no tiene audio sale **aquí**, sin
  `track_id` y con los metadatos del proveedor (D-150, ADR-0020 §3.3).
  **Artistas y álbumes no se deduplican** entre las dos secciones (D-157): no
  hay identidad del proveedor guardada con la que compararlos, y un mismo
  artista puede salir en las dos.
- **Páginas externas de artista y de álbum** (D-155): tocar un artista o un
  álbum de «Not on your server yet» abre **las pantallas de atrezo que ya
  existen** (`features/detail/artist_screen.dart`, `album_screen.dart`, con las
  secciones de `artist_sections.dart`), rellenas desde YouTube Music por los
  dos endpoints de lectura de §3.1.1. Sus canciones salen **una vez**: como
  propias y reproducibles si ya están en el servidor con identidad confirmada,
  como externas con Download si no (el filtro de S13). Oyentes mensuales cuando
  el proveedor los da (D-52). Sin artwork, sin seguir y sin reproducir todo.
  Abrirlas no escribe nada.
- **Download sobre un resultado externo** (D-142, D-144: en la misma entrega):
  el clic confirma la identidad y acaba en M13 por
  `POST /api/v1/me/downloads/search-result` (ADR-0020 entero). **Solo vídeos
  oficiales** (D-153), **tope de 100 al día por usuario**, ajustable, contando
  R0 y RS (D-154). Es el mismo clic desde la búsqueda, desde la página de
  género y desde las páginas externas.
- **Lo que ADR-0020 exige fuera de la búsqueda:**
  - los escritores de `track_recording` de M11 y M12 ante un `video_id` ya
    ocupado (D-152, ADR-0020 §4.1), con su migración (motivo de descarte nuevo
    e índice único, §4.1.2, §4.2) y el privilegio `INSERT` mínimo (§1.2);
  - la **ocultación de artistas** sin audio ni álbum en Catalogue y en la
    búsqueda, y el filtro de los listados de pistas por artista (§3.1.2,
    §3.1.3);
  - la **pieza de cliente de «Needs your pick»** (§4.1.6), que **bloquea la
    entrega de Download al owner**.
- **Browse por géneros** (CAP-034, D-151): solo las casillas **Rock, Metal y
  Clásica** («Classics»). Al tocarlas se abre la página del género de YouTube
  Music con **sus canciones**, leídas con un **lector propio** porque el de
  `ytmusicapi` está roto. Una canción que ya está en el servidor sale **una
  vez, como propia y reproducible**; el resto, como resultado externo con
  Download (§4.1, ajuste de D-151). «Live» y «Acoustic» desaparecen (no existen
  en YouTube Music); «Your mix», fuera.
- **Búsquedas recientes** (CAP-033, D-148): dentro, **guardadas en el
  servidor**, privadas por usuario y sincronizadas entre dispositivos. **Qué se
  guarda, cuántas y cómo se borran está abierto** (§6): sus piezas no empiezan.
- **Catalogue se mantiene** junto a la búsqueda (D-141) y se retira en M8. No
  es una pieza: no hay trabajo de cliente, solo no quitarla.
- La fila de resultado local con la **forma** que admite like sin audio (D-38):
  una pista del catálogo es una entidad canónica con `track_id`, aunque no
  tenga audio.

**Fuera, y por qué:**

- **Likes** (M10). «Admitir like sin audio» es la forma de la entidad, no la
  función: el corazón de la fila no hace nada nuevo en M7.
- **Descarga en lote** (M14), y cola y progreso de descargas (M15, M16): M7
  pide **una** pista por clic.
- **Biblioteca privada** (M8) y **playlists** (M9).
- **Mixes** (D-13): la casilla «Your mix».
- **Artwork** (D-143), también en las páginas externas aunque el proveedor dé
  miniaturas (D-155 punto 4).
- **Seguir, reproducir todo y aleatorio en las páginas externas** (D-155 punto
  3): seguir necesita una identidad del proveedor que el esquema no guarda
  (D-157), y añadirla es un ADR, no una pieza de M7.
- **Deduplicar artistas y álbumes** entre las dos secciones (D-157), por el
  mismo motivo.
- **Las listas de la página de género** (D-151): Melora no importa playlists
  de YouTube Music en M7. Solo sus canciones sueltas.
- **Álbumes desde RS**: una pista dada de alta por un clic queda sin álbum
  (ADR-0020 §1.1), también si el clic sale de una página externa de álbum
  (D-155 punto 6).
- **Corrección de identidades** (rebind, merge, split) y detección de
  duplicados: M24 (ADR-0020 §5.3).
- **El defecto del semáforo general del proveedor** en búsqueda y matching
  (ADR-0020 «Qué queda abierto» 8): deuda anotada; M7 solo lo arregla en el
  camino del clic (S7).
- **Reabrir D-32**: Spotify no busca; sólo importa por URL.
- Lo que YouTube Music no dé de forma fiable **no se inventa** (D-32).

## 3. Piezas, una por encargo

**Lado:** **S** = servidor (`server-engineer`), **C** = cliente
(`flutter-client-engineer`), **T** = integración (`test-verifier`). Cada pieza S
y C lleva **sus pruebas unitarias**; las de integración contra `melora_ci` son
**pieza aparte** T (`.claude/rules/agent-boundaries.md`). Una pieza = un
encargo.

**Paralelismo** (`.claude/rules/model-policy.md`, regla 7): hay **dos carriles**,
servidor y cliente, que **sí pueden ir a la vez**. Dentro de cada carril, **en
secuencia**. Las piezas **T no se solapan con ningún agente de código** (la
excepción cliente ∥ servidor no se extiende a `test-verifier`): son pausas en los
dos carriles.

### 3.0 Correspondencia con los nombres que usa ADR-0020

ADR-0020 se escribió contra la numeración antigua. Para que siga resolviendo:

| ADR-0020 dice | Aquí es |
|---|---|
| «P6» (materialización, endpoint, migración, escritores de M11/M12, ocultación de artistas) | **S1–S7, S10, S16–S18** y sus integraciones **T3–T7** |
| «P3» en §3.2 (filtro de «Not on your server yet») | **S13** (búsqueda externa), integración **T2** |
| «P3» en §3.4 y en «Validation» (orden de la búsqueda local, filtro D-150 en local) | **S11** y **S12** (búsqueda local), integración **T1** |
| «la pieza de cliente de M7» (§4.1.6) | **C8** |
| antiguo P7 de esta especificación (materializar → descargar) | **T7** |

Donde ADR-0020 dice «los nombres los fija P6», los fija **la pieza S que
implementa ese elemento** (columna «Fija nombres» de §3.3).

### 3.1 Contrato de `GET /api/v1/search` (para que el cliente no espere al servidor)

Forma mínima que S14 implementa y C3 consume. S14 puede **añadir** campos, no
cambiar los de aquí sin avisar al carril de cliente.

```
GET /api/v1/search?q=<texto>&type=all|songs|artists|albums
```

- `q`: obligatorio, recortado, **1 a 200 caracteres** tras recortar (tope
  propio, ajustable por S14; la frontera HTTP acota la consulta, §4.3). Fuera de
  rango: 422.
- `type`: por defecto `all`. Con un chip, solo vuelve el tipo pedido; los
  demás bloques vienen vacíos.

```json
{
  "query": "thunderstruck",
  "type": "all",
  "top_result": null,
  "tracks":  { "on_your_server": [ /* fila de pista del catálogo */ ],
               "not_on_your_server_yet": [ /* fila externa de pista */ ] },
  "artists": { "on_your_server": [ /* artista del catálogo */ ],
               "not_on_your_server_yet": [ /* artista externo */ ] },
  "albums":  { "on_your_server": [ /* álbum del catálogo */ ],
               "not_on_your_server_yet": [ /* álbum externo */ ] },
  "external": { "status": "ok" }
}
```

- **Fila de pista del catálogo:** la misma que ya devuelve el catálogo de M6
  (`interfaces/http/track_row.py`, con `derive_row_availability`), con
  `track_id`.
- **Artista y álbum del catálogo:** la forma que ya usan `/api/v1/artists` y
  `/api/v1/albums/{id}` en su versión de lista; tocarlos abre las páginas de M6
  que ya existen.
- **Fila externa de pista:** `video_id`, `title`, `artists` (lista de nombres),
  `album_title` (puede ser `null`), `duration_ms` (puede ser `null`: D-112),
  `explicit`. **Sin `track_id`**, también cuando la pista ya existe sin audio
  (ADR-0020 §3.3). Su acción es Download (C6).
- **Artista externo:** `browse_id`, `name`. **Álbum externo:** `browse_id`,
  `title`, `artists` (lista de nombres), `year` (**entero** o `null`, la misma forma que en §3.1.1). Tocarlos
  abre su página externa (D-155), con los contratos de §3.1.1.
- `top_result`: **siempre `null` en M7** (D-159: el prototipo no tiene
  destacado). Se conserva en el contrato, que C3 ya parsea, para no cambiarlo
  cuando se diseñe. La regla que se aplicará entonces, sin implementar ahora:
  `{ "kind": "track"|"artist"|"album", "item": <una de las
  filas> }` o `null` si no hay ningún resultado (D-156). **Regla:**
  `similarity()` de trigramas entre el texto escrito y el nombre del candidato
  (título de pista, nombre de artista, título de álbum), con **la misma
  normalización única** de S11 (§4.3 punto 7), calculada igual para candidatos
  **locales y externos** —el orden del proveedor y la similitud de Postgres no
  están en la misma escala; esto sí—. Desempate: local antes que externo;
  luego artista, álbum, pista; luego el orden dentro de su bloque. Con `type`
  distinto de `all`, `top_result` es `null`.
- `external.status`: `ok`, `unavailable` (proveedor caído o con forma rota) o
  `rate_limited` (límite del proveedor o del usuario). Con algo distinto de
  `ok`, los bloques `not_on_your_server_yet` vienen vacíos y la respuesta sigue
  siendo **200** con lo local (§4.4).
- **Todo texto del proveedor es texto plano** para el cliente, nunca HTML ni
  Markdown (ADR-0020 §1.1).

#### 3.1.1 Páginas externas de artista y álbum (D-155)

```
GET /api/v1/external/artists/{browse_id}
GET /api/v1/external/albums/{browse_id}
```

- **`browse_id` es una entrada no confiable** que el servidor pasa al
  proveedor: frontera nueva. Se valida **en la ruta y en el método del
  proveedor** (como `video_id` en ADR-0020): solo `[A-Za-z0-9_-]`, longitud
  acotada (S-pieza fija el tope con el formato medido: artistas `UC…`,
  álbumes `MPREb_…`), y el prefijo esperado para cada ruta. Fuera de formato:
  422 **sin llamar al proveedor**.
- **Mismo limitador por usuario** que la búsqueda externa y mismo cupo del
  proveedor (ADR-0020 §6.1); con el límite lleno, `rate_limited`.
- **Solo lectura**: no escriben nada en el catálogo ni en la auditoría.
- **Todo texto del proveedor es texto plano.** Sin artwork (Q8).
- Proveedor caído, forma rota o `browse_id` inexistente: **200** con
  `external.status` = `unavailable` y el cuerpo vacío. **Sin 404**
  (medido en S20, 2026-10-14, con red real): ante un `browse_id` de formato
  válido e inexistente, ytmusicapi 1.12.3 lanza `KeyError` igual que ante
  una respuesta rota, así que «no existe» no se distingue de «se rompió».
  Decidido por el orquestador: los dos son `unavailable`. Coste pequeño:
  esos identificadores siempre salen de respuestas del propio servidor. El
  cliente sigue tratando un 404 si llegara.
- **«Cuerpo vacío»** (fijado el 2026-10-14, para que cliente y servidor
  coincidan): `external` **siempre** viene; `artist`/`album` es `null` y
  todas las listas vienen como `[]`. El límite lleno es **200** con
  `rate_limited`, **nunca 429**.

```json
{
  "artist": { "browse_id": "UC…", "name": "AC/DC",
              "monthly_listeners": "…" /* texto o null, D-52 */ },
  "top_tracks": [ /* fila de pista del catálogo, o fila externa de pista */ ],
  "albums":  [ /* álbum externo */ ],
  "singles": [ /* álbum externo */ ],
  "related": [ /* artista externo */ ],
  "external": { "status": "ok" }
}
```

```json
{
  "album":  { "browse_id": "MPREb_…", "title": "…", "artists": ["…"],
              "year": 1980 /* entero o null */ },
  "tracks": [ /* fila de pista del catálogo, o fila externa de pista */ ],
  "external": { "status": "ok" }
}
```

- **Cada pista** de `top_tracks` y `tracks` sale **una vez**: si su
  `video_id` ya es de una pista del servidor con identidad confirmada
  (`track_recording.video_id`) **y** pasa el filtro de «On your server»
  (D-149, D-150), va la fila del catálogo, reproducible; si no, la fila
  externa con Download. Solo `videoType` permitidos (D-153); los demás no
  salen. Es **el filtro de S13**, no uno segundo. El orden es el del
  proveedor.
- **Sin seguir ni reproducir todo** en estas páginas (D-155 punto 3).

#### 3.1.2 Búsquedas recientes (D-148, cerrada el 2026-10-14)

Para que C9 no espere a S19. Privadas: cada usuario solo ve, crea y borra las
suyas; solo usuarios autenticados.

```
GET    /api/v1/me/recent-searches            -> 200 {"items": [{"id": "<uuid>", "query": "thunderstruck"}, ...]}
POST   /api/v1/me/recent-searches            {"query": "Thunderstruck"} -> 200 {"items": [...]}
DELETE /api/v1/me/recent-searches/{id}       -> 204
DELETE /api/v1/me/recent-searches            -> 204
```

- `items`: como mucho **10**, la más reciente primero.
- `POST`: `query` recortado, **1 a 200** caracteres (fuera de rango: 422). Si ya
  existe una con la **misma forma normalizada** (la forma única de §4.3 punto
  7), **sube arriba** y conserva el texto nuevo, sin duplicarse. Al pasar de
  10 se borra la más antigua. Devuelve la lista entera ya actualizada, para que
  el cliente no haga otra petición.
- `DELETE /{id}` de una que no existe **o es de otro usuario**: **204** igual
  (no se revela si el id existe).
- **Cuándo llama el cliente al `POST`** (regla del cierre de D-148): al actuar
  sobre un resultado de esa búsqueda —abrir un artista o un álbum, reproducir o
  descargar una pista— o al pulsar Intro. Nunca en cada pulsación, nunca con
  una consulta sin resultados ni con una URL de Spotify (D-30).
- `query` es dato privado: **nunca en los registros**, y se borra con la cuenta
  (M5b).

#### 3.1.3 Página de género (D-151; fijado el 2026-10-15)

```
GET /api/v1/genres/{genre}      genre ∈ rock | metal | classical
```

- **Sin endpoint de lista**: las tres casillas son fijas (D-151 punto 2) y el
  cliente ya las pinta (C2); un endpoint que devolviera siempre las mismas tres
  sería código sin uso. Se corrige aquí la fila de S15.
- `genre` fuera de esos tres valores: **422** sin llamar al proveedor ni
  consumir cupo.
- Mismo limitador por usuario que la búsqueda y las páginas externas (la misma
  instancia), y misma degradación: proveedor caído o forma rota ⇒ **200** con
  `external.status = "unavailable"` y `tracks: []`; límite lleno ⇒ **200** con
  `rate_limited`, nunca 429.
- **Sin conexión retenida** durante la llamada al proveedor (§4.3 punto 8).

```json
{
  "genre": "rock",
  "tracks": [ /* fila de pista del catálogo, o fila externa de pista (§3.1) */ ],
  "external": { "status": "ok" }
}
```

- Cada canción pasa por **el filtro único de S13** (`split_external_tracks`):
  ya en el servidor y «On your server» ⇒ fila del **catálogo**, reproducible,
  **una vez** (ajuste de D-151, §4.1); el resto ⇒ fila externa sin
  `track_id`; `videoType` no permitido ⇒ no sale. **En el orden del
  proveedor**, intercalando las dos clases (la misma función común que las
  páginas externas, S21/S22).
- Las filas externas de género **no traen duración** (medido en S9): van con
  `duration_ms: null` y el cliente ya pinta la celda vacía (arreglo B3).
- Texto plano; solo lectura.

#### 3.1.4 Download de un resultado externo: respuestas y códigos estables (S18, 2026-10-15)

`POST /api/v1/me/downloads/search-result` con `{"video_id": "<11>"}`. **Éxito**
(corregido el 2026-10-15 tras la auditoría, para cumplir §3.3: **R0 y RS
responden igual**): **202 `accepted`** con el `download` propio —sustituye a
`created` y `joined`, que delataban si otro usuario la había pedido—, 200
`already_in_pool` (con `track{id, availability}`) y 200
`previous_failure_skipped`. `POST /api/v1/me/downloads` no cambia.

| HTTP | `code` | cuándo |
|---|---|---|
| 403 | (el de permisos) | sin `downloads.request` |
| 422 | `validation_error` | `video_id` fuera de formato |
| 429 | `rate_limited` (+ `Retry-After`) | más de 10 clics por minuto |
| 409 | `search_result_click_in_flight` | otro clic del mismo usuario en vuelo |
| 429 | `search_result_daily_cap_reached` (+ `limit`) | tope diario (D-154), igual en R0 y RS |
| 429 | `too_many_active_requests` (+ `limit`, `active`) | cuota de solicitudes activas (D-57) |
| 422 | `video_not_official` | `videoType` no permitido o `playabilityStatus` ≠ OK (D-153) |
| 422 | `video_not_audio` | `videoType` OMV (videoclip): no se descarga desde un resultado de búsqueda, se rechaza antes de escribir y tras comprobar que es oficial y reproducible (D-162) |
| 422 | `video_duration_missing` | sin duración, o más de 24 h |
| 422 | `video_details_incomplete` | sin título o sin autor |
| 503 | `provider_unavailable` (+ `Retry-After`) | YouTube Music caído, forma rota, limitado o sin plaza en el cupo de clics |
| 503 | `unavailable` (+ `Retry-After`) | base de datos |
| 404 | `not_found` | raro: la pista desapareció (fusión o borrado) entre el alta y `ensurePlayable` |
| 422 / 409 | `variant_key_mismatch` / `identity_not_confirmed` | raros: los de `ensurePlayable` que ya devolvía `POST /me/downloads` |

Los tres últimos no deberían verse desde la pantalla; el cliente los trata como
un código desconocido (`invalidResponse`, con su mensaje propio y nunca el de
«servidor inaccesible»).

C6 los mapea **por código**, no por estado HTTP, y enruta el Download por este
contrato, **nunca** por `handleTrackAction` (hallazgo B5).

**Nota sobre la cuota como lectura previa** (§6 paso 4 del ADR, literal): un
usuario con la cuota llena recibe 429 aunque el vídeo ya estuviera disponible
para él. Desde la pantalla no se alcanza: lo que ya tiene audio o una solicitud
viva propia sale en «On your server», no como externo (D-149, D-150).

El contrato de Download (`POST /api/v1/me/downloads/search-result`) es el de
ADR-0020 §6; los **códigos de error estables** los fija S18 y C6 los mapea. El
de géneros lo fija S15 con la misma fila externa de pista.

### 3.2 Las piezas

| # | Pieza | Lado | Depende de | Cumple |
|---|---|---|---|---|
| **S1** | **Migración de M7 para la identidad**: índice único sobre `track_recording.video_id` con comprobación previa que **falla listando** `video_id`, `track_id` y títulos repetidos, y el procedimiento SQL de limpieza escrito (rol de migración); los dos CHECK de `match_candidate` con **siete** motivos y el `CASE` de puntuación; `downgrade` que falla si hay filas del motivo nuevo; `GRANT INSERT ON artist, track, track_artist` al rol `app`, **y nada más** | S | — | ADR-0020 §1.2, §4.1.2 (1-3), §4.2.1 |
| **S2** | **Store y modelos del matching**: `DiscardReason` con el valor nuevo; `DiscardedCandidate` que lleva su `ScoredCandidate` solo con ese motivo; `store.save` lo escribe con puntuación; `record_confirmed_match` traduce **solo** la violación del índice nuevo a un error de dominio propio, sin savepoint; `_violated_constraint` sale del servicio al store; corrige el comentario de `matching/store.py:320` | S | S1 | ADR-0020 §4.1.1, §4.1.2 (4-5), D-152 |
| **S3** | **Resolvedor puro con ocupados**: `resolve(..., occupied)`; mejor elegible; guarda del segundo candidato contra **todos** los de encima y el siguiente, llamando a `_wins_clearly` por par; conserva los atajos `baseline_mode` y `len(ranked) < 2`; `NO_CANDIDATES` sin elegibles; función pura de recálculo sobre `occupied ∪ {v}`. Con `occupied` vacío, las pruebas de M11 del resolvedor **sin cambios**. **El `rank` de toda candidata puntuada —elegida, alternativas y ocupadas— es su posición en `ranked`, intercalada** (decidido el 2026-10-14 al cerrar S2: la guarda depende de los vecinos en esa lista y la decisión debe reproducirse desde lo guardado; S2 dejó un `rank` provisional para las ocupadas que S3 sustituye) | S | S2 | ADR-0020 §4.1.3 (resolvedor), D-152, D-33 |
| **S4** | **`MatchingService.request`**: lectura previa de ocupados sin transacción; dos intentos en savepoints **propios**; el segundo choque fuerza decisión no automática; sin auditoría de una afirmación no hecha; un `NEEDS_CHOICE` pendiente sin elegibles pasa a `expired` (UPDATE guardado por `state`) y se abre una resolución nueva | S | S3 | ADR-0020 §4.1.3 (servicio), D-152 |
| **S5** | **`MatchingService.choose` y lecturas del expediente**: error de dominio **nuevo, 4xx**, con **código estable** y estado real (ni `ResolutionNotPendingError` ni `DatabaseUnavailableError`); rollback entero; `expired` si era el último elegible; `_dossier_body` reparte por «elegible al leer», con el motivo sintético en `discarded` y docstring que lo dice; la fila y la pantalla no proyectan como «Needs your pick» un expediente sin elegibles | S | S4 | ADR-0020 §4.1.4, §4.1.3 (último punto); **desbloquea C8** |
| **S6** | **Proveedor: consulta por `video_id`**: valida `^[A-Za-z0-9_-]{11}$` sin E/S; **una** llamada `get_song` (ya medido, «Qué queda abierto» 6: no se re-mide); devuelve título, autor, duración, `musicVideoType`, `playabilityStatus`; topes de 500 caracteres; un fallo **lanza** `ProviderError`, nunca `None` | S | — | ADR-0020 §1.1, D-153 (lectura de los campos) |
| **S7** | **Cupo de clics en el proveedor**: semáforo propio de 1 plaza antes del general; timeout de 5 s que cubre la espera; liberación con *callback* sobre el `concurrent.futures.Future`, `loop.call_soon_threadsafe` con el `loop` capturado antes del `submit`, `RuntimeError` tolerado al apagar, **una sola liberación por permiso**, `asyncio.shield`. Pruebas unitarias: con el proveedor colgado el permiso vuelve al terminar el hilo y nunca dos veces; clics sucesivos no ocupan más de un hilo; con el cupo ocupado una búsqueda encuentra plaza y el clic falla a los 5 s | S | S6 | ADR-0020 §6.1 |
| **S8** | **Proveedor: `search_artists`**, con la traducción desconfiada y los topes de §4.3 (descartar antes que inventar) | S | — | D-145 |
| **S9** | **Proveedor: lector propio de la página de género**: `get_mood_categories` para localizar Rock, Metal y Clásica; analizador propio que extrae **solo las canciones** de la página (ignora las listas); forma desconocida ⇒ `UpstreamChanged`; topes de §4.3. Fixture sacada de una respuesta real, guardada en las pruebas. **Medido el 2026-10-14** (respuesta cruda de `browse` con `FEmusic_moods_and_genres_category` y los `params` de `get_mood_categories`, idioma `es`, país `ES`): Rock, Metal y Clásica traen cada uno un estante **«Canciones» con 50** `videoId` y otro **«Vídeos musicales» con 50**; las listas no llevan `videoId`. El analizador lee el estante de canciones | S | — | D-151 |
| **S10** | **Visibilidad de artistas y listados por artista**: un artista sale en Catalogue y en la búsqueda local solo con (a) audio `available` o (b) aparición en `track_artist` de una pista con `album_track`; el predicado vive en un solo sitio y S12 lo reutiliza; los listados planos de pistas por artista aplican el filtro de D-150; decide y **deja escrito** si la página directa de un artista oculto responde 404 | S | — | ADR-0020 §3.1.2, §3.1.3, «Qué queda abierto» 5, D-150 |
| **S11** | **Búsqueda local de pistas**: migración del índice GIN de trigramas; consulta por título/artista/álbum con **una sola** normalización (§4.3 punto 7); filtro de «On your server» (`AVAILABLE` o relación propia viva); orden **solo** por similitud con desempate por `id`; proyección por usuario. **Similitud = `word_similarity` con `<%`** (decisión del orquestador, 2026-10-14: la búsqueda va al teclear y `similarity` deja fuera los prefijos; medido «thund»/«thunderstruck» 0,33 frente a 0,83, «thu» no sale con `similarity`) | S | — | D-144, ADR-0020 §3.2, §3.4, D-83, D-149 |
| **S12** | **Búsqueda local de artistas y álbumes**, con el predicado de S10 para artistas y el mismo orden por relevancia ; **sin acentos** con la forma única de §4.3 punto 7 | S | S10, S11 | D-145, ADR-0020 §3.1.2, §3.4 |
| **T1** | Integración de S10–S12: acentos y mayúsculas; `DOWNLOADING` ajeno ⇒ `NOT_AVAILABLE`; pista de RS ajena sin audio **no** sale en local; orden solo por relevancia; artista sin audio ni álbum oculto en Catalogue y en búsqueda; artista con su único asset en `downloading` oculto; artista solo invitado en un álbum **visible**; la página de un artista visible no lista una pista de RS ajena sin audio | T | S10–S12 | ADR-0020 «Validation» (P3; artistas) |
| **S13** | **Búsqueda externa**: servicio sobre `search_tracks`, `search_albums` y `search_artists` que traduce a filas externas; filas externas sin `track_id`; límite de ritmo por usuario con números en ajustes; no reintenta `UpstreamChanged`; un fallo degrada solo lo externo. **El filtro de pistas es una función única**: para una lista de candidatos del proveedor, quita los `videoType` no permitidos (D-153) y separa los que tienen pista del servidor con identidad confirmada (`track_recording.video_id`) que es `AVAILABLE` o tiene relación propia viva —devueltos como fila del catálogo— del resto —fila externa— (no «todo lo que tiene `track_recording`»). La búsqueda solo usa la parte externa; S15, S21 y S22 usan las dos. Artistas y álbumes externos **sin deduplicar** contra los locales (D-157) | S | S8 | D-149, D-150, D-153, D-157, ADR-0020 §3.2, §3.3, D-146 (lado servidor) |
| **S14** | **Endpoint `GET /api/v1/search`** según §3.1: compone S11–S13, aplica `type`, valida `q`, 200 con `external.status` si lo externo falla. **`top_result` siempre `null`** (D-159); la regla de D-156 **no** se implementa | S | S12, S13 | D-145, D-159, §3.1 |
| **T2** | Integración de S13–S14 con proveedor doble (sin red): dedupe entre secciones (D-149) y pista ajena sin audio como externa sin `track_id` (D-150); degradación; ritmo; aislamiento por usuario; los cuatro valores de `type`. `top_result` es `null` siempre (D-159). **Sin dedupe** (D-157): un artista local y uno externo con el mismo nombre salen los dos | T | S14 | ADR-0020 §3.2, §3.3, D-157, D-159 |
| **S20** | **Proveedor: `get_artist` y la forma de `get_album` para §3.1.1**. `get_artist(browse_id)` nuevo, con la traducción desconfiada y los topes de §4.3: nombre; canciones top como `CandidateTrack` con `video_type` y `available`; `albums` y `singles` como `AlbumRef` (browse_id, título, nombres de artista, año); `related` como artistas externos (browse_id, nombre); `monthly_listeners` como texto o `None` (D-52); sin miniaturas (D-143). **Validación de `browse_id` en el método, sin E/S**: `[A-Za-z0-9_-]`, prefijo `UC` para artistas y `MPREb_` para álbumes, y el tope de longitud fijado con el formato medido; hoy `get_album` solo valida `^[A-Za-z0-9_-]{1,64}$` sin prefijo (`youtube_music.py:101`, `:212`) y responde con `UpstreamChanged`. Si endurecer `get_album` cambia lo que recibe el resolvedor de M11, se mide antes y las pruebas de M11 quedan **sin cambios**. **Mide y deja escrito** qué devuelve ytmusicapi ante un `browse_id` inexistente (excepción, `None` o forma rota), que es lo que decide 404 frente a `unavailable` en S21 y S22 | S | — | D-155, §3.1.1, §4.3 |
| **S21** | **Endpoint `GET /api/v1/external/albums/{browse_id}`** según §3.1.1: validación del `browse_id` **en la ruta** (formato, prefijo `MPREb_`, tope de S20) con **422 sin llamar al proveedor**, antes de que el `UpstreamChanged` del proveedor la convierta en `unavailable`; el **mismo limitador por usuario** de S13 y el cupo del proveedor; `tracks` por la función de filtro de S13, en el orden del proveedor; `album.artists` como lista de nombres (hoy `AlbumDetail.artists` son `ArtistRef`); inexistente ⇒ 404 o `unavailable` según lo medido en S20; proveedor caído o forma rota ⇒ 200 con `unavailable` y cuerpo vacío; **solo lectura**: ninguna escritura en el catálogo ni en la auditoría; texto plano | S | S13, S20 | D-155, D-149, D-150, D-153, §3.1.1 |
| **S22** | **Endpoint `GET /api/v1/external/artists/{browse_id}`** según §3.1.1: lo mismo que S21 con prefijo `UC`; `top_tracks` por la función de filtro de S13; `albums`, `singles` y `related` como filas externas; `monthly_listeners` texto o `null` | S | S21 | D-155, D-52, §3.1.1 |
| **T10** | Integración de S21–S22 con proveedor doble (sin red): `browse_id` con caracteres fuera de `[A-Za-z0-9_-]`, demasiado largo o con el prefijo de la otra ruta ⇒ 422 **con cero llamadas al doble**; el limitador es el mismo que el de la búsqueda (agotarlo con búsquedas ⇒ `rate_limited` en las páginas); proveedor caído ⇒ 200 con `unavailable`; inexistente ⇒ lo que fijó S20; pista con identidad confirmada y `AVAILABLE` ⇒ fila del catálogo **una vez**; pista ajena sin audio ⇒ fila externa sin `track_id`; `videoType` no permitido ⇒ no sale; aislamiento: la relación propia viva de A no hace propia la fila para B; **solo lectura**: el recuento de `track`, `artist`, `track_recording` y `audit_event` no cambia tras abrir las dos páginas | T | S22 | §3.1.1, D-155, D-149, D-150, D-153 |
| **T3** | Integración de S1–S4, **`request`**: exclusión; todos ocupados ⇒ `no_candidates`; carrera sin segunda llamada al proveedor; doble carrera ⇒ no automática (en rojo sin el savepoint del segundo intento); guarda en los dos lados y reproducible desde lo guardado; pendiente sin elegibles ⇒ `expired` | T | S4 | ADR-0020 §4.1.5 «Pruebas exigibles» (`request`) |
| **T4** | Integración de S1, S2 y S5: **`choose`** (error nuevo, `expired` si era el último, fila con el motivo nuevo no elegible); **proyección** (fila ocupada después de guardarse ⇒ `discarded` con el motivo nuevo, `match_candidate` sin cambiar); **migración** (CHECK admite el motivo nuevo con puntuación y rechaza puntuación con los otros seis; `downgrade` falla con filas del motivo nuevo; el índice único falla y lista con `video_id` repetidos); el rol `app` **no** tiene `UPDATE` ni `DELETE` sobre `artist`, `track`, `track_artist` | T | S5 | ADR-0020 §4.1.5, «Validation» (migración, privilegios) |
| **S16** | **Auditoría y tope diario**: dos `AuditAction` nuevas (alta RS y reutilización R0), con actor, recurso y `video_id`; consulta de la cuenta en las últimas 24 h sobre las dos; ajuste de entorno con **100 por defecto, mínimo 1**; error de dominio del tope (código estable); índice compuesto en `audit_event` solo si la medición lo pide | S | — | ADR-0020 §5.2, §6.2, D-154 |
| **S17** | **`materializeSearchResult`**: metadatos del proveedor (S6) con D-153 (lista de permitidos `ATV`/`OMV`, `playabilityStatus == OK`), duración obligatoria, `VariantDescriptor`, artista reutilizado por `name_normalized` con **`id` menor**, sin álbum; la transacción de §4.2.2 en su orden (tope, R0, artista, pista, `ON CONFLICT DO NOTHING`, rollback + R0 en transacción corta que repite el tope, auditoría en la misma transacción); identificadores UUIDv4 | S | S1, S6, S16 | ADR-0020 §1, §1.1, §2, §3.1.1, §4.2, §4.3, D-142, D-153 |
| **S18** | **Endpoint `POST /api/v1/me/downloads/search-result`** en el orden de §6: permiso como dependencia de la ruta; validación; limitador propio ≤ 10/min; **un clic en vuelo por usuario** liberado en `finally`; tope, admisión y cuota como lecturas antes del proveedor; proveedor con cupo; D-153 y duración; materialización; `ensurePlayable`. Misma forma de respuesta en R0 y RS; **códigos estables** de cada error propio. **Su informe confirma** que `track.created_at` y `artist.created_at` no salen en ninguna respuesta, con la lista recorrida | S | S7, S17 | ADR-0020 §3.1.1, §3.3, §5.1, §6, D-154 |
| **T5** | Integración de S16–S17: dos materializaciones concurrentes del mismo `video_id` ⇒ una `track`, una `track_recording`, ningún artista huérfano (en rojo sin el índice); homónimos ⇒ el de `id` menor, sin tercero (en rojo sin `ORDER BY id`); R0 no reescribe la confianza; la auditoría va en la misma transacción y su fallo deshace la identidad; el tope cuenta igual R0, RS y el RS que perdió la carrera, **una sola vez** | T | S17 | ADR-0020 §4.2, §4.3, §5.2, §6.2, «Validation» |
| **T6** | Integración de S18, **rechazos**: sin `downloads.request` no escribe ni llama al proveedor; cuota llena igual; el undécimo clic en un minuto se corta antes del proveedor; segundo clic simultáneo rechazado al momento y registro liberado aunque el proveedor falle; tope alcanzado rechaza R0 y RS sin llamar al proveedor; `video_id` inválido rechazado en la ruta; `videoType` fuera de la lista o `playabilityStatus` distinto de `OK` no escriben; sin duración no hay pista | T | S18 | ADR-0020 §5.1, §6, «Validation» |
| **T7** | Integración de S18, **camino feliz**: materializar → descargar → `already_in_pool` / `joined` / `created` como en M13; dos usuarios sobre el mismo `video_id` ⇒ una pista, un job, dos `job_requester`; la respuesta de R0 y la de RS tienen la misma forma | T | T6 | ADR-0020 §3.3, §4.2.3 |
| **S15** | **Endpoints de géneros**: lista de las tres casillas (Rock, Metal, Clásica) y página de un género con sus canciones por **la función de filtro de S13**: una canción ya en el servidor con identidad confirmada sale **una vez, como fila del catálogo reproducible** —no se quita (§4.1, ajuste de D-151)—; el resto, como **fila externa de pista** de §3.1; un indicador de proveedor no disponible; limitador por usuario | S | S9, S13 | D-151, D-149, D-150, §4.1 |
| **T8** | Integración de S15 con proveedor doble: solo tres géneros; las listas de la página no salen; una canción ya en el servidor con identidad confirmada sale **una vez, como propia**, y no desaparece; una ajena sin audio sale externa sin `track_id` (D-150); degradación | T | S15 | D-151, §4.1 |
| **S19** | Búsquedas recientes, servidor: tabla privada, migración, endpoints, borrado con la cuenta (M5b) | S | **D-148** | D-148 (cerrada: texto escrito, 10 últimas sin duplicar, borrar una y todas, guardar al actuar sobre un resultado o con Intro) |
| **T9** | Integración de S19, aislamiento por usuario y borrado con la cuenta. **Cubierta** por las integraciones que entregó S19 (`tests/integration/test_recent_searches_store.py`, `test_recent_searches_route.py`: dos usuarios reales, tope, repetida, ajeno, borrado con la cuenta) | T | S19 | D-148 |
| **C1** | **Filas nuevas de artista y de álbum**, móvil y escritorio, con los estilos que ya existen (placeholder de D-143, texto plano), **con acción de abrir**: las del catálogo abren las páginas de M6; las externas llevan su `browse_id` y abren su página externa, cuya navegación conectan C10 y C11. Solo widgets, sin datos reales | C | — | D-145, D-143, D-155 |
| **C2** | **Casillas de Browse**: solo Rock, Metal y Classics; desaparecen Live, Acoustic y Your mix. Sin acción todavía (la pone C7) | C | — | D-151 (2) |
| **C3** | **Repositorio y controlador de búsqueda** contra el contrato de §3.1 (con doble mientras no exista S14): consulta al teclear con **espera configurable**, cancelación de la consulta anterior, estado del chip, `external.status` | C | — (contrato §3.1) | D-146, D-145 |
| **C4** | **`search_screen.dart` (móvil)** pinta desde C3: «All» con secciones por tipo, **sin destacado** (D-159, fiel al prototipo); chips que acotan; las dos secciones, con un artista o álbum que puede salir en las dos (D-157); estados vacío, cargando y externa no disponible | C | C1, C3 | D-145, D-149, D-150, D-157, D-159 |
| **C5** | **`desktop_search_screen.dart` (escritorio)**: lo mismo que C4 en la shell de escritorio | C | C4 | D-145, D-159 |
| **C10** | **Página de álbum externa**: `album_screen.dart` con una **segunda fuente**, `GET /api/v1/external/albums/{browse_id}` (repositorio contra el contrato de §3.1.1, con doble mientras no exista S21); título, artistas y año; `tracks` con la fila del catálogo (reproducible) o **la misma fila externa de pista** de C4, que es la que recibe el Download de C6; **sin** seguir, reproducir todo ni aleatorio; sin artwork; estados vacío, cargando, `unavailable`, `rate_limited` y 404. Conecta la navegación del álbum externo de C1. **Regresión**: la página de álbum del catálogo de M6 sigue igual, con sus pruebas sin cambios y vistas en verde antes y después | C | C5 (contrato §3.1.1) | D-155, D-143, §3.1.1 |
| **C11** | **Página de artista externa**: `artist_screen.dart` y las secciones de `artist_sections.dart` (`DiscographySection`, `SimilarArtistsSection`, que reciben objetos y `routeFor`) con una **segunda fuente**, `GET /api/v1/external/artists/{browse_id}` (con doble mientras no exista S22); nombre; oyentes mensuales **solo si vienen** (D-52); `top_tracks` como en C10; `albums` y después `singles` en la discografía (D-158), que abren C10; `related` en artistas similares, que abren otra página externa de artista; **sin** el botón de seguir —hoy ligado a `artist.id`, que un artista externo no tiene—, reproducir todo ni aleatorio; sin artwork; los mismos estados que C10. Conecta la navegación del artista externo de C1 (sin destacado: D-159). **Regresión**: la página de artista del catálogo de M6 sigue igual, con sus pruebas sin cambios y vistas en verde antes y después | C | C10 (contrato §3.1.1) | D-155, D-52, D-143, §3.1.1 |
| **C6** | **Download en «Not on your server yet»** contra `POST /api/v1/me/downloads/search-result`: mapea **cada código estable** de S18 (clic en vuelo, tope diario, vídeo no oficial, sin duración, proveedor) a su mensaje propio y **no** a `network`; tras el clic, la fila sigue el estado de la solicitud propia; al tener audio pasa a «On your server». La fila externa es **una sola**, así que el Download llega también a las páginas de C10 y C11 | C | C5, **S18** (códigos) | D-142, D-153, D-154, ADR-0020 §6, D-155 punto 6 |
| **C7** | **Página de género**: tocar Rock, Metal o Classics abre la página con sus canciones: las del servidor como filas del catálogo, reproducibles; el resto como filas externas con el Download de C6 | C | C2, C6, **S15** | D-151 (1), §4.1 |
| **C8** | **«Needs your pick» ante una versión ocupada**, exactamente los cuatro puntos de ADR-0020 §4.1.6: fila con el motivo nuevo **sin acción**; su texto propio; el código del error nuevo en `MatchingErrorCode` **y** su caso en el `switch` de `needs_pick_screen.dart`, con recarga del expediente; `_loadDossier` y el error pasan a `settled` con el estado real, para que `expired` se vea por el camino real. Tres pruebas vistas en rojo | C | **S5** (nombres) | ADR-0020 §4.1.6 — **bloquea la entrega de Download al owner** |
| **C9** | Búsquedas recientes, cliente | C | S19 | D-148 (cerrada); la × por fila y el «Clear» con los estilos de la app |
| **R** | Revisión + auditoría sobre el diff, verificación extremo a extremo y paquete de prueba del owner (`.claude/rules/milestone-gates.md`) | — | todo lo anterior | `code-reviewer` ∥ `security-auditor`, luego orquestador + owner |

La numeración de C10 (álbum) antes que C11 (artista) es a propósito: la página
de artista enlaza a la de álbum, así que esta tiene que existir antes.

**Las delicadas:** S4 y S7 (concurrencia sutil, y las dos tienen pruebas que
solo valen vistas en rojo), S17 (primera escritura del usuario en el catálogo
compartido), S9 (un analizador propio de una API interna, sin red de
seguridad de la librería), S20 y S21 (una frontera nueva: un identificador del
cliente que llega al proveedor) y C11 (dos fuentes en unas secciones que ya
usa la página del catálogo).

### 3.3 Cada condición de ADR-0020 tiene dueño

| Condición de ADR-0020 | Pieza | Fija nombres |
|---|---|---|
| §1 peldaño RS, `matched_manual`, `resolution_id = NULL`; §1.1 metadatos, D-153, topes, duración, variante, artista, sin álbum | S17 (lectura: S6) | método del proveedor: S6 |
| §1.2 `GRANT INSERT` mínimo | S1; prueba en T4 | — |
| §2 solo se busca por `video_id` antes de crear | S17 | — |
| §3.1.1 sin `created_at` en ninguna respuesta; UUIDv4 | S18 (informe), S17 (UUIDv4) | — |
| §3.1.2 y §3.1.3 ocultación de artistas y listados por artista; «Qué queda abierto» 5 | S10, S12; prueba en T1 | — |
| §3.2 filtro de las dos secciones | S11 (local), S13 (externa); pruebas en T1, T2 | — |
| §3.3 misma forma, mismo tiempo, fila externa sin `track_id` | S18, S13; pruebas en T7, T2 | — |
| §3.4 orden solo por relevancia | S11, S12; prueba en T1 | — |
| §4.1.1 error propio del store, `_violated_constraint` | S2 | error del store: S2 |
| §4.1.2 motivo nuevo, CHECK, `downgrade`, modelos, comentario de `store.py:320` | S1 (migración), S2 (modelos); prueba en T4 | motivo de descarte: S1/S2 |
| §4.1.3 `request` y resolvedor | S3, S4; prueba en T3 | — |
| §4.1.4 `choose` y proyección | S5; prueba en T4 | error de `choose`: S5 |
| §4.1.5 rebind de M24 | fuera de M7 | — |
| §4.1.6 cliente de «Needs your pick» | C8 | textos: C8 |
| §4.2 índice, procedimiento, transacción de RS | S1 (índice), S17 (transacción); prueba en T4, T5 | índice único: S1 |
| §4.3 carrera de artistas aceptada, `id` menor | S17; prueba en T5 | — |
| §5.1 permiso en el decorador | S18; prueba en T6 | — |
| §5.2 dos `AuditAction`, misma transacción, no *best effort* | S16, S17; prueba en T5 | `AuditAction`: S16 |
| §6 orden del endpoint, limitador, clic en vuelo, códigos estables | S18; prueba en T6, T7 | errores de en vuelo, vídeo no oficial, sin duración: S18 |
| §6.1 cupo, timeout, liberación por hilo | S7 (pruebas unitarias) | constante del cupo: S7 |
| §6.2 tope diario, ajuste, carrera aceptada | S16 (cuenta y ajuste), S17 (dentro de la transacción), S18 (lectura previa); pruebas en T5, T6 | error y ajuste del tope: S16 |
| «Qué queda abierto» 8 (semáforo general) | fuera de M7, deuda | — |

Y las condiciones de D-155 a D-157 y de §3.1.1:

| Condición | Pieza | Fija nombres |
|---|---|---|
| Validación de `browse_id` **en el método del proveedor**, sin E/S: caracteres, prefijo por tipo, tope medido | S20 (pruebas unitarias) | patrones y tope: S20 |
| Validación de `browse_id` **en la ruta**: 422 sin llamar al proveedor, no `unavailable` | S21, S22; prueba en T10 | — |
| `browse_id` inexistente: 404 o `unavailable`, según lo que dé ytmusicapi | S20 (mide y lo deja escrito), S21, S22 (lo aplican); prueba en T10 | — |
| Mismo limitador por usuario que la búsqueda externa y mismo cupo del proveedor | S13 (limitador), S21, S22 (lo reutilizan, no crean otro); prueba en T10 | limitador: S13 |
| **Filtro único** de pistas (D-149, D-150, D-153): una vez, como propia si tiene identidad confirmada y pasa «On your server»; si no, externa sin `track_id` | S13 (la función), S15, S21, S22 (la reutilizan); pruebas en T2, T8, T10 | función de filtro: S13 |
| Páginas externas **solo lectura**: sin escrituras en catálogo ni auditoría | S21, S22; prueba en T10 (recuento de filas) | — |
| Texto plano del proveedor y sin artwork (D-143) | S20 (traductor), S21, S22 (respuesta), C10, C11 (pintado) | — |
| Oyentes mensuales opcionales (D-52) | S20 (texto o `None`), S22, C11 | — |
| Sin seguir, reproducir todo ni aleatorio en las páginas externas (D-155 punto 3) | C10, C11 | — |
| Download desde las páginas externas: el mismo clic de ADR-0020, sin materializar el álbum (D-155 punto 6) | C6 (la fila externa única); el servidor no cambia | — |
| Sin destacado en M7 (D-159): `top_result` siempre `null`, nada lo pinta | S14; prueba en T2; C4, C5 | — |
| Sin dedupe de artistas y álbumes (D-157) | S13, S14; prueba en T2; C4 | — |
| **Regresión de las páginas locales** al darles dos fuentes a `album_screen.dart`, `artist_screen.dart` y `artist_sections.dart` | C10 (álbum), C11 (artista y secciones): pruebas de las páginas de M6 sin cambios, verdes antes y después | — |

### 3.4 Orden propuesto

**Pueden empezar ya, sin esperar a nada:**

- Servidor: **S1**, **S6**, **S8**, **S9**, **S10**, **S11**, **S16**, **S20**
  (sin dependencias; por el carril, de una en una).
- Cliente: **C1**, **C2**, **C3** (C3 contra el contrato de §3.1, con un
  doble).

**Carril de servidor** (en secuencia; las T paran también el de cliente):

1. **Búsqueda, para que el cliente tenga servidor real cuanto antes:**
   S10 → S11 → S12 → **T1** → S8 → S13 → S14 → **T2** → S20 → S21 → S22 →
   **T10**.
2. **Identidad y matching (ADR-0020 §4.1), que desbloquea C8:**
   S1 → S2 → S3 → S4 → S5 → **T3** → **T4**.
3. **Clic de Download:** S6 → S7 → S16 → S17 → **T5** → S18 → **T6** → **T7**.
4. **Géneros:** S9 → S15 → **T8**.
5. (S19 → T9 cuando D-148 se resuelva.)

**Carril de cliente** (en paralelo con el de servidor, salvo durante las T):

C1 → C2 → C3 → C4 → C5 → C10 → C11 → C8 (en cuanto S5 esté) → C6 (en cuanto
S18 esté) → C7 (en cuanto S15 esté) → (C9 cuando S19 esté).

Por qué la búsqueda va primero en el servidor: es lo que el owner ve, y el
carril de cliente tiene C1–C5 de trabajo propio mientras tanto. Las páginas
externas (S20–S22, T10) cierran ese tramo porque son lo que se abre al tocar un
resultado de la búsqueda, y C10 y C11 van justo detrás de C5 contra un doble
del contrato de §3.1.1, sin esperar a C6: la fila externa es la misma, y el
Download le llega cuando C6 se ponga. El tramo 2 va antes que el 3 porque S17
necesita el índice único de S1, y porque C8, que bloquea la entrega, solo puede
empezar tras S5.

Después de todo, **R**, sobre el diff entero.

## 4. Riesgos que estas piezas deben respetar

### 4.1 Huecos de producto — cerrados el 2026-10-14

**Los tres los decidió el owner el 2026-10-14: hueco 1 → D-155, hueco 2 →
D-156, hueco 3 → D-157.** Lo que manda es la decisión y §3.1/§3.1.1; el texto
de abajo queda como el estado en que se planteó, y sus «hasta decisión» ya no
valen.

D-145 fija la estructura de Spotify, pero la investigación
(`docs/discovery/search-ux-research.md`, Q2, «No averiguado») no cubre tres
cosas, y ninguna decisión las cerraba:

1. **Qué pasa al tocar un artista o un álbum externo** (sin equivalente en el
   catálogo). ADR-0020 §1.1 deja fuera los álbumes de RS y `AlbumRef` no basta
   para pintar una página. Afecta a S13, S14, C4, C5. Hasta decisión: las filas
   se pintan **sin acción**.
2. **Qué decide el resultado destacado de «All».** La única fuente son quejas
   de usuarios. Afecta a S14, C4, C5. Hasta decisión: `top_result = null` y la
   vista «All» sin destacado.
3. **Deduplicación de artistas y álbumes entre las dos secciones.** D-149 la
   fija para canciones por identidad confirmada; para artistas y álbumes no hay
   identidad entre fuentes (ADR-0020 §1.1: todo es texto). Medido el
   2026-10-14: ninguna tabla del esquema (`0001`–`0016`) guarda un `browseId`
   ni un `channelId` del proveedor para artistas o álbumes, así que «deduplicar
   como las canciones» no está disponible. Afecta a S13. Hasta decisión: no se
   deduplican.

Y uno menor de D-151, **resuelto por el orquestador** (2026-10-14): **una
canción de la página de género que ya está en el servidor** se muestra **una
vez, como propia y reproducible**, no se quita. La primera lectura de este plan
(aplicarle el filtro de «Not on your server yet» y quitarla) confundía la regla
de D-149, que existe para que **una consulta con dos secciones** no pinte la
misma canción dos veces; la página de género no tiene sección «On your server»,
así que filtrar quitaría justo las canciones que el owner puede reproducir. Lo
que se conserva de D-149 es su intención: una sola fila, la local, con la
identidad confirmada por `track_recording.video_id` (S15).

### 4.2 Medidos hoy

1. **El lector de géneros es propio y frágil.** Medido el 2026-10-14:
   `get_mood_categories()` funciona (24 géneros, 12 estados de ánimo) y
   `get_mood_playlists()` falla con `KeyError` en los cinco géneros probados,
   porque la página ya trae canciones sueltas además de listas. Es la última
   versión (1.12.3, 2026-09-16) y **no hay fallo publicado**, así que no hay
   arreglo que esperar. S9 escribe el analizador y **se romperá** si YouTube
   cambia la página: tiene que fallar con `UpstreamChanged`, nunca con un
   `KeyError` ni inventando filas, y la página de género degrada como la
   sección externa (S15).
2. **El cupo del proveedor es compartido.** Una instancia, un executor de 4
   plazas, timeout de 15 s, compartido por búsqueda, matching y el clic
   (ADR-0020 «Hechos»; hallazgo M11-3: con `asyncio.to_thread` un proveedor
   lento dejaba sin respuesta el login). Con S7, los clics no ocupan más de
   **una** plaza y la búsqueda conserva **tres**, que siguen compartidas con el
   matching y con la página de género. La búsqueda al teclear (D-146) es lo que
   más presiona: la espera del cliente (C3) y el límite por usuario del servidor
   (S13, S15) son los que la contienen, y sus números son ajustes. **Deuda
   aceptada:** el semáforo general se suelta al volver `wait_for`, no al
   terminar el hilo; solo el camino del clic lo arregla (ADR-0020 §6.1, «Qué
   queda abierto» 8). Un proveedor colgado puede seguir agotando las tres
   plazas de la búsqueda.
3. **La carrera de artistas está aceptada.** Dos altas simultáneas de
   `video_id` distintos de un artista nuevo pueden crear dos homónimos; no se
   añade índice único. Converge porque la reutilización elige el `id` menor
   (ADR-0020 §4.3). Y a la inversa, **dos homónimos distintos se funden** en
   uno. Las dos cosas las corrige M24.
4. **El tope diario se puede superar** en una carrera hasta en unas 20 por
   proceso `api` en el peor caso (ADR-0020 §6.2), y el limitador es por
   proceso y de ventana fija. Aceptado.
5. **La lectura previa de `request` crece con el catálogo confirmado**
   (ADR-0020 §4.1.3); disparador de revisión a ~100 000 filas.

### 4.3 Medidos al escribir el plan (siguen valiendo)

1. **El `limit` es una petición, no un límite.** La auditoría de M11 pidió 5 y
   recibió 200 000 filas fabricadas; de ahí `_MAX_ROWS = 100`,
   `_MAX_TEXT_LENGTH = 500` y la validación de `video_id`
   (`^[A-Za-z0-9_-]{11}$`). Todo método nuevo del adaptador (S6, S8, S9)
   hereda esos topes y la traducción desconfiada: descartar antes que inventar.
   La consulta del usuario también se acota en la frontera HTTP (S14).
2. **`ytmusicapi` es una API interna reconstruida** (ADR-0002 §2). Forma rota ⇒
   `UpstreamChanged`; límite de ritmo ⇒ `RateLimited`. La búsqueda **no**
   reintenta `UpstreamChanged` y degrada solo lo externo.
3. **Materializar es escribir en lo compartido** y revela el **qué**, nunca el
   **quién** ni con marca de tiempo. Cerrado por D-150 y ADR-0020 §3; lo que
   queda es cumplirlo (§3.3).
4. **Identidad:** M13 rechaza lo no confirmado por diseño; RS confirma con el
   criterio escrito en ADR-0020 §1, y nada más.
5. **Dos fuentes para un dato:** la duración de YouTube Music y la del fichero
   difieren (4:52 frente a 5:02 medido). Una pista que pasa de externa a local
   cambia de duración en pantalla; la de la fila local manda.
6. **El progreso posterior al clic puede delatar** que otro pidió la misma
   canción poco antes (ADR-0020 §3.3): consecuencia aceptada de E3.
7. **Dos normalizaciones.** Las columnas `*_normalized` se escriben con
   `normalize_v1` en Python (`casefold`, `normalization.py:117`), y
   `unaccent`/`lower` de Postgres no dan lo mismo. S11 y S12 comparan **una
   sola** forma: normalizar la consulta con la misma función que escribió la
   columna, o las funciones de Postgres en los dos lados, nunca mezclarlas.
   **Forma única fijada el 2026-10-14** (S14 midió que «album» no encontraba
   «Álbum de Prueba»: `normalize_v1` conserva los acentos y está congelada por
   `variant_key`): `normalize_v1` en Python sobre la consulta, y después
   `immutable_unaccent` (migración `0018`, diccionario cualificado con el
   esquema) en Postgres **sobre el parámetro y sobre la columna**. Medido:
   `word_similarity('album','álbum de prueba')` 0,50; con `unaccent` en los dos
   lados, 1,00. Spotify ignora los acentos.
8. **Una conexión del pool retenida durante la llamada al proveedor** (S14,
   2026-10-14): la búsqueda abre la conexión, busca en local y la mantiene
   mientras S13 espera al proveedor (hasta los 5 s del cupo, ADR-0020 §6.1)
   para cruzar después con `split_external_tracks`. Con búsqueda al teclear y
   varios usuarios agota el pool, y el límite de 60/min no acota la
   concurrencia. **Arreglado el 2026-10-14**:
   partir S13 en «traer» (sin conexión) y «cruzar» (con conexión), y que S14
   abra la conexión dos veces (la segunda solo si hay pistas que cruzar). Lo
   prueba `test_no_hay_conexion_abierta_mientras_se_espera_al_proveedor`, vista
   en rojo con el código anterior.
9. **La imagen de Docker no recoge commits:** toda prueba del owner que dependa
   de piezas S exige reconstruir `api` y `worker` antes.

### 4.4 Degradación

Con YouTube Music caído, lento o con forma rota, `GET /api/v1/search` responde
**200** con lo local y `external.status` distinto de `ok`; la página de género,
igual; el clic de Download falla con su código de proveedor; y el login no se
entera.

## 5. Lo que cierra M7

- El owner **escribe** una canción real y ve resultados **mientras teclea**,
  en móvil y escritorio, con lo que ya está en su servidor separado de lo que
  no, y **una sola vez** cada canción con identidad confirmada.
- «All», Songs, Artists y Albums se comportan como en Spotify: All mezcla
  tipos en secciones, sin destacado (D-159), cada chip acota a uno; las filas de artista
  y álbum nuevas siguen los estilos de la app. Un artista puede salir en las
  dos secciones (D-157).
- Toca una de «On your server» y **suena**; toca Download en una de «Not on
  your server yet» y **acaba en el servidor** por la ruta de M13, sin
  duplicarse si otro usuario pide la misma.
- Toca un artista o un álbum de «Not on your server yet» y **se abre su
  página**, la de atrezo de siempre, con datos de YouTube Music: del artista,
  sus canciones top, su discografía y artistas similares, y los oyentes
  mensuales si los hay; del álbum, sus pistas. Las canciones que ya están en el
  servidor **suenan**, las demás tienen Download; no hay botón de seguir ni de
  reproducir todo. Las páginas de artista y álbum del catálogo siguen igual.
- Un vídeo no oficial **no** se puede dar de alta; al llegar al tope diario,
  Download sobre lo externo se rechaza con su propio mensaje y lo local se
  sigue descargando.
- Rock, Metal y Classics abren su página con sus canciones: las que ya están
  en el servidor **suenan**, las demás son descargables; Live, Acoustic y Your
  mix no están.
- «Needs your pick» **no ofrece** elegir una versión que ya es de otra canción,
  y si la elección choca, lo dice con su mensaje y no con «servidor
  inaccesible» (C8).
- Con YouTube Music caído o lento, la búsqueda local **sigue respondiendo** y
  el login también.
- Un segundo usuario **no deduce** qué busca ni qué está bajando el primero: lo
  que el primero dio de alta sin audio le sale como externo, sin `track_id`, y
  los artistas nuevos sin audio no aparecen. Abrir una página externa no deja
  rastro en el catálogo.
- La entrada Catalogue sigue (D-141).
- Las búsquedas recientes, según lo que se decida en D-148 (§6).
- Todas las condiciones de §3.3 cumplidas, con las pruebas de ADR-0020
  «Validation» vistas en rojo donde el ADR lo pide.
- Revisión y auditoría sobre el diff entregado, **antes** del paquete
  (`milestone-gates.md`); **Download no llega al owner sin C8** (ADR-0020
  §4.1.6).

### 5.1 Lista que la revisión y la auditoría del milestone deben nombrar

Para que nada pase por «ya se revisó» (`.claude/rules/milestone-gates.md`),
cada uno de estos puntos tiene que salir **con su nombre** en el informe de
`code-reviewer` y en el de `security-auditor` sobre el diff de M7:

1. El filtro de logs que tapa `ticket` **y ahora `q`** en la línea de acceso
   de Uvicorn (`platform/logging.py`, S14): que no deje pasar la consulta por
   otra vía (otro nombre de parámetro, codificación, logs propios).
2. La frontera de `browse_id` (§3.1.1, S20–S22): validación en la ruta **y**
   en el proveedor, 422 sin llamar al proveedor.
3. La conexión retenida durante la llamada al proveedor (§4.3 punto 8):
   arreglada, o anotada con decisión explícita.
4. `immutable_unaccent` (migración `0018`): diccionario cualificado con el
   esquema; ninguna consulta mezcla formas de normalización.
5. Aislamiento por usuario del limitador de búsqueda y de la proyección de
   «On your server» (relación propia viva de **ese** usuario).
6. Búsquedas recientes (migración `0019`, `search/recent_store.py`,
   `routes/recent_searches.py`): el rol `app` solo actualiza `query` y
   `searched_at`; `DELETE` de un id ajeno es 204 sin tocar nada; borrado con la
   cuenta por `USER_SCOPED_TABLES`; el texto, privado, no aparece en ningún
   registro **ni en un middleware que vuelque cuerpos** (no comprobado fuera
   de la ruta). **Sin limitador propio** y el cuerpo se lee antes de acotarlo
   a 200: decidir si hace falta.
7. Validación con `fullmatch` en todos los identificadores del proveedor
   (`video_id`, `browse_id`): `re.match` con `$` aceptaba un salto de línea
   final (S20, `aac6d14`).
8. **Ampliación de privilegios sobre tablas compartidas** (S1, parte iii):
   `GRANT INSERT ON artist, track, track_artist` al rol `app`, **y nada más**.
   Debe existir y nombrarse la prueba de «Validation» de ADR-0020: el rol `app`
   **no** tiene `UPDATE` ni `DELETE` sobre esas tres tablas.

### 5.2 Resultados de la revisión y la auditoría, según llegan

| informe | alcance | veredicto | hallazgos y decisión |
|---|---|---|---|
| revisión (a), 2026-10-14 | `routes/search.py`, `external_search.py`, `external_track_filter.py` contra §3.1, §4.3 (7, 8), §5.1 (3, 5) | PASS con hallazgos | **M1 (media)**: una pista del proveedor que es tuya y visible, pero que la búsqueda local deja fuera de su límite, desaparece de los dos bloques (`_external_tracks` descarta `split.catalog`). **Decidido**: se añade a `tracks.on_your_server` **detrás** de los resultados locales, en el orden del proveedor y una sola vez (D-149: «una vez, en On your server»). **B1 (baja)**: `q` con `\x00` llega a Postgres y responde 503 en vez de 422. **Decidido**: rechazar caracteres de control con 422 en la frontera de `GET /search` **y** de `POST /me/recent-searches`. Los dos, pendientes de pieza. |
| revisión (b), 2026-10-14 | `local_track_search.py`, `local_catalog_search.py`, `artist_visibility.py`, `0017`, `0018` contra ADR-0020 §3.1.2, §3.1.3, §3.4 y §4.3 (7), §5.1 (4) | PASS con hallazgos | **1 (baja)**: la búsqueda fija `has_own_pending_pick` y `own_last_attempt_failed` a `False`, así que una pista propia puede verse distinta que en la biblioteca. **Decidido**: rellenarlos con la misma fuente que `track_row` (otra vez la familia «dos fuentes para un dato»); pendiente de pieza junto a M1 y B1. **2 (baja)**: `0001` crea `unaccent` sin esquema y `0018` asume `public`; e «inmutable» lo declaramos nosotros. **Decidido**: anotarlo en el docstring de `0018` (dónde debe estar la extensión y que actualizar `unaccent` exige `REINDEX` de los tres índices), en la misma pieza. **3 (info)**: un álbum puede salir con su artista principal oculto, y su enlace da 404; no revela actividad. **Se acepta** (álbumes solo de siembra o importación). **4 (info)**: una pista fusionada podría mantener visible a su artista. **Se acepta** hasta M24 (fusiones), que es quien decide qué filas mueve. No medido: que el planificador use los GIN (con `melora_ci` casi vacía elegiría un barrido igual). |
| revisión (c), 2026-10-14 | cliente: `search_controller.dart`, `search_repository.dart`, `search_responses.dart`, `search_screen.dart`, `desktop_search_screen.dart`, `external_track_item.dart` contra §3.1 y §3.1.2 | PASS con hallazgos | **M1**: Intro durante la espera o con la consulta en vuelo **no graba** la búsqueda (exige `loaded`). **Decidido**: Intro marca «grabar cuando llegue», y se graba si la respuesta de esa misma generación trae filas. **M2**: en escritorio la fila externa pinta un corazón «Like» que no hace nada. **Decidido**: `showDisabledDownloadScaffold: true` en la fila externa. **B1**: al cambiar de chip sale un «No results» falso mientras carga. **B2**: el estado puede quedarse en «cargando» (servidor sin URL, o una excepción no prevista). **B3**: sin duración se pinta «0:00». **B4**: un `browse_id`/`video_id` vacío se acepta y navega a una ruta vacía. **Decidido**: arreglar los cuatro. **B5**: la fila externa rellena `Track` con un `video_id` como id; hoy no escapa. **Decidido**: C6 enruta Download por su propio contrato y **nunca** por `handleTrackAction` (escrito en su encargo). Tres piezas de cliente: M1; M2+B3+B4; B1+B2. |
| auditoría (1+6), 2026-10-14 | `platform/logging.py` y la línea de acceso de Uvicorn; búsquedas recientes (`0019`, `recent_store.py`, `routes/recent_searches.py`, `user_scoped_tables.py`) | PASS con hallazgos | Confirmado: el filtro está en el único camino de arranque; privilegios mínimos; siempre el `user_id` de la sesión; `DELETE` ajeno sin efecto ni oráculo; borrado con la cuenta; ningún middleware vuelca cuerpos; el 422 global no devuelve la entrada. **H1 (baja)**: `%71=` (y `%74icket=`) se salta la regex y deja la consulta o el ticket en claro. **H2 (baja)**: una `"` sin codificar corta la redacción. **Decidido**: en la línea de acceso se tapa **toda la query** (`?<redactado>`), que cierra las dos y cualquier parámetro privado futuro; pruebas con `%71=` y `"`. **H3 (media en general, baja para M7)**: la app no tiene tope de tamaño de cuerpo y FastAPI lee el cuerpo **antes** de autenticar. **Decidido**: middleware de tope global (413 en `problem+json`, `Content-Length` y cuerpos troceados) dentro de M7: es barato y M7 añade una ruta más con cuerpo. **Limitador propio de las recientes**: **no** hace falta (10 filas, transacción corta, sin proveedor). **HIP-1**: una consulta de 200 caracteres puede crecer con NFKC (medido: 3600 caracteres) y pasarse del tamaño de fila del índice único. **Decidido**: acotar la longitud de `query_key` con 422, sin esperar a reproducirlo. **Aviso**: `str(SQLAlchemyError)` lleva los parámetros, así que un `logger.exception` futuro filtraría la consulta: comentario junto a los `except`. Cuatro piezas de servidor tras S1. |
| revisión (g), 2026-10-15 | Download: `search_result_download.py`, `search_result_click.py`, `ensure_quota_available`, `ensured_availability_response` contra ADR-0020 §6 y §3.1.4 | PASS con hallazgos | Confirmado: el orden 1 → 8 sin escrituras antes de tiempo; el clic en vuelo se marca sin `await` y se libera en `finally`; limitador propio de 10/min; `ensure_quota_available` usa la misma regla que `ensure_playable` y no escribe; `POST /me/downloads` sin cambio de comportamiento; códigos y estados de la tabla; base y proveedor separados; ningún `created_at`. **1 (menor)**: faltaban en §3.1.4 los códigos raros del paso 8. **Hecho**: añadidos a la tabla. **2 (info)**: la cuota previa es más estricta que la de `ensure_playable`; ya anotado en §3.1.4. **3 (menor)**: un fallo al construir el proveedor perezoso acaba en 500, igual que en la búsqueda; **se acepta** (no es de M7). **4 (info)**: si el paso 8 falla, la pista y la auditoría del paso 7 quedan y el clic cuenta; aceptado por el ADR. |
| revisión (h), 2026-10-15 | géneros: `get_genre_tracks`, `_genre_song_rows`, `GenreKey`, `fetch_genre`, la ruta `get_genre` contra §3.1.3 y D-151 | PASS con hallazgos | Confirmado: estante por estructura; `params` constantes; género validado antes del limitador y del proveedor; forma rota ⇒ `UpstreamChanged` ⇒ 200 `unavailable`; topes y `fullmatch`; filtro de S13 y orden del proveedor; una canción del servidor sale como propia; mismo limitador; sin conexión retenida. **1 (baja)**: el docstring de `external_pages.py` dice que el género no va a ningún registro, pero los avisos del proveedor lo llevan (`what=get_genre_tracks[rock]`). **Decidido**: el género **no es dato sensible** (tres categorías públicas, misma decisión que en la línea de acceso); se corrige la frase, no el registro. **2 (info)**: el estante es el primer carrusel de filas de lista; como mucho saldría una página vacía con `ok`. Se acepta. **3 (info)**: el filtro de la búsqueda no mira `playabilityStatus`; el Download sí lo comprueba (`plan_materialization`, D-153), que es donde importa. Se acepta. |
| revisión (i), 2026-10-15 | cliente: Download externo (`9294f71`), «Needs your pick» (`dbf7cb0`, `3ed2758`), página de género (`66cd207`) contra §3.1.2, §3.1.4 y ADR-0020 §4.1.6 | PASS con hallazgos | **M1 (media, aislamiento)**: `externalDownloadControllerProvider` no se borra al cerrar sesión (`session_controller.dart`, `_clearUserScopedState`): quien entra después en el mismo dispositivo ve las descargas pedidas por el anterior y no puede pedirlas. **Decidido**: invalidarlo al cerrar sesión, con `ref.mounted` antes de escribir una respuesta en vuelo. **B1**: tras el éxito, la fila externa de escritorio vuelve a pintar el corazón «Like» muerto. **Decidido**: la fila externa no pinta nunca el corazón. **B2**: la fila externa ofrece Download sin el permiso `downloads.request`. **Decidido**: solo con el permiso, como el catálogo. **B3**: «Needs your pick» pinta «se identificó sola» para `dismissed` y `resolved_manual`. **Decidido**: un mensaje propio para cada uno. **B4**: si falla la recarga tras el 409, se pierde el motivo y la versión ocupada sigue pulsable. **Decidido**: se conserva el mensaje del 409 y la versión ocupada sale de la lista aunque la recarga falle. Dos piezas de cliente: M1+B1; B2+B3+B4. |
| revisión (j), 2026-10-15 | alta: `materialization.py`, `search_result_materialization.py`, `search_result_audit.py` contra ADR-0020 §1, §1.1, §4.2.2, §4.3, §5.2, §6.2 | PASS con hallazgos | Confirmado punto por punto: orden de la transacción, paso 6 sin `DELETE` y con una sola reutilización, auditoría estricta en la misma transacción, reloj de la base y ventana de 24 h, R0 sin escrituras, RS `matched_manual`, D-153, UUIDv4, sin red dentro. **1 (bajo)**: sin techo de duración, un vídeo de ≥ 24,8 días desborda `Integer` y responde 503 «base no disponible» con reintento eterno. **Decidido**: techo de **24 h** en `plan_materialization`, rechazado con `video_duration_missing` (texto: sin duración válida); sin código nuevo para el cliente. **2 (info)**: `except SQLAlchemyError` convierte también errores de programación en 503; mismo patrón que el resto; **se acepta**. **3 (info)**: el `VariantDescriptor` va fijo (`original`) porque aún no hay extractor de variante; **línea de revisión en ADR-0020** para que M11 lo recoja. |
| revisión (k), 2026-10-15 | proveedor: `get_song_details`, `_call_click`, `_submit_and_wait` contra ADR-0020 §1.1 y §6.1 | PASS con hallazgos | Confirmado: ningún camino libera un permiso dos veces ni lo pierde (cancelación en cada espera, entre `submit` y el callback, timeout del `shield`, callback con el bucle cerrado); el refactor no cambia `_call`; traducción desconfiada. **H1 (media)**: un vídeo desconocido o retirado. **Medido el 2026-10-15** con red real (`aaaaaaaaaaa`, `zzzzzzzzzzz`, `dQw4w9WgXc0`): `get_song` devuelve **solo** `playabilityStatus = {status: ERROR, reason: Video unavailable}`, **sin** `videoDetails`; hoy eso da `UpstreamChanged` (se registra como integración rota) y el usuario ve `provider_unavailable`. **Decidido**: sin `videoDetails` pero con `playabilityStatus` legible, `get_song_details` devuelve un `SongDetails` con ese estado y el resto a `None`, y `plan_materialization` lo rechaza con `video_not_official` (422, sin escribir), que es el código de «estado de reproducción distinto de OK»; sin ninguno de los dos, sigue siendo `UpstreamChanged`. Pieza de servidor. **H2 (baja)**: un `video_id` mal formado en el proveedor da `UpstreamChanged`; la ruta ya valida antes; se acepta. **H3 (baja)**: un `CancelledError` al apagar, igual que `_call`; se acepta. |
| auditoría (Download + re-cierre + géneros), 2026-10-15 | `search_result_download.py`, `search_result_click.py`, la materialización y su auditoría, `get_song_details`; re-cierre de `047a3b4` y `96b3772`; géneros | PASS con hallazgos | Confirmado: permiso antes de todo; orden de barreras; los metadatos solo del proveedor; D-153 antes de R0; tope dentro de la transacción y repetido, una fila por clic, exceso acotado; auditoría con actor y `video_id` y nada más; ningún `created_at`; ningún log con el `video_id`; cupo correcto; los dos commits del re-cierre cierran lo que dicen; géneros PASS. **H1 (media)**: ADR-0020 §3.3 promete **el mismo código** en R0 y RS, pero un clic RS da `201 created` y uno R0 sobre un job vivo de otro usuario da `200 joined`: con un clic se sabe que **alguien** la pidió hace poco (nunca quién). **Decidido**: en **este** endpoint, `created` y `joined` se responden igual — **`202` con `result: "accepted"`** y el `download` propio —; que el progreso del job se vea después ya lo acepta §3.3. `already_in_pool` y `previous_failure_skipped` no cambian (D-83: que el audio exista no es secreto). `POST /me/downloads` no cambia. Pieza de servidor y su pieza de cliente (C6 mapea `accepted`). **H2 (baja)**: `get_song_details` no comprueba que `videoDetails.videoId` sea el pedido. **Decidido**: si difieren, `IncompleteVideoDetailsError` (misma pieza de servidor). **Informativo**: el filtro de la línea de acceso ancla en `^`; con un `root_path` futuro dejaría de tapar. **Se acepta** hoy (no se usa `root_path`) y queda dicho aquí. |
| re-cierre servidor, 2026-10-15 | `6872cba`, `76d0c93`, `076272f` | PASS con hallazgos | Confirmado: techo de 24 h sin desbordamiento posible; vídeo retirado ⇒ `video_not_official`; `videoId` distinto ⇒ `video_details_incomplete` sin perder las demás comprobaciones; `POST /me/downloads` sin cambio; en `.../search-result` R0 y RS con el mismo código y `result`. **1 (bajo)**: el `download` del 202 aún lleva el progreso del job ajeno en un R0; pendiente de la auditoría de re-cierre. **2 (bajo)**: un `OK` sin `videoDetails` daría `video_not_official` y taparía una rotura de forma. **Decidido**: ese camino solo para estados **distintos de `OK`**; `OK` sin `videoDetails` sigue siendo `UpstreamChanged`. **3 (info)**: la fila `video_duration_missing` de §3.1.4 debe decir también «más de 24 h». **Hecho**. |
| re-cierre cliente, 2026-10-15 | `04d846d`, `ab84374` | PASS con hallazgos | **M-1 (media, aislamiento)**: la generación solo sube al reconstruir, y Riverpod no reconstruye un provider invalidado sin oyentes: en escritorio (búsqueda desmontada al ir a Ajustes) la respuesta en vuelo de A se escribe en el estado de B y su aviso sale en el login. **Decidido**: la generación sube en `ref.onDispose`, síncrono al invalidar; prueba sin oyente. **B-1**: un 409 con una sola candidata y recarga fallida deja la hoja abierta vacía. **Decidido**: `settled` (`expired`) con el mensaje del 409. **B-2**: una respuesta de `choose` puede aplicarse a otra pista abierta después. **Decidido**: descartarla si cambió el `trackId`. |
| auditoría de re-cierre, 2026-10-15 | `6872cba`, `76d0c93`, `076272f`, `04d846d`, `ab84374` | PASS con hallazgos | Confirmado: el permiso sigue siendo la barrera del servidor (403); el vídeo retirado y el `videoId` distinto se rechazan antes de escribir y el `reason` del proveedor no sale ni a logs ni al cliente; techo de 24 h limpio. **C1 (baja-media)**: el `download` del 202 sigue saliendo del job compartido (estado, fase, bytes): unirse a un job ajeno en marcha da «downloading» y su porcentaje en la respuesta **inmediata**, que §3.3 dice igual. **Decidido**: en ese camino, cuerpo sintético de admisión nueva (`queued`, sin fase, 0 bytes) con los identificadores propios; el progreso real se ve después, como acepta §3.3. **H-a**: es el M-1 del re-cierre del cliente, ya en arreglo. **H-b**: `needsPickControllerProvider` tampoco se invalida al cerrar sesión. **Decidido**: invalidarlo también (misma pieza de cliente). **H-c (info)**: con `videoId` distinto, el código depende de los datos ajenos; no escribe nada; **se acepta**. **Hipótesis no verificada (409 `identity_not_confirmed` solo en R0)**: R0 solo existe si el `video_id` ya tiene `track_recording`, que es una identidad confirmada; no es alcanzable. |
| re-cierre final (revisión), 2026-10-15 | `8a3b668`, `871178d` | PASS con hallazgos | Servidor sin hallazgos: `POST /me/downloads` igual; en `.../search-result` R0 y RS dan el mismo cuerpo salvo los identificadores; vídeo retirado y `OK` sin `videoDetails` como se decidió. Cliente: `ref.onDispose` solo salta al invalidar (ninguno de los dos providers es `autoDispose`). **B-1 (baja)**: con una sola candidata, un 409 y recarga fallida, el aviso es el de `expired`, no el del 409. **Decidido**: se acepta y se corrige lo decidido antes: el mensaje de `expired` («ya no están disponibles; vuelve a pulsar Download») es correcto y dice qué hacer. **B-2 (baja)**: `start` y `_loadDossier` solo comprueban `trackId`; si tras cerrar sesión el siguiente abre **la misma** pista con una respuesta en vuelo, se le escribe la del anterior. **Decidido**: comprobar también la generación. **Aviso fantasma (baja)**: cuando `choose` descarta un resultado devuelve `false` y la pantalla avisa (y puede cerrar) sobre la pista nueva, sin comprobar `context.mounted`. **Decidido**: distinguir «descartado» de «rechazado» y no avisar ni cerrar en el primero. |
| re-cierre final (auditoría), 2026-10-15 | `8a3b668`, `871178d` | PASS con hallazgos | **C1 cerrado**: en `.../search-result` la respuesta inmediata es idéntica en R0 y RS (código, `result`, claves, valores, cabeceras, lo que pinta el cliente); los caminos que no cambian solo revelan lo público (D-83) o el historial propio. **H-a y H-b cerrados**. **C-1**: el mismo hueco que la revisión llamó B-2 (generación en `start`/`_loadDossier`); en la misma pieza. **Toast (hipótesis)**: un aviso de A puede seguir visible al entrar B. **Decidido**: descartarlo al cerrar sesión (misma pieza). **S-1 (info)**: en un R0 sobre una pista fusionada, el cuerpo lleva el `variant_key` de la pista muerta; revela una fusión (acción de administración), no actividad de otro usuario; **se acepta** hasta M24. |
| re-cierre de `32087c8` (revisión y auditoría), 2026-10-15 | `32087c8` | PASS con hallazgos | Revisión: el `null` de `choose` lo trata bien su único llamador; la generación solo sube al cerrar sesión o cambiar de servidor; `dismiss()` no se come avisos del usuario nuevo; ningún `context` tras `await` sin `mounted`. Auditoría: C-1 y el aviso cerrados también sin oyentes; **ningún provider con datos por usuario sobrevive al cierre de sesión** (los que no están en `_clearUserScopedState` se vacían solos escuchando la sesión). **Hallazgos, todos anteriores a M7 y de gravedad baja o informativa — se aceptan y se anotan en `docs/improvements.md` §21**: un aviso de fallo que no sale si se cierra la hoja durante `choose`; un aviso genérico si `start` descarta una respuesta; el aviso de una descarga del catálogo con el título de la canción del usuario anterior si la sesión muere con la petición en vuelo y la ficha sigue montada; cargas del catálogo en vuelo que escriben tras el cierre (catálogo de la instancia, no datos privados); `adminControllerProvider` sin invalidar (hoy datos de prueba). |

| revisión (l), 2026-10-15 | servidor sin revisar hasta hoy: `get_artist`, `_require_browse_id`, las rutas de álbum y artista externos, `_compose_tracks`, migraciones `0020` y `0021` | PASS con hallazgos | Confirmado: `browse_id` con `fullmatch` y prefijo en la ruta antes del limitador y del proveedor; degradación sin 404 ni 429; sin escrituras; `0020` comprueba antes de tocar y su downgrade restaura; el `CASE` de `0021` y su downgrade. **1 (baja)**: `search_albums` no filtra los `browse_id` de álbum por el patrón, así que uno raro llegaría a `get_album` (rechazo) y al cliente (422). **Decidido**: filtrarlos en la traducción, como ya hace la página de artista. **2 (baja)**: una pista borrada entre dos consultas desaparece de la página en vez de salir como externa. **Se acepta**. |
| revisión (m), 2026-10-15 | cliente sin revisar hasta hoy: `external_page_repository.dart`, `external_page_providers.dart`, `external_album_screen.dart`, `external_artist_screen.dart`, la capa de datos de las búsquedas recientes | PASS con hallazgos | **B1 (baja)**: el cliente acepta `MPREb_` con hasta 58 caracteres, el servidor 32. **Decidido**: igualarlo. **B2 (baja)**: dos borrados optimistas solapados se pisan al revertir. **Decidido**: al fallar, `load()` en vez de restaurar la copia. **Pendiente de medir**: si la fila externa pide artwork a la red con el `video_id` (D-143 dice sin artwork). |
| auditoría (§5.1 punto 2 y `0020`), 2026-10-15 | la frontera del `browse_id`; el procedimiento de limpieza de `0020` | PASS con hallazgos | **§5.1 punto 2 cumplido**: la misma regla con `fullmatch` en ruta y proveedor, 422 antes del limitador y del proveedor, ninguna codificación llega al proveedor, el `browse_id` no va a registros propios y queda tapado en la línea de acceso. El procedimiento de `0020` exige de hecho el rol de migración (`app` no tiene `DELETE`) y no arrastra identidades. **P1-1 (baja)**: el manejador de excepciones no controladas registra la ruta en claro (`error_handlers.py:~291`): una página externa que falle deja el `browse_id` en el log. **Decidido**: tapar ahí la ruta con la misma sustitución. **P2-1/P2-2/P2-3 (bajas)**: el procedimiento de limpieza de `0020` depende de que el operador no se equivoque y no dice que se paren `api` y `worker`, que se repite por cada fila sobrante ni que se deje constancia. **Decidido**: `DELETE` con guarda (id, `video_id`, `track_id` y sin audio), parar `api` y `worker`, `ROLLBACK` si no es `DELETE 1`, por cada fila, y apuntar qué se borró y por qué. **P1-2**: el ancla `^` con un `root_path` futuro; **se acepta**. |
| re-cierre de `da8304f` y `26d0d3e` (revisión y auditoría), 2026-10-15 | `da8304f`, `26d0d3e` | PASS con hallazgos | Los cuatro puntos cerrados: `browse_id` tapado también en el manejador de excepciones (misma función que la línea de acceso), `search_albums` filtra por patrón, cliente y servidor con el mismo tope, `DELETE` con guarda que no puede borrar audio ni más de una fila. **Revisión H1 (regresión sin conexión)**: tras cambiar a `load()`, si la lista tampoco llega se quedaba la optimista. **Hecho** (`a5fb635`): vuelve la copia anterior; rojo visto. **Auditoría H1 (info)**: con `%2F` se registraba el resto de la ruta tras el marcador. **Decidido**: tapar todo lo que va detrás del prefijo. **H3 (info)**: variables psql sin comillas en el docstring de `0020`, `ROLLBACK`/`COMMIT` como secuencia, y faltaba revisar los `acquisition_job` pendientes de la pista perdedora. **Decidido**: corregir el texto. **H2 (baja, hipótesis)**: `logger.exception` adjunta mensajes de excepciones encadenadas que podrían llevar el `browse_id` o la consulta; no se encontró ningún camino que lo dispare (los mensajes propios no los llevan y `ProviderError` se mapea antes). **Se acepta** y queda dicho aquí. |
| re-cierre de `a5fb635` y `b3af305` (revisión y auditoría), 2026-10-15 | `a5fb635`, `b3af305` | revisión FAIL, auditoría PASS | **Revisión, media**: con dos borrados solapados sin red, reponer la copia entera de B borraba de la pantalla la `a` cuyo borrado había fallado. **Hecho** (`45ec1c1`): cada operación fallida reinserta sobre el estado actual solo lo que quitó; rojo visto. **Ambas, baja**: `.` sin `DOTALL` dejaba en el log de excepciones lo que sigue a un salto de línea decodificado. **Hecho** (`9a82036`, rojo visto). **Auditoría, baja**: el paso «cancelar los jobs de la perdedora» de `0020` no decía cómo. **Hecho** (`9a82036`): sentencia literal con guarda, igual que `_MARK_CANCELLED_SQL` del worker. |
| re-cierre de `45ec1c1` y `9a82036` (revisión y auditoría), 2026-10-15 | `45ec1c1`, `9a82036` | PASS las dos | Confirmado: `clear()` y `remove()` solapados quedan completos en los dos órdenes; la generación sigue impidiendo escribir en la sesión de otro usuario; el `UPDATE` de `0020` solo toca jobs vivos de la pista perdedora y cumple los CHECK de `0016`; el regex cierra el salto sin abrir otra vía. **Se aceptan, anotados en `docs/improvements.md` §21 (6 y 7)**: una entrada de recientes puede reaparecer si un `clear()` llegó al servidor mientras otro borrado falla con la lista caída (cosmético, lo corrige la siguiente carga); falta prueba fija de `clear()`+`remove()` solapados (verificado a mano); el procedimiento de `0020` deja los `job_requester` vivos sobre un job `cancelled` (a propósito: cancelar es decisión del usuario; mismo precedente que un job `failed`) y no escribe `job_event`. |

**Estado del gate (2026-10-15):** tras la vuelta (l), (m) y la auditoría de §5.1 punto 2 —que cubren lo que no se había revisado por su nombre—, todo el diff de M7 tiene revisión y auditoría; todo lo escrito después de cada revisión ha vuelto a pasar por las dos; no queda ningún hallazgo abierto sin decisión. **Listo para el paquete de prueba del owner.** Actualizado el mismo día tras las tres últimas vueltas de re-cierre (hasta `45ec1c1` y `9a82036`, PASS las dos): el árbol que se entrega es el revisado. Imagen de Docker reconstruida con `9a82036`, migraciones en `0022_catalog_insert_grant` en la base de desarrollo, y prueba rápida contra la api viva (búsqueda con YouTube Music `ok`, página de artista externo, Rock con 50 filas). Paquete: `docs/specifications/m7-owner-test-package.md`.

| informe | alcance | veredicto | hallazgos y decisión |
|---|---|---|---|
| revisión y auditoría del runtime de JS, 2026-10-15 | `cf85aae` (Deno y `yt-dlp-ejs` con hash en la imagen) | PASS las dos | Con Deno el JS de YouTube corre sin red, ficheros ni entorno. L-1 (`--only-binary :all:`), L-2 (`--ignore-config --no-remote-components`) y L-3 (Deno siempre de la imagen) **hechos** en `fc991fb` y `b642af9`. |
| revisión del actualizador y de D-161, 2026-10-15 | `cf85aae..af0a9f0` | FAIL (H1) | **H1 (alta)**: el interruptor no llegaba al contenedor. **M1**: una descarga cancelada congelaba la fila. **M2**: el lock se soltaba al apagar con pip aún escribiendo. **B1** fallo de `switch_to` sin auditoría; **B3** 401/403 sondeaban sin fin. **Hechos** (`3429644`, `f0502e5`, `5fc0380`). B2 y B4 se aceptan (B4 resuelto de paso en `39f279d`). |
| auditoría del actualizador y de D-161, 2026-10-15 | `cf85aae..af0a9f0` | PASS con observaciones | **M-1**: una versión retirada de PyPI se quedaba activa ⇒ `retired_yanked` (`39f279d`). **L-1**: `current` sin validar daba persistencia ⇒ `valid_current_dir` (`788540a`). L-2, L-3, I-1 y el tope del sondeo **hechos** (`3429644`, `5fc0380`, `0ec627e`). |
| re-revisión y re-auditoría, 2026-10-15 | `af0a9f0..5fc0380` | PASS las dos | Medido además en el worker real: el id de humo vacío abortaba la pasada ⇒ **hecho** (`2fb0861`). Restos (limpieza tras conmutar, binario inexistente, aviso repetido, directorio viejo, plazo de PyPI no efectivo, `remove_incomplete` borrando el destino de `current`, ruta sin resolver, cancelación del bucle) **hechos** en `aba7255` y `a437ba5`. |
| re-cierre final (revisión y auditoría), 2026-10-15 | `5fc0380..a437ba5` | PASS las dos | Restos de gravedad baja o informativos **aceptados** y anotados en `docs/improvements.md` §22. |

| revisión y auditoría de los dos defectos de Windows, 2026-10-15 | `394a04d..6752d48` (recarga al terminar una descarga, D-161; ADR-0021 y D-162) | PASS las dos | Revisión **M1** (recargas sin agrupar gastaban el limitador), **L1** (dos recargas solapadas), **L2** (error no Dio sin capturar); auditoría **L1** (una recarga silenciosa no `ok` vaciaba la página). **Hechos** en `33d369a`; formato en `1480f65`. |
| re-cierre de las recargas, 2026-10-15 | `6752d48..1480f65` | PASS las dos | Restos de gravedad baja **aceptados** y anotados en `docs/improvements.md` §23. |

**M7 APROBADO por el owner el 2026-10-15** sobre `9d9f772` (cierre en `docs/quality/milestones.md`).

**Estado del gate (2026-10-15, tras los dos defectos de Windows):** el árbol que se entrega es `e413573`, revisado y auditado entero. Medido: servidor 1618 (unitarias y arquitectura), cliente 1158 sobre `e413573`; integración 808 sobre `be5632c` (después sólo cambios de formato; las pruebas de ADR-0021 repetidas en verde sobre el final). Contra la api viva: *Thunderstruck* sale como tuya en *The Razors Edge*.

**Estado del gate actualizado (2026-10-15, tras D-160 y D-161):** el árbol que se entrega es `a437ba5` más documentación, revisado y auditado entero. Medido sobre él: unitarias y arquitectura 1586, integración 806, cliente 1142; worker reconstruido, pasada real «sin novedades» y una instalación forzada en un directorio de prueba con el código final (instaló, pasó el humo, conmutó y se borró).
| revisión (e), 2026-10-15 | identidad: `choose`, `read`, `mark_occupied_at_read`, `_dossier_body` contra ADR-0020 §4.1.4 y §4.1.6.3 | PASS con hallazgos | **1 (media)**: una descartada por un **filtro** cuyo vídeo pasa después a ser de otra pista se sigue ofreciendo como elegible a mano (CR-2): el cliente la pinta pulsable y cada toque da 409, en bucle mientras queden otros elegibles. `mark_occupied_at_read` solo marca filas sin motivo. **Decidido**: al leer, **toda** fila ocupada —tenga o no motivo de filtro— sale con `taken_by_other_track`; se pierde su motivo de filtro **en la respuesta** (no en la base), porque §4.1.4 manda que lo ocupado llegue siempre por el mismo sitio y con el mismo valor. Línea de revisión en el ADR. **2 (baja, escala)**: `occupied_video_ids` lee **todo** `track_recording` en cada GET del expediente y cada `choose`, y el GET no tiene límite. **Decidido**: en `read` y `choose` se acota a los `video_id` del expediente (`= ANY(:ids)`); en `request` sigue global (los candidatos no se conocen antes del proveedor, §4.1.3). **3 (info)**: el 409 puede traer `resolved_manual` o `dismissed` si otra petición resolvió entre medias; es el estado real y el cliente ya trata como `settled` todo lo que no es `needs_choice`. Una pieza de servidor tras S9 para 1 y 2. |
| revisión (d), 2026-10-15 | identidad: `request`, `_write_dossier`, `_save_only`, `_write_auto` contra ADR-0020 §4.1.3 | PASS con hallazgos | Confirmado punto por punto: un savepoint por intento, recálculo sin proveedor, como mucho dos intentos, la rama forzada nunca llama a `record_confirmed_match`, auditoría solo si `asserted`, ningún estado intermedio, `expired` guardado por `state`, ningún 5xx por el choque de `video_id`. **1 y 2 (bajos, anteriores a M7)**: un `RESOLVED_AUTO` guardado aunque otra afirmación de más precedencia ganara entre medias, y un 503 en la carrera del índice de pendientes. **Decidido**: no se arreglan en M7 (no los introduce M7); anotados en `docs/improvements.md` §20. **4 (info)**: un `decide(...)` calculado y sin usar tras el segundo choque (`service.py:~448`). **Decidido**: quitarlo en la pieza de arreglos de (e). |
| revisión (f), 2026-10-15 | identidad: `resolver.py` (`rank_candidates`, `decide`, `_passes_guard`, `_wins_clearly`, `_rank`), `models.py`, `store.save` contra ADR-0020 §4.1.2 y §4.1.3 | PASS con hallazgos | Confirmado: con `occupied` vacío, idéntico a M11 (el `abs()` no cambia nada porque `_sort_key` ordena por puntuación); la guarda mira todos los de encima y solo el inmediato de debajo; atajos conservados; los descartados por filtro nunca entran en `ranked`; `NO_CANDIDATES` cumple `Resolution.__post_init__`; nadie depende de `rank == 0`. **Baja (documentación)**: el docstring de `tests/integration/test_matching_store.py:~232` dice que el `rank` identifica al elegido. **Decidido**: corregirlo en la pieza de arreglos de (e) a la regla actual (lo identifica `chosen_video_id`; sin ocupados queda en 0). |
| auditoría (identidad + re-cierre), 2026-10-15 | `0022` (§5.1 punto 8), el 409 y el motivo sintético (qué, nunca quién), logs; re-cierre de `ec69e5c`, `5acb143`, `db99bdd`, `c43057c` | PASS con hallazgos | Confirmado: `0022` concede solo `INSERT` (la prueba que lo demuestra es `test_migrations.py::test_0022_la_aplicacion_inserta_pero_no_actualiza_ni_borra_catalogo`); ningún otro `GRANT` de M7 amplía nada; el 409 lleva solo `state`; el motivo sintético solo revela que alguna pista tiene el vídeo; los cuatro arreglos cierran lo que dicen. **Hueco de prueba**: tras el downgrade de `0022` solo se comprueba `artist`. **Decidido**: comprobar las tres tablas (pieza de arreglos de (e)). **A (baja)**: el `browse_id` va en la **ruta** de las páginas externas y la línea de acceso la conserva, así que el log guarda qué álbum o artista abrió cada IP; es la misma actividad personal que `q`, que sí se tapa. **Decidido**: tapar también el último segmento de `/api/v1/external/(albums|artists)/` en el filtro de acceso (misma pieza). **B (info)**: el tope de cuerpo no corta si la respuesta ya empezó; hoy ninguna ruta lo hace. **Se acepta** y queda dicho aquí. **Hipótesis**: el `INSERT` sobre el catálogo permite llenarlo por materialización; es el diseño, y el clic de Download (S18) lleva su limitador de ≤10/min, un clic en vuelo por usuario y el tope diario de 100 (D-154): la auditoría del tramo de Download lo comprobará. |

**Estado de los arreglos** (se va actualizando): revisión (a) **M1 cerrado** (la pista del proveedor que es tuya va al final de «On your server», una vez; rojo visto). Revisión (b) **1 cerrado a medias, con el motivo**: `own_last_attempt_failed` sale ahora de la misma fuente que la biblioteca, pero con el criterio de «On your server» no hay ninguna fila de búsqueda en que cambie la disponibilidad (audio `available` o job vivo ganan antes en la escalera), así que es una protección y no un fallo visto en rojo; `has_own_pending_pick` sigue en `False` **también en la biblioteca**, que no tiene fuente todavía (llegará con «Needs your pick», C8). Revisión (c) **M1, M2, B1, B2, B3 y B4 cerrados**. **Cerrados también** (2026-10-14): B1 de (a) e HIP-1 (`5acb143`), H1/H2 (`db99bdd`), H3 (`c43057c`) y los dos comentarios. **Todo el tramo de búsqueda queda sin hallazgos abiertos.** Por `.claude/rules/milestone-gates.md`, los commits de arreglos (`ec69e5c`, `5acb143`, `db99bdd`, `c43057c` en el servidor; `81f838f`, `cb1e2e6`, `0174323` en el cliente) **vuelven a revisión y auditoría** antes del paquete de prueba: es el re-cierre, solo sobre ese diff.

### 5.3 Dónde se quedó el trabajo (pausa del 2026-10-14, a petición del owner)

**Hecho y comitado:** todo el tramo de búsqueda (S8, S10–S14, S19–S22; C1–C5, C9–C11; T1, T2, T9, T10), con su revisión y auditoría y todos sus hallazgos cerrados; S1 completo (`0020` índice único, `0021` CHECK del motivo nuevo, `0022` `GRANT INSERT`); S2 completo; S3; **S4 primera mitad** (`2975b2c`). La fuga de conexiones de la batería, arreglada (`3da72c4`).

**Actualizado el 2026-10-15:** S4, S5, C8, T3 y T4 hechos (`da8db9c`…`b929376`). **Reordenado:** los géneros (S9 → S15 → T8) van **antes** que el clic de Download, porque desbloquean C7 y el cliente estaría parado las cinco piezas del Download. La revisión y la auditoría del tramo de identidad, en paralelo con S9.

**Siguiente, en este orden:**
1. **S4 segunda mitad**: los dos intentos con savepoint propio ante `VideoIdTakenByOtherTrackError` (ADR-0020 §4.1.3, «La carrera», puntos 1-6). Hasta entonces ese error sale como 500 en `request`.
2. **S5**: `choose` y las lecturas del expediente (§4.1.4). Desbloquea **C8**.
3. **T3** y **T4** (integración de `request` y de `choose`).
4. Tramo del clic de Download: S6 → S7 → S16 → S17 → T5 → S18 → T6 → T7. Desbloquea **C6** (que enruta Download por su propio contrato y **nunca** por `handleTrackAction`, hallazgo B5).
5. Géneros: S9 → S15 → T8. Desbloquea **C7**.
6. **Re-cierre** de revisión y auditoría sobre todo lo escrito después de la revisión del tramo de búsqueda (§5.2), y revisión y auditoría del resto del diff; lista de §5.1 nombrada punto por punto.
7. Reconstruir la imagen de Docker (`api` y `worker`) y preparar el paquete de prueba del owner. Desviaciones que enseñarle: el aviso de «externa no disponible» (texto propio), la × que sustituye al chevron en las recientes de escritorio, y la línea vacía bajo el nombre en la página de artista externa sin oyentes mensuales.

## 6. Preguntas abiertas para el owner

### D-148 · Qué guardan las búsquedas recientes, cuántas, y cómo se borran — [Spotify]

Decidido ya: entran, guardadas en el servidor, privadas por usuario y
sincronizadas (D-148). Abierto: **qué es una búsqueda reciente**. Las fuentes de
`docs/discovery/search-ux-research.md` (Q3) **se contradicen**:

- **Spotify, versión antigua** (moderadores de la comunidad, ~2023-2024; solo
  por el resumen del buscador): la lista «Recent searches» guarda **elementos
  tocados o reproducidos** (canciones, artistas), no lo escrito; es **por
  dispositivo**; en móvil, «Clear recent searches» borra todas, y en escritorio
  se quita una con clic derecho.
- **Spotify, 2025** (Idea Exchange, idea marcada implementada el 24-07-2025;
  solo por el resumen): un historial de **términos escritos** usado por el
  autocompletado, **sincronizado** entre dispositivos, que se borra **uno a
  uno** deslizando.
- **Apple Music** (ayuda oficial): guarda **elementos** (canción, artista,
  álbum). Borrado: «Clear» para todas; según una guía de 2016, no una a una.
- **Cuántas:** ninguna fuente da una cifra (el «50» de la ayuda de Spotify es
  de canciones escuchadas, no de búsquedas).
- **No averiguado:** si en Spotify 2026 son una lista o dos; si Apple Music
  sincroniza; YouTube Music no se buscó.

Lo único con fuente oficial es lo de Apple Music: **elementos**. D-148 eligió
sincronizar, que en Spotify solo aparece en la lectura de **términos**.

**Resuelta el 2026-10-14** (`open-questions.md`, cierre de D-148): texto escrito, las 10 últimas sin duplicar, borrado una a una y todas, y se guarda al actuar sobre un resultado o al pulsar Intro. **S19, T9 y C9 ya pueden empezar.** Lo que sigue es el planteamiento original:

**Recomendación (ya cumplida): no empezar S19, T9 ni C9 hasta resolverla.** El modelo de
datos (elemento con referencia a una pista, artista o álbum —que además tendría
que respetar la ocultación de ADR-0020 §3— frente a texto libre), el tope y el
borrado cambian la tabla, la migración y la pantalla; empezar antes es rehacer.
Como son datos privados nuevos, la pieza pasa por auditoría (borrado con la
cuenta, M5b) cuando se decida.

### Ya decididas

- Q1 Catalogue → **D-141**. Q2 chips → **D-145**. Q3 recientes entran →
  **D-148** (queda lo de arriba). Q4 géneros → **D-151** (sustituye a D-147).
  Q5 deduplicación → **D-149**, y su subpregunta de privacidad → **D-150**.
  Q6 identidad del clic → **D-142** y **ADR-0020**. Q7 al teclear → **D-146**.
  Q8 artwork → **D-143**. Q9 Postgres → **D-144** (`pg_trgm` con GIN).
- Una entrega o dos → **D-144**. Versión ocupada en el matching → **D-152**.
  Solo vídeos oficiales → **D-153**. Tope diario → **D-154**.
- Huecos que **no** son preguntas de §6 pero tampoco están decididos: §4.1.
