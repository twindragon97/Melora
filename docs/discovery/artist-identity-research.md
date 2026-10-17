# Identidad de artista: cómo saber si dos artistas son el mismo

**Fecha de verificación:** 2026-10-17. **Tipo:** investigación (sin código).
**Motivo:** con M10 se puede seguir un artista del catálogo (`artist.id`) o uno
externo de YouTube Music (`browse_id` `UC…`, `docs/specifications/m10-external-library.md`
§«Artista externo que también está en el catálogo: no se deduplica»). Si el
mismo artista real existe de las dos formas, Biblioteca → Artistas lo enseña dos
veces. El owner rechaza casar sólo por nombre y pidió investigar cómo se
identifica un artista de forma fiable.

Fuentes marcadas como **[oficial]** (documentación del fabricante o del propio
servicio) o **[terceros]** (foros, distribuidoras, artículos, fragmentos de
búsqueda). Lo **no verificado** se dice como tal.

---

## 0. Resumen

1. **El id exacto ya nos llega y lo tiramos.** `get_song` (la única llamada que
   hace hoy el clic de materialización) devuelve `videoDetails.channelId`, y hoy
   `SongDetails` sólo guarda `author`; la materialización crea el artista por
   nombre. Guardar ese `channelId` **no cuesta ninguna llamada de red**. El otro
   id, `artists[].id` (filas de búsqueda/álbum/`get_watch_playlist`), **no está
   en el servidor en el momento del clic**: cuesta una llamada más
   (`get_watch_playlist(video_id)`) o que el cliente lo reenvíe desde la búsqueda.
2. **Un artista puede tener varios `UC…`** (canal *Topic* generado por YouTube,
   Canal Oficial de Artista, Vevo…). La relación tiene que ser **muchos ids → un
   artista**, no una columna en `artist`.
3. **MusicBrainz es el eje canónico** (MBID): guarda enlaces artista→YouTube,
   artista→YouTube Music y artista→Spotify como datos CC0, y Last.fm (ya
   planificado) habla MBID.
4. **La heurística que pidió el owner (nombre + tipo + año de formación + país +
   género) no tiene datos propios con los que trabajar.** Ni nuestro `artist`
   ni la página de artista de YTM traen tipo, año, país ni género: esos campos
   **sólo existen en MusicBrainz/Wikidata**, y para leerlos ya hace falta haber
   resuelto el MBID, momento en que la heurística sobra. Recomendación: **la
   heurística nunca fusiona sola**; como mucho sugiere «¿es el mismo artista?».

---

## 1. Lo que ya recibimos de YouTube Music

### 1.1 En el código (medido leyendo, no ejecutando)

| Dónde | Qué trae el proveedor | Qué guardamos |
|---|---|---|
| `providers/youtube_music.py:285-334` `get_song_details` (`get_song`) | `videoDetails.author` **y** `videoDetails.channelId` | sólo `author` (`SongDetails`, `providers/catalog.py:171-185`); `channelId` se descarta |
| `interfaces/http/routes/search_result_click.py` | el cliente manda sólo `video_id`; el servidor llama sólo a `get_song` | — |
| `catalog/search_result_materialization.py:124-137` | — | artista nuevo **por `name_normalized`** (`find_reusable_artist`), `disambiguation = NULL`, sin id de proveedor |
| `CandidateTrack.artists` / `AlbumDetail.artists` (`ArtistRef.provider_id`, `youtube_music.py:870-885`) | `artists[].id` (`UC…`) | se traduce, pero ningún alta lo persiste |
| `ExternalArtistRef.browse_id` (búsqueda de artistas, `get_artist`) | `browseId` validado con `^UC[A-Za-z0-9_-]{22}$` | lo que el usuario sigue en M10 |
| Importación Spotify → resolvedor (`matching/models.py:171`) | — | sólo **nombres** (`artists: tuple[str, ...]`); no hay id de artista de Spotify |

**Incoherencia a decidir (no se arregla aquí):** el catálogo **ya** deduplica
artistas sólo por nombre normalizado al materializar. La regla del owner («nada
de casar sólo por nombre») es más estricta que lo que el catálogo hace hoy: dos
artistas homónimos distintos ya acaban en la misma fila `artist`.

