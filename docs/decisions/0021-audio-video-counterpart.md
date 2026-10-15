# ADR-0021: Una canción con dos `video_id` (audio ATV y videoclip OMV) es una sola grabación

- Status: Accepted (2026-10-15), tras medir sus [VERIFICAR] y la decisión del owner D-162. **§3 original (contraparte en el clic) descartado por medición**; ver «Medido el 2026-10-15».
- Date: 2026-10-15
- Enmienda: **ADR-0020 §2, §3.3, §4.2 y §6** (y por ellos ADR-0001 §5, peldaño R0) **solo** para el caso de la contraparte audio/vídeo. Se escribe como ADR aparte y no como otra revisión fechada de ADR-0020 porque introduce **dos llamadas nuevas al proveedor** (`get_playlist`, `get_watch_playlist`) y una regla de identidad nueva en R0; ADR-0020 ya lleva cuatro enmiendas. Línea añadida en la cabecera de ADR-0020.
- No reabre: D-142, D-150, D-152, D-153, D-154, D-155 (las páginas externas siguen siendo de **solo lectura**: este ADR no les añade ninguna escritura).

## Context

Defecto del owner (2026-10-15): busca «Thunderstruck» y sale en «On your server». Entra en el álbum *The Razors Edge* (desde el chip Albums o desde la página de AC/DC) y la página dice que Thunderstruck hay que descargarla.

Hechos medidos por el orquestador el 2026-10-15:

- Base: Thunderstruck está guardada con `track_recording.video_id = lhg9bYNLvOg`. El catálogo **no tiene duplicados** hoy.
- `search(filter="songs")` ⇒ `lhg9bYNLvOg`, `MUSIC_VIDEO_TYPE_ATV`. `search(filter="videos")` ⇒ `v2AC41dglnM`, `MUSIC_VIDEO_TYPE_OMV`.
- `get_album(browseId)` de *The Razors Edge* ⇒ 12 pistas, **7 ATV y 5 OMV**; Thunderstruck aparece como `v2AC41dglnM` (OMV).
- `get_playlist(album["audioPlaylistId"])` (`OLAK5uy_…`) ⇒ las **12 en ATV**, **en el mismo orden**; Thunderstruck es `lhg9bYNLvOg`.

Hechos del código (2026-10-15):

- `_compose_tracks` (`interfaces/http/routes/external_pages.py:109-167`) y `split_external_tracks` (`interfaces/http/external_track_filter.py:69-95`) cruzan con el catálogo **solo por `video_id`**. Un OMV cuya canción está como ATV sale como externo.
- `YouTubeMusicCatalogProvider.get_album` (`providers/youtube_music.py:332-366`) lee solo `raw["tracks"]`; no lee `audioPlaylistId`. Lo usan la página externa de álbum **y** el resolvedor de M11.
- `split_external_tracks` **descarta** todo candidato cuyo `video_type` no esté en `ALLOWED_VIDEO_TYPES` (`external_track_filter.py:75`).
- El parser de `ytmusicapi` instalado (`.venv/Lib/site-packages/ytmusicapi/parsers/watch.py:6-44`) **sí** expone la contraparte: si la fila es un `playlistPanelVideoWrapperRenderer`, añade `track["counterpart"] = parse_watch_track(...)`, con `videoId` y `videoType`. Verificado en el código, **no** medido en vivo para Thunderstruck.
- El clic (ADR-0020 §6) hace **una** llamada (`get_song_details`, por `_call_click`: cupo propio de 1 plaza, 5 s) y luego R0 **solo** por el `video_id` pedido. §6.1 ya admite dos llamadas por clic si se dice.

**El riesgo mayor no es la página, es la descarga.** Un Download desde esa página manda `v2AC41dglnM`; R0 no lo encuentra y RS materializa **otra** Thunderstruck en el catálogo compartido. ADR-0020 §2 aceptaba «dos `video_id` distintos, dos pistas» pensando en vídeos **sin relación** elegidos por dos personas; aquí el proveedor **dice** que son la misma canción (el conmutador Canción/Vídeo de YouTube Music) y Melora lo ignora. Y el mismo proveedor ofrece una versión u otra según la superficie (estante de canciones y `audioPlaylistId` ⇒ ATV; `get_album`, estante de vídeos, a veces el *Top result* ⇒ OMV), así que el duplicado no sería raro: sería sistemático.

