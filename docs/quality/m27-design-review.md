# M27 — Revisión técnica del diseño (antes de código, 2026-10-25)

Sobre `docs/specifications/m27-artwork.md` (`5d55b2e`). Veredicto: **PASS con cambios**. Las seis decisiones [DA-1..DA-6] se sostienen contra el código; los dos altos son de texto de diseño (alias y cableado del cliente) y no reabren D-245..D-247 ni cambian columnas de 0039. Ninguna pieza afectada (S5a, S12, C1a) se encarga hasta que el arquitecto los cierre en la spec. Revisión de solo lectura; pendiente de `security-auditor` (S3, S4a, S6, S7, S11b, S12).

## Hechos de §0 comprobados

| hecho | resultado |
|---|---|
| Última migración `0038_download_scheduler_worker_grants` | Cierto (`migrations/versions/`). |
| `"artwork": None` en `track_row.py:504/537`, `catalog.py:185/199/388`, `search.py:129/141`, `library.py:242/264`, `playlists.py:286` | Cierto, sin más sitios en `src/melora`. |
| `MediaResource.ARTWORK` (`ticket.py:63`), `PROFILE_MISMATCH` (`:73`), firma sobre `prf` | Cierto. `verify_media_ticket` comprueba `res` **antes** que `prf` (`ticket.py:~200-206`). |
| AT-6 identifica la guarda por identidad (`session_enforcement.py:120`) | Cierto: `authorize_audio_request in calls`; habrá que convertirlo en un conjunto. |
| Parsers tolerantes (`catalog_responses.dart:824`, `library_saves_repository.dart:776`, `downloads_responses.dart:409`) | Cierto: `value is String ? value : null`; un objeto da `null`. |
| Discriminadores `search_responses.dart:202` y `:408` | Cierto: `containsKey` de primer nivel; el objeto anidado no los toca. Ningún `as String?` sobre `artwork` en `lib/`. |
| `downloads_responses.dart:146` lee `json["track"]` | Es `RequestDownloadResponse`, con `is Map` tolerante; no discrimina. |
| Eventos SSE: tope de 64 KiB para los que no son `downloads.*` | Cierto (`sse_parser.dart:23`, `:31-34`); `downloads.*` admite 32 M. |
| Número de procesos de la API (por medir en S11a) | **Uno**: `uvicorn.Config` sin `workers` (`entrypoints/api_entrypoint.py:124`) y sin `command` en compose. La tabla `UNLOGGED` de §1.10 sobra y los límites «por proceso» de [DA-5] son de hecho globales. |
| «Antes de serializar» queda fuera de la transacción | Cierto en el patrón actual: las rutas cierran `engine.connect()` antes de construir el cuerpo (`catalog.py:522-560`). El motor de la API usa el pool por defecto (5 + 10) y `READ COMMITTED` (`data/engine.py:46-52`). |

## Altos