### 1.2 En ytmusicapi

- `get_song` → `videoDetails` incluye `channelId` y `author` (ejemplo de la
  documentación: `"channelId": "UCvCk2zFqkCYzpnSgWfx0qOg"`, `"author": "Thomas Bergersen"`).
  **[oficial]** <https://ytmusicapi.readthedocs.io/en/stable/reference/browsing.html>
- `get_watch_playlist` → `tracks[].artists = [{"name", "id": "UC…"}]`; en
  `counterpart` (la versión vídeo) el `id` puede venir `null`.
  **[oficial]** <https://ytmusicapi.readthedocs.io/en/stable/reference/watch.html>
- `get_artist` lleva un aviso: *«The returned channelId is not the same as the
  one passed to the function. It should be used only with subscribe_artists().»*
  **[oficial]** (misma página de browsing). De ahí se infiere (**inferencia**,
  no lo dice la documentación) que un mismo artista aparece con al menos dos
  `UC…` según por dónde se mire.

### 1.3 ¿Varios canales para un mismo artista? Sí

- YouTube crea automáticamente un canal **«Artista - Topic»** con las *Art
  Tracks* (pistas `MUSIC_VIDEO_TYPE_ATV`) a partir de los metadatos de la
  distribuidora. **[terceros]** <https://support.the-source.eu/kb/a39/about-youtube-music-art-tracks-artist-channels-and-topics.aspx>,
  <https://help.interspacemusic.com/article/why-is-my-music-on-a-topic-channel-on-youtube>
- Un **Canal Oficial de Artista (OAC)** fusiona *los suscriptores* del canal
  Topic, Vevo y el canal propio; los otros canales dejan de mostrar el botón de
  suscribirse. Google **no dice que se fusionen los ids**: los canales siguen
  existiendo. **[oficial]** <https://support.google.com/youtube/answer/7336634>
- Las pistas pueden caer en el **Topic de otro artista homónimo**. **[terceros:
  fragmento de búsqueda, página no abierta]**
  <https://support.the-source.eu/kb/a98/how-to-fix-incorrect-art-track-placement-on-youtube.aspx>
- Wikidata P2397 (YouTube channel ID) **admite varios valores** por artista
  (su ejemplo, Basshunter, tiene cuatro). **[oficial]** <https://www.wikidata.org/wiki/Property:P2397>

### 1.3b Medido (2026-10-17, ytmusicapi contra YouTube Music real)

Ocho artistas (AC/DC, Avantasia, Queen, Led Zeppelin, Taylor Swift, Rosalía, Bad
Bunny, Iron Maiden) y cuatro videoclips. Se comparó el `browseId` que da la
búsqueda de artistas (el que el usuario **sigue**) con los demás ids:

| fuente | ¿igual al `browseId` seguido? |
|---|---|
| `artists[].id` de una fila de canción (búsqueda `songs`, `get_watch_playlist`) | **8/8** (con varios artistas, el primero es el principal: Rosalía) |
| `get_song(video_id).videoDetails.channelId` de una **canción** (ATV) | **8/8** |
| `artists[].id` de una fila de **videoclip** oficial (OMV) | **3/3** |
| `get_song(...).channelId` de un **videoclip** oficial (OMV) | **0/3**: es el canal oficial del artista, otro id |
| `get_artist(browseId).channelId` | **0/8**: otro canal; no sirve como clave |
| videoclip de un usuario (UGC, «ukeplayalongs») | apunta al que lo subió, **no** al artista |

Conclusión: la clave fiable es **`artists[].id` de una fila de YTM**, que es el
mismo id que el usuario sigue. En el clic de descarga, el servidor solo tiene
`get_song`: su `channelId` vale **solo si `musicVideoType` es ATV**; en un OMV
hace falta una llamada a `get_watch_playlist(video_id)` para leer
`artists[].id`; de un UGC no se mapea nada. Guardar un álbum externo ya trae
`AlbumDetail.artists[].provider_id`.

