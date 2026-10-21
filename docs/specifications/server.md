# MeloraServer — Initial Requirements

Implementation technology is intentionally undecided until Discovery and an architecture ADR are approved.

## Core responsibilities

- account/authentication lifecycle;
- multi-user authorization and isolation;
- user profile/preferences;
- shared canonical music catalog;
- shared media asset pool and deduplication;
- private user library state;
- playlists;
- likes/follows/history;
- external-account links;
- Spotify playlist import orchestration;
- search orchestration;
- Last.fm integration;
- recommendation/mix generation inputs and persistence;
- download/acquisition jobs;
- media serving/streaming;
- admin/maintenance capabilities if later approved.

## Authentication baseline

Required product semantics:

- short-lived access token;
- refresh token;
- refresh rotation;
- server-side revocation capability;
- logout/revoke-current-session;
- logout/revoke-all-sessions should be considered;
- password hashing using a modern password KDF;
- no plaintext token/secret storage.

Before coding, write an ADR defining exact token formats, storage of refresh-token hashes/families, expiry, replay handling and CSRF/cookie vs bearer behavior for supported clients.

## Data isolation invariant

Every user-owned table/entity must be explicitly scoped to a user (directly or through an ownership chain) and authorization must be enforced server-side.

Shared catalog/media entities must not expose which user caused an asset to be acquired.

## Shared track pool

Do not equate title+artist strings with identity.

The design must establish a canonical identity strategy using available provider IDs/fingerprints/metadata and must account for:

- multiple releases of the same recording;
- remasters/live versions;
- explicit/clean variants;
- different durations;
- differing source quality/codecs.

Only deduplicate when identity confidence is sufficient.

## Download jobs

Acquisition should eventually be asynchronous and idempotent:

`requested -> resolving -> queued -> downloading -> validating -> available | failed`

Concurrent requests for the same target should converge on one active acquisition job where safe.

## Contratos de API construidos

Este documento son los requisitos iniciales; los contratos reales viven en las
especificaciones de cada milestone y en ADR-0011. Último cambio de contrato:
M10 v2 (2026-10-18) — `POST /api/v1/catalog/track-rows/lookup`, `video_id` en
las filas del catálogo de las páginas externas, `youtube_music_browse_id` y
`on_your_server` en `GET /api/v1/artists/{id}`, `artist.description`,
`on_your_server` y `?language=` en `GET /api/v1/external/artists/{browse_id}`,
`catalog_artist_id` en los artistas de búsqueda, contexto de escucha
`external_album` y el ajuste `MELORA_TRACK_ROWS_LOOKUP_RATE_LIMIT_PER_MINUTE`.
Detalle: `docs/specifications/m10-v2-as-built.md`.

Último cambio de contrato: **M14 (2026-10-20)** — `POST/GET /api/v1/me/bulk-downloads`,
`/preview`, `GET /me/bulk-downloads/{id}` y `/cancel`; en las cuatro listas
`track_list.supports_bulk_download`, `active_bulk` en raíz, `download_summary` de 7 claves
(con `cancelled` real) y, en cada fila, `download_progress` real y `acquisition_job`;
filas de proveedor del álbum externo con `download_state`; `GET /me/downloads` igual que
antes por defecto, con `?view=rows` (filas de M14) y `?view=summary` (recuento). Ajustes
nuevos `MELORA_BULK_DRAIN_*`. Detalle: `docs/specifications/m14-download-all.md` §4, §15,
§19 y ADR-0011 §10.7-10.8.

Último cambio de contrato: **M19 (2026-10-21)** — `version` (entero) en la raíz de
`GET /me/downloads` (las tres vistas; `view=rows` gana `summary` y, por fila, `attempt` y
`progress_seq`), `GET /me/bulk-downloads[/{id}]`, los `GET` de playlist, álbum, Liked,
álbum y artista externos, `POST /catalog/track-rows/lookup`, búsqueda e historial, y las
respuestas de descargar, cancelar, crear y cancelar lote, elegir pick y pedir
identificación; `download_progress` de las filas gana `phase` y `state`; las filas de
descarga llevan `external_video_id` también con `track_id`; nuevo `GET /api/v1/events`
(SSE). Ajuste nuevo `MELORA_REALTIME_ENABLED`. Detalle: `docs/specifications/m19-realtime.md`
§1–§2 y ADR-0027.
