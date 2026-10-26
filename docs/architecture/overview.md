# Melora Architecture — Target Shape (Pre-ADR)

This is a conceptual target, not permission to choose technologies before discovery.

```text
+---------------------------+
|       MeloraClient        |
|        (Flutter)          |
|                           |
| Mobile UI   Desktop UI    |
+-------------+-------------+
              |
              | Melora API
              v
+---------------------------+
|       MeloraServer        |
|                           |
| Auth / Users              |
| Library / Playlists       |
| Search                    |
| Recommendations           |
| Import / Acquisition Jobs |
| Streaming                 |
+----+---------+---------+--+
     |         |         |
     v         v         v
 Last.fm   Spotify    Acquisition
                     provider layer
                         |
                         v
                  YouTube Music
                  (Downtify-derived
                    adapter/logic)

              +-------------------+
              | Shared catalogue  |
              | + media asset pool|
              +-------------------+
                     ^
                     |
              private references
                     |
              +-------------------+
              | Per-user state    |
              +-------------------+
```

## Domain separation

The server should keep these concepts separate even if initially deployed as one process:

1. Identity/Auth
2. User library
3. Shared music catalog
4. Media assets/storage
5. Search/resolution
6. Imports
7. Acquisition jobs
8. Recommendations/Last.fm
9. Streaming/playback API

Start as a modular monolith unless discovery yields a strong reason otherwise. Do not introduce microservices by default.

## Client separation

One Flutter application should have shared navigation/domain concepts but allow two independent presentation shells:

```text
                 shared app/domain
                       |
              +--------+--------+
              |                 |
         mobile shell      desktop shell
              |                 |
        mobile screens      desktop screens
```

Do not implement desktop merely by widening mobile widgets when the source designs are structurally different.

## Realidad actual: cliente de YouTube Music por idioma (M10 v2, 2026-10-18)

Nota de estado construido, no de objetivo. El proveedor de catálogo de YouTube
Music (`MeloraServer/src/melora/providers/factory.py`) mantiene **un cliente
`YTMusic` por idioma** de la lista blanca `SUPPORTED_LANGUAGES`
(`providers/catalog.py`, hoy sólo `en`). El de `en` es el de siempre y lo usan
todas las llamadas; los demás se crearían la primera vez que se pidan y sólo
los usa `get_artist` (descripción del artista, `?language=` de
`GET /api/v1/external/artists/{browse_id}`). Un idioma fuera de la lista nunca
crea cliente ni llega a ytmusicapi: se resuelve a `en`. Sin caché de páginas
externas. Detalle: `docs/specifications/m10-v2-as-built.md` §2.1.

## Realidad actual: lotes «Download all» y drenador (M14, 2026-10-20)

Nota de estado construido. Un «Download all» crea un lote privado del usuario
(`bulk_download_request` + `bulk_download_item`, migración 0032) con la foto de la lista;
lo que ya está disponible no genera item. El **drenador** (`acquisition/bulk_drainer.py`)
corre como tarea de *lifespan* dentro de `melora-api` (no en el worker): cada 5 s, con la
**clave advisory 9 como lock de sesión en AUTOCOMMIT** (un solo drenador a la vez), asienta
items cuyo job terminó, identifica y materializa pistas pendientes (ritmo global de 6 s con
YouTube Music, enfriamiento exponencial ante 429, 5 reintentos con backoff) y admite cada
item con el núcleo `ensure_playable_on` bajo la **clave 5 del usuario**. El worker no sabe
nada de lotes. **Restricción**: el ritmo, el enfriamiento y el cursor de reparto viven en
memoria del proceso, así que Melora despliega **una sola réplica de `api`**. El cliente se
entera por sondeo (2 s mientras algo se baja); el canal en tiempo real es M19. Detalle:
`docs/specifications/m14-download-all.md` §3.4 y §17-19; revisión en
`docs/quality/m14-review.md`.

## Realidad actual: canal en tiempo real de descargas (M19, 2026-10-21)

