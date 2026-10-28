# M28 · Mosaicos de playlists

Fecha: 2026-10-28. Origen: **D-276**, **D-277**. Entradas: `docs/discovery/m28-mosaics-inventory.md` (hechos con
`fichero:línea`, no se repiten aquí), `docs/research/playlist-mosaics.md`, ADR-0007 §6/§6.1 y su **Enmienda (D-277)**,
`docs/specifications/m27-artwork.md` (§2.1 objeto `artwork`, §1.10 interés, §1.11 promoción), ADR-0009.

## 0. Decidido (D-277) y lo que esta spec añade

Del owner: hasta **4 carátulas distintas** (por contenido) en el orden de la playlist; 4 ⇒ 2×2 sin separación con el
radio de cada sitio sobre el conjunto; 1-3 ⇒ **una sola**, la primera; 0 ⇒ degradado con iniciales (como hoy); en la
tarjeta de Home el título sigue encima; Liked Songs fija; mixes fuera (M23). Del orquestador: el **servidor elige** las
componentes al leer y el **cliente las coloca**; sin imagen compuesta, sin migración, sin ruta `/media/mosaic`.

Decisiones del arquitecto en esta spec (marcadas **[DM-n]**):
- **[DM-1] Forma del cable:** campo hermano `artwork_tiles` (§1). `artwork` sigue `null`, reservado a la portada
  subida (fuera de v1, D-10).
- **[DM-2] «Carátula válida»:** la de la cadena de la pista (la misma que pinta su fila) con estado de red
  `available`, **o** `pending` **con BlurHash**. Clave de distinción: `content_hash` si existe; si no, el
  `artwork_id` de la superviviente. Motivo en §3. Consecuencia aceptada: dos `pending` que luego colapsan en la misma
  imagen se ven repetidas hasta la siguiente relectura (no es un defecto).
- **[DM-3] Sin evento nuevo:** `playlist.artwork_changed` (ADR-0009:249) sigue reservado y sin construir (§3).
- **[DM-4] Las teselas nunca esperan:** la espera acotada ([DA-2]) no las incluye (requisito de S2a, §2.2).

## 1. Contrato

Todo **resumen de playlist** que emite el servidor lleva `artwork_tiles`, **siempre presente** (nunca omitido):

```json
"playlist": { "id": "…", "name": "Rock Classics", "track_count": 24, "revision": 7,
  "artwork": null,
  "artwork_tiles": [ {artwork §2.1}, {…}, {…}, {…} ] }
```

| Regla | |
|---|---|
| Longitud | **0, 1 o 4**, nunca otra. El servidor decide el layout; el cliente no recuenta |
| Elementos | El objeto `artwork` de m27 §2.1 tal cual (6 claves, URL firmada para la sesión, `{profile}` en plantilla) |
| Orden | Orden de la playlist: celda 0 arriba-izquierda, 1 arriba-derecha, 2 abajo-izquierda, 3 abajo-derecha |
| Ventana | Sólo ítems con `position < MOSAIC_SCAN_LIMIT` (= 50, constante en `library/rules.py`, ADR-0007 §6) |
| 1-3 distintas | Se manda **1**: la primera |
| Cliente tolerante | Ausente o no lista ⇒ `[]`. Elementos que `ServerArtwork.tryParse` rechaza se descartan. Tras filtrar: 4 ⇒ 2×2; 1-3 o >4 ⇒ sólo la primera; 0 ⇒ degradado. Así un layout futuro (2 o 3 celdas) no rompe al cliente de M28 |

**Seguridad para el cliente instalado (medido):** `PlaylistSummary.fromJson` lee claves concretas e ignora el resto
(`playlists_repository.dart:29-38`); `recently_played_repository.dart:68-78` elige tipo por `kind`, no por presencia de
clave, y no lee `artwork` de la playlist. Nadie discrimina por `artwork_tiles`, y `artwork` no cambia de tipo.

**Dónde sale** (los productores de `playlist_summary_body`, `routes/playlists.py:277`):