**Referencia de producto (regla `look-at-spotify-first`).** En YouTube Music, el audio y el videoclip oficiales son **una canción con dos vistas** (conmutador Canción/Vídeo, enlazadas por `counterpart`); en Spotify, el videoclip va **pegado a la canción** y no es una entrada aparte del catálogo. Ninguna de las dos enseña al usuario la misma canción como «tuya» en un sitio y «por descargar» en otro. Fuente: comportamiento de los propios productos y el modelo de datos de `ytmusicapi`; no hay documentación oficial citada.

## Options considered

**Página de álbum**

1. Usar solo `get_playlist(audioPlaylistId)` como lista de pistas. Pierde la página entera si falta el id o la llamada falla.
2. **Pedir las dos y sustituir por posición con guarda de título**, quedándose con `get_album` donde no cuadre.
3. Resolver cada OMV con `get_watch_playlist`: N llamadas por página.

**Clic (R0/RS)**

1. No hacer nada: el duplicado es el de ADR-0020 §2, lo corrige el merge (M24). Rechazada: no es un duplicado accidental, es sistemático, y el merge no existe aún.
2. **Una llamada a `get_watch_playlist` por clic para conocer la contraparte, y elegir sobre qué `video_id` actuar antes de R0.**
3. Tabla persistente de alias `video_id → track_id`. Resolvería también la visualización de listas (punto 2), pero es un almacén nuevo con su índice cruzado contra `track_recording.video_id`; se deja para un ADR propio si la medición del punto 2 lo pide.

## Decision

### 1. Página externa de álbum: sustitución por posición con guarda de título

- El adaptador lee además `audioPlaylistId` en `get_album` (campo nuevo `AlbumDetail.audio_playlist_id`, `None` si falta o no tiene forma). Es un parámetro que acabará en el proveedor, así que **se valida con su propio patrón**, por la misma razón que `browse_id` (M11-9). [VERIFICAR] la forma exacta (`OLAK5uy_` + longitud y alfabeto) sobre varios álbumes antes de fijar la expresión.
- Método nuevo del adaptador, `get_album_audio_tracks(playlist_id, *, fallback_artists)`, sobre `get_playlist(playlist_id, limit=<nº de pistas del álbum>)`, con el **mismo** `_track_from_row(row, fallback_artists=album_artists)` (sin el relevo de artistas, D-108 tira las filas). Va por `_call` (cupo general de 4, 15 s).
- **Cuándo se llama:** solo si el álbum trae **al menos una fila OMV** y `audio_playlist_id` existe. Un álbum todo ATV no paga nada. Las dos llamadas **no** pueden ir en paralelo: el id sale de la primera.
- **Sustitución, función pura** (sin E/S, testeable sola): si el número de filas coincide, para cada posición *i* en la que la fila del álbum sea OMV, la de la playlist sea ATV y los títulos coincidan normalizados (casefold, espacios), la fila del álbum toma el `video_id` y el `video_type` ATV de la playlist; el resto de campos sigue saliendo de `get_album`. Si el número no coincide, o el título de una posición no coincide, **esa** fila queda como estaba. La guarda de título detecta un orden distinto, que el recuento solo no ve. **No** se usa la duración: el videoclip suele durar más que el audio.
- **Degradación:** falta `audioPlaylistId`, la llamada falla (`ProviderUnavailable`, timeout, `UpstreamChanged`) o las filas no traen `videoType` ⇒ la página se sirve con las filas de `get_album` **sin cambios** (el comportamiento de hoy) y un aviso en el registro sin el `browse_id`. Nunca una lista vacía por culpa de la segunda llamada. [VERIFICAR] que las filas de `get_playlist` sobre un `OLAK5uy_` traen `videoType`; si no lo traen, la sustitución no se aplica nunca y hay que decidir otra cosa.
- **Dónde vive:** en `ExternalSearchService.fetch_album` (la página), **no** en `get_album`. El resolvedor de M11 también usa `get_album` y cambiarle los candidatos es otra decisión, con su línea base (`matching-baseline.md`); queda en «Qué queda abierto».
- **Coste:** una llamada más al proveedor por apertura de una página de álbum con algún OMV, contra el mismo presupuesto de `m7-search.md` §4.1 y el mismo limitador por usuario de la búsqueda (la página sigue contando como **una** petición del usuario).

### 2. Página de artista y estante de vídeos: sin resolución al mostrar; se resuelve al pulsar

