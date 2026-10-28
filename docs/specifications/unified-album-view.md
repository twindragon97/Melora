# Una única vista de álbum, rellenada por el servidor (D-262, D-263)

Estado: **implementada**, aprobada por el owner el 2026-10-27 (D-264) y entregada en `3ab8875..6235b8e`
(2026-10-28), pendiente del APROBADO tras su prueba. Sustituyó la redirección de D-261 (`3da77a3`, `502f49e`,
`0cdf43f`), que ya no existe. Hallazgos y arreglos: `docs/quality/unified-album-view-review-audit.md`.

Entradas (no re-derivar): `docs/discovery/open-questions.md` D-261..D-263;
`docs/research/album-screens-inventory.md` (en adelante **INV**); `docs/research/unified-album-view.md`
(**INVEST**, opción A elegida); `docs/specifications/saved-album-import.md` (**D257**).

## 0. Fuente viva: YouTube Music, nunca YouTube

La única fuente externa de **álbumes** es **YouTube Music** (ytmusicapi, browse ids `MPREb_…`, valor de
proveedor `youtube_music`, el mismo de `album_provider_ref`). **La resolución de un álbum nunca va a YouTube
a secas**: la búsqueda de vídeos de youtube.com y yt-dlp son sólo el camino de **adquisición de audio**, que
esta especificación no toca. Todo nombre nuevo usa `ytm`/`youtube_music`, nunca `yt`/`youtube`.

## 1. Referencia de álbum

### 1.1 Formato

Una referencia (`ref`) es **un único segmento de ruta**, igual en cliente y servidor:

| forma | ejemplo | significado |
|---|---|---|
| UUID desnudo | `5f0c…-…` | álbum del catálogo del servidor (`album.id`) |
| `ytm:` + browse id | `ytm:MPREb_abc123` | álbum de YouTube Music; regex `^ytm:MPREb_[A-Za-z0-9_-]{1,32}$` (el CHECK de 0031/0040) |

Cualquier otra cosa ⇒ 404 `album.invalid_ref`, sin proveedor ni base de datos. El prefijo explícito (y no
detección por formato) deja sitio a otro proveedor sin ambigüedad. El cliente codifica el segmento
(`Uri.encodeComponent`) al construir la ruta; la pieza C-A comprueba que `:` sobrevive ida y vuelta en
go_router en los dos shells.

### 1.2 Referencia canónica (decisión de esta especificación)

> **Canónica = `ytm:{browse_id}` siempre que el álbum tenga fila en `album_provider_ref`; si no, el UUID.**

**Se aparta de la redacción de INVEST §6-A** («UUID si existe copia») y se dice por qué:

- La copia es una **caché de YouTube Music**, no una identidad propia del catálogo (D257 §3.1). La identidad
  que el usuario vio y guardó es la de YouTube Music; es la lección de Spotify (*relinking*): la identidad
  guardada no cambia aunque cambie lo que se sirve (INVEST §1).
- **Hoy ya es así en todo el servidor**: D257 §3.2 mantiene `track_list = {kind: external_album, id:
  browse_id}` en las copias; el lote `external_album` lee la copia (D257 §2, S4c); `recently_played._album_key`
  (`routes/recently_played.py:120-124`) funde el UUID de una copia en la clave `external_album`; D-261 manda
  las copias a la página por browse id. Con esta regla **ningún** `kind` del servidor cambia (§5).
- **Estable al guardar**: un álbum vivo `ytm:X` que el usuario guarda pasa a tener copia y su canónica sigue
  siendo `ytm:X`. Con la regla de INVEST cambiaría a UUID y partiría historial y rutas en dos.
- `album_provider_ref` no se borra nunca (sin `DELETE` para `melora_app`, D257 §1.1), así que un `ytm:` es un
  alias permanente.

Caso límite: un álbum sólo del servidor (UUID) que **más tarde** quede enlazado a YouTube Music pasa a
canónica `ytm:`. Sus escuchas `album`/UUID antiguas ya las funde `_album_key`. Hoy no hay ningún camino que
enlace un álbum existente (la importación crea siempre `album` nuevo, D257 §1.2), así que es teórico; ver
el final de §8.

