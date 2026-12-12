# ListenBrainz / MusicBrainz: endpoints medidos (2026-12-12)

Informe completo. Encargo de medición, no de diseño: no propone arquitectura.

## Método y sus límites (leer primero)

- Medido el **2026-12-12** con la herramienta WebFetch del agente, **sin shell ni curl**. Consecuencias:
  - **No se pudo fijar el User-Agent** `Melora/1.0 ( https://github.com/twindragon97/Melora )`; salió el de la
    herramienta. Ninguna petición llevó token, cuenta ni dato personal.
  - **El código HTTP sólo se ve cuando es error** (la herramienta informa 401/503 explícitamente). "200" en este
    informe significa «devolvió el cuerpo JSON», no un código leído. Las cabeceras `X-RateLimit-*` no se vieron.
  - Las respuestas las resume un modelo pequeño: recuentos y extremos de `score` son los que él contó sobre el
    cuerpo, no un volcado. Para cifras exactas, repetir con curl.
  - Ritmo: peticiones secuenciales, nunca dos a la vez, 12 peticiones de datos en total.
- Etiquetas: **[medido]** = petición real hoy; **[oficial]** = documentación/blog/páginas de MetaBrainz;
  **[inferido]** = deducción mía.

## 1. Similar artists (Labs) — SIN token, funciona

**Parámetros vigentes [medido]**, desde la portada `https://labs.api.listenbrainz.org/` (18 endpoints, sin
parámetros listados; remite a la interfaz web de cada uno) y desde `https://labs.api.listenbrainz.org/similar-artists`:
campos `artist_mbids` y `algorithm`. Opciones de `algorithm` ofrecidas hoy (sin valor por defecto en el formulario):

- `session_based_days_1800_session_300_contribution_3_threshold_10_limit_100_filter_True_skip_30`
- `session_based_days_75_session_300_contribution_5_threshold_10_limit_100_filter_True_skip_30`
- `session_based_days_9000_session_300_contribution_5_threshold_15_limit_50_skip_30`
- `session_based_days_7500_session_300_contribution_5_threshold_10_limit_100_filter_True_skip_30`
- `session_based_days_1825_session_300_contribution_3_threshold_10_limit_100_filter_True_skip_30`
- `session_based_days_7500_session_300_contribution_3_threshold_10_limit_100_filter_True_skip_30`

La portada de Labs **no lista ningún `top-recordings`** hoy [medido]; sí lista `similar-recordings`,
`mlhd-similar-recordings`, `tag-similarity` y `bulk-tag-lookup` (no medidos). Los `mbid-mapping*` fueron retirados
[oficial, blog 2025-12-11].

**Petición 1a [medido]** — Led Zeppelin, algoritmo `days_7500 … contribution_5 … limit_100`:
`https://labs.api.listenbrainz.org/similar-artists/json?artist_mbids=678d88b2-87b0-403b-b63d-5da7465aecc3&algorithm=session_based_days_7500_session_300_contribution_5_threshold_10_limit_100_filter_True_skip_30`
- Estado: cuerpo JSON (≈200), sin token.
- Forma: array plano de **100** objetos `{artist_mbid, name, comment, type, gender, score, reference_mbid}`.
- Extracto: Pink Floyd `score 11033`, The Beatles `10200`, The Rolling Stones `9989`; mínimo `3072`
  (The Allman Brothers Band). `reference_mbid` = el MBID pedido.

**Petición 1b [medido]** — AC/DC, algoritmo `days_1825 … contribution_3 … limit_100`:
`https://labs.api.listenbrainz.org/similar-artists/json?artist_mbids=66c662b6-6e2f-4930-8610-912e24c63ed1&algorithm=session_based_days_1825_session_300_contribution_3_threshold_10_limit_100_filter_True_skip_30`
- Estado: cuerpo JSON, sin token. **100** elementos, misma forma.
- Extracto: Queen `3314`, Led Zeppelin `3065`, Guns N' Roses `2978`; mínimo `796`.