Relleno de lo que ya hay (base de desarrollo, mismo día): AC/DC 6/6 pistas con
`video_id`, Avantasia 6/7, Led Zeppelin 1/3, Queen 0/1, «Artista Que No Existe»
0/1. Se puede rellenar AC/DC, Avantasia y Led Zeppelin con una llamada por
artista; Queen solo cuando se descargue algo suyo.

### 1.4 Señal exacta local, sin servicios externos

`get_artist(browse_id).top_tracks[].video_id` ∩ `track_recording.video_id` →
`track.primary_artist_id` de esas pistas. Son ids exactos de YTM contra ids
exactos nuestros. Es una señal **fuerte**, pero no infalible (colaboraciones,
*features* y recopilatorios cruzan artistas), así que se propone como
**sugerencia**, salvo que el owner decida otra cosa (p. ej. fusionar si ≥ N
coincidencias y el artista coincide como primario).

---

## 2. MusicBrainz

- **Identidad:** MBID (UUID) por artista. Campos útiles para desambiguar:
  `type` (Person, Group, Orchestra, Choir, Character, Other), `area` (a menudo
  país de nacimiento/formación), `life-span.begin` (para grupos, fecha de
  formación), alias, IPI, ISNI y comentario de desambiguación.
  **[oficial]** <https://musicbrainz.org/doc/Artist>
- **Enlaces a otros servicios (relaciones artista→URL):** existen los tipos
  `youtube` (*«links an artist to their channel at YouTube»*), `youtube music`
  (*«links an artist to its channel at YouTube Music»*), `free streaming` (p. ej.
  Spotify), `streaming`, `apple music`, `last.fm`, `wikidata`, `discogs`…
  **[oficial]** <https://musicbrainz.org/relationships/artist-url>
- **Consulta por URL:** `GET https://musicbrainz.org/ws/2/url?resource=<url>&inc=artist-rels`
  (`resource` admite **varias** URL en una petición). Por MBID:
  `GET /ws/2/artist/<MBID>?inc=url-rels+aliases+genres&fmt=json`.
  **[oficial]** <https://musicbrainz.org/doc/MusicBrainz_API>
- **Límites:** ~1 petición/s por IP de media; si se supera, **503** a todo.
  `User-Agent` obligatorio con contacto: `Aplicacion/<versión> ( contacto )`.
  **[oficial]** <https://musicbrainz.org/doc/MusicBrainz_API/Rate_Limiting>
- **Licencia:** núcleo **CC0** — artistas, «Relationships & URLs», géneros como
  entidad. **Suplementario CC BY-NC-SA 3.0** — anotaciones, valoraciones y
  **etiquetas, incluidas las asociaciones de género**. O sea, los géneros *de un
  artista* no son CC0. El servicio web es libre para uso no comercial (encaja con
  un servidor personal autoalojado; uso comercial requiere hablar con MetaBrainz).
  **[oficial]** <https://musicbrainz.org/doc/About/Data_License>,
  <https://musicbrainz.org/doc/MusicBrainz_Database>

**Riesgos:**
- La consulta por URL exige la URL **como MusicBrainz la guarda**. Hay que
  probar a la vez `https://www.youtube.com/channel/UC…` y
  `https://music.youtube.com/channel/UC…`. Si el editor guardó el enlace con
  *handle* (`youtube.com/@ACDC`), la consulta por channel id **no lo encuentra**.
- La **cobertura** de enlaces `youtube music` (y de qué `UC…`: Topic u OAC) no
  está medida. Artistas pequeños pueden no tener ninguno.

## 3. Wikidata

| Propiedad | Qué es | Verificado |
|---|---|---|
| P2397 | YouTube channel ID; *«The same ID can also be used for music.youtube.com»*; formato `UC[-_0-9A-Za-z]{21}[AQgw]`; multivalor | **[oficial]** <https://www.wikidata.org/wiki/Property:P2397> |
| P434 | MusicBrainz artist ID (UUID) | **[oficial]** <https://www.wikidata.org/wiki/Property:P434> |
| P1902 | Spotify artist ID, 22 caracteres, `open.spotify.com/artist/$1` | **[oficial]** <https://www.wikidata.org/wiki/Property:P1902> |
| P11245 | YouTube handle (relacionada con P2397) | **[oficial]** (enlazada desde P2397) |
| P571 | inception (fecha de formación) | dato del encargo, **no consultado** |