## 2. Endpoint único

### 2.1 Ruta

**`GET /api/v1/albums/{ref}`**. Subsume la ruta actual `GET /api/v1/albums/{id}` (un UUID es un `ref`
válido) y **cambia su forma de respuesta**: es una ruptura sobre una ruta existente, aceptada porque el
cliente del owner se compila y se instala junto con la imagen del servidor (recordar reconstruir `api` +
`worker`). `GET /api/v1/external/albums/{browse_id}` **se retira en la misma entrega** (pieza S-B): un
envoltorio tendría que devolver la forma vieja, que es justo lo que se retira. Escrituras (`PUT/DELETE
/me/library/...`) y `POST` de lotes **no cambian** (§3).

### 2.2 Orden de resolución

1. Parsear `ref` (§1.1). Inválida ⇒ 404 `album.invalid_ref`.
2. **UUID**: `album` no existe ⇒ 404 `album.not_found`. Con fila en `album_provider_ref` ⇒ paso 3 con su
   browse id (`source = "copy"`). Sin ella ⇒ **álbum del servidor** (`source = "catalog"`), cuerpo desde
   `_album_detail_body` (`catalog.py:369-440`, hoy) adaptado a §2.3.
3. **`ytm:` con copia** ⇒ servir la copia **con cero llamadas al proveedor**, exactamente D257 §3.2 pasos
   3-5 (incluye el refresco en segundo plano de §3.3 y, con `fetched_at` NULL, el paso 4: página viva +
   completar la lista). `source = "copy"` (o `"youtube_music"` en ese paso 4).
4. **`ytm:` sin copia** ⇒ YouTube Music en vivo (`fetch_album`, como `external_pages.py:891-990` hoy),
   `source = "youtube_music"`. **Abrir nunca escribe en el catálogo compartido** (D-263, descartada la B).

### 2.3 Forma de la respuesta

Base: la página externa de hoy (INV §3), con los cambios marcados **[nuevo]**.

```json
{
  "version": 586,                                            // versión de «mis descargas», como hoy (m19 §1.2, ADR-0027): la compara el sondeo de filas vivas
  "source": "catalog | copy | youtube_music",               // [nuevo]
  "album": {
    "canonical_ref": "ytm:MPREb_… | <uuid>",                 // [nuevo] §1.2
    "album_id": "<uuid> | null",                             // copia o servidor; null en vivo
    "browse_id": "MPREb_… | null",                           // copia o vivo; null en servidor
    "title": "…",
    "artists": [{"id": "<uuid>|null", "browse_id": "…|null", "name": "…"}],
    "year": 1999,                                            // release_year o año de release_date
    "release_date": "YYYY-MM-DD | null",                     // [nuevo aquí] sólo servidor
    "release_type": "…|null", "edition": "…|null",           // [nuevo aquí] sólo servidor
    "total_tracks": 12,
    "artwork": { … }                                         // cadena de carátulas actual
  },
  "user_state": {"is_saved": true},
  "available_actions": ["save_album", …],
  "items": [ /* filas, §2.4 */ ],                            // [nuevo nombre] antes `items` / `tracks`
  "track_list": {"kind": "album | external_album", "id": "<uuid> | MPREb_…",
                 "supports_bulk_download": true, "revision": <int> | null},
  "active_bulk": { … } | null,
  "download_summary": { … },
  "external": {"status": "ok | unavailable | rate_limited | not_found | invalid_browse_id"}
}
```

- **`track_list`** se deriva de la canónica: `ytm:X` ⇒ `{external_album, X}`; UUID ⇒ `{album, uuid}`. Es lo
  que ya mandan hoy los dos endpoints, así que lote, recuadro D-209/D-214 y escucha no cambian. Lleva
  también `supports_bulk_download` y `revision` tal como los emite el contenido de cada fuente (el cliente
  lee `supports_bulk_download` para habilitar «Descargar todo»); la página viva que no se pudo leer manda
  `supports_bulk_download: false` y `revision: null`, para que la forma sea constante.