| id | hallazgo | dónde | remedio esperado | decisión |
|---|---|---|---|---|
| R-H1 | **Las referencias apuntan al alias y la limpieza sólo mira a la superviviente.** Tras el colapso, `track/album/artist.artwork_id` siguen con el id antiguo (sólo se repuntan las `artwork_source`). La promoción y el `NOT EXISTS` del desalojo filtran `merged_into_id IS NULL` y comparan contra el id de la fila evaluada, así que una superviviente cuya única referencia (like, playlist, `track_asset`) apunta a su alias **no se promociona y se desaloja**. Rompe la garantía de [DA-3] para todo colapso por hash. | §1.5 «Si `content_hash` ya existe», §1.11 pasos 1-2, [DA-3] | La consulta de referencias resuelve el alias: una referencia a `X` cuenta para `COALESCE(X.merged_into_id, X)`. Unitaria en S12 y caso en T4 (mutación: comparar sin resolver el alias). | |
| R-H2 | **El alias puede quedar a dos saltos, con la lectura limitada a uno.** A → B (alias); B es `temporary_ttl`, se desaloja (`content_hash=NULL`), vuelve a bajarse y [DA-4] admite que llegue con otro hash; si ese hash ya es de C, B pasa a `merged_into_id=C`. Quien lee A sigue un salto, llega a B sin bytes y recibe `404 artwork.pending` para siempre (B ya no se reclama: está fusionada). | §1.5, §1.6 «un salto como mucho», §1.7, [DA-4] | En la misma transacción del colapso, `UPDATE artwork SET merged_into_id = <superviviente> WHERE merged_into_id = <perdedora>` (compresión de caminos), y un `CHECK`/invariante: una fila con `merged_into_id` nunca es destino de otra. Caso en T1 (colapso de una fila que ya era destino). | |
| R-H3 | **C1a no es una pieza: sustituir `Artwork` rompe la compilación de medio cliente, y nadie cablea los datos hasta los 33 sitios.** `Artwork(` se construye en 21 sitios de 27 ficheros, `placeholderGradient/Initials` se usan 24 veces y `ArtworkImage(` en 33. Además el dominio sólo lleva `String artworkId` (`domain/track.dart:253/274`) y las pantallas obtienen el `Artwork` con `artworkFor: (id) => Artwork(id: id)` (`catalog_artist_screen.dart:214`) o del catálogo de la maqueta (`artist_screen.dart:95`). «No hay que tocar los 33 sitios» (§3.5) vale para el perfil, no para los datos: ninguna pieza lleva el objeto de la respuesta al dominio (`Track`, `Album`, `Artist`, cola, reproductor) ni al `ArtworkStore`, así que tras C1a..C7 las pantallas seguirían pintando iniciales. | §3.1, §3.5, §8 C1a/C1b/C5 | C1a **añade** los campos nuevos junto a los actuales (sin quitar `placeholder*`); piezas nuevas de cableado, partidas por área (catálogo y búsqueda / biblioteca y descargas / reproductor, miniplayer y cola), que llevan el `artworkId` del almacén al dominio y a `ArtworkImage`; la retirada del modelo de la maqueta, al final y aparte. | |

## Medios