- `top_tracks` de la página de artista y los estantes `VIDEOS`/`TOP` de la búsqueda **pueden** traer el OMV de una canción que está como ATV: el estante de vídeos por definición; las `top_tracks`, [VERIFICAR] (contar `videoType` en `get_artist(<AC/DC>)["songs"]["results"]`). Los *singles* son álbumes (`browse_id`) y pasan por §1.
- **Decisión: no se llama al proveedor por fila para mostrar.** `get_watch_playlist` por cada OMV de una lista son N llamadas por página contra un cupo de 4 compartido con la búsqueda. Si alguna llegara como OMV, saldría como «Not on your server yet» y su Download se rechazaría (§3, D-162). **Medido: 0 de 15** OMV en las canciones top, así que hoy no ocurre.
- Se acepta como excepción mientras la medición diga que es raro. Si las `top_tracks` empezaran a traer OMV a menudo, se reabre con ADR propio.
- En el estante de vídeos de la búsqueda, que sea un videoclip es lo que el usuario buscó; que la fila del estante de canciones ya diga «On your server» en la misma pantalla reduce la confusión.

### Medido el 2026-10-15 (orquestador, YouTube Music real, sin sesión)

- **Contraparte: no existe sin sesión.** `get_watch_playlist` para `v2AC41dglnM` (OMV) y `lhg9bYNLvOg` (ATV), con y sin `radio=True` y sin `limit`: 50 pistas cada vez y **ninguna** con `counterpart` (200 pistas). El §3 original no tiene fuente: se descarta.
- **Lista de audio del álbum:** *The Razors Edge*, *Moonglow* y *Back in Black* traen `audioPlaylistId` con forma `OLAK5uy_` + 33 caracteres `[A-Za-z0-9_-]`, y `get_playlist` devuelve el **mismo número** de pistas que `get_album` (12, 12, 10), **todas ATV** y con `videoType`. En *The Razors Edge*, `get_album` mezcla 7 ATV y 5 OMV; la lista de audio da Thunderstruck como `lhg9bYNLvOg`, la grabación confirmada del catálogo.
- **Dónde más llegan OMV a Melora:** canciones top de AC/DC, Avantasia y Metallica, 0 de 15; géneros Rock, Metal y Classical, 0 de 150; búsqueda externa (filtro `songs`) de tres consultas, 0 de 60. **La página de álbum es la única fuente medida de OMV**, así que §1 es la defensa principal.

### 3. Defensa en el clic: un videoclip no se descarga (D-162)

**Decisión del owner (D-162):** si a `POST /me/downloads/search-result` llega un `video_id` cuyo `musicVideoType` es **OMV**, se **rechaza** con un `422` y código propio (`video_not_audio`), sin escribir nada: Melora sólo descarga la versión de audio. Spotify, la referencia del producto, no tiene videoclips como canciones.

- **Sin red extra:** `plan_materialization` ya recibe `SongDetails` de `get_song_details` y comprueba `musicVideoType` para D-153; la regla nueva es una condición más ahí, antes de R0/RS.
- **Coste medido casi nulo:** tras §1, un OMV sólo llega al clic desde un álbum que caiga a las filas de `get_album` (sin `audioPlaylistId`, recuento distinto o título que no casa). En los tres álbumes medidos no pasa.
- **R0 sobre un OMV ya materializado** (anterior a este ADR) sigue funcionando igual: la regla aplica antes de materializar algo **nuevo**; hoy el catálogo no tiene ningún OMV duplicado (comprobado).
- **Trazabilidad:** el rechazo se registra (sin el `video_id` en claro en el log de acceso) como el resto de rechazos de §3.1.4 de m7-search.
- **No se hace** emparejamiento por título y artista como sustituto de la contraparte: sería la primera regla de identidad del proyecto que no se basa en un identificador, y versiones o remezclas la harían fallar justo donde importa.

### 4. Lo que ve el usuario

Nada nuevo que construir: cuando el `video_id` de la fila coincide con una grabación confirmada, `_compose_tracks` ya emite `local_track_row` con la proyección **del propio usuario** (ADR-0005 §16.1) —disponibilidad y audio—, igual que en la búsqueda. Con §1, Thunderstruck en *The Razors Edge* sale como pista del servidor, reproducible si tiene audio. Las reglas de visibilidad de ADR-0020 §3 (D-150: una pista sin audio dada de alta por otro sale como externa) no cambian, porque el cruce sigue siendo el mismo `_CONFIRMED_VISIBLE_TRACKS_SQL`. Las filas de §2 son la excepción dicha.