| Respuesta | Origen | Teselas |
|---|---|---|
| `GET /me/playlists` | `playlists.py:403-412` | calculadas, una pasada para N playlists |
| `GET /me/playlists/{id}` (cabecera, `playlist` del cuerpo) | `:415-478`, `:325` | calculadas sobre esa playlist |
| `POST` crear y `PATCH` renombrar (`_outcome_summary_response`, `:241-251`) | `:249` | crear ⇒ `[]` sin consulta; `PATCH` ⇒ calculadas (si no, renombrar borraría la portada en el cliente) |
| `GET /me/recently_played`, contexto `playlist` | `recently_played.py:270-277` | calculadas para los ids de `list_playlists_by_ids` |

`playlist_summary_body(summary, artwork_tiles)` recibe la lista ya serializada como **parámetro obligatorio**: ningún
productor puede olvidarlo sin que falle el tipado. Las respuestas de ítems (`add/remove/move`) no llevan resumen. El
cliente no envía `If-None-Match` (medido en `lib/data`), así que una carátula que llega sin cambiar la revisión no queda
escondida tras un `304`.

## 2. Servidor

### 2.1 Consulta (S1)

`ArtworkRefs.resolve_playlist_tiles(user_id, playlist_ids, scan_limit) -> dict[UUID, list[ArtworkRef]]`:
- **Una sentencia** para N playlists: `FROM playlist_item pi JOIN playlist p ON p.id = pi.playlist_id AND p.user_id =
  :user_id AND p.deleted_at IS NULL` (defensa en profundidad: los ids ya vienen filtrados; borrado blando D-180,
  `0024_playlist.py:58`) `JOIN track t … WHERE pi.playlist_id = ANY(:ids) AND pi.position < :scan_limit ORDER BY
  pi.playlist_id, pi.position`. Usa el índice del `UNIQUE (playlist_id, position)` de `0024_playlist.py`.
- La cadena de carátula **se reutiliza, no se copia**: mismo `LATERAL` de álbum, `_LINK_JOINS` y `chains_from_row` /
  `pick_artwork` de `media/artwork_refs.py:46-243`. `_link_columns` gana la columna `content_hash` de la superviviente
  (aditivo; los demás llamadores la ignoran). Resultado: la tesela de una pista es exactamente su `track.artwork`.
- **Sin ids virtuales** (`V`) y **sin encolar backfill**: una pista sin cadena se salta (lo encola su fila al abrir la
  playlist). `/me/playlists` no debe inundar la cola de 500.
- Coste acotado: ≤ 50 × N filas, N ≤ `MAX_PLAYLISTS_PER_USER` = 1000 (`library/rules.py:17`). Aceptado para v1: el caso
  real son decenas; T1 mide 200 × 50 y lo deja en el informe.

Función pura `pick_tiles(pares) -> list[ArtworkRef]`, con `pares` = lista **ordenada** de `(ArtworkRef, content_hash |
None)` (el `ArtworkRef` del cable no lleva hash): filtra válidas [DM-2], distingue por la clave de [DM-2] conservando la
primera aparición, corta en 4; 4 ⇒ 4, 1-3 ⇒ `[primera]`, 0 ⇒ `[]`.

### 2.2 Servido (S2a) y rutas (S2b)

- **S2a:** `ArtworkServing.load(…, playlist_ids=…)` llama a S1 y guarda `RequestArtwork.playlist_tiles: dict[UUID,
  list[ArtworkRef]]`, **incluido en `resolved_refs()`**. Con eso las teselas se firman por sesión, se hacen `touch` y
  las `pending` quedan anotadas en el interés de la sesión (m27 §1.10) ⇒ su llegada viaja por `artwork.changed`.
  Método `playlist_tiles_of(playlist_id) -> list[dict]` con `artwork_object`. **Requisito [DM-4]:** las teselas se
  excluyen **explícitamente** del conjunto que mira `_with_waited_blurhashes` (`needs_interest` trata `pending` como
  sin asentar, que es lo que se quiere para el interés y justo por eso la espera podría cogerlas). Firma nueva de
  `playlist_summary_body`.