| id | hallazgo | dónde | remedio esperado | decisión |
|---|---|---|---|---|
| R-M1 | **Espera acotada bajo carga.** Las 8 miniaturas en paralelo por respuesta quieren cada una una conexión para guardar su `blurhash`, más el `upsert_sources` y el `last_accessed_at` en lote; con el pool por defecto (15) y unas pocas listas a la vez se agota, y entonces la espera de las rutas que no tienen nada que ver (el `pool_timeout` es de 30 s) supera de largo los 400 ms. Además, con el limitador saturado pero no «frenado», toda respuesta paga los 400 ms enteros para no recibir nada, y las tareas que «siguen sin cancelarse» forman una cola sin tope. | §1.9, [DA-2], [DA-5] | Las miniaturas devuelven el BlurHash en memoria y se escriben en **un** `UPDATE` por lote (o por un único escritor); si no hay hueco inmediato en el limitador, no se espera (regla 4 ampliada a «saturado»); cola de segundo plano con tope y descarte, con *single-flight* como hoy. T3a con varias respuestas concurrentes, no una. | |
| R-M2 | **`upsert_sources` en dos tablas con carrera.** Dos peticiones concurrentes con la misma URL nueva insertan cada una su fila `artwork`; el `ON CONFLICT DO NOTHING` de `artwork_source` deja a la perdedora como fila sin fuente ni referencias, que nunca se borra (D-246.2) y que el paso 2 reclama sin nada que bajar. Tampoco se dice en qué transacción va el `INSERT` en rutas GET cuyas lecturas de estado van en `REPEATABLE READ, READ ONLY` (m19). | §1.5 paso 1, S4b, S9a | Una sentencia con CTE que inserta la fuente primero (o `artwork` con id determinista) y relee; transacción de escritura propia, siempre fuera de la `READ ONLY`. Unitaria de concurrencia en S4b. | |
| R-M3 | **El *fetch-through* puede saltarse el calendario de reintentos.** §1.7 lanza la descarga para `pending`/`failed` sin decir si respeta `next_attempt_at`, la lease del paso 2 ni el limitador; cada vista de una fila `failed` con espera de 2 h volvería a pedirla al host. Tampoco se dice que la espera de 3 s no retenga una conexión del pool. | §1.7, S7 | El *fetch-through* sólo adelanta si la fila es reclamable (misma condición y lease que §1.5) y pasa por el cupo de portadas de [DA-5]; si no, `404 artwork.pending` inmediato. La espera, sin conexión abierta. | |
| R-M4 | **El canal que vuelve no recupera nada.** El registro de interés vive en la memoria del proceso: un reinicio de la API (justo E7) lo pierde, y al reabrirse el stream nadie reenvía las carátulas que pasaron a definitivas mientras tanto. El cliente con canal sólo hace **un** respaldo a los 5 s; si en ese momento sigue en `pending` (el paso 2 tras el reinicio tarda hasta 10 s más la descarga), la carátula se queda en BlurHash hasta salir de la pantalla. | §1.10, §3.6 C7, §10 E7 | Al (re)abrir el stream, el cliente vuelve a pedir por *fetch-through* (o con un `GET` de lote) las `pending` que tiene en el almacén, con el mismo tope de 3 intentos; o el *hub* emite, al abrir, `artwork.changed` de las anotadas que ya son definitivas. Prueba en C-IT o T3b. | |
| R-M5 | **`hasSameContentAs` del cliente.** `downloads_responses.dart:591-603` compara campo a campo y su comentario avisa de que todo campo nuevo hay que añadirlo. La spec quita `url`/`expires_at` del delta del *hub* (S9b) pero no dice lo mismo para el cliente: o un cambio de carátula en Downloads no se ve, o cada foto difiere. | §2.3, C1b | C1b añade `artwork_id`, `state` y `blurhash` a la comparación y excluye `url` y `expires_at`. Prueba unitaria. | |
| R-M6 | **El cuerpo `track` deja de ser idéntico para cualquier usuario.** `track_object_body` (`track_row.py:507-537`) está documentado como «nada de este cuerpo depende del solicitante» (ADR-0011 §8); con un ticket por sesión dentro ya depende. | §2.1, S8a, tabla de enmiendas de §4 | A1 enmienda también ADR-0011 §8 (no sólo §7) y S8a pasa el firmante como parámetro explícito; ningún lugar puede reutilizar el cuerpo entre sesiones. | |
| R-M7 | **Huecos de integración.** No hay IT para: la cadena en las consultas reales de S8a/S8b/S9a (herencia pista→álbum→artista, salto de `permanently_unavailable`, alias, sin N+1); el delta del *hub* sin `url` (S9b); la materialización y la resolución perezosa (S-bf); la renovación `POST /media/tickets` con `kind: "artwork"` y su respuesta igual para ids desconocidos (S6); la vuelta tras desalojo (`pending` → `available`, también con hash colisionado, R-H2). | §5 | Piezas T nuevas: T5 (cadena y objeto en listas, con mutación «no seguir el alias» o «no saltar `permanently_unavailable`»), T6 (*hub*, mutación: incluir `url` en el delta), T7 (S-bf), y la renovación y la vuelta tras desalojo en T2 y T4. | |

## Troceado (§8) contra `agent-boundaries.md`

Las dependencias son acíclicas y cliente y servidor van separados. Piezas que son dos (o más):

| id | pieza | por qué | partir en |
|---|---|---|---|
| R-S1 | S4b | `upsert` + paso 1 + *single-flight* + `ImageHostLimiter` con cupos reservados, 20 rps y freno exponencial: el limitador es un componente con su propia semántica. | S4b-limitador ([DA-5]) → S4b-paso 1. |
| R-S2 | S5a | Seis prioridades: reclamación y lease, descarga y publicación, colapso con alias (ahora con R-H2), reintentos y `permanently_unavailable`, retraso de prueba. | S5a (reclamación → publicación → reintentos) y S5b (colapso, alias, compresión de caminos, retraso de prueba). |
| R-S3 | S6 | Ticket + guarda + tres puertas + AT-6 **y** la ruta de renovación. | S6a (ticket, guarda, AT-6) y S6b (`POST /media/tickets` con `kind: "artwork"`). |
| R-S4 | S7 | Ruta, alias, derivados en hilo con *single-flight*, *fetch-through*, caché HTTP, límite y `/api/v1/server`. | S7a (ruta, autorización, alias, caché HTTP, límite, perfiles) y S7b (`derivatives.py` y *fetch-through*). |
| R-S5 | S9b | Biblioteca externa, `display_snapshot` y filas de descargas, y el delta del *hub*: tres subsistemas. | S9b (biblioteca externa) y S9c (snapshot, `/me/downloads`, *hub*). |
| R-S6 | S-bf | Materialización + bucle de resolución perezosa con su freno, más una investigación de identificadores. | S-bf1 (materialización) y S-bf2 (bucle). |
| R-S7 | C1a | Ver R-H3. | C1a aditivo; piezas de cableado por área; retirada de la maqueta al final. |
| R-S8 | C2 | Almacén con fusión **y** renovación de tickets por HTTP. | C2a (almacén) y C2b (renovación). |
| R-S9 | T2 | «Mide si 600/min aguanta Home → búsqueda → álbum» es una medición, no una prueba con rojo. | Medición aparte (informe), T2 sin ella. |

