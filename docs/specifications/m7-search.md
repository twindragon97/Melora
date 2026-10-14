# M7 — Búsqueda

> Estado: **plan**, escrito el 2026-10-14. **No abre implementación**: §6 tiene
> preguntas para el owner que deciden el alcance.
> Decisiones que lo fijan: **D-32** (YouTube Music es la fuente de búsqueda y
> metadatos, detrás de un proveedor abstracto), **D-08** y **D-83** (la fila
> proyecta disponibilidad por usuario), **D-38** y **D-41** (metadatos y artwork
> sin audio), **D-59** (TTL del artwork de búsqueda), **D-09** (tocar una pista
> no disponible), **D-127** (la pantalla actual es atrezo).
> Depende de: M6 (catálogo, aprobado), M11 (proveedor de YouTube Music y
> matching, aprobado), M13 (descarga, aprobada).

## 1. Lo que el Discovery midió, y cambia el encargo

### 1.1 La pantalla ya existe; lo que no existe es su fuente

Inventario (`docs/discovery/feature-matrix.md`), usado tal cual:

| CAP | Elemento | Clasificación |
|---|---|---|
| CAP-031 | Campo de búsqueda (hoy consulta fija «thunderstruck», no se escribe) | `missing backend contract` |
| CAP-032 | Chips All/Songs/Artists/Albums. **No hay diseño de resultados de artistas ni de álbumes**; en móvil no hacen nada | `ambiguous` |
| CAP-033 | Recent searches | `missing backend contract` |
| CAP-034 | Browse: Rock, Metal, Classics, Live, Acoustic, Your mix (abren `playlist`) | `ambiguous` |
| CAP-035 | Sección «On your server» (tocar fila reproduce) | `missing backend contract` |
| CAP-036 | Sección «Not on your server yet» + Download | `missing backend contract` |
| CAP-037 | ✕ limpiar, vuelve a reposo | `clear` |
| CAP-014 | Escritorio: búsqueda global en la barra de título, ⌘K da foco | `clear` |
| CAP-047 | Descargas vacía → «Find music» abre `search` | `clear` |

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
| `duration_of(video_id)` | — | duración |

**No hay `search_artists`**, ni ningún dato de artwork en los tipos. El chip
Artists no tiene backend externo hoy; Albums sí tiene medio camino.

`CandidateTrack` es un **candidato, no una identidad** (D-84, docstring del
tipo). Eso importa en §1.3.

### 1.3 Download no puede reutilizar M13 tal como está para un resultado externo

`POST /api/v1/me/downloads` (`interfaces/http/routes/downloads.py:284`) recibe
un **`track_id` de Melora** y `AcquisitionService.ensure_playable` rechaza con
`TrackIdentityNotConfirmedError` (`acquisition/service.py:90`) toda pista sin
mapeo confirmado en `track_recording` (ADR-0001 §5.1, ADR-0005 §3: «un
`CandidateMatch` no puede entrar en el pipeline»).

Un resultado de «Not on your server yet» es un `video_id` de YouTube Music que
**no existe en el catálogo**. Para que Download reutilice M13 —y el plan exige
reutilizarlo, no abrir otro camino— hace falta un paso previo:
**materializar** el resultado en el catálogo compartido (artista, álbum, pista)
con identidad confirmada, y sólo entonces pedir la descarga por `track_id`.
Ese paso no existe y su regla de identidad es una pregunta (§6, Q6).

### 1.4 La mitad local no tiene búsqueda de texto, pero sí las extensiones

M6 dejó lectura pura (`/api/v1/artists`, `/artists/{id}`, `/albums/{id}`;
`implementation-plan.md` §8 punto 2: «sin ranking ni consulta de texto»). Hay
columnas normalizadas (`name_normalized`, índice `ix_artist_name_normalized_id`
de la migración `0006`) y la normalización vive en Python
(`catalog/normalization.py`: `normalize_title`, `normalize_name`).

**`pg_trgm` y `unaccent` ya están instaladas**: migración
`MeloraServer/src/melora/migrations/versions/0001_initial_extensions.py`, y
**decididas en ADR-0004** (§«Búsqueda difusa indexada»: sostienen el nivel R2
de ADR-0001, buscar en el catálogo local antes de ir al proveedor) y citadas en
ADR-0010 («búsqueda con `pg_trgm`»). Ningún código las usa todavía; tampoco hay
índice GIN de trigramas. `tsvector` **no** está decidido.

La proyección por usuario de la fila ya existe: `derive_row_availability` en
`routes/catalog.py`.

