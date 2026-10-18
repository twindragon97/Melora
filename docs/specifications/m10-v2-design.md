# M10 v2 — Diseño de los tres hallazgos del owner

> **Lo construido (M10 v2, 2026-10-18): `docs/specifications/m10-v2-as-built.md`; donde difieran, manda ese.**

Fecha: **2026-10-18**. Entradas: `docs/specifications/m10-owner-findings-v2.md`,
`docs/discovery/m10-v2-findings-research.md`, decisiones **D-209 a D-213**
(`docs/discovery/open-questions.md`). Sin código: esto es el plan que ejecutan
las piezas del §5.

Rutas: cliente `MeloraClient/lib`, servidor `MeloraServer/src/melora`.

---

## A. Álbum externo = «hijo» de la playlist (D-209)

### A.1 Alcance: toda página de álbum externo, guardado o no

**Recomendación:** los controles de playlist aparecen en **cualquier** página de
álbum de YouTube Music, esté guardado o no.

Por qué: el conjunto de controles es una propiedad **del tipo de página**, no de
la pertenencia a la biblioteca. Save sólo cambia qué hay en tu biblioteca, no lo
que la página sabe hacer. En Spotify y YouTube Music la página de un álbum es
idéntica antes y después de guardarlo (research §1). Hacerlo sólo para guardados
daría una página cuyos botones aparecen al pulsar Save, sin razón visible.

**Desviación a confirmar con el owner:** D-209 dice «guardado» (§4).

### A.2 Qué hereda de la playlist y qué no

| control | álbum externo | nota |
|---|---|---|
| Play | sí | `playList()` (`features/detail/detail_scaffold.dart` ~712): suenan sólo las filas `Availability.available`; ninguna → toast `nothingToPlayYet`. Play nunca descarga (D-09). |
| Shuffle | sí | conmutador `PlaybackController.toggleShuffle`, igual que en playlists. |
| `_StatusCard` | sí | ver A.4. |
| Download por fila | sí | ver A.3. |
| Download all | **deshabilitado «Coming soon»** | `supportsBulkDownload:false`, igual que las playlists (D-210). No se diseña aquí. |
| Save/Saved | sí (propio de álbum) | ya existe (C20). |
| Artista y año, orden fijo | sí (propio de álbum) | orden del proveedor. |
| Renombrar, añadir, quitar, reordenar, portada, descripción | **no** | sólo playlists propias. |

Cliente: `features/search/external_album_screen.dart` (~131-217) pasa a
`showPlaybackButtons:true`, en móvil (`detail_scaffold.dart`) y escritorio
(`detail_desktop.dart`).

### A.3 Filas

- **Fila del catálogo** (el servidor ya la casa por `video_id` y devuelve el
  `local_track_row` completo): su disponibilidad real, sin cambios.
- **Fila externa** (`{video_id,title,artists,album_title,duration_ms,explicit}`):
  el cliente la mapea a `Availability.notAvailable` («not on server»). Así
  `trackActionsFor` (`domain/track_list.dart:416`) le ofrece `download` si hay
  permiso, y tocarla abre la **confirmación de descarga existente**
  (`requestExternalDownload`, `features/search/external_track_item.dart`) →
  `POST /api/v1/me/downloads/search-result {video_id}`. Sin permiso: fila gris,
  inerte. Los límites (10/min, 1 en vuelo, tope diario 100 →
  `search_result_daily_cap_reached`) y sus mensajes no cambian.

### A.4 Recuadro de estado: el arreglo está en el mapeo, no en el resumen

Hoy el resumen es todo ceros y el recuadro nunca sale. Con el mapeo de A.3,
`TrackListDownloadSummary.from(items)` corre **sin cambios** sobre todas las
filas del álbum:

- `total` = filas del álbum;
- en el servidor = filas `available`;
- descargándose / en cola = las categorías que ya cuenta para playlists;
- sin descargar = el resto (externas + catálogo sin audio o fallidas).

El recuadro sale si `available < total` y desaparece cuando todo está, como en
playlists (D-82 §5). **Ninguna categoría ni tipo de resumen nuevo.**

### A.5 Estado vivo tras pedir una descarga

Una fila externa que se descarga se materializa: pasa a ser pista del catálogo
con `track_recording.video_id` = el `video_id` pulsado
(`catalog/search_result_materialization.py`). El cliente aún no conoce su
`track_id`, así que el sondeo va **por `video_id`**.