Dependencias incompletas: C7 también depende de C3 (el *fetch-through* y el `429` viven en el `ImageProvider`); S11a depende de T3a sin motivo técnico (sólo de S10); S12 necesita la regla de alias de S5b. **Duplicado:** el `NOTIFY melora_artwork` lo hacen S4b y S5a (§1.5) y también S11a (§8, `media/artwork_ingest.py`): una sola pieza debe ser la dueña.

## Bajos

| id | hallazgo | remedio | decisión |
|---|---|---|---|
| R-L1 | [DA-1] se sostiene: como `res` se comprueba antes que `prf`, un comodín condicionado a la reclamación **firmada** `res=artwork` no alcanza al audio. Fijarlo en el texto: la condición es sobre `claims.resource`, nunca sobre `expected_profile` ni la consulta; `mint_audio_ticket` rechaza `profile == "*"`; la guarda de artwork lee `artwork_id` y `profile` de `request.path_params` (patrón `media_authorization.py:76-80`); AT-6 pasa de una identidad a un conjunto. | S6 | |
| R-L2 | `expires_at` es `last_accessed_at + 7 días`: es el mismo dato derivable que §1.2 usa como motivo para quitar `local_storage_reference`, y la escritura en lote de `last_accessed_at` tendría que moverlo también. | Derivarlo en la consulta de desalojo, o decir que se escribe en la misma sentencia. | |
| R-L3 | Filas fusionadas: §1.6 elige «el primer eslabón cuyo `state` no sea `permanently_unavailable`» sin decir si mira el estado del alias o el de la superviviente. | El de la superviviente. | |
| R-L4 | [DA-2] dice «la portada buena **nunca** se espera en la ruta de petición», y §1.7 la espera 3 s en la ruta de bytes. | Decir «en las rutas de listas». | |
| R-L5 | Dónde va el objeto en las filas de descargas: `download_rows.py:227` copia `display_snapshot` tal cual, así que el `artwork_id` guardado en el jsonb saldría al cliente además del objeto resuelto. | Fijar que el objeto va en la fila y que el `artwork_id` del jsonb no se reenvía. | |
| R-L6 | Las persistentes sin referencias no se limpian nunca (la promoción no vuelve atrás) y la gracia de 30 días de D-59 no aparece; tampoco en §11. | Anotarlo en §11 como fuera de M27. | |
| R-L7 | Toda URL vista en una búsqueda crea una fila `artwork` que no se borra nunca: crecimiento sin tope de la tabla. Es lo que acepta D-246.2; falta decirlo con su orden de magnitud. | Frase en [DA-4] o en D1. | |
| R-L8 | Paquete del owner: E1 no recorre historial, «recently played» ni las filas dentro de una playlist; no hay escenario de artista sin imagen (iniciales); E3 y E7 necesitan las órdenes de PowerShell (variable de entorno, reconstruir `api`, parar y arrancar). | Añadirlos al paquete. | |

## Siguiente paso

El arquitecto corrige la spec con R-H1..R-H3 y los medios; los troceados de R-S1..R-S9 entran en §8 con sus dependencias. Pasa a `security-auditor` con las piezas **Seg** más S4b (escritura en rutas GET, R-M2) y S12 (R-H1 afecta al borrado correcto).
