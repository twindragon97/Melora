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

**Estado:** M20 **APROBADO** el 2026-10-29 (D-286): spec `docs/specifications/m20-spotify-import.md`, ADR-0032,
informes `docs/quality/m20-*.md`, restos en `docs/improvements.md` §35. Pendiente fuera del milestone: grabaciones
reales de Spotify (F0) para las pruebas sin red.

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

## Siguiente milestone tras M14: M19, actualizaciones en tiempo real (D-222)

Decisión del owner (2026-10-20): **M19 es el siguiente milestone tras M14**, para que los
fallos de sincronización cliente/servidor no se confundan con errores de otras piezas. El canal en tiempo real
como milestone propio y con su ADR. Lo decidido y los requisitos ya fijados:

- **Transporte (D-223):** SSE; al conectar, foto de las descargas propias y después el
  estado completo de cada una al cambiar (modelo MeTube). El worker avisa a la API con
  PostgreSQL `LISTEN/NOTIFY`; el sondeo queda de respaldo (cada 30 s con el canal
  abierto, 2-4 s si se cae). Confirma ADR-0009.
- **Cadencia del progreso (D-224):** cada 0,5 s o cada 1 %, lo que ocurra antes, y en
  cada cambio de estado; el progreso viaja por el aviso y en memoria, sin escribir en la
  base cada vez.
- **El servidor es la única fuente de verdad (owner, 2026-10-20):** tras una acción manda
  su respuesta y se descarta toda lectura que empezó antes; **cada entidad (job, item,
  lote) lleva una versión monótona** en eventos y lecturas, y el cliente nunca aplica una
  más vieja que la que ya tiene. Nace del fallo «cancelar deja filas en Matching» de la
  prueba de M14 v2.
- Sustituye el sondeo de 2 s de M14 (`kLivePollInterval`) y los restos de
  `docs/improvements.md` §27.8 y §27.9.
- **Criterios de aceptación heredados del APROBADO con matices de M14** (2026-10-20):
  1. la barra de progreso **avanza de forma progresiva** en todas las filas (hoy algunas
     avanzan un poco y otras pasan de 0 % a descargadas);
  2. tras **cancelar** un «Download all» ninguna fila se queda en «Matching», también en
     el recorrido: descargar todo un álbum de YouTube Music → Downloads → buscador →
     artista → álbum → Cancel download.
- **Pendiente de prueba del owner desde M14:** «Needs your pick» desde Downloads y
  «Try again» de una descarga fallida (se arreglan si fallan).

Investigación: `docs/discovery/m14-realtime-sync-research.md`.

**M19 APROBADO por el owner el 2026-10-21**, sobre el árbol `af3be65`, revisado y auditado
(R1–R20 de `docs/quality/m19-review.md`), con el paquete de prueba
`docs/quality/m19-test-package.md` (E1–E6, que cubre lo pendiente de M14).

**M15 APROBADO por el owner el 2026-10-25** (cola de descargas, reparto y pausas; ADR-0028), sobre
el árbol `af8333d`, revisado y auditado, incluidos los arreglos de sus tres pruebas: el feedback de
rotar y pausar (D-240–D-242), subir canciones en «Matching…» (D-243) y el aviso «Downloads next»
(D-244). Paquetes `docs/quality/m15-test-package.md`, `-2.md` y `-3.md`. Queda sin responder si las
esperas llevan movimiento (R7 de la guía de feedback).

## Siguiente milestone tras M15: carátulas (D-246)

Decisión del owner (2026-10-25): **las carátulas van antes que M16**. Tienen diseño desde septiembre
(ADR-0007) y no tenían milestone (D-98, D-143). La carga con BlurHash y línea brillante está decidida en
D-245 y D-246 (`docs/discovery/artwork-loading-proposal.md`). Antes de especificar:
- repasar ADR-0007 contra el código actual;
- medir la miniatura con portadas reales;
- proponer el tamaño de la portada (D-78).

**M27 APROBADO por el owner el 2026-10-27** tras el paquete 3 (antes: implementado el 2026-10-26). Especificación
`docs/specifications/m27-artwork.md` (D-247, D-248, D-250); dependencias en ADR-0029 y ADR-0030; las
piezas, en `git log --oneline 1856cdf..HEAD`. Servidor y cliente revisados hasta CF17 y auditados
hasta CF16 (CF17 sólo añade pruebas); informes en `docs/quality/m27-*.md`, y los restos de bajo riesgo
en `docs/improvements.md` §30. Estado construido en `docs/architecture/overview.md`. Los mosaicos de
playlists llegaron con M28, **APROBADO** el 2026-10-28 (D-279): spec `docs/specifications/m28-mosaics.md`, informes `docs/quality/m28-*.md`, restos en `docs/improvements.md` §34.

## Mejoras pendientes

Trabajo **decidido pero aplazado** —piezas con diseño escrito, refuerzos de
casos hoy inalcanzables y preguntas de producto sin contestar— vive en
[`docs/improvements.md`](improvements.md), abierto el 2026-10-13 al cerrar M18.

No es un milestone: es la lista de la que se saca trabajo cuando toque, con el
análisis ya hecho y las prioridades razonadas.

**Corrección de M10, álbumes guardados — APROBADA por el owner el 2026-10-28** (D-269): guardar un álbum de YouTube
Music lo copia al servidor (`docs/specifications/saved-album-import.md`), una única vista de álbum rellenada por el
servidor (`unified-album-view.md`, ADR-0031) y una sola lista en la Biblioteca (`single-library-list.md`, migración
0041). Revisión y auditoría en `docs/quality/saved-album-import-review-audit.md` y `unified-album-view-review-audit.md`.

**M16 APROBADO por el owner el 2026-10-28** (D-275): velocidad y ETA reales por descarga, tarjetas Speed y Server free
space (sólo Owner/Admin) en escritorio, barras sólo en descargas en curso y avisos al terminar (uno por suelta, uno por
lote). Especificación `docs/specifications/m16-progress.md`; revisión y auditoría en `docs/quality/m16-review-audit.md`.