**No se re-pide `GET /api/v1/external/albums/{browse_id}` en cada tick:**
`ExternalSearchService.fetch_album` (`interfaces/http/external_search.py:227`)
consume el cupo de búsqueda en cada llamada y además llama al proveedor.

Endpoint nuevo, sólo base de datos:

```
POST /api/v1/catalog/track-rows/lookup
{ "video_ids": ["…", …] }            # 1..200, cada uno validado con el formato de video_id
→ 200 { "rows": { "<video_id>": <local_track_row> | null } }
```

- Misma composición que `_compose_or_problem` (`routes/external_pages.py`) sin
  la llamada al proveedor; `local_track_row` con el estado de usuario **sólo del
  que llama**.
- Sesión obligatoria; lectura idempotente (POST por el tamaño de la lista).
- Sin cupo propio: cuesta lo que un GET de playlist.

Cliente:
- Tras un `POST search-result` correcto, **un tick inmediato** de lookup con
  los `video_id` del álbum.
- Después, el mismo patrón que `PlaylistScreen.setPollingTarget` +
  `state/playlists_controller.dart` ~361-543: sólo hay ticks mientras haya filas
  vivas (`hasLiveAcquisitionRows`), `albumPollSchedulerProvider` compartido,
  contador de generación, `onlyWhenIdle`, pausa/reanudación en segundo plano.
- Cada fila que vuelve con `local_track_row` sustituye a la externa; las `null`
  se quedan externas.

### A.6 A verificar dentro de la pieza C1 (no se decide aquí)

`playList()` necesita un descriptor de contexto («Playing from…», recientes de
la portada, `recent_context_route.dart`). El implementador comprueba si existe
un tipo de contexto para álbum externo (`browse_id`). Si no existe, reproduce
sin registrar contexto reciente y lo dice en su informe. No se inventa un tipo
de contexto en el servidor dentro de la pieza.

---

## B. Una sola página de artista (D-211, D-212)

### B.1 Resolución universal: el detalle de artista del catálogo lleva su canal

`GET /api/v1/artists/{artist_id}` (`routes/catalog.py:446`) añade
`youtube_music_browse_id: string | null`.

- Sale de una función nueva por lotes en `catalog/artist_identity.py`:
  `browse_ids_of_artists(conn, artist_ids) -> {artist_id: browse_id}`. Es la
  inversa por lotes de `resolve_catalog_artists` y usa la misma preferencia
  (ref `youtube_music` propia primero; si no, MBID resuelto). Si un artista
  tiene varios canales, se elige uno **determinista** (`ORDER BY` estable en la
  consulta). `channels_of_artist` se queda como está.
- Hoy, en la base de desarrollo: AC/DC, Avantasia y Led Zeppelin → canal; Queen →
  `null`.

Cliente, ruta `/catalog/artist/:id` (`app/routing/routes.dart:41`):
`CatalogArtistScreen` hace de **resolutor**. Carga el detalle, y:
- `youtube_music_browse_id` no nulo → `context.replace(Routes.externalArtist(id))`
  (**replace**, no push, para que Atrás no caiga en el resolutor);
- nulo → pinta la **página de reserva** (D-212).

Así funcionan **sin tocarlos** todos los puntos de entrada actuales: búsqueda,
«Go to artist» (`detail_scaffold.dart:876`, vía `CatalogController.artistRoute`),
panel de escritorio (`desktop_now_playing_panel.dart:136`), recientes de la
portada (`recent_context_route.dart:12`), tarjetas de Library → Artists sin
`browse_id`. Una tarjeta de un artista seguido desde el catálogo que ya tiene
canal abre la página viva por este mismo camino.

Bucle inofensivo: «Go to artist» desde una fila de «On your server» → ruta del
catálogo → resolutor → la misma página externa (con replace, sin pila extra).

La ruta mock `/artist/:id` no se toca.

### B.2 Página de reserva (D-212)

Se **reutiliza** `CatalogArtistScreen`, recortada a lo que dice D-212: nombre,
sus pistas y álbumes en el servidor, y Follow. Se quita todo lo demás (artistas
similares incluidos). Sin nombre nuevo de fichero, para que el diff sea pequeño.
Nunca se busca el canal por nombre (D-206): en cuanto el artista gana referencia
(descarga con audio oficial o MusicBrainz), el resolutor manda a la página viva.

### B.3 Follow

- Página externa: el follow externo existente (por `browse_id`), que por
  `interfaces/http/follow_identity.py` ya es seguir la identidad.
- Página de reserva: el follow de catálogo existente. Cuando el artista gana
  canal, `follow_identity` ya los une (el resumen no cuenta doble, unfollow quita
  las dos relaciones).