**Sobre el peso [inferido]:** `score` es un **entero no acotado** (co-ocurrencias en sesiones), no un 0..1. Su
escala depende del algoritmo y del artista (máximo 11033 frente a 3314), así que habría que **normalizar por
consulta** (p. ej. `score / max_score`). El tope lo fija el propio algoritmo (`limit_100` o `limit_50`). Al ser
«Labs», no hay compromiso de estabilidad: el nombre del algoritmo puede desaparecer [inferido].

## 2. Pistas top por artista

**Petición 2a [medido]** — `https://api.listenbrainz.org/1/popularity/top-recordings-for-artist/678d88b2-87b0-403b-b63d-5da7465aecc3`
→ **HTTP 401 Unauthorized** sin token. Repetido con AC/DC
(`…/top-recordings-for-artist/66c662b6-6e2f-4930-8610-912e24c63ed1`) → **401** otra vez.
La documentación oficial (`listenbrainz.readthedocs.io/en/latest/users/api/popularity.html`) **no menciona token**
[oficial] y documenta la forma: `artist_mbids, artist_name, caa_id, caa_release_mbid, length, recording_mbid,
recording_name, release_color, release_mbid, release_name, total_listen_count, total_user_count`. No encontré
anuncio que explique el 401 [no verificado]. Con token funcionaría presumiblemente, pero eso exige una **cuenta
ListenBrainz** (la del owner o una de servicio) — no probado, por regla del encargo.

**Petición 2b [medido, control]** — `https://api.listenbrainz.org/1/popularity/top-release-groups-for-artist/678d88b2-87b0-403b-b63d-5da7465aecc3`
→ cuerpo JSON sin token (~990 kB). Objetos `{artist, release, release_color, release_group, release_group_mbid,
tag, total_listen_count, total_user_count}`. O sea: el 401 es **propio de top-recordings**, no de toda la API ni
del cliente usado.

