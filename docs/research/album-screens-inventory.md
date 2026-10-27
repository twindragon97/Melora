# Inventario de las dos pantallas de álbum (2026-10-27, para D-262)

Inventario de sólo lectura sobre `cae4eb8`. Rutas del cliente bajo `MeloraClient/lib/`; del servidor bajo
`MeloraServer/src/melora/interfaces/http/routes/`.

## 1. Función × pantalla

| Función | Catálogo `features/catalog/catalog_album_screen.dart` | Externa `features/search/external_album_screen.dart` |
|---|---|---|
| Ruta | `/catalog/album/:id`, uuid (routes.dart:44-45) | `/external/album/:id`, browseId (routes.dart:49-50) |
| Estado | `serverCatalogControllerProvider` global, una sola ranura de detalle; `loadAlbum` server_catalog_controller.dart:630 | `externalAlbumPageProvider(browseId)`, family autoDispose, external_page_providers.dart:159 |
| Repositorio / endpoint | `CatalogRepository.getAlbum` → `GET /api/v1/albums/{id}` | `ExternalPageRepository.album` → `GET /api/v1/external/albums/{browse_id}` |
| Pintado | `DetailScaffold` (escritorio: `DesktopDetailView`, detail_desktop.dart:38) | el mismo `DetailScaffold`, más `inertTrackIds` para filas del proveedor |
| Reproducir / aleatorio | sí | sí; sólo filas con audio, las del proveedor sin toque ni menú (detail_scaffold.dart:278) |
| Contexto de reproducción | `PlaybackContext.album(uuid)`, `album` | `PlaybackContext.externalAlbum(browseId, title)`, `external_album` |
| «Playing from» | `catalog.albumRoute(id)` (detail_scaffold.dart:1426) | `playFromRouteTarget: Routes.externalAlbum` |
| Fuente de «Download all» | `BulkSourceKind.album`, uuid | `BulkSourceKind.externalAlbum`, browseId |
| Resumen de descargas | `download_summary` del servidor, con `matching` recalculado | `TrackListDownloadSummary.from(items)`; no usa el del servidor |
| Guardar / quitar | `PUT/DELETE /me/library/albums?id=` | `PUT/DELETE /me/library/external-albums?browse_id=` (PUT copia el álbum, D-257) |
| Estado guardado | `savedAlbumOverrides[id] ?? user_state.is_saved` | `isSavedExternal(browseId, rowSaysSaved: page.isSaved)` |
| «No longer available» | se parsea, pero `/albums/{id}` nunca manda `upstream` | `upstream:{available:false}` desde la copia; `_onServerItem` conserva la marca |
| Releer | `ListHeaderRefresh` y recarga al volver (`catalogAlbumRouteObserver`) | filas vivas por sondeo de lookup + lote; `ref.invalidate` para reintentar |
| Errores | `CatalogDetailFailureView` | `external.status` ≠ ok → `ErrorState`; notFound / invalidBrowseId → `EmptyState` |
| D-261 | redirige a la externa si llega `browse_id` | — |

## 2. Dónde se construye cada ruta

- `catalog/catalog_artist_screen.dart:216` (rejilla de álbumes) → catálogo
- `search/external_artist_screen.dart:263` → externa
- `search/external_artist_on_server_section.dart:97` (go) y `:147` (push) → catálogo
- `search/search_screen.dart:511` → catálogo; `:528` → externa (móvil)
- `search/desktop_search_screen.dart:461` → catálogo; `:478` → externa
- `home/recent_context_route.dart:11` (`album`) → catálogo; `:16` (`externalAlbum`) → externa
- `library/library_index_screens.dart:320-333` `libraryAlbumRoute` / `savedAlbumRoute`: con browseId → externa
- `library/library_hub_screen.dart:370` → externa
- `home/desktop_home_screen.dart:304` → `savedAlbumRoute`
- `state/catalog_controller.dart:284` `albumRoute` → catálogo; lo usan «Ir al álbum» (detail_scaffold.dart:908)
  y «Playing from» (:1426)

## 3. Diferencias de los endpoints

- **`GET /albums/{id}`** (`_album_detail_body`, catalog.py:369-440): cabecera plana `id, title, primary_artist_id,
  primary_artist_name, release_date, release_type, edition, total_tracks, artwork`, `user_state`, `available_actions`,
  `items[]`, `track_list{kind:"album"}`, `active_bulk`, `download_summary`; `browse_id` sólo en copias (D-261). Sin
  `version` ni `external`.
- **`GET /external/albums/{browse_id}`** (external_pages.py:891-990; la copia en `_serve_album_copy` :666-735): `version`,
  `user_state`, `available_actions`, `album{browse_id, album_id (sólo copia), title, artists[], year, artwork}`,
  `tracks[]` (filas del catálogo o del proveedor), `track_list{kind:"external_album"}`, `active_bulk`, `download_summary`,
  `external{status}`. Guardar sin copia exige además `downloads.request`.
- Diferencias principales: `items` frente a `tracks`; cabecera plana frente a `album{}`; `track_list.kind`; `version`,
  `external.status` y `upstream` sólo en la externa.
- Escuchas: `album` y `external_album` (playback/models.py:20; migración 0031).
- Lote: `Literal["playlist","album","liked","external_album"]` (bulk_downloads.py:59); `external_album` usa las pistas de
  la copia si existe.

## 4. Lo que ya las une

- D-257: `album_provider_ref`; la externa sirve la copia y el lote usa sus pistas.
- D-261 (`3da77a3`, `502f49e`, `0cdf43f`): `browse_id` en `/albums/{id}` y redirección del cliente con historial de
  escritorio corregido.
- Las dos comparten `DetailScaffold`/`DesktopDetailView`, el botón de guardar, `albumHeroMeta`,
  `watchDownloadOverlay` y `ListHeaderRefresh`.