- D-193 sobrevive **sólo** en la página de reserva.

### B.4 Search: un resultado por artista

Contrato de `routes/search.py`: `artists` deja de tener las dos secciones y pasa
a ser **una lista**:

```
"artists": [ { "name", "browse_id": str|null, "catalog_artist_id": uuid|null,
               "artwork": …|null, "disambiguation": str|null } ]   # al menos un id no nulo
```

Composición en servidor:
1. Resultados externos en el orden del proveedor. `resolve_catalog_artists` sobre
   sus `browse_id`: el que case lleva además `catalog_artist_id`, y ese artista
   del catálogo **no** se repite.
2. Si dos externos resuelven al mismo artista, se queda el primero.
3. Detrás, los artistas del catálogo que no casaron, en su orden actual, con
   `browse_id` de `browse_ids_of_artists` si lo tienen (sí, aunque YouTube Music
   no lo haya devuelto en esta búsqueda).

Cliente (`search_screen.dart:478`, `desktop_search_screen.dart:428`): una sección
«Artists». Al pulsar: si hay `browse_id`, la página externa; si no, la ruta del
catálogo (→ página de reserva). Canciones y álbumes no cambian.

Es una ruptura de contrato: servidor y cliente se despliegan juntos (§5 los
empareja).

### B.5 «On your server» en la página externa

`GET /api/v1/external/artists/{browse_id}` (`routes/external_pages.py:357`)
añade:

```
"on_your_server": null | {
  "artist_id": uuid,
  "tracks": [<local_track_row>…],     # hasta 5
  "albums": [<resumen de álbum del catálogo>…],  # hasta 10
  "total_tracks": int
}
```

- `resolve_catalog_artists(conn, [browse_id])` → `artist_id`; sin identidad →
  `null` y la sección no se pinta.
- Pistas y álbumes donde ese artista es **artista principal**, con la misma
  semántica de visibilidad que el catálogo (los ocultos no salen, como en
  `GET /artists/{id}`). Pistas ordenadas: disponibles primero, luego el orden
  del catálogo.
- Es catálogo compartido, ya visible en la página del catálogo: no expone
  actividad ni propiedad de nadie.
- Un fallo de base de datos aquí devuelve el problema de base de datos, como el
  resto de la ruta.
- «See all» **queda fuera** de esta versión (YouTube Music lo tiene; se anota
  como desviación).

Cliente: sección «On your server» (etiqueta revisable) en las dos shells,
debajo del bloque About (C) y antes de Top songs. Las filas reutilizan las filas
de pista existentes.

---

## C. Descripción del artista (D-213)

### C.1 Contrato

- `providers/catalog.py` `ArtistPage` (~154-167): `description: str | None`.
- `providers/youtube_music.py` (~468-515) lee `description` de `get_artist`.
  `descriptionRuns` se ignora en esta versión (texto plano, sin enlaces).
- Normalización en servidor (una función pura, en el adaptador): quitar
  caracteres de control salvo `\n`; colapsar espacios y tabuladores; conservar
  los saltos de párrafo (3+ saltos → 2); recortar los extremos; tope de
  **2000 caracteres** cortando en límite de palabra y añadiendo `…`; vacío →
  `null`.
- Ruta: `artist.description: string | null`. La descripción no se escribe en
  los logs.

### C.2 Idioma: parámetro de consulta

`GET /api/v1/external/artists/{browse_id}?language=en`

Por qué parámetro y no `Accept-Language`: sólo lo necesita este endpoint, es
explícito, se valida con un patrón y se ve en pruebas y logs.

- Patrón `^[a-z]{2}(-[A-Z]{2})?$`; mal formado → 422. Bien formado pero fuera
  de la lista blanca, o ausente → `en`.
- Lista blanca: **sólo `en` hoy**. Motivo: `get_artist` devuelve también otros
  campos que dependen del idioma (el texto de oyentes mensuales, etiquetas de
  sección) y el parseo del adaptador sólo está medido en `en`; en `es` sólo se
  midió la descripción. **Una pieza que añada un idioma corre antes la prueba
  de contrato del adaptador en ese idioma.**
- `providers/factory.py:47`: deja de construir un único `YTMusic()`. Instancias
  por idioma de la lista blanca, creadas la primera vez que se usan; `en` es la
  de siempre para todo lo demás (búsqueda, álbumes, etc.).
- Sin caché nueva: hoy no hay caché de páginas externas y esto no la justifica.

Cliente: manda el idioma de **Settings → Appearance** (hoy siempre `en`).