- **Excepción: página viva que no se pudo leer** (YouTube Music `unavailable`/`rate_limited`): `album: null`,
  `items: []`, **sin `version` ni `download_summary`** (no se lee «mis descargas»), `track_list` de forma
  constante como arriba. `user_state` y `available_actions` sí salen de la base (sin proveedor), de modo que
  una copia con `fetched_at` nulo o una fila heredada se ve guardada, y se conserva el refresco de la copia.
- **`download_summary`** lo da **siempre el servidor**, con `matching` recalculado como hoy en el catálogo;
  el cliente deja de calcularlo desde las filas (`TrackListDownloadSummary.from`, hoy en la externa). Las
  filas marcadas sin audio no cuentan (D257 §3.2.3).
- **`external.status`** siempre presente; `"ok"` cuando no se consulta a YouTube Music (`catalog`, `copy`).
- **`user_state.is_saved`**: `saved_album` del usuario sobre `album_id` **o** su fila heredada de
  `saved_external_album` para ese browse id (como hoy la externa, `external_pages.py:561-586`): una fila cuya
  conversión de arranque sigue fallando debe verse guardada. En vivo sin copia y sin fila heredada, `false`.
- **`available_actions`**: los calcula el servidor con la regla de D257 §3.2.5, incluido que guardar sin
  copia exige además `downloads.request`. El cliente no conoce esa regla; sólo lee la lista.
- Sin `browse_id` suelto en la raíz (el campo D-261 de `/albums/{id}` desaparece con la forma vieja).

### 2.4 Filas

Una sola lista `items` con la **unión de filas que ya compone la página externa** (`external_pages.py:385-436`):
fila del catálogo (lleva la clave `track`) o fila del proveedor (sin `track`). En `catalog` y `copy` todas
son del catálogo. Aditivo sólo en filas de copia marcadas: `upstream: {"available": false}`, **nunca la
fecha** (D257 A3).

**Riesgo de discriminador (memoria «aditivo no basta si el parser discrimina»):** el cliente decide tipo de
fila **por presencia de `track`** (`search_responses.dart:416-427`). Por tanto: (a) ninguna fila de proveedor
puede llevar jamás una clave `track`; (b) el cliente tiene **un solo parser de filas** para esta respuesta,
no `TrackListItemResponse` para unas y el de la externa para otras; (c) S-A comprueba que la fila del
catálogo de `catalog_row` lleva todo lo que `DetailScaffold` lee hoy de `items` del catálogo (posición, like,
disponibilidad, asset) y añade lo que falte como campo aditivo, diciendo cuál en su informe.

## 3. Acciones bajo una referencia

| acción | cómo, con la canónica `c` | cambia el servidor |
|---|---|---|
| Guardar / quitar | `ytm:X` ⇒ `PUT/DELETE /me/library/external-albums?browse_id=X` (crea la copia si falta, D-257, `downloads.request` sólo al crear); UUID ⇒ `PUT/DELETE /me/library/albums?id=` | no |
| «Download all» | `ytm:X` ⇒ `BulkSourceKind.externalAlbum` + X (con copia lee `album_track`, D257 S4c); UUID ⇒ `BulkSourceKind.album` | no |
| Contexto de escucha | `ytm:X` ⇒ `external_album`, X y título (D-215); UUID ⇒ `album`, uuid | no |
| «Playing from» | `Routes.albumPage(c)` | — |
| «Go to album» (menú de pista) | `Routes.albumPage(uuid del álbum de la pista)`; el servidor resuelve y el cliente reemplaza si es copia | — |

El cliente **reparte por el tipo de ref**, que es mecánico; la decisión de fuente (copia, servidor, vivo) es
sólo del servidor. Recently played ya funde `album` y `external_album` de una copia en una tarjeta
`external_album` (`recently_played.py:120-147`, hoy), y su ruta pasa a `Routes.albumPage('ytm:'+id)` o
`Routes.albumPage(uuid)`. Historial y escuchas no se reescriben.

