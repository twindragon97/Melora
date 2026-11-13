# ADR-0025 — Identidad de artista por id de proveedor y MusicBrainz

- Estado: **aceptado** (2026-10-17, M10), por D-204, D-205, D-206 y D-208.
  Ampliado en M10 v2 (2026-10-18, D-211, D-212): §7.
- Especificación: `docs/specifications/m10-external-library.md` §7.3b.
- Investigación: `docs/discovery/artist-identity-research.md` (§1.3b medido,
  §2 MusicBrainz, §5 capas).
- Decisiones del owner que lo motivan: D-204, D-205, D-206 (y D-199, D-200).
- Enmienda: **ADR-0020 §1** (la reutilización de artista por nombre
  normalizado de `find_reusable_artist` deja de existir). Lo complementa
  ADR-0024 §9.

## Contexto

- El catálogo reutiliza artistas **sólo por nombre normalizado**
  (`find_reusable_artist`, `catalog/materialization.py`; lo llama
  `search_result_materialization.py` L124-126). D-206 lo prohíbe: hay grupos
  distintos con el mismo nombre.
- No existe ninguna relación guardada artista ↔ proveedor. ADR-0001 fijó que en
  v1 «todo es texto + duración» y que `ArtistRef.provider_id` no decide nada.
- D-199 permite seguir un artista de YouTube Music fuera del catálogo; D-205
  pide que, si es el mismo que uno del catálogo, Library → Artists muestre una
  sola tarjeta. Hace falta una identidad fiable.
- Medido (research §1.3b): el `browseId` que el usuario sigue **es igual** a
  `artists[].id` de las filas de canción y de videoclip oficial de YTM (8/8,
  3/3) y a `get_song(video_id).videoDetails.channelId` **sólo si** el vídeo es
  ATV (8/8; en OMV 0/3). `get_artist(browseId).channelId` nunca coincide (0/8).
  Las filas UGC apuntan a quien subió el vídeo.
- MusicBrainz (oficial): MBID por artista; relaciones artista→URL de tipo
  `youtube` y `youtube music`; consulta inversa
  `GET /ws/2/url?resource=<url>&inc=artist-rels` con varias URL por petición;
  ~1 petición/s por IP, 503 a todo si se supera; `User-Agent` obligatorio con
  contacto. Núcleo CC0 (artistas, relaciones y URL); **etiquetas y asociaciones
  de género CC BY-NC-SA 3.0**; servicio web libre para uso no comercial.

## Decisión

### 1. Identidad por referencias externas, en una tabla de catálogo

`artist_provider_ref (artist_id, provider, external_id, confidence,
first_seen_at)`, **muchos a uno** hacia `artist`, `UNIQUE (provider,
external_id)`, `provider ∈ ('youtube_music', 'musicbrainz')`, y **como mucho un
MBID por artista** (índice único parcial sobre `artist_id` donde `provider =
'musicbrainz'`). Un artista puede tener varios canales de YTM (Topic, OAC,
Vevo: research §1.3); un canal o un MBID pertenece a un solo artista.

Es catálogo compartido: «el artista X tiene el canal UC…» es un hecho público,
sin usuario. `melora_app` y `melora_worker`: `SELECT, INSERT`; nadie `UPDATE`
ni `DELETE` (reasignar es corrección administrativa, M24).

### 2. Qué se usa como id y cuándo se rellena

- **Clic de descarga desde búsqueda:** sólo llega ATV (D-162 rechaza OMV), así
  que el id es `get_song.videoDetails.channelId`, que el adaptador pasa a
  traducir (`SongDetails.channel_id`, `None` si falta o no tiene la forma de
  `is_artist_browse_id`). Si algún día se admite OMV, el id sale de **una**
  llamada a `get_watch_playlist(video_id)` (`artists[].id`); de un UGC no se
  saca ninguno.
- **Coincidencia confirmada** al descargar una pista que ya estaba en el
  catálogo: `TrackCandidate.artists[0].provider_id`, sólo ATV y sólo con
  confianza alta (`m10-external-library.md` §7.12). La importación de álbum
  externo que figuraba aquí se retiró (D-207).