- **S2b:** los cuatro sitios de §1. El detalle reutiliza su `artwork.load` añadiendo `playlist_ids=[playlist_id]`.
  Sin `ArtworkServing` configurado ⇒ `[]` (como las filas, `null`).

### 2.3 Persistencia y janitor

**Nada que construir.** Toda tesela sale de la cadena de una pista referenciada por `playlist_item`, y S12 de M27 ya
promociona a `persistent` **todos** los eslabones de esa cadena (m27 §1.11, l. 463), con el desalojo re-comprobando la
referencia en la misma sentencia. No hay fichero derivado, ni fila `generated_mosaic`, ni limpieza a 7 días, ni copia de
seguridad nueva. ADR-0007 §8.6 se cumple por construcción.

## 3. Frescura: cómo se entera el cliente

Medido: el *hub* sólo emite `downloads.*`, `download.progress` y `artwork.changed` (`realtime/hub.py:76-80`); no existe
`playlist.changed`.

| Cambio | Cómo llega |
|---|---|
| Mutación propia (añadir, quitar, mover, renombrar) | `PATCH` ya trae teselas. Para ítems, **C4**: al vaciarse la cola de escrituras de esa playlist con ≥1 éxito de ítem, se relee el detalle si está abierto (`_refetchOnDrain`, hoy sólo para añadir, `playlists_controller.dart:600,828`; el detalle repone el resumen en `:392`) y, si no, `reload()` de la lista (una por vaciado). La hoja «Añadir a playlist» ya hace `reload()` al abrir (`detail_scaffold.dart:1525`) |
| Mutación desde otro dispositivo | Sin empuje (como hoy el nombre o el recuento): en la siguiente relectura. Degradación aceptada |
| Llega la carátula de un ítem de la ventana | Si ya era tesela `pending`+BlurHash: `artwork.changed` la pinta en su celda sin releer. Si no era válida (sin BlurHash): entra en la siguiente relectura. Por eso [DM-2] admite `pending`+BlurHash: sin ello una importación recién hecha se queda en degradado y nada la avisa |

Si el segundo caso molesta en la prueba del owner, la salida es un evento de entidad de playlist genérico (otro
milestone), no uno de portada.

## 4. Cliente

### 4.1 Modelo y parsers (C1a, C1b)

- **C1a:** `PlaylistSummary.artworkTiles: List<String>` (ids), por defecto `const []`, y un `copyWith`. El repositorio
  fusiona cada objeto en el `ArtworkStore` y guarda el id (patrón C1b de m27 §3.1), en `list`, detalle, `create` y
  `update`. **Constructores a mano que borrarían la portada:** `playlists_controller.dart:456` y `_withTrackCount` /
  `_withRevision` (`:1038` y siguiente) pasan a `copyWith`. Grep de `PlaylistSummary(` en `lib` y `test` al empezar.
- **C1b:** `RecentContext` gana `artworkTiles` para `kind == playlist`, leyendo `playlist.artwork_tiles` con la misma
  regla tolerante (`recently_played_repository.dart:68-78`), y fusiona en el almacén.

### 4.2 `PlaylistCover` (C2), `lib/ui/playlist_cover.dart`

`PlaylistCover({tiles, fallbackLabel, gradientKey, size, radius, initialsFontSize, gloss})`:
- 4 ids ⇒ `ClipRRect(radius)` sobre una rejilla 2×2 de `ArtworkImage.server`, cada una de `size/2`, **sin separación y
  sin radio propio**. El perfil por celda sale solo: `ArtworkImage` lo elige por su caja (m27 §3.5), o sea media caja.
- 1 id ⇒ un `ArtworkImage.server` a tamaño completo. 0 ⇒ el `ArtworkImage` de hoy con `gradientKey` + iniciales.
- Cada celda: BlurHash ⇒ fundido 200 ms ⇒ imagen (m27 §3.5). Celda sin nada en el almacén ⇒ el color de fondo del
  degradado de la playlist (nunca iniciales en un cuarto).
- Cambio de composición: fundido cruzado de 200 ms del conjunto; **en seco** con `disableAnimations` **o**
  `reduceMotion` (`ui-feedback-guide.md`).