### 1.5 El artwork es `null` en todo el contrato

`routes/catalog.py` devuelve `"artwork": None` en todas las respuestas (sin
tabla de artwork, M6 §8). D-41 exige que **las imágenes las sirva
MeloraServer** y que el cliente no pida a YouTube Music. Los resultados
externos traen miniaturas del proveedor que hoy ni se traducen. Ver Q8.

## 2. Qué entra y qué no

**Entra** (sujeto a §6):

- Consulta de texto real desde el campo (CAP-031), en móvil y escritorio, con
  ✕ (CAP-037), ⌘K (CAP-014) y «Find music» (CAP-047), que ya navegan.
- Sección **«On your server»** (CAP-035): pistas del catálogo compartido que
  coinciden, con la disponibilidad **proyectada por usuario** (D-08, D-83: una
  descarga ajena en curso se ve como `NOT_AVAILABLE`), y tocar reproduce o
  sigue D-09.
- Sección **«Not on your server yet»** (CAP-036): resultados de YouTube Music
  vía `MusicCatalogProvider`, con **Download que acaba en M13**
  (`POST /me/downloads`), pasando antes por la materialización de §1.3.
- La fila de resultado con la **forma** que admite like sin audio (D-38): una
  pista materializada es una entidad canónica con `track_id`, aunque no tenga
  audio.
- La decisión sobre la entrada **Catalogue** de la Biblioteca (Q1).

**Fuera, y por qué:**

- **Likes** (M10, no hecho). «Admitir like sin audio» es la **forma** de la
  entidad que devuelve la búsqueda, no la función: el corazón de la fila no
  hace nada nuevo en M7.
- **Descarga en lote** (M14), y cola y progreso de descargas (M15, M16): M7
  pide **una** pista con la ruta de M13 que ya existe.
- **Biblioteca privada** (M8) y **playlists** (M9): nada de guardar resultados
  en la biblioteca ni en listas.
- **Mixes** (D-13): el tile «Your mix» de Browse depende de Last.fm y del
  motor de recomendación.
- **Reabrir D-32**: Spotify no busca; sólo importa por URL.
- Lo que YouTube Music no dé de forma fiable **no se inventa** (D-32).

## 3. Piezas, una por encargo