## 4. Cliente

### 4.1 Pantalla y estado

- **Una pantalla** `features/album/album_screen.dart` (`AlbumScreen(ref)`) sobre el `DetailScaffold` /
  `DesktopDetailView` que ya comparten las dos; sustituye a `CatalogAlbumScreen` y `ExternalAlbumScreen`
  (se borran).
- **Estado por ref**: `albumPageProvider(ref)`, `FutureProvider.autoDispose.family`, como
  `externalAlbumPageProvider` (`external_page_providers.dart:159`). Se retiran `loadAlbum` y las ranuras
  `albumDetail*` de `ServerCatalogController` (la ranura global única que obligaba a comprobar
  `requestedAlbumId`). Hoy además las leen `features/detail/bulk_download_action.dart` y
  `data/api/catalog_repository.dart`: C-A comprueba qué usan y lo pasa al provider nuevo.
- **Repositorio**: `AlbumRepository.page(ref)` → `GET /api/v1/albums/{ref}`, modelo `AlbumPage` con el parser
  único de §2.4. Se retiran `CatalogRepository.getAlbum` y `ExternalPageRepository.album`.
- **Filas del proveedor**: sin toque ni menú (`inertTrackIds`, como hoy la externa); se conserva el sondeo de
  lookup + lote que hoy aviva esas filas.
- **Releer**: `ListHeaderRefresh` y reintento ⇒ `ref.invalidate(albumPageProvider(ref))`. La recarga al volver
  (`catalogAlbumRouteObserver`) se conserva para la pantalla nueva: es la que refresca guardado/descargas al
  volver de otra página.
- **Guardado**: un solo estado optimista keyed por canónica en lugar de `savedAlbumOverrides[id]` +
  `isSavedExternal(browseId)`. Si unificar los dos mapas toca Library más allá de leerlos, C-D lo limita a
  despachar por tipo de ref y lo dice.
- **Errores**: 404 `album.invalid_ref`/`album.not_found` ⇒ `EmptyState`; `external.status ≠ ok` ⇒
  `ErrorState` con reintento; resto ⇒ `CatalogDetailFailureView`. Marcas «No longer available» de D-258 (C2
  de D257) sin cambios.
- `ui-feedback.md`: la sustitución de ruta no anima ni avisa (es la misma página); guardar sigue optimista y
  un error deja marca persistente.

### 4.2 Canónica ≠ pedida

Si `page.album.canonicalRef != ref`, **una sola vez** por pantalla: `desktopHistoryProvider.replaceCurrent(t)` y
`context.replace(t)` con `t = Routes.albumPage(canonical)` (el patrón de `catalog_album_screen.dart:121-134`, hoy).
Pide la canónica de nuevo (lectura de base de datos, sin proveedor en una copia); se acepta.

**Arreglo del hallazgo MEDIUM de 0cdf43f**: `replaceCurrent` (`desktop_router.dart:90-97`) sobrescribe
`entries[index]`; si `entries[index-1] == location` deja `X, X` y Atrás no hace nada visible. Debe, en ese
caso, **quitar la entrada actual y bajar `index`**. Prueba unitaria propia (pieza C-C).

### 4.3 Rutas y entradas (INV §2)

- `Routes.albumPage(ref)` = `/albums/:ref` en `mobile_router.dart` y `desktop_router.dart`. **No** se usa
  `Routes.album`: ese nombre y `/album/:id` ya existen (`routes.dart:25-26`) para el álbum del mock de la fase
  de prototipo (`catalog_controller.dart:285`); C-B comprueba si aún tiene uso y, si no, lo retira. Se **borran**
  `/catalog/album/:id` y `/external/album/:id` (`routes.dart:44-45, 49-50`), `catalog.albumRoute` y
  `Routes.externalAlbum`. Una prueba falla si queda alguna referencia a ellas.
- Cada entrada pasa la **mejor ref que ya conoce** (con `browse_id`, `ytm:` directo, y no hay reemplazo):