- **Relleno de lo existente:** orden de línea de órdenes acotada (una llamada
  al proveedor por artista con alguna `track_recording`).
- **MBID:** sólo lo escribe el trabajo de §4.

### 3. Reutilizar un artista (sustituye a `find_reusable_artist`)

1. Con id de YTM: el artista de `artist_provider_ref (youtube_music, id)`; si no
   existe, **artista nuevo** con esa referencia. Nunca el nombre.
2. Sin id (filas sin id; en el futuro, la importación de Spotify, que sólo da
   nombres): **artista nuevo** en los caminos síncronos. La resolución por
   nombre **con datos verificables** (§5) sólo corre donde ya hay un trabajo en
   segundo plano (la importación de Spotify), antes de crear el artista.
3. Nunca se une por nombre solo ni por parecido. Lo no confirmado es un artista
   nuevo.

### 4. MusicBrainz, sólo en el worker

- Cola-caché pública `musicbrainz_lookup (channel_id PK, status, mbid,
  attempts, next_attempt_at, checked_at)`; sin usuario. La API inserta
  `pending` (`ON CONFLICT DO NOTHING`) cuando nace una referencia de YTM o un
  usuario sigue un artista externo; el worker la consume.
- Petición: `GET /ws/2/url?resource=https://music.youtube.com/channel/<id>&resource=https://www.youtube.com/channel/<id>&inc=artist-rels&fmt=json`.
  Un único MBID distinto entre las relaciones ⇒ resuelto; cero o varios ⇒
  `none` (caché negativa con caducidad).
- Resuelto y el canal pertenece a un artista del catálogo ⇒ `INSERT` de la
  referencia `musicbrainz` (`ON CONFLICT DO NOTHING`). Si ese MBID ya es de
  **otro** artista, **no se fusiona** (no hay merge de artistas hasta M24): se
  deja el conflicto contado para M24 y la lectura de §5 ya los trata como
  uno.
- Ritmo: un consumidor global (bloqueo consultivo), ≤ 1 petición/s, 503 o 429
  ⇒ espera exponencial respetando `Retry-After`, tope de intentos.
- `User-Agent` `Melora/<versión> ( <contacto> )` con el contacto en un **ajuste
  del operador** (`musicbrainz_contact`). Sin ajuste, la capa está **apagada**:
  no se llama a MusicBrainz y todo queda `pending`. Nunca un contacto fijo en el
  repositorio.

### 5. Identidad al leer (D-205)

Un artista externo seguido (`browse_id`) es el artista del catálogo A si
`artist_provider_ref (youtube_music, browse_id) → A`, o si
`musicbrainz_lookup(browse_id).mbid → artist_provider_ref (musicbrainz, mbid) →
A`. Seguir es **por identidad**: el estado es la unión de las dos relaciones,
dejar de seguir borra las dos, y el resumen no cuenta dos veces. Sin
resolución (MusicBrainz caído, apagado o sin datos) se ven las dos tarjetas.
Desde M10 v2 lo mismo vale para Search y para la página que se abre (§7): sin
resolución, el artista del catálogo y el externo salen por separado.

### 6. Resolución por nombre (sólo trabajos, cuando exista la importación de Spotify)

Búsqueda de artistas de MusicBrainz por nombre o alias exacto normalizado;
candidatos filtrados con datos verificables: grabación o disco del candidato con
el título que trae la importación (propuesta propia, datos CC0), `type`,
`area` y `life-span` cuando la fuente los dé, y etiquetas contra los géneros de
la fuente **sólo en memoria** (CC BY-NC-SA: no se guardan ni se sirven). Se
acepta sólo si sobrevive **un** candidato con al menos una prueba que no sea el
nombre; si ese MBID ya es de un artista, se reutiliza; si no, artista nuevo.

### 7. La identidad decide qué página abre y deduplica Search (M10 v2, 2026-10-18)

Por D-211 y D-212 la identidad deja de ser sólo de Library → Artists:

