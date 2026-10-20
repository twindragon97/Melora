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