| entrada (INV §2) | ref |
|---|---|
| `catalog_artist_screen.dart:216`, `external_artist_on_server_section.dart:97/147`, `search_screen.dart:511`, `desktop_search_screen.dart:461` | UUID |
| `external_artist_screen.dart:263`, `search_screen.dart:528`, `desktop_search_screen.dart:478` | `ytm:` |
| `recent_context_route.dart:11` / `:16` | UUID / `ytm:` |
| `library_index_screens.dart:320-333` (`libraryAlbumRoute`, `savedAlbumRoute`), `library_hub_screen.dart:370`, `desktop_home_screen.dart:304` | `ytm:` si hay browse id; si no, UUID |
| «Go to album» (`detail_scaffold.dart:908`), «Playing from» (`:1426`) | UUID del álbum / canónica del contexto |

- Se borra la redirección D-261 (`_redirectToExternalAlbum`, `_hasRedirected`, `albumDetailBrowseId`).
- Contexto de reproducción: un solo `PlaybackContext.album(ref, title)` que produce `album` o
  `external_album` según el tipo de ref; sustituye a `PlaybackContext.album(uuid)` y
  `PlaybackContext.externalAlbum(...)`. «Playing from» deja de usar `playFromRouteTarget: Routes.externalAlbum`.

## 5. Migración de datos

**Ninguna, y sin migración 0041.** Consecuencia directa de §1.2: escuchas (`album`, `external_album`, CHECK de
0031), lotes (`album`, `external_album`), `track_list.kind` y Recently played conservan sus claves. 0040 sigue
intacta.

**ADR:** sí. No hay esquema nuevo, pero se rompe una ruta existente y se fija el contrato de identidad de un
álbum (prefijo `ytm:`, regla de canónica, retirada de `/external/albums`). Va como ADR propio (pieza D-0,
sólo documento) antes de S-A1.

## 6. Pruebas y criterios de aceptación

**Automáticas** (servidor): parseo de ref (UUID, `ytm:` válida, inválidas ⇒ 404 sin proveedor); UUID de copia ⇒
`canonical_ref = ytm:`, `source = copy`, **cero llamadas al proveedor**; `ytm:` con copia ⇒ ídem; `ytm:` sin
copia ⇒ vivo, sin escrituras en el catálogo (contar filas antes/después); UUID sin enlace ⇒ `catalog`,
`track_list.kind = album`; dos usuarios: `user_state` de cada uno sin ver el del otro; `upstream` sin fecha;
`available_actions` con y sin `downloads.request`; la ruta `/external/albums/…` responde 404 tras S-B.
**Cliente**: parser único con filas mixtas; `replaceCurrent` sin duplicado; ninguna referencia a rutas viejas;
reemplazo de ruta una sola vez.

**A mano (owner, móvil y escritorio)**:
1. Un álbum guardado abierto desde Búsqueda «On your server», la página del artista, Library, Home y Recently
   played muestra **la misma página** (mismas pistas, mismo estado de guardado, «Ya no disponible» igual).
2. En escritorio, abrir ese álbum desde la búsqueda y pulsar **Atrás una vez** vuelve a la búsqueda; Adelante
   vuelve al álbum.
3. Un álbum de YouTube Music sin guardar se ve, se reproduce lo que tiene audio, y al pulsar **Save** cambia el
   corazón al instante; al reabrirlo sigue guardado y la URL/historial no cambia de álbum.
4. «Download all» en un álbum guardado y en uno sólo del servidor encola el lote y el recuadro de estado se
   rellena.
5. Reproducir desde el álbum y abrir «Playing from» lleva a esa misma página; en Recently played aparece **una**
   tarjeta del álbum, no dos.
6. «Go to album» desde una pista de un álbum guardado abre la página del álbum guardado.

## 7. Piezas (una por encargo)

S-A cambia la forma de `GET /albums/{id}`, así que las pruebas existentes que leen ese cuerpo se ponen en rojo **a
propósito** (unas 86 de integración en 7 ficheros, más las unitarias de `_album_detail_body` y de la página
externa); S-B hace lo mismo con las de `external_pages`. Repararlas es trabajo propio y va en piezas aparte, para
que ningún agente se quede sin turnos con un `catalog.py` a medias (`agent-boundaries.md`).