- Accesibilidad: **una** etiqueta para toda la portada, la que ya tiene el sitio (o «Portada de {nombre}»); celdas con
  `ExcludeSemantics`. El brillo (`gloss`) va sobre el conjunto, no por celda.
- `gradientKey` sigue saliendo de `coverGradientForList(id)`, sólo como relleno del caso 0 (D-277.3).

### 4.3 Sitios (C3a cabecera, C3b móvil, C3c escritorio)

| # | Sitio | Lógicos | Pieza |
|---|---|---|---|
| 1 | Cabecera: `playlist_screen.dart:190` → `DetailScaffold` (`detail_scaffold.dart:183,251,335`) y `detail_desktop.dart:44-45,192`. Hoy aceptan un solo `coverArtworkId`: ganan `coverTiles` | 128 / 196 | C3a |
| 2 | Barra lateral `desktop_sidebar.dart:274` | 30 | C3c |
| 3 | Rejilla de Library escritorio `desktop_library_screen.dart:314` | 168-225 | C3c |
| 4 | Índice de playlists móvil `library_index_screens.dart:293` (`PlaylistCard`) | 48-56 | C3b |
| 5 | Hub de Library `library_hub_screen.dart:378` (`PlaylistCard`) | 48 | C3b |
| 6 | Hoja/modal «Añadir a playlist» `detail_scaffold.dart:1548` (móvil y escritorio) | 44 | C3b |
| 7 | Accesos rápidos escritorio `desktop_home_screen.dart:277` | 48 | C3c |
| 8 | Home «Your playlists» `home_screen.dart:530` (`PlaylistCard` grid: título **encima** con el sombreado inferior existente, `playlist_card.dart:85-98`) | 150 | C3b |
| 9 | Home «Recently played», playlist `home_screen.dart:408` | 132 | C3b |
| 10 | Escritorio «Recently played», playlist `desktop_home_screen.dart:604` | el del *tile* | C3c |

**Fuera:** mixes (`home_screen.dart:459`, `desktop_home_screen.dart:497`, `playlist_screen.dart:289`), Liked Songs
(`'gnr'` + ♥) y la fila-icono «Your playlists» del hub. `PlaylistCard` gana un parámetro **aditivo** `tiles` junto a
`gradientKey` (no lo sustituye); su comentario de `playlist_card.dart:19-25` se actualiza.

### 4.4 Frescura (C4)

§3, primera fila: quitar y mover también relanzan la relectura al vaciar la cola, no sólo añadir.

## 5. Privacidad

- La playlist es privada: las teselas sólo salen en respuestas autenticadas del dueño; S1 filtra por `user_id` y
  `deleted_at` en la propia sentencia. Una playlist ajena o borrada no produce teselas (404 uniforme existente).
- Las carátulas son catálogo compartido: la URL firma `artwork_id` + sesión del que pide (ticket de m27 §1.8). El
  objeto no lleva nada de la playlist ni de su dueño, y no hay ruta ni fichero de mosaico que enumerar.
- `touch` sobre teselas sólo actualiza `last_accessed_at`, como cualquier carátula servida.

## 6. Pruebas