Orden de dependencia. **S** = servidor (`server-engineer`), **C** = cliente
(`flutter-client-engineer`), **T** = integración (`test-verifier`). Cada pieza
de implementación lleva sus pruebas unitarias; las de integración son pieza
aparte (`.claude/rules/agent-boundaries.md`). Las piezas marcadas *(Q#)*
cambian o desaparecen según la respuesta del owner.

| # | Pieza | Lado | Agente |
|---|---|---|---|
| P1 | **Búsqueda local**: consulta de texto sobre pistas del catálogo (título, artista, álbum) con la técnica que fije **Q9**, y proyección por usuario (`derive_row_availability`). Si hace falta índice GIN de trigramas, su migración va en esta pieza | S | `server-engineer` |
| P2 | Integración de P1 contra `melora_ci`: coincidencias, acentos/mayúsculas, proyección `DOWNLOADING` ajeno → `NOT_AVAILABLE` (D-83) | T | `test-verifier` |
| P3 | **Búsqueda externa**: servicio que llama a `MusicCatalogProvider.search_tracks` y traduce a filas de «Not on your server yet»; **excluye** los `video_id` que ya tienen `track_recording` confirmado (pasan a «On your server», Q5); límite por minuto por usuario con el patrón de `RefreshSessionRateLimiter`; fallo del proveedor degrada sólo esta sección | S | `server-engineer` |
| P4 | **Endpoint de búsqueda**: `GET /api/v1/search?q=` que compone P1 + P3 en dos secciones. Si P3 falla, la respuesta sigue siendo `200` con la sección local y un indicador de sección externa no disponible | S | `server-engineer` |
| P5 | Integración de P3+P4 con un proveedor doble (sin red): dedupe entre secciones, degradación, límite de ritmo, aislamiento por usuario | T | `test-verifier` |
| P6 | **Materializar un resultado externo** en el catálogo compartido con identidad confirmada, idempotente por `video_id` (dos usuarios a la vez → una pista). Regla de identidad según **Q6**; **bloqueada por su ADR** | S | `server-engineer` |
| P7 | Integración de P6 + `POST /me/downloads`: materializar → descargar → `already_in_pool` / `joined` / `created` como en M13; concurrencia de dos usuarios sobre el mismo `video_id` | T | `test-verifier` |
| P8 | Cliente: repositorio y controlador de búsqueda contra P4 (debounce, cancelación de la consulta anterior), sin tocar pantallas | C | `flutter-client-engineer` |
| P9 | Cliente: `search_screen.dart` y `desktop_search_screen.dart` pintan las dos secciones desde P8; estados vacío, cargando, error de la sección externa | C | `flutter-client-engineer` |
| P10 | Cliente: Download de «Not on your server yet» → P6 → ruta de descarga de M13 que el cliente ya tiene; la fila pasa a la sección local al terminar | C | `flutter-client-engineer` |
| P11 | Cliente: entrada **Catalogue** según **Q1** (sustituir o conservar) | C | `flutter-client-engineer` |
| P12 *(Q2)* | Chips Songs/Albums/Artists con lo que decida el owner | S + C, dos encargos | ambos |
| P13 *(Q3)* | Búsquedas recientes privadas por usuario: tabla, migración, endpoints, cliente | S, luego C | ambos |
| P14 *(Q4)* | Browse por géneros | — | a definir |
| P15 *(Q8)* | Artwork de resultados servido por MeloraServer (D-41, D-59) | S, luego C | ambos |
| P16 | Revisión + auditoría sobre el diff, verificación extremo a extremo y paquete de prueba del owner (`.claude/rules/milestone-gates.md`) | — | `code-reviewer` ∥ `security-auditor`, luego yo + owner |

**Las delicadas son P6 y P3.** P6 porque es la primera vez que un usuario crea
filas del catálogo compartido desde la interfaz (identidad y privacidad, §4.4).
P3 porque es la primera vez que una acción de teclado del usuario llega a
YouTube Music (ritmo, §4.1).

## 4. Riesgos ya medidos que estas piezas deben respetar

1. **El proveedor está acotado a propósito, y la búsqueda al teclear lo
   satura.** `YouTubeMusicCatalogProvider` usa un executor **propio** de 4
   hilos con semáforo y `wait_for` de 15 s (hallazgo M11-3: con
   `asyncio.to_thread` un proveedor lento dejaba sin respuesta el login).
   Cuatro usuarios tecleando ocupan todos los permisos. P3/P8 necesitan
   **debounce en el cliente**, **límite por usuario en el servidor** y,
   preferiblemente, que la búsqueda no comparta permisos con el matching de
   M11 (o que se mida que no lo bloquea).
2. **El `limit` es una petición, no un límite.** La auditoría de M11 pidió 5 y
   recibió 200 000 filas fabricadas; de ahí `_MAX_ROWS = 100`,
   `_MAX_TEXT_LENGTH = 500` y la validación de `video_id`
   (`^[A-Za-z0-9_-]{11}$`). Cualquier método nuevo del adaptador (p. ej.
   `search_artists`, miniaturas) hereda esos topes y la traducción
   desconfiada: descartar el candidato antes que inventarlo. La consulta del
   usuario también se acota en longitud en la frontera HTTP (P4).
3. **`ytmusicapi` es una API interna reconstruida** (ADR-0002 §2). Una forma de
   respuesta rota lanza `UpstreamChanged`; un límite de ritmo, `RateLimited`.
   La búsqueda **no** debe reintentar `UpstreamChanged` y debe degradar sólo la
   sección externa, nunca la local.
4. **Materializar es escribir en lo compartido.** El catálogo compartido no
   debe revelar actividad privada (CLAUDE.md, invariante). Una pista que
   aparece en el catálogo porque alguien pulsó Download revela que *alguien*
   la pidió. D-83 ya acepta que `AVAILABLE` sea visible para todos; lo que no
   está decidido es si una pista materializada **sin audio** puede aparecer en
   «On your server» o en Catalogue para otro usuario (Q5, Q6).
5. **Identidad: M13 rechaza lo no confirmado por diseño.**
   `TrackIdentityNotConfirmedError` existe porque ningún job ejecuta la
   escalera de identidad. P6 no debe saltarse la regla: o confirma la
   identidad con un criterio escrito, o no materializa.
6. **Dos fuentes para un dato** (D-127 y el patrón cazado en M17/M18): la
   duración de YouTube Music y la del fichero difieren (4:52 frente a 5:02
   medido). Una pista que pasa de externa a local cambiará de duración en
   pantalla; la de la fila local manda.
7. **Dos normalizaciones.** Las columnas `*_normalized` se escriben con
   `normalize_v1` en Python (`casefold`, comentario en
   `normalization.py:117`), mientras que `unaccent`/`lower` son de Postgres y
   no dan lo mismo. P1 tiene que comparar **una sola** forma: normalizar la
   consulta con la misma función que escribió la columna, o usar las funciones
   de Postgres en los dos lados, nunca mezclarlas.
8. **La imagen de Docker no recoge commits**: toda prueba del owner que dependa
   de P1–P6 exige reconstruir `api` y `worker` antes.

## 5. Lo que cierra M7

- El owner **escribe** una canción real y ve, en móvil y escritorio, lo que ya
  está en su servidor separado de lo que no.
- Toca una de «On your server» y **suena**; toca Download en una de «Not on
  your server yet» y **acaba en el servidor** por la ruta de M13, sin
  duplicarse si otro usuario pide la misma.
- Con YouTube Music caído o lento, la sección local **sigue respondiendo** y
  el login también.
- Un segundo usuario **no deduce** qué busca ni qué está bajando el primero.
- La entrada Catalogue queda como diga Q1.
- Revisión y auditoría sobre el diff entregado, antes del paquete
  (`milestone-gates.md`).

## 6. Preguntas abiertas para el owner

Marcadas **[Spotify]** las de comportamiento visible: necesitan investigar cómo
lo hace Spotify (luego otras apps) **antes de presentarlas**
(`.claude/rules/look-at-spotify-first.md`). Las técnicas, **[técnica]**, se
pueden presentar directamente.

### Q1 · La entrada Catalogue de la Biblioteca — [técnica/producto, sin Spotify]

El plan (`implementation-plan.md` §8 punto 3) dice: «En M7 esa entrada se
sustituye por la búsqueda real». Pero **hoy es la única forma de llegar a las
pistas reales** navegando artista → álbum → pistas, y la búsqueda sólo
encuentra lo que uno sabe escribir. Sin home real ni biblioteca (M8), quitarla
deja al owner sin forma de *ver* qué hay en el servidor.

- **A (recomendada).** Mantener las dos en M7 y retirar Catalogue cuando M8
  traiga la biblioteca real. Cambia el plan: anotarlo como ajuste.
- B. Sustituirla como dice el plan.
- C. Mantenerla sólo en builds de desarrollo.

**El plan dice sustituir; ¿confirmar, o mantener las dos?**

### Q2 · Los chips Artists y Albums sin diseño de resultados (CAP-032) — [Spotify]

El prototipo no diseña resultados de artista ni de álbum. Además el proveedor
no tiene `search_artists` (§1.2) y sí `search_albums`. Spotify sí tiene
pestañas por tipo; hay que mirar qué enseña cada una.

- **A (recomendada).** M7 entrega sólo canciones (All = Songs); los chips
  Artists/Albums se ven pero inactivos, o se ocultan, hasta que haya diseño.
- B. Albums en M7 (hay medio backend), Artists después.
- C. Los tres en M7, diseñando las filas a imagen de Spotify (más alcance y
  diseño nuevo que no está en los HTML).

### Q3 · Búsquedas recientes (CAP-033): ¿entran en M7? — [Spotify]

Son **datos privados por usuario** (tabla nueva, migración, endpoints, borrado
con la cuenta de M5b). Hay que mirar qué guarda Spotify: ¿la consulta o el
resultado tocado?, ¿cuántos?, ¿se borran una a una?

- **A (recomendada).** Fuera de M7: el reposo enseña sólo Browse (o nada)
  hasta un milestone de biblioteca/historial.
- B. Dentro, guardadas en el servidor (sincronizan entre dispositivos).
- C. Dentro, sólo locales en el dispositivo (no son datos del servidor, pero
  tampoco sincronizan).

### Q4 · «Browse» por géneros (CAP-034): ¿entra? — [técnica + Spotify]

D-13 dice que los tiles pueden ser géneros o categorías independientes de los
mixes, y deja abierta **la fuente de género**. YouTube Music no da género por
pista en lo que tiene el adaptador; Downtify lo saca de la iTunes Search API
(`downtify-reuse-matrix.md`), que sería un proveedor externo nuevo.

- **A (recomendada).** Fuera de M7: los tiles se ocultan (o se quedan de
  atrezo sin acción) hasta decidir la fuente de género en su propio milestone.
- B. Tiles fijos que lanzan una búsqueda de texto con el nombre del género
  (barato, pero no es «browse» de verdad).
- C. Dentro con fuente de género (iTunes u otra): exige ADR de proveedor.

### Q5 · Una pista que está en el servidor **y** en YouTube Music — [Spotify + técnica]

La misma canción puede salir en las dos secciones. Spotify sólo tiene un
catálogo, así que la referencia directa no existe; hay que mirar cómo mezclan
lo local y lo de la nube otras apps (Apple Music con biblioteca + catálogo,
YouTube Music con subidas).

- **A (recomendada).** Deduplicar por identidad confirmada: si el `video_id`
  ya tiene `track_recording`, sale **sólo** en «On your server». Una pista
  materializada **sin audio** sale en «On your server» con la acción de
  descarga de D-09 (como en la página de álbum, D-08).
- B. Deduplicar también por texto + duración (como el matching de M11): menos
  repetidos, más falsos positivos.
- C. No deduplicar: enseñar las dos.

Subpregunta de privacidad (§4.4): con A, una pista que otro usuario materializó
y no terminó de bajar aparece en mi «On your server». ¿Aceptable, como D-83
acepta `AVAILABLE`, o debe verse como externa hasta tener audio?

### Q6 · Qué identidad recibe un resultado al pulsar Download — [técnica]

M13 exige identidad confirmada (§1.3). El usuario ha elegido **un `video_id`
concreto**, que es más que un candidato del matching.

- **A (recomendada).** Elegir un resultado concreto **confirma** su
  `video_id` como grabación de una pista nueva del catálogo (análogo a elegir
  en «Needs your pick», D-33), sin pasar por el scoring de M11. Si ese
  `video_id` ya está mapeado, se reutiliza esa pista.
- B. Pasar el resultado por el matching de M11 y descargar sólo si sale banda
  Alta; si no, «Needs your pick».
- C. Materializar sin confirmar y ampliar M13 para lanzar la escalera de
  identidad dentro del job (lo que ADR-0005 §3 hoy prohíbe).

A y C tocan ADR-0001/ADR-0005: ver «Exige ADR» abajo.

### Q7 · Cuándo se busca: al teclear o al confirmar — [Spotify]

CAP-031 dice «búsqueda al teclear». Choca con §4.1 (4 permisos contra YouTube
Music). Hay que mirar el comportamiento de Spotify (resultados mientras se
escribe) antes de fijar números.

- **A (recomendada).** Local al teclear (barato) y externa con debounce
  (~400 ms) y mínimo de caracteres; números como ajuste configurable.
- B. Las dos al teclear con debounce.
- C. Sólo al pulsar Enter/buscar.

### Q8 · Artwork en los resultados — [técnica]

Todo el contrato devuelve `artwork: null` (§1.5) y D-41 prohíbe que el cliente
pida imágenes a YouTube Music. D-59 ya fija TTL de 7 días + 30 de gracia para
artwork de búsqueda.

- **A (recomendada).** M7 sin artwork (placeholder, como hoy el catálogo); el
  sistema de artwork de D-41 en su propio milestone, que lo necesita todo el
  catálogo y no sólo la búsqueda.
- B. Implementar en M7 la caché de artwork de D-41/D-59 (tabla, almacenamiento,
  limpieza, endpoint): es un subsistema entero.
- C. Pasar la URL de YouTube al cliente: **contradice D-41**, no recomendado.

### Q9 · Cómo buscar en Postgres — [técnica]

`pg_trgm` y `unaccent` **ya están instaladas** (migración `0001`) y decididas
en ADR-0004 para buscar en el catálogo local (§1.4). El catálogo hoy son ~58
pistas.

- **A (recomendada).** `pg_trgm` (similitud de trigramas, tolera erratas) con
  índice GIN sobre las columnas normalizadas, cumpliendo §4.7. Usa lo ya
  decidido: **sin ADR nuevo**.
- B. `LIKE` de subcadena sin trigramas: más simple, no tolera erratas, y deja
  sin usar lo que ADR-0004 ya pagó.
- C. `tsvector` (texto completo): **no** está en ADR-0004 → exigiría ADR, y
  para títulos cortos aporta poco frente a trigramas.

### Exige ADR

- **Q6 A o C**: cambia la escalera de identidad (ADR-0001 §5) o la regla de
  admisión de ADR-0005 §3 → enmienda o ADR nuevo **antes** de P6. **Es el
  único ADR que exige el camino recomendado.** Q6 B no lo exige.
- **Q9 C** (`tsvector`) → ADR. Q9 A y B no: `pg_trgm`/`unaccent` ya están en
  ADR-0004.
- **Q4 C** (iTunes u otra fuente de género) → ADR de proveedor externo.
- **Q8 B** (sistema de artwork) → ADR de almacenamiento y caché de artwork, si
  no lo cubre ya uno existente.
