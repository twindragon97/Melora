# Melora Roadmap and Gates

## Phase 0 — Discovery [BLOCKING]

Deliver:

- repository map;
- Downtify reuse matrix;
- mobile screen/interaction inventory;
- desktop screen/interaction inventory;
- cross-platform capability matrix;
- open questions;
- initial API/domain capability list.

**Gate:** user reviews questions/assumptions. No coding before approval.

## Phase 1 — Flutter prop/mock client

Deliver a navigable visual client based on the two approved designs.

**Gate:** visual/navigation acceptance. No real backend required.

Status (2026-09-23): **`M0` = `ACCEPTED`, `UI_GATE` = `PASSED`.** The owner
approved the mobile look on 2026-09-22 and the whole of M0 on 2026-09-23, after
a round of desktop fixes (transitions, window sizing, stacked sections, search
focus). The acceptance script is `docs/specifications/m0-owner-test-package.md`
and the deliberate departures from the prototype are in
`docs/specifications/m0-visual-rework.md` §6.

Phase 2 is **not** started: the owner opens it explicitly.

## Phase 2 — Search foundation

Design search domain based on what was verified in Downtify. Use adapters and mock API first, then server contract.

**Gate:** deterministic search behavior and tests.

## Phase 3 — Server foundation + authentication

Create `MeloraServer` implementation, persistence, account model, access/refresh lifecycle and authorization boundaries.

**Gate:** security review + auth integration tests.

## Phase 4 — Shared music catalog / private libraries

Canonical tracks and globally shared media identities; private user favorites/playlists/follows/history.

**Gate:** isolation tests proving user A cannot access user B private state.

## Phase 5 — Spotify import

Import playlist via URL with idempotent behavior and per-user playlist ownership while reusing global tracks/assets.

**Gate:** repeated import does not duplicate shared canonical media incorrectly.

## Phase 6 — Last.fm linking + personalization

Account linking/authentication, data synchronization, recommendation inputs, mixes/generated playlists.

**Gate:** credentials/session data protected; per-user personalization isolated.

## Phase 7 — Acquisition/download engine

Provider adapter based on verified Downtify mechanisms. Add queue, retries, deduplication, validation and storage.

**Gate:** duplicate concurrent acquisition requests converge safely; failures recover cleanly.

## Phase 8 — Playback / streaming / remaining UI capabilities

Wire media playback, queue and other approved capabilities from discovery.

## Phase 9 — Production hardening

Observability, backup/migrations, deployment, reverse proxy docs, security, rate limits, recovery, performance and end-to-end tests.

## Pendiente decidido: «Download all» de una lista entera (D-210)

Decisión del owner (2026-10-18): **se implementa cuando toque, sin forzarlo, y no
se puede olvidar.** Hoy no existe en ninguna lista: en playlists, álbumes y Liked
el botón sale desactivado con «Coming soon» (`supports_bulk_download: false` en el
servidor; `DownloadsController.downloadAll` del cliente es la simulación de M14) y
el servidor no tiene ruta de descarga en lote. Cuando se haga, un solo mecanismo
para **playlists, álbumes, Liked y álbumes de YouTube Music guardados**; cada
canción externa cuenta contra el tope diario de descargas desde búsqueda.
Contexto: `docs/specifications/m10-owner-findings-v2.md` §1.

## Mejoras pendientes

Trabajo **decidido pero aplazado** —piezas con diseño escrito, refuerzos de
casos hoy inalcanzables y preguntas de producto sin contestar— vive en
[`docs/improvements.md`](improvements.md), abierto el 2026-10-13 al cerrar M18.

No es un milestone: es la lista de la que se saca trabajo cuando toque, con el
análisis ya hecho y las prioridades razonadas.