| Id | Lado | Qué | Mutación obligatoria (verla en rojo, pegar salida, revertir) |
|---|---|---|---|
| U-S1 | servidor unit | `pick_tiles`: 4 distintas en orden; 4 del mismo álbum ⇒ 1; 2-3 ⇒ 1 (la primera); 0 ⇒ []; sin carátula se salta; `pending` sin BlurHash se salta, con BlurHash entra; mismo `content_hash` con distinto id ⇒ una; `unavailable` se salta | quitar la deduplicación |
| U-S2 | servidor unit | `playlist_summary_body` siempre emite `artwork_tiles` y `artwork: null`; una tesela `pending` no entra en la espera acotada | omitir la clave con lista vacía; meter teselas en la espera |
| T1 | servidor integración | nº de sentencias de S1 igual con 1 y con 30 playlists; `position = 50` no entra y 49 sí; id de otro usuario o borrada ⇒ sin teselas; alias ⇒ superviviente; `PATCH` y `recently_played` las traen; `/me/playlists` no espera a teselas `pending`; tiempo de 200 × 50 en el informe | quitar el filtro de `user_id` |
| U-C1 | cliente unit | parser tolerante (ausente, no lista, basura, 2 o 3 ⇒ 1, 5 ⇒ 1); fusión en el almacén; `_withTrackCount`/`_withRevision`/optimistas conservan las teselas; `RecentContext` | volver a construir `PlaylistSummary` a mano |
| W-C2 | cliente widget | 4 ⇒ 4 celdas `size/2` y un solo recorte; 1 ⇒ una; 0 ⇒ iniciales; una sola etiqueta semántica; sin fundido con `disableAnimations` y con `reduceMotion` | dar radio a cada celda |
| W-C3 | cliente widget | los 10 sitios pintan `PlaylistCover`; toda llamada a `coverGradientForList` en `lib/features` va en una lista de argumentos que también pasa `tiles:`/`coverTiles:`, salvo una lista nombrada de excepciones para los mixes (prueba de arquitectura). *Corregido en implementación: la versión anterior («ninguna llamada con un id de playlist») contradecía §4.2, donde el degradado sigue saliendo de ahí para el caso 0* | dejar uno |
| U-C4 | cliente unit | quitar y mover con detalle cerrado ⇒ una `reload()` tras vaciar; con detalle abierto ⇒ relee el detalle | quitar la relectura de `moveItem` |

## 7. Piezas (una por encargo; implementación + unitarias juntas, integración aparte)

| Pieza | Lado | Qué | Depende | Paralelo con |
|---|---|---|---|---|
| S1 | servidor | consulta + `pick_tiles` + U-S1 | — | cliente |
| S2a | servidor | `ArtworkServing`/`RequestArtwork`, exclusión de la espera, firma de `playlist_summary_body` + U-S2 | S1 | cliente |
| S2b | servidor | los cuatro productores de §1 | S2a | cliente |
| T1 | `test-verifier` | integración de servidor | S2b | **ninguno** (usa `melora_ci`) |
| C1a | cliente | `PlaylistSummary`, repositorio, almacén, constructores del controlador + U-C1 | — (contrato fijado aquí) | servidor |
| C1b | cliente | `RecentContext` + su parte de U-C1 | C1a | servidor |
| C2 | cliente | `PlaylistCover` + W-C2 | — | servidor |
| C3a | cliente | cabecera móvil y escritorio | C1a, C2 | servidor |
| C3b | cliente | sitios 4, 5, 6, 8, 9 | C1b, C2 | servidor |
| C3c | cliente | sitios 2, 3, 7, 10 + W-C3 | C3b | servidor |
| C4 | cliente | relectura al vaciar + U-C4 | C1a | servidor |
| R / A | `code-reviewer` / `security-auditor` | diff completo, antes del paquete del owner | todo | entre sí |

Servidor en serie; cliente en serie entre sí y solapable con el servidor (`model-policy.md` regla 7). Antes del
paquete: reconstruir `api` + `worker` (la imagen no recoge commits).

## 8. Aceptación del owner (móvil y escritorio)

1. Playlist con pistas de ≥4 álbumes distintos: 2×2 sin separación en barra lateral, Library, Home, accesos rápidos,
   «Recently played», cabecera y hoja «Añadir a playlist»; mismo radio que hoy; en Home el título se lee encima.
2. Playlist con 4 pistas del mismo álbum, o con 2-3 álbumes: **una** portada, la de la primera pista.
3. Playlist vacía: degradado con iniciales. Añadir una pista desde la hoja: la portada aparece sin reiniciar.
4. Reordenar o quitar pistas de las cuatro primeras: el mosaico cambia al volver a la lista, sin reiniciar.
5. Renombrar: la portada se conserva.
6. Liked Songs y los mixes, iguales que antes.
7. Con «reducir movimiento» del sistema: las portadas aparecen sin fundido.
8. Lector de pantalla: la portada se anuncia una vez, no cuatro.

## 9. Fuera de M28

Mixes (M23); portada subida (D-10, usaría `artwork`); evento de entidad de playlist (§3); composiciones de 2-3.