### 5. Piezas de implementación, una por encargo, en orden

| # | agente | pieza | prueba que la demuestra (vista en rojo) |
|---|---|---|---|
| 0 | orquestador | Medir los [VERIFICAR] 1-3 de abajo **antes** de las piezas 1 y 5 | — |
| 1 | server-engineer | Adaptador: `AlbumDetail.audio_playlist_id`, leído y validado con su patrón | Unitaria con fixture de `get_album`: id válido ⇒ se lee; ausente o malformado ⇒ `None`. Rojo quitando la validación |
| 2 | server-engineer | Adaptador: `get_album_audio_tracks(playlist_id, *, fallback_artists)` sobre `get_playlist`, valida el id antes de E/S | Unitaria con fixture de playlist `OLAK5uy_`: 12 ATV en orden, artistas heredados; id malformado ⇒ error sin llamar al cliente |
| 3 | server-engineer | Función pura de sustitución por posición con guarda de título | Unitaria: OMV en la posición *k* pasa a ATV; recuento distinto ⇒ intacto; título distinto en *k* ⇒ solo *k* intacta; una fila ATV no se toca. Rojo quitando la guarda de título |
| 4 | server-engineer | `ExternalSearchService.fetch_album` cablea 1-3: segunda llamada solo si hay OMV y id; degradación a `get_album` sin cambios | Unitaria con proveedor falso: sin OMV ⇒ **una** llamada; con OMV ⇒ dos y sustitución; la segunda falla ⇒ filas originales, sin lista vacía |
| 5 | test-verifier | Integración del defecto tal cual: Thunderstruck sembrada con `lhg9bYNLvOg`; la página del álbum (proveedor falso con OMV en `get_album` y ATV en la playlist) la devuelve como fila de catálogo | Rojo quitando la sustitución en `fetch_album` |
| 6 | server-engineer | `plan_materialization`: OMV ⇒ `422 video_not_audio` sin escribir (D-162) | Unitaria: OMV rechazado, ATV sigue igual. Rojo quitando la condición |
| 7 | flutter-client-engineer | Texto del código `video_not_audio` en el Download externo | Unitaria del mapeo |
| 8 | test-verifier | Integración: clic sobre un OMV ⇒ 422 y ninguna fila nueva en `track` ni `track_recording` | Rojo quitando la condición de la pieza 6 |

Las piezas 1-5 arreglan el defecto visible y quitan la única fuente medida de OMV; 6-8 cierran el resto del riesgo de duplicado. Mientras no estén en la imagen que corre, el owner no descarga desde páginas de álbum o artista.

## Rationale

- Se sigue el modelo del propio proveedor (contraparte declarada) en vez de inventar una equivalencia por texto, que ADR-0020 §2 prohíbe para crear.
- La sustitución del álbum es barata (una llamada, solo si hace falta), degrada al comportamiento actual y no toca M11.
- La defensa del clic convierte la página en una comodidad y no en la garantía: aunque §1 falle o §2 deje pasar un OMV, el catálogo no se duplica.

## Consequences

### Positive

- La misma canción se ve igual en búsqueda y en álbum.
- El catálogo compartido prefiere el audio oficial y no acumula pares ATV/OMV.

### Negative / trade-offs

- Un videoclip sin versión de audio en el proveedor no se puede descargar (D-162).
- Una llamada más por página de álbum con OMV.
- Si una página de álbum cae a las filas de `get_album`, sus OMV se ven como externos y su Download se rechaza.

## Qué queda abierto

1. ~~[VERIFICAR] contraparte en vivo~~ — **medido: no existe sin sesión** (ver «Medido»).
2. ~~[VERIFICAR] `videoType` y forma de `OLAK5uy_`~~ — **medido** en tres álbumes.
3. ~~[VERIFICAR] OMV en las canciones top~~ — **medido: 0 de 15**; §2 queda como excepción aceptada sin tabla de alias.
4. Si M11 (matching del catálogo importado) debe usar también la sustitución de §1. No urgente.

## Validation / revisit trigger

- Reabrir si la medición 1 falla, si la 3 muestra OMV frecuentes en `top_tracks`, o si aparece un par ATV/OMV duplicado en `track_recording`.