### C.3 Cliente

Bloque «About» (etiqueta revisable) bajo la cabecera de la página externa, en
las dos shells. Texto plano, recortado a **3 líneas** con elipsis. «More»/«Less»
sólo se muestra si el texto **de verdad** desborda (medirlo con `TextPainter`,
no por número de caracteres). Sin descripción, no hay bloque. Textos largos:
el tope de 2000 lo pone el servidor; el cliente no asume nada más.

---

## D. Pruebas, seguridad, desviaciones

### D.1 Pruebas

Unitarias (servidor, `tests/unit tests/architecture` juntas):
- lookup: lista vacía y >200 → 422; `video_id` mal formado → 422; mezcla de
  conocidos y desconocidos → filas y `null`.
- `browse_ids_of_artists`: ref YTM propia, MBID, sin identidad, varios canales
  (elige siempre el mismo).
- detalle de artista con y sin `youtube_music_browse_id`.
- search: externo + catálogo con ref → un solo resultado con los dos ids;
  catálogo sin ref → sólo `catalog_artist_id`; catálogo con ref no devuelto por el
  proveedor → con `browse_id`; dos canales del mismo artista → uno.
- `on_your_server`: sin identidad → `null`; topes 5/10; ocultos fuera.
- normalización de la descripción: espacios, párrafos, control, tope en palabra,
  vacío → `null`.
- `language`: mal formado → 422; `es` y ausente → instancia `en`; la factoría crea
  una instancia por idioma.

Integración (servidor, piezas aparte):
- lookup contra una pista materializada con trabajo vivo (estado `queued` /
  `downloading`) y otra no materializada.
- identidad: Avantasia-like con ref, Queen-like sin ref → detalle, search y
  `on_your_server`.

Cliente (widget, en cada pieza):
- álbum externo: Play/Shuffle visibles; fila externa → `notAvailable` y diálogo
  de descarga; recuadro con los conteos correctos y oculto con todo disponible;
  Download all deshabilitado; sin acciones de edición. Móvil y escritorio.
- sondeo: tick inmediato tras descargar, sustitución de fila, para sin filas
  vivas, generación invalida ticks viejos.
- resolutor: con canal hace replace a la externa; sin canal pinta la reserva.
- search: una sola sección; cada tipo de resultado navega a su sitio.
- About: sin texto no hay bloque; texto corto sin «More»; largo con More/Less.

Toda prueba nueva se ve en rojo antes de entregar (`agent-boundaries.md` §7),
y la mutación se revierte antes del informe.

### D.2 Seguridad

- `language`: patrón + lista blanca; nunca llega libre a ytmusicapi.
- lookup: tope de 200, formato de cada `video_id`, sesión obligatoria; sólo
  catálogo compartido + el estado del propio usuario.
- `on_your_server` y search no exponen quién descargó o escuchó nada.
- La descripción es texto de terceros: texto plano, sin HTML ni enlaces, con tope.
- Al proveedor no se le manda ningún dato de usuario nuevo: sólo el idioma.

### D.3 Desviaciones para enseñar al owner

1. Controles de playlist en **todo** álbum externo, no sólo los guardados.
2. Search pierde «On your server / Not on your server yet» **para artistas**:
   una sola lista «Artists».
3. La página de reserva sólo tiene nombre, pistas, álbumes y Follow (sin
   similares).
4. «On your server»: hasta 5 pistas y 10 álbumes, sin «See all».
5. Descripción sólo en inglés hasta que la app tenga otro idioma; sin enlaces.
6. Abrir un artista del catálogo con canal es un salto (carga el detalle y
   redirige): puede verse un instante de carga.
7. Posición y etiquetas de About y «On your server»: propuestas revisables.

---

## 5. Piezas (una por encargo)

`S` = `server-engineer`, `C` = `flutter-client-engineer`, `I` = `test-verifier`.
Cada implementador escribe sus pruebas unitarias; las de integración son piezas
aparte.