**Petición 2c [medido, alternativa sin token]** —
`https://api.listenbrainz.org/1/lb-radio/artist/678d88b2-87b0-403b-b63d-5da7465aecc3?mode=easy&max_similar_artists=5&max_recordings_per_artist=3&pop_begin=0&pop_end=100`
→ cuerpo JSON **sin token**. Objeto cuyas claves son MBIDs de artista (5: Queen, Black Sabbath, AC/DC,
Led Zeppelin —la semilla incluida—, Guns N' Roses); cada valor es una lista de
`{recording_mbid, similar_artist_mbid, similar_artist_name, total_listen_count}`.
Sólo trae MBIDs de grabación (sin título) y conteos bajos en el extracto (3, 13): es material de radio con
muestreo por popularidad, **no un top ordenado** [inferido]. Resolver títulos exigiría otra llamada (MusicBrainz
`/ws/2/recording/<mbid>` o el POST de popularity/metadata) [inferido, no medido].

## 3. MusicBrainz etiquetas/géneros por artista — SIN token

**Petición 3a [medido]** — `https://musicbrainz.org/ws/2/artist/678d88b2-87b0-403b-b63d-5da7465aecc3?inc=tags+genres&fmt=json`
→ **HTTP 503, `Retry-After: 1`** (limitador de MusicBrainz; User-Agent de la herramienta, IP compartida). No se
reintentó ese MBID.

**Petición 3b [medido]** — `https://musicbrainz.org/ws/2/artist/66c662b6-6e2f-4930-8610-912e24c63ed1?inc=tags+genres&fmt=json`
→ cuerpo JSON. Primer nivel incluye `genres` y `tags` (más `name`, `type`, `country`, `life-span`, `area`…).
`tags[]` = `{name, count}`; `genres[]` = `{id, name, count, disambiguation}`. AC/DC: 5 tags y 5 genres; géneros
hard rock 50, rock 19, blues rock 12, classic rock 2, rock and roll 2.
Implicación [inferido]: un 503 con `Retry-After` es la respuesta normal al limitador; el cliente debe respetarlo y
mandar su User-Agent propio (que aquí **no** se pudo probar).

## 4. Material por etiqueta sin token (equivalente a tag.getTopTracks)

**Petición 4a [medido]** — `https://api.listenbrainz.org/1/lb-radio/tags?tag=hard%20rock&operator=or&pop_begin=0&pop_end=100&count=10`
→ cuerpo JSON **sin token**. Array de 10 `{recording_mbid, percent, source, tag_count}`; `source` vale `artist` o
`release-group` (la etiqueta puede venir heredada del artista o del álbum). Sin título ni artista: sólo MBID.

**Petición 4b [medido]** — `https://api.listenbrainz.org/1/explore/lb-radio?prompt=tag%3A%28hard%20rock%29&mode=easy`
→ **HTTP 401** sin token. Coincide con el blog del 2025-12-11 [oficial]: «LB Radio will now require users to be
logged in… API endpoint users will need to send the Authorization header».

Conclusión [medido + inferido]: el token se exige en el **generador por prompt** (`/1/explore/lb-radio`), **no** en
los sub-endpoints `/1/lb-radio/tags` y `/1/lb-radio/artist/<mbid>`, que hoy responden sin token. Si es intencionado
o una omisión **no está verificado**: podría cerrarse sin aviso, como top-recordings.

## 5. Términos, licencia y anuncios

- `https://listenbrainz.org/data/` y `https://listenbrainz.org/terms-of-service/`: **ilegibles** con esta
  herramienta (aplicación JS; sólo devuelve el título «ListenBrainz»). Siguen sin verificar.
- `https://metabrainz.org/social-contract` [oficial]: «The factual database content will be in the public domain»;
  el no factual, bajo licencias Creative Commons; «We won't object to commercial use of our content»; «charging for
  the content itself is forbidden»; remite a la página de licencia de cada proyecto.
- `https://metabrainz.org/datasets` [oficial]: «Personal use of our datasets will always be free»; «We ask
  commercial supporters to support us…». Melora es autoalojado y de uso personal [inferido: encaja en lo gratuito].
- Límites, `listenbrainz.readthedocs.io/en/latest/users/api/index.html` [oficial, citado por la herramienta]:
  clientes a **no más de una llamada por segundo**; cabeceras `X-RateLimit-Limit/Remaining/Reset-In/Reset`;
  exceso → **429**; con token válido «may receive higher rate limits». No dice que las lecturas exijan token.
- Anuncios posteriores al 2025-12-11: la búsqueda sólo encontró el post del 2025-12-11 («We can't have nice
  things… because of AI scrapers») y la nota de MusicBrainz Server del 2025-12-16 (`/metadata/lookup` con token).
  **Nada posterior localizado**, lo que no prueba que no exista.

## Tabla de cierre

| endpoint | token | estado (2026-12-12) | forma | utilidad para Melora |
|---|---|---|---|---|
| Labs `/similar-artists/json?artist_mbids&algorithm` | no | JSON [medido] | array `{artist_mbid,name,comment,type,gender,score,reference_mbid}`, 100 | grafo de similares con peso (normalizar `score`); sin garantía de estabilidad (Labs) |
| `/1/popularity/top-recordings-for-artist/<mbid>` | **sí** | **401** [medido] | (doc) `recording_mbid,recording_name,artist_name,total_listen_count,…` | la ideal para «top por artista», pero exige cuenta LB |
| `/1/popularity/top-release-groups-for-artist/<mbid>` | no | JSON [medido] | `{release_group,release_group_mbid,total_listen_count,total_user_count,…}` | álbumes populares; no pistas |
| `/1/lb-radio/artist/<mbid>?mode&max_similar_artists&max_recordings_per_artist&pop_begin&pop_end` | no | JSON [medido] | `{<artist_mbid>: [{recording_mbid,similar_artist_mbid,similar_artist_name,total_listen_count}]}` | pistas por artista (y similares) sin token; sólo MBIDs, no es un top |
| `/1/lb-radio/tags?tag&operator&pop_begin&pop_end&count` | no | JSON [medido] | `[{recording_mbid,percent,source,tag_count}]` | material por etiqueta sin token; sólo MBIDs |
| `/1/explore/lb-radio?prompt&mode` | **sí** | **401** [medido] | — | no usable sin cuenta |
| MB `/ws/2/artist/<mbid>?inc=tags+genres&fmt=json` | no | JSON; 503 `Retry-After:1` al primer intento [medido] | `tags[{name,count}]`, `genres[{id,name,count,disambiguation}]` | etiquetas/géneros por artista |

## Repetido con curl y el User-Agent de Melora (orquestador, 2026-12-12)

User-Agent `Melora/1.0 ( https://github.com/twindragon97/Melora )`, sin token, una petición cada 1,2 s:

- `/1/popularity/top-recordings-for-artist/<mbid>` (Led Zeppelin): **401**, cuerpo literal: *«Due to bad actors and
  AI scrapers causing undue traffic on our sites, you need to provide an Auth token for this endpoint.»* Es una
  **política**, no un fallo. La forma con `?artist_mbid=` da 404.
- `/1/lb-radio/artist/<mbid>?mode=easy&max_similar_artists=2&max_recordings_per_artist=3&pop_begin=0&pop_end=100`:
  **200**, con la forma de la tabla.
- `/1/lb-radio/tags?...` sin `count`: **400** *«count param is missing»*; `count` es obligatorio.
- Las respuestas llevan `X-RateLimit-Remaining` (28-29 en ese momento), así que el límite se puede leer de las
  cabeceras.

Esto cierra los puntos 1, 2 y 3 de la lista de abajo en lo que toca a estos endpoints.

**Títulos por lotes, sin token (medido el mismo día):**

- `GET /1/metadata/recording/?recording_mbids=<mbid>,<mbid>&inc=artist` y su forma `POST` con
  `{"recording_mbids": [...], "inc": "artist"}`: **200**, respuesta indexada por `recording_mbid` con
  `recording.name`, `recording.length` (milisegundos; **ausente en una de las dos** grabaciones probadas) y los
  artistas acreditados con su `artist_mbid`. Resuelve el título que falta en `lb-radio/*` en una llamada por lote.
- MusicBrainz `/ws/2/recording/<mbid>?inc=artist-credits&fmt=json`: **200**, con `title` y `length` (ms). Una
  grabación por llamada.

**Con token (medido por el owner con su cuenta, 2026-12-12):** `GET /1/popularity/top-recordings-for-artist/<mbid>`
con `Authorization: Token <token>` y el User-Agent de Melora: **OK, 1480 grabaciones** para Led Zeppelin, **ordenadas
por popularidad**, con `recording_name` y `length` (ms). Las cinco primeras: Stairway to Heaven (482000), Immigrant
Song (145666), Whole Lotta Love (334053), Black Dog (295866), Rock and Roll (220800). Es el top canónico que
`lb-radio` no da. Pendiente de medir: si admite un parámetro para limitar el número de resultados (1480 por artista es
mucho para guardar entero).

**P0 del plan, parte sin token (orquestador, 2026-12-12, script con el User-Agent de Melora y 1,2 s entre
peticiones):**

- **Latencia de Labs:** 9-15 s por petición de `similar-artists` (medido 5 veces). El adaptador necesita un tiempo de
  espera holgado (≥ 60 s); un primer intento con 30 s **caducó en la conexión**.
- **Reparto de `score`** (algoritmo `session_based_days_7500_session_300_contribution_5_threshold_10_limit_100_filter_True_skip_30`):
  - Led Zeppelin: 100 vecinos, máx. 11033, mín. 3072; normalizado, 25 ≥ 0,5 y los 100 ≥ 0,25. Primeros: Pink Floyd
    1,0, The Beatles 0,92, The Rolling Stones 0,91, Queen 0,86, The Doors 0,80, David Bowie 0,76.
  - AC/DC: 100 vecinos, máx. 8322, mín. 2372; 30 ≥ 0,5 y los 100 ≥ 0,25. Primeros: Queen, Led Zeppelin, Guns N' Roses,
    Metallica, Aerosmith, The Rolling Stones.
  - Avantasia (MBID real del catálogo, `2ecbc483-…`): responde con vecinos del género (p. ej. Nocturnal Rites, 394).
  - **Consecuencia:** con `score / max`, el mínimo ronda 0,28; un suelo de 0,25 como el de Last.fm **no filtra nada**.
    El suelo de LB hay que fijarlo por número de vecinos o por un umbral más alto (≈0,5 deja 25-30).
  - Ojo: un primer intento con un MBID de Avantasia **inventado por mí** dio 0 vecinos y 404 en MusicBrainz; no era
    un fallo del servicio.
- **MusicBrainz `artist?inc=tags+genres`** (Avantasia): `genres` con `{name, count, id, disambiguation}` (power metal
  9, symphonic metal 8, metal 1, rock opera 1…) y `tags` con `{name, count}`. Recuentos pequeños: muchas etiquetas con
  1 voto.
- **Lote de `/1/metadata/recording/` (POST):** 25 → 25 (23 con `length`), 50 → 50 (47), 100 → 100 (93), 200 → 198
  (176), ~190 KB. Todos 200, sin token. Lote de 100 es seguro; la duración falta en ~7-12 %.

**P0 con token (medido por el owner, 2026-12-12):**

- **Forma del token:** 36 caracteres, **forma UUID** (`^[0-9a-fA-F]{8}-([0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}$`). La
  validación de arranque puede exigir esa forma.
- **Sin límite de resultados:** con `?count=50` y con `?limit=50` devuelve igual las **1480** grabaciones; los dos
  parámetros se ignoran.
- **Tamaño del cuerpo completo (Led Zeppelin): 1 008 081 bytes**, a un 4 % del tope de 1 MiB (1 048 576) de
  `providers/musicbrainz.py`. Un artista con más grabaciones **lo superaría**. Consecuencia para S4: el adaptador de
  ListenBrainz necesita **su propio tope, más alto** (p. ej. 8 MiB) para este endpoint, y recortar a N tras ordenar;
  heredar el de 1 MiB rompería con los artistas más escuchados.

**Riesgo de calidad visto en la muestra:** las dos grabaciones que `lb-radio/artist` dio para Led Zeppelin con
`pop_begin=0&pop_end=100` fueron un ensayo («Black Dog / Roll Over Beethoven (vocal rehearsal)») y un directo pirata
(«Over the Hils and Far Away (1973‐01‐15: Threntham Garden)»). Con el rango de popularidad completo salen
grabaciones marginales; el rango, el modo y un filtro de versiones no canónicas hay que decidirlos y medirlos antes de
dar por buena esa fuente de material.

## No verificado

1. Códigos HTTP de los éxitos y cabeceras `X-RateLimit-*` (la herramienta no los expone): repetir con curl.
2. Comportamiento con el User-Agent de Melora (no se pudo fijar), sobre todo en MusicBrainz.
3. Si top-recordings-for-artist responde con token, y si el 401 es una política nueva o un fallo: sin anuncio
   encontrado.
4. Si la ausencia de token en `/1/lb-radio/tags` y `/1/lb-radio/artist` es intencionada y estable.
5. Textos de `listenbrainz.org/data` y de los ToS de ListenBrainz (SPA ilegible); licencia exacta de los datos de
   escuchas/estadísticas (CC0 vs otra) sin confirmar en fuente primaria hoy.
6. Labs `tag-similarity`, `bulk-tag-lookup`, `similar-recordings` (listados, no medidos).
7. Cifras exactas (recuentos, mínimos de `score`): resumidas por la herramienta, no leídas del cuerpo crudo.
8. Anuncios de MetaBrainz posteriores al 2025-12-11.