Nota de estado construido. El estado de descargas de cada usuario lleva una **versión
monótona** (`user_download_version`, migraciones 0033/0034): la suben disparadores
diferidos `SECURITY DEFINER` en el `COMMIT` de cualquier cambio de `job_requester`,
`acquisition_job` (estado, fase, intentos, fallo), lotes, items y `match_resolution`, con la
**clave advisory 10** pedida siempre en el ayudante. Toda lectura de descargas y toda
respuesta de acción llevan `version` en la raíz, leída en una transacción `REPEATABLE READ,
READ ONLY` (`data/versioned_read.py`) o tras el `COMMIT` de la acción. El aviso
`pg_notify('melora_downloads', '')` va **sin payload** (`LISTEN` no tiene control de
privilegios). El worker publica el progreso por `pg_notify('melora_progress', …)` en
AUTOCOMMIT cada 0,5 s o 1 % y ya **no escribe la fila por tick**; la API lo guarda en una
caché de memoria (`realtime/progress_cache.py`) y lo sirve sólo bajo las condiciones de la
proyección (`acquisition/progress_projection.py`: fila y job en `downloading`, intento
abierto de la base, sin bajar de lo persistido). Dentro de `melora-api` viven la escucha
(`realtime/listener.py`, conexión asyncpg dedicada con ping y reconexión), el **hub por
usuario** (`realtime/hub.py`: compara versiones de los conectados, relee y emite el delta) y
`GET /api/v1/events` (SSE: `hello`, `downloads.snapshot`, `downloads.changed`,
`download.progress`; cola de 100; 1 stream por sesión que desplaza, 4 por usuario y 200 por
proceso; revalidación por sesión cada 30 s; TTL del access token; apagado limpio con un
`uvicorn.Server` propio). El cliente mantiene un **almacén de descargas**
(`DownloadSyncStore`) con un suelo de versión por faceta y lo superpone en todas las listas;
el sondeo queda de respaldo (30 s con canal, 2/4 s sin él). **Restricción**: una sola
réplica de `api` (la escucha y el hub son por proceso). Detalle:
`docs/specifications/m19-realtime.md`, ADR-0027; revisión en `docs/quality/m19-review.md`.

## Realidad actual: carátulas servidas por Melora (M27, 2026-10-26)

Nota de estado construido. Especificación: `docs/specifications/m27-artwork.md`; dependencias en
ADR-0029 (servidor: Pillow, BlurHash propio, httpx) y ADR-0030 (cliente); modelo y enmiendas de M27 en
ADR-0007 y ADR-0011. Rutas de servidor relativas a `MeloraServer/src/melora/`, de cliente a
`MeloraClient/lib/`.

**Servidor.** Los bucles de carátulas y el ejecutor de imágenes son tareas de *lifespan* de
`melora-api`, cableadas en `interfaces/http/app.py`:
- **Fila compartida sin dueño** `artwork` + `artwork_source` (migración `0039_artwork`), con
  `blurhash`, `content_hash` nullable y alias `merged_into_id` (colapso por hash con compresión de
  caminos, un salto como mucho). Las referencias (`track`/`album`/`artist.artwork_id`) apuntan a la
  fila; la cadena pista → álbum → artista se resuelve en la misma consulta (`media/artwork_refs.py`).
- **Paso 1, miniatura → BlurHash** (`media/artwork_ingest.py`: `ArtworkThumbnailIngest`,
  `BlurhashBatchWriter`): la miniatura no toca disco; un escritor único guarda los BlurHash en un
  `UPDATE` por lote. Las respuestas de lista esperan como mucho 400 ms a las 24 primeras filas sin
  BlurHash (`media/artwork_wait.py`).