| # | lado | toca | depende de | en paralelo |
|---|---|---|---|---|
| D-0 | documento | ADR del contrato de identidad del álbum (§5) | — | sí |
| S-A1 | servidor | resolutor de ref + `GET /albums/{ref}` (`routes/catalog.py`, reutiliza la copia/vivo de `external_pages.py`) + unitarias nuevas; las viejas del cuerpo quedan rojas y se listan en el informe | D-0 | con cliente |
| S-A2 | servidor | reparar las unitarias rojas por S-A1 | S-A1 | con cliente |
| T-A1 | prueba | integración nueva de §6 servidor | S-A2 | con cliente |
| T-A2 | prueba | reparar la integración existente que lee `/albums/{id}` | T-A1 | con cliente |
| S-B1 | servidor | retirar `GET /external/albums/{browse_id}` y sus helpers huérfanos (comprobar llamadores de `_serve_album_copy`/`_album_detail_body`) | T-A2 | con cliente |
| T-B | prueba | reparar o retirar las pruebas de `external_pages` rotas por S-B1 + batería completa | S-B1 | con cliente |
| C-A | cliente | `AlbumRepository`, modelo/parser `AlbumPage`, `albumPageProvider`, `AlbumScreen`, ruta `/albums/:ref` en los dos routers, reemplazo una vez (§4.2) + pruebas | contrato de S-A1 | con servidor |
| C-B | cliente | todas las entradas de §4.3, borrar las dos pantallas, rutas viejas y D-261 + prueba de no-referencias | C-A | con servidor |
| C-C | cliente | `replaceCurrent` con deduplicación + prueba unitaria | — | sí |
| C-D | cliente | guardar, «Download all», `PlaybackContext.album(ref,title)`, «Playing from» por tipo de ref + pruebas | C-B | con servidor |

Orden: las piezas de servidor y prueba van estrictamente en secuencia (comparten `melora_ci`). Cliente: C-C en
cualquier momento; C-A → C-B → C-D en secuencia (mismo subtree). Cliente y servidor pueden solaparse
(`model-policy.md` regla 7). Antes del paquete de prueba: revisión y auditoría del diff (`milestone-gates.md`).

**Entrega:** la forma nueva no es aditiva y el cliente instalado elige el tipo de fila por la clave `track`, así que
**no se reconstruye `api` + `worker` hasta que el cliente nuevo esté listo para entregarse**. Durante el trabajo el
humo va contra la batería, no contra el servidor del owner. El paquete de prueba dice: instalar primero el cliente
nuevo y luego reiniciar el servidor.

## 8. Preguntas para el owner

**P1. Álbum guardado que desaparece entero de YouTube Music.** Hoy D-258 pone en gris pistas sueltas, pero un
álbum retirado se ve como `UNAVAILABLE` (D257 §1.3: `NOT_FOUND` no se dispara en la práctica), así que la copia
**se sigue sirviendo tal cual**. Spotify deja lo guardado en la biblioteca, en gris, con sus metadatos
[terceros]. **Recomendación:** no hacer nada ahora (ya se comporta bien: la copia se ve y lo descargado suena);
cuando exista la detección de `improvements.md` §31, aplicar la marca D-258 a todas las pistas sin audio.

**P2. Mostrar las pistas que la copia no tiene frente a YouTube Music.** Spotify no lo hace (sirve su
versión sin comparar); Plex+TIDAL mezcló local y remoto y produjo álbumes con huecos y duplicados (INVEST §4).
**Recomendación:** no; el refresco de D257 §3.3 ya incorpora pistas nuevas en segundo plano. Queda como
mejora futura si se echa en falta.

**Decidido sin preguntar (teórico):** un álbum sólo del servidor que más tarde quedara enlazado a YouTube Music
pasaría a su página de YouTube Music automáticamente y sin aviso, como Spotify al sustituir versiones; hoy no hay
ningún camino que lo enlace (§1.2).