- **Dirección inversa por lotes:** `browse_ids_of_artists(conn, artist_ids) ->
  {artist_id: browse_id}` (`catalog/artist_identity.py`), una consulta para
  todo el lote. Misma preferencia que `resolve_catalog_artists`:
  1. Referencia `youtube_music` propia del artista; entre varias, la de
     `first_seen_at` más antigua y, a igualdad, el `external_id` menor.
  2. Sólo si no tiene ninguna: un canal resuelto por MusicBrainz (MBID del
     artista → `musicbrainz_lookup` resuelto), **excluidos** los canales que
     tienen referencia `youtube_music` propia (son de su dueño aunque el MBID
     coincida). Entre varios, `checked_at` más antiguo con los nulos al final
     y, a igualdad, el `channel_id` menor.
  La elección es estable aunque lleguen canales nuevos de nivel inferior.
  `channels_of_artist` (todos los canales, para seguir) no cambia.
- **Qué página abre un artista del catálogo:** `GET /api/v1/artists/{id}`
  devuelve `youtube_music_browse_id` con esa función; el cliente redirige a la
  página viva de YouTube Music o, sin canal, pinta la página de reserva.
  Nunca se busca el canal por nombre (D-206).
- **Search:** un externo que resuelve a un artista del catálogo lleva
  `catalog_artist_id` y ese artista no se repite; un artista del catálogo con
  canal sale como externo. Contrato aditivo
  (`docs/specifications/m10-v2-as-built.md` §1).
- **«On your server»** de la página externa usa `resolve_catalog_artists` sobre
  el `browse_id` de la página.

**Alternativas descartadas:**

- *Columna `artist.mbid`*: exige `UPDATE` sobre `artist` (hoy sólo `INSERT`,
  `0022`) para rellenarla después, y no expresa varios canales por artista. La
  tabla es sólo inserción y uniforme con `album_provider_ref`.
- *MusicBrainz síncrono en la petición*: 1 petición/s por IP compartida por
  todos los usuarios y 503 global; una ráfaga de clics bloquearía la API.
- *Wikidata (P2397 → P434)*: posible segunda fuente; sin probar (research §3).
  Se deja para «Revisar si».
- *Heurística de nombre + datos sin MBID, o señal de pistas comunes como
  fusión*: D-206 lo prohíbe; como mucho una sugerencia futura.
- *Que el cliente mande el id del artista*: texto no confiable sobre el
  catálogo compartido.

## Consecuencias

- Positivas: no más fusiones de homónimos; una tarjeta por artista cuando hay
  prueba; el MBID sirve después a Last.fm (`artist.getInfo` acepta `mbid`).
- Negativas:
  - Dependencia externa nueva (MusicBrainz), con límite global de ritmo y
    cobertura no medida; si el enlace se guardó con *handle* no se encuentra.
  - Artistas ya fusionados por nombre siguen así hasta M24; un artista sin
    `track_recording` (p. ej. Queen en la base de desarrollo) no se puede
    rellenar y la próxima descarga creará otro artista con el mismo nombre.
  - Dos artistas del catálogo con el mismo MBID conviven hasta el merge de M24.
  - Uso no comercial del servicio web de MusicBrainz: correcto para un servidor
    personal autoalojado; un uso comercial obliga a revisarlo.
  - Desde §7, un artista sin identidad (Queen hoy) abre la página de reserva y
    no la viva, y en Search puede salir dos veces si YouTube Music lo devuelve.

## Revisar si

- ~~M24 trae el merge de artistas (resolver los conflictos de MBID contados).~~
  **Hecho (2026-11-13, M24d-2, ADR-0043).** El merge de artistas lo hace un
  admin, nunca el sistema. Dos artistas con **MBID distinto no se pueden
  fusionar**: son artistas distintos y el intento se rechaza. Los candidatos se
  proponen por nombre normalizado o por MBID igual, y el nombre solo propone
  (D-206 sigue intacto).
- La cobertura medida de enlaces de YTM en MusicBrainz resulta baja (añadir
  Wikidata).
- Se admite OMV o UGC en el clic (id por `get_watch_playlist`).
- Llega la importación de Spotify (implementar §6).