No se encontró propiedad específica de «artista de YouTube Music»: P2397 cubre
los dos dominios.

- **Búsqueda inversa por channel id:** SPARQL `SELECT ?item ?mbid WHERE { ?item wdt:P2397 "UC…" . OPTIONAL { ?item wdt:P434 ?mbid } }`
  o la búsqueda de MediaWiki `haswbstatement:P2397=UC…`. **Sin probar.**
- **Límites de WDQS:** 60 s por consulta; 60 s de proceso por minuto por
  cliente (User-Agent + IP); 30 errores/min; 5 consultas paralelas por IP; 429
  con `Retry-After` (ignorarlo lleva a bloqueo); `User-Agent` obligatorio.
  **[oficial]** <https://www.mediawiki.org/wiki/Wikidata_Query_Service/User_Manual>

## 4. Cómo lo resuelven otros

- **Spotify:** la identidad es el id interno del artista; los errores (música en
  el perfil de otro homónimo) **no se resuelven con heurística en el cliente**,
  sino con una corrección manual vía distribuidora o el formulario de Spotify for
  Artists (2-4 semanas). **[terceros]** <https://community.spotify.com/t5/Accounts/My-music-is-on-the-wrong-artist-profile/m-p/6157835/highlight/true>,
  <https://www.hypebot.com/music-on-the-wrong-spotify-artist-profile-how-to-fix-it-in-2026/>
- **Lidarr:** sólo gestiona artistas que **existen en MusicBrainz**; se añade
  por nombre o pegando el MBID (`lidarr:<MBID>`). **[oficial]** <https://wiki.servarr.com/lidarr/concepts>
- **beets:** busca candidatos en MusicBrainz y calcula una **similitud**; aplica
  solo con similitud muy alta (ejemplo: 98,4 %) y **pregunta** al usuario en el
  resto. Guarda `mb_artistid`. **[oficial]** <https://beets.readthedocs.io/en/stable/guides/tagger.html>,
  <https://beets.readthedocs.io/en/stable/reference/pathformat.html>
