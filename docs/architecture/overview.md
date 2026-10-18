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