- **Paso 2, portada completa** (`ArtworkFetcher`, mismo módulo; reclamación en
  `media/artwork_fetch_store.py`): `FOR UPDATE SKIP LOCKED` con lease de 60 s, reintentos con espera
  creciente y `permanently_unavailable` al agotarlos. Comprueba presupuesto y espacio libre antes de
  publicar `/data/media/artwork/<h[0:2]>/<h>/original.<ext>` (`media/artwork_files.py`).
- **Derivados WebP perezosos** (`media/derivatives.py`): `<perfil>.webp` junto al original,
  generado al primer pedido de cada perfil (`media/artwork_profiles.py`); nunca se amplía.
- **Ruta de bytes** `GET /api/v1/media/artwork/{artwork_id}/{profile}`
  (`interfaces/http/routes/media_artwork.py`, `interfaces/http/artwork_serving.py`) con ticket de
  artwork de 24 h, `prf="*"`, sesión viva comprobada en cada petición
  (`media/artwork_ticket_authorizer.py`); renovación por `POST /api/v1/media/tickets` con
  `kind: "artwork"`. Un id desconocido responde igual que `pending`. *Fetch-through* de 3 s si la
  fila es reclamable.
- **Limpieza** (`media/artwork_janitor.py`, tarea `artwork-janitor`, cada hora en lotes de 500):
  promociona a `persistent` lo que tenga referencia privada (alias resuelto) y nunca lo desaloja; el
  resto es `temporary_ttl` con TTL de 7 días desde `last_accessed_at` y desalojo LRU por presupuesto.
  Al desalojar se borran los ficheros, pero la fila, sus fuentes y el BlurHash se quedan y vuelve a
  `pending`.
- **Resolución perezosa** del catálogo anterior a M27 (`media/artwork_backfill.py`, tarea
  `artwork-backfill`): 1 llamada a YouTube Music cada 2 s, para 10 min ante `RateLimited`.
- **Tiempo real:** `media/artwork_notify.py` es el único emisor de `NOTIFY melora_artwork` (carga:
  sólo el `artwork_id`); `realtime/listener.py` relee en lote y `realtime/hub.py` envía
  `artwork.changed` por el SSE de M19 sólo a las sesiones que tenían el id anotado
  (`media/artwork_interest.py`, en memoria, 10 min por anotación).
- **Pillow sólo en `ImageCpu`** (`media/image_cpu.py`, 4 hilos fuera del bucle de eventos); las
  imágenes se piden con un cliente anti-SSRF a la CDN de Google y con `ImageHostLimiter` propio,
  separado del freno de descargas.

**Cliente.**
- `ArtworkStore` (`state/artwork_store.dart`), indexado por `artwork_id`, sin retroceder de estado.
  Lleva un **epoch**: quien pide por red lo lee antes y sólo fusiona si sigue igual, y nada fusiona
  mientras `sessionEndingProvider` (`state/session_ending.dart`) esté alto, la bandera que cubre el
  cierre de sesión. El almacén se reinicia al pasar a autenticado.
- `ArtworkDiskCache` (`ui/artwork_provider.dart`) con clave `(artwork_id, perfil)`, nunca la URL; su
  `clearGeneration` descarta las escrituras que empezaron antes de un borrado.
- `ArtworkImage.server` (`ui/artwork_image.dart`): iniciales → BlurHash → brillo a los 300 ms
  (`ui/artwork_shimmer.dart`, tope de 5 s) → portada con fundido. Por D-250, `pending` o `429` con
  intentos por delante no apagan el brillo; sólo un fallo definitivo deja el BlurHash quieto.
- `state/artwork_ticket_renewer.dart` renueva en lote los tickets que caducan en menos de 1 h, y
  `state/artwork_realtime_sync.dart` aplica `artwork.changed` y relee las `pending` al reabrir el
  stream.

**Restricción**: una sola réplica de `api`, ahora también porque el limitador de hosts, el registro
de interés, el *single-flight* y las colas acotadas de miniaturas y de resolución perezosa viven en
memoria del proceso. Revisiones y auditorías en `docs/quality/m27-*.md`; restos en
`docs/improvements.md` §30.