| # | agente | pieza | depende de |
|---|---|---|---|
| S1 | S | `POST /api/v1/catalog/track-rows/lookup` | — |
| S2 | S | `browse_ids_of_artists` + `youtube_music_browse_id` en `GET /artists/{id}` | — |
| S3 | S | search: lista única de artistas con deduplicación | S2 |
| S4 | S | `on_your_server` en la página externa de artista | — |
| S5 | S | `ArtistPage.description` + lectura en el adaptador + normalización | — |
| S6 | S | parámetro `language` + instancias por idioma en la factoría + campo en la ruta | S5 |
| I1 | I | integración de S1 | S1 |
| I2 | I | integración de identidad (S2, S3, S4) | S2-S4 |
| C1 | C | álbum externo: controles, mapeo de filas, recuadro, Download all deshabilitado (dos shells) | — |
| C2 | C | álbum externo: tick inmediato y sondeo por lookup | C1, S1 |
| C3 | C | resolutor en `/catalog/artist/:id` + página de reserva recortada | S2 |
| C4 | C | search: sección única de artistas (dos shells) | S3 |
| C5 | C | sección «On your server» en la página externa (dos shells) | S4 |
| C6 | C | bloque About con More/Less + envío de `language` | S6 |

Orden: S y C pueden solaparse (excepción de `model-policy.md` §7); dos S nunca a
la vez. S3+C4 salen en el mismo despliegue (ruptura de contrato). Antes de la
prueba del owner: reconstruir la imagen de `api` + `worker`, revisión y
auditoría del diff completo (`milestone-gates.md`).

---

## 6. Enmiendas a otros documentos (las aplica el orquestador)

- `docs/discovery/open-questions.md`: D-193 marcada **sustituida** por D-211/D-212
  (sólo vive en la página de reserva). D-209: anotar el alcance «todo álbum
  externo» cuando el owner lo confirme.
- ADR-0025 (identidad de artista): nota de que la identidad ahora también decide
  qué página abre un artista y deduplica Search; nueva función
  `browse_ids_of_artists` y su regla de desempate determinista.
- ADR-0024: nota de que seguir desde el catálogo sólo queda en la página de
  reserva.
- `docs/specifications/m10-saves.md`: el álbum externo (guardado o no) tiene los
  controles de playlist; referencia a este documento.
- `docs/specifications/m10-external-library.md`: las tarjetas de Library →
  Artists abren la página viva vía el resolutor.
- Especificación de búsqueda de M7 (`m7-search`): nuevo contrato de `artists`.
- `docs/specifications/server.md` / contratos de API: endpoint lookup,
  `youtube_music_browse_id`, `on_your_server`, `description`, `language`.
- `docs/architecture/overview.md`: instancias de `YTMusic` por idioma.

## 8. Enmiendas del orquestador (2026-10-18), prevalecen sobre lo anterior

1. **Alcance (D-214):** controles de playlist en **toda** página de álbum de
   YouTube Music, guardado o no. La desviación correspondiente queda resuelta.
2. **Contexto de escucha (D-215):** nuevo `kind` `external_album` con la columna
   `context_external_album_browse_id` (formato `MPREb_…` validado), migración
   `0031_listen_external_album` como hizo `0028` con `liked_songs` (tupla literal
   de los kinds, CHECK de coherencia: `external_album` ⇒ esa columna no nula y las
   demás de contexto nulas). La cola muestra «Playing from» con el título del
   álbum; Recently played devuelve `{"kind":"external_album","external_album":
   {browse_id,title}}` y la tarjeta abre la página externa. El título se guarda
   como hoy se resuelve el de los demás contextos (revisar cómo; si hace falta
   foto del título, en la misma migración). Piezas nuevas **S7** (migración +
   ingesta + recently-played, con su integración **I3** aparte) y **C7** (cliente:
   contexto al reproducir desde la página externa, tarjeta de recientes).
3. **Search sin romper clientes:** en vez de cambiar el contrato, se mantienen
   `on_your_server` y `not_on_your_server_yet` y se deduplica **dentro**: un
   artista del catálogo con referencia de YouTube Music sale **sólo** en
   `not_on_your_server_yet`, con `catalog_artist_id`; los del catálogo sin canal
   siguen en `on_your_server`. Un cliente antiguo sigue funcionando. S3 y C4 ya no
   tienen que desplegarse juntas.
4. **S1 reutiliza la composición de la página de álbum** (`_compose_tracks` /
   `local_track_row` de `external_pages.py`), para que visibilidad, disponibilidad,
   acciones y `user_state` sean idénticas; una pista no visible → `null`.
5. **Desempate de `browse_ids_of_artists`:** el canal con `first_seen_at` más
   antiguo y, a igualdad, el `external_id` menor. Lo usan S2, S3 y S4 por igual.
6. **C1, tocar una fila sin audio:** fila del catálogo → confirmación por
   `POST /me/downloads` (track_id); fila externa → `search-result` (video_id). No
   confundir los dos caminos.
7. **Página de reserva sin «Similar artists»** es desviación visible: va en la
   lista del paquete de prueba.