- **Navidrome:** según su documentación de PIDs, el id de artista **depende sólo
  del nombre** (por limitaciones de TagLib/Picard con MBIDs), reconociendo que
  causa duplicados. **[terceros: fragmento de búsqueda]** — la página
  (<https://navidrome.org/docs/usage/pids>) no se pudo abrir (certificado), y
  puede ser anterior a 0.55.
- **Patrón común:** id externo exacto (MBID) cuando existe; puntuación de
  similitud sólo para **proponer**; la decisión dudosa la toma una persona.

## 5. Recomendación para Melora (por capas)

Todas las capas son **del catálogo compartido**, no del usuario: decir que
`artist X ≡ UC…` es un hecho público, no actividad de nadie.

1. **Id exacto.** Nueva tabla tipo
   `artist_provider_ref(artist_id, provider, browse_id)` con
   `UNIQUE (provider, browse_id)` — homóloga de `album_provider_ref` de M10 —,
   rellenada al materializar y al guardar álbumes externos
   (`AlbumDetail.artists[].provider_id`, que ya está en mano). En el clic,
   `get_song.channelId` sale gratis; `artists[].id` cuesta una llamada más
   (`get_watch_playlist`) o un reenvío desde el cliente. Cuál de los dos usar lo
   decide la medición de §1.3. Biblioteca → Artistas: si el `browse_id` seguido
   está en esa tabla, es el artista del catálogo y se muestra **una vez**.
   Requiere ADR (migración).
2. **Señal local de pistas** (§1.4): coincidencia `video_id` entre los
   `top_tracks` del artista externo y nuestras grabaciones. Exacta pero con
   colaboraciones: sugerencia, o fusión con umbral si el owner lo decide.
3. **Resolución por id externo** (cuando entre Last.fm o como pieza propia):
   `UC…` → MusicBrainz (`/ws/2/url?resource=…`, ambas URL) o Wikidata (P2397 →
   P434) → MBID. **Dos `UC…` con el mismo MBID son el mismo artista**: eso sí
   justifica fusionar automáticamente y añadir el segundo `UC…` a la tabla.
   Guardar `artist.mbid` sirve también a Last.fm (`artist.getInfo` acepta y
   devuelve `mbid`, **[oficial]** <https://www.last.fm/api/show/artist.getInfo>).
   Respetar 1 req/s, `User-Agent` con contacto, caché del resultado (también el
   negativo, con caducidad).
4. **Heurística (nombre + tipo + año + país + género): no fusiona nunca.**
   Motivo práctico además del de prudencia: esos atributos no los tenemos ni
   los da YTM; sólo vienen de MusicBrainz/Wikidata, y si ya hay MBID la capa 3
   decide. Sin MBID, lo único honesto es nombre normalizado + señal de pistas →
   como mucho un aviso «¿es el mismo artista?» que el owner/usuario confirma, y
   la confirmación se guarda como `matched_manual` en la tabla de la capa 1.
5. **Si nada resuelve: se muestran los dos**, el externo con su distintivo de
   YouTube Music (comportamiento actual de M10). **Esto es criterio propio**,
   coherente con lo visto en §4 (beets pregunta en la duda; Spotify corrige a
   mano): un duplicado visible es preferible a una fusión errónea, que mezcla
   discografías y es más difícil de deshacer.

**Privacidad:** las consultas a MusicBrainz/Wikidata envían sólo identificadores
públicos (channel id, URL de canal, MBID) y el `User-Agent` del servidor. Ningún
dato de usuario, ni quién sigue a quién. El contacto del `User-Agent` debe ser
del operador del servidor, configurable, nunca un correo fijo en el repositorio.

## 6. Riesgos y preguntas abiertas

- **Medición pendiente (§1.3):** qué `UC…` llega en `get_song.channelId`,
  `artists[].id` y `search(filter="artists").browseId` para un mismo artista.
  Sin ella, la capa 1 puede no casar artistas con OAC.
- **Homónimos ya fusionados por nombre** en el catálogo (§1.1): la capa 1 los
  hará visibles (un `artist` con dos `UC…` de artistas distintos). Decisión del
  owner: ¿se acepta, o se cambia `find_reusable_artist` para preferir el id?
- **Cobertura de MusicBrainz** para artistas pequeños y enlaces guardados con
  *handle*: la capa 3 puede no resolver nada en muchos casos.
- **Licencia de géneros** (CC BY-NC-SA) si algún día se guardan.
- **Fragilidad de ytmusicapi:** `channelId`/`artists[].id` son campos de una API
  no oficial; deben traducirse con la misma desconfianza que el resto (`None` si
  faltan, nunca inventar un id).

## 7. Medido contra MusicBrainz real (2026-10-17, orquestador)

Tres peticiones a `/ws/2/url` con `inc=artist-rels&fmt=json`:

- **Dos `resource`** (canal de AC/DC en `music.youtube.com` y en `www.youtube.com`):
  HTTP 200 con envoltorio `{"urls":[...],"url-count":2}`; cada URL trae su
  relación (`youtube music` y `youtube`) al **mismo** MBID
  `66c662b6-6e2f-4930-8610-912e24c63ed1` («AC/DC», Group, AU). Un MBID distinto
  ⇒ resuelto.
- **Un `resource`** (el canal oficial `UCB0JSO6…`, que §1.3b descartó como clave
  de YTM): HTTP 200 **sin** envoltorio, objeto suelto, y **también** apunta al
  mismo MBID. O sea que MusicBrainz une canales que el id exacto no une.
- **URL desconocida sola**: HTTP 404 `{"error":"Not Found"}`. Mezclada con una
  conocida: HTTP 200 con sólo la conocida.

El adaptador de S26 maneja las tres formas.
