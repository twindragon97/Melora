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
