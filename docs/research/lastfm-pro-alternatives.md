# Last.fm exige Pro: qué cae, qué sigue libre y con qué sustituirlo

- **Fecha de verificación:** 2026-12-11.
- **Autor:** `integration-researcher` (investigación, sin código).
- **Alcance:** las funciones de Last.fm que usa Melora según ADR-0014 §5-§6 y ADR-0038, tal como las resume el encargo
  (no se han vuelto a derivar del código). Se ha leído código sólo para los puntos 4 y «Encaje».
- **Convenciones:** **[oficial]** = Last.fm/fabricante; **[tercero]** = issues de GitHub, foros, prensa;
  **[medido]** = observado en la instancia del owner o leído en el código de Melora; **[inferido]** = conclusión mía.
- **Límites de esta investigación, dichos primero:**
  - `https://www.last.fm/api/tos` y `https://www.last.fm/pro` devolvieron **HTTP 402** a la herramienta de lectura las dos
    veces. **No he leído el ToS actual.** Lo que se dice del ToS viene del encargo o de los documentos previos
    (`lastfm-link-2026-10.md`, `lastfm-scrobbling-2026-10.md`), que lo leyeron en octubre.
  - Los dos anuncios oficiales del foro se leyeron mediante un resumidor que no permite citas largas: tengo
    **paráfrasis y citas cortas**, no el texto íntegro. Tampoco la segunda página de respuestas del hilo 121188.

---

## 1. Qué ha cambiado en Last.fm

### 1.1 Medido en la instancia del owner

`user.getTopArtists` con la clave de la instancia, 2026-12-11 **[medido]**:

```
HTTP 403 {"error":33,"message":"Pro Required - The owner of this API key must have an active Pro subscription to call this method"}
```

### 1.2 Oficial (foro de soporte de Last.fm, personal de Last.fm)

1. **«API keys will require Pro from 1st December»**, publicado el **2026-11-18** por personal de Last.fm
   **[oficial]** — https://support.last.fm/t/api-keys-will-require-pro-from-1st-december/121030
   - Desde el 1 de diciembre, *«all API methods other than those required for scrobbling will stop working until you
     subscribe»*; las llamadas devuelven el **error 33** mientras no haya Pro.
   - **Crear una clave nueva exige Pro** a partir del 1 de diciembre. Una clave creada con Pro activo puede seguir
     haciendo scrobbling si el Pro caduca.
   - Pro sólo lo necesita **el dueño de la clave**: los usuarios de una app ajena no necesitan Pro, y la app *«will
     keep working as long as its developer is subscribed»*.
   - Pro cubre el **uso personal y no comercial**. Para uso comercial o de investigación hace falta *«a commercial or
     research licence»* (partners@last.fm).
   - Respuesta del personal: Pano Scrobbler, Web Scrobbler, fmbot, OpenScrobbler, foobar, MusicBee y otros **no se ven
     afectados**.
   - Una pregunta del desarrollador de multi-scrobbler sobre **instancias autoalojadas con una clave cada una** quedó
     **sin respuesta** en lo que leí. Existe un hilo enlazado, «Free API tier for self-hosted scrobblers», que **no he
     podido encontrar ni leer**.
   - Motivo declarado (según la prensa que lo cita): carga de la API y *scraping* masivo **[tercero]**.
2. **«API Update: Pro will not be required to use scrobbling methods»**, publicado el **2026-11-26** **[oficial]** —
   https://support.last.fm/t/api-update-pro-will-not-be-required-to-use-scrobbling-methods/121188
   - Métodos que **no** exigen Pro: `track.scrobble`, `track.updateNowPlaying`, `track.removeNowPlaying`,
     `auth.getSession`, `auth.getToken`, `auth.getMobileSession`.
   - **Discrepancia:** el post del 18 nombraba 4 métodos libres; el del 26 nombra 6. Manda el del 26, que es posterior.
   - **`track.love` no está en la lista.** Hay usuarios preguntando por él y por `user.getRecentTracks` del propio
     usuario; en la primera página **no hay respuesta del personal**.

### 1.3 Terceros (issues de GitHub, todos de diciembre de 2026)

| Método que devuelve 33 | Fuente | Tipo |
|---|---|---|
| `user.getRecentTracks` y otros `user.*` | https://github.com/pterw/ScrobbleScope/issues/293, https://github.com/tsu-nera/dailybuild/issues/351 | tercero |
| `artist.getTopTags` | https://github.com/pixelg/replay-crate/issues/435 (también: reintentar el 33 durante horas) | tercero |
| `artist.getSimilar`, `track.getSimilar` (1 466 fallos y ningún éxito entre el 1 y el 3) | https://github.com/Dextrd/Melodex/issues/290 | tercero |
| `track.love`, `track.unlove` | https://github.com/KenanSalar/Melodia/issues/216 (cita al personal diciendo que «lo elevarán» al equipo) | tercero |
| relleno de «infinite play» vacío | https://github.com/MuratBicici/Groovium/issues/4 | tercero |
| migración a ListenBrainz | https://github.com/go-christianharrel/scrobblehaus/issues/63 | tercero |

Prensa: https://www.smarthomeassistent.de/last-fm-api-pro-abo-pflicht/ **[tercero]**.

### 1.4 Tabla para Melora

| Uso en Melora | Método | ¿Libre sin Pro? | Evidencia |
|---|---|---|---|
| Vincular cuenta | `auth.getToken`, `auth.getSession` | **Sí** | oficial (lista del 26-nov) |
| Scrobble | `track.scrobble` | **Sí** | oficial |
| Now playing | `track.updateNowPlaying` | **Sí** | oficial |
| Señales | `user.getTopArtists`, `user.getTopTracks`, `user.getRecentTracks`, `user.getLovedTracks` | **No** | oficial por exclusión; medido (`getTopArtists`); terceros |
| Grafo | `artist.getSimilar`, `artist.getTopTracks`, `artist.getTopTags`, `tag.getTopTracks` | **No** | oficial por exclusión; terceros para similar y tags |
| Duraciones | `track.getInfo` | **No** | oficial por exclusión |
| Loved ↔ Liked | `track.love`, `track.unlove` | **No** | oficial por exclusión (no está en la lista); tercero lo ha medido |

**Conclusión:** sin Pro, Melora conserva **vincular, scrobble y now playing**. Pierde **todas** las señales, el grafo
entero, las duraciones y la sincronización de loved en los dos sentidos.

---

## 2. Con Pro y sin Pro

- **Precio:** **4,99 USD/mes o 49,99 USD/año**. **[tercero]** — sólo lo da el artículo alemán; `last.fm/pro` devolvió
  402 y **no lo he podido verificar**. El precio en euros no está confirmado.
- **Con Pro en la cuenta dueña de la clave de la instancia:** todo vuelve a funcionar como hasta el 30 de noviembre.
  **[oficial]** (el anuncio dice que la app sigue funcionando mientras el desarrollador esté suscrito).
- **¿Cubre a todos los usuarios de la instancia?** El anuncio dice que los usuarios de la app no necesitan Pro
  **[oficial]**. Pero también dice que Pro cubre el **uso personal y no comercial**, y la pregunta sobre instancias
  autoalojadas multiusuario **no tiene respuesta** en lo que he leído. Por tanto: **«una clave Pro cubre a todos los
  usuarios de una instancia doméstica» es [inferido], no verificado.** Una instancia familiar sin ánimo de lucro
  encaja en «no comercial» por lectura natural; no hay texto que lo confirme.
- **Instancias nuevas:** crear una clave exige Pro **[oficial]**. Así que **quien instale Melora desde cero no puede
  obtener una clave gratis, ni siquiera para scrobbling.** La instancia actual del owner sí conserva el scrobbling
  porque su clave ya existía. Esto pesa en cualquier propuesta de «Last.fm sólo para scrobbling»: sirve para
  instancias que ya tienen clave, no para instalaciones nuevas.
- **ToS:** según el encargo, el ToS dice que todo uso salvo el scrobbling exige Pro. **No lo he leído** (402). Lo que
  sabíamos de octubre, y que podría haber cambiado: 3.1 sólo no comercial; 4.3.4 caché según cabeceras HTTP y tope de
  100 MB; 4.3.3 no sublicenciar los datos; 9.3 borrar datos al terminar (`lastfm-link-2026-10.md` §1,
  `lastfm-scrobbling-2026-10.md` §4). **Los términos de caché vigentes no están verificados.**

---

## 3. Sustitutos, función por función

### 3.1 Fichas de candidatas

**ListenBrainz** (MetaBrainz, código abierto, autoalojable).
- Límite: *«never make more than ONE call per second»*; cabeceras `X-RateLimit-*`; 429 al pasarse; un token de
  usuario puede dar más cupo. Exige `User-Agent` con nombre/versión/contacto. **[oficial]**
  https://listenbrainz.readthedocs.io/en/latest/users/api/index.html
- Estadísticas de usuario: `GET /1/stats/user/{user}/artists|recordings|release-groups|listening-activity|artist-map`,
  rangos `this_week, this_month, this_year, week, month, quarter, year, half_yearly, all_time`; **204** si aún no están
  calculadas; grabaciones sólo top 1000 en all_time. **[oficial]**
  https://listenbrainz.readthedocs.io/en/latest/users/api/statistics.html
- Escuchas: `GET /1/user/{user}/listens` (`count` ≤ 1000, `min_ts`/`max_ts`), con la advertencia *«Do not scrape or
  paginate through the user's entire history»*: para el histórico, la exportación. `POST /1/submit-listens` con token
  de usuario, ≤ 1000 escuchas por petición. **[oficial]**
  https://listenbrainz.readthedocs.io/en/latest/users/api/core.html
- Recomendaciones: `GET /1/cf/recommendation/user/{user}/recording` (MBID + puntuación, **marcado experimental**, 204 si
  no están generadas) y *feedback* love/hate con token. **[oficial]**
  https://listenbrainz.readthedocs.io/en/latest/users/api/recommendation.html
- Material por artista: `GET /1/popularity/top-recordings-for-artist/{artist_mbid}`. **[oficial]**
  https://listenbrainz.readthedocs.io/en/latest/users/api/popularity.html
- Radio: `GET /1/explore/lb-radio?prompt=…&mode=easy|medium|hard`, devuelve JSPF. Los *prompts* admiten artista y
  etiqueta según la documentación de LB Radio **[inferido: no he leído la sintaxis del prompt]**.
  https://listenbrainz.readthedocs.io/en/latest/users/api/misc.html
- **Artistas similares:** `https://labs.api.listenbrainz.org/similar-artists?artist_mbid=…&algorithm=session_based_days_9000_session_300_contribution_5_threshold_15_limit_50_skip_30`.
  Es un endpoint de **labs**, **no figura en la referencia oficial**; la puntuación es un número bruto, **no 0-1**
  (habría que normalizarlo para que haga de `match`); dos preguntas de 2025 sobre si está listo para producción
  siguen **sin respuesta**. **[tercero: respuesta de un desarrollador de MetaBrainz en el foro, 2024-02-07]**
  https://community.metabrainz.org/t/how-does-similar-artists-work/678642
- Licencia de los datos y si las lecturas públicas exigen token: **no verificado** en esta sesión.
- Clave: **todo va por MBID**. La parte de señales de usuario exige que el usuario tenga cuenta en ListenBrainz (basta
  su nombre para leer lo público **[inferido]**; para escribir, su token).

**MusicBrainz** (ya usado por Melora: `MusicBrainzProvider.artist_for_channel`, canal de YouTube → MBID **[medido]**).
- ~**1 petición/s por IP**, `User-Agent` identificable obligatorio, 503 al pasarse. **[oficial]**
  https://musicbrainz.org/doc/MusicBrainz_API/Rate_Limiting
- Aporta etiquetas y géneros de artista y grabación y la **duración** de la grabación. Licencia de datos: no la he
  releído hoy.

**Deezer** (API pública, sin cuenta del usuario para lecturas de catálogo).
- `artist/{id}/related` y `artist/{id}/top` existen según bibliotecas cliente **[tercero]**; la página oficial de
  artista **no cargó** el detalle.
- Directrices oficiales: prohibido guardar audio y exponer URLs de pista completa; **nada** sobre límites, caché de
  metadatos ni uso comercial en lo que se pudo leer. **[oficial]** https://developers.deezer.com/guidelines
- Límite «50 peticiones / 5 s»: **sólo terceros**, no verificado.
- `related` **no** trae un peso por artista (no verificado; una lista ordenada sin `match`).

**YouTube Music vía ytmusicapi** (ya en Melora).
- `get_artist` trae una sección `related`; `get_watch_playlist` trae un `related` que alimenta `get_song_related`
  (secciones «You might also like», «Similar artists»). **[oficial de la biblioteca]**
  https://ytmusicapi.readthedocs.io/en/stable/reference/browsing.html
- Sin pesos, sin estadísticas de usuario de Melora, API **no oficial** de Google (riesgo de rotura y de términos ya
  asumido por Melora para la búsqueda). Tiene la gran ventaja de que **devuelve directamente pistas que Melora sabe
  reproducir**.

**Spotify Web API.**
- 2024-11-27: retirados *Related Artists*, *Recommendations*, *Audio Features* y otros para apps sin *extended mode*.
  **[oficial]** https://developer.spotify.com/blog/2024-11-27-changes-to-the-web-api
- 2026-02-06: el modo desarrollo pasa a uso personal no comercial, **exige Premium** al dueño, máx. 5 usuarios y menos
  endpoints. **[oficial]** https://developer.spotify.com/blog/2026-02-06-update-on-developer-access-and-platform-security
  y https://developer.spotify.com/documentation/web-api/tutorials/february-2026-migration-guide
- **Descartado** como fuente de recomendaciones (además, D-32 prohíbe Spotify como motor de búsqueda).

### 3.2 Mapa

| Función de Melora | Hoy | Sustituto recomendado | Alternativa | Cuenta del usuario | Notas |
|---|---|---|---|---|---|
| Top artistas/pistas, 1 mes y total | `user.getTop*` | **Historial propio de Melora** | LB `stats/user` (rangos `month`, `all_time`) | No / Sí (LB) | LB recalcula en lote; 204 si no hay datos |
| Recientes | `user.getRecentTracks` | **Historial propio** | LB `listens` | No / Sí | |
| Loved → Liked | `user.getLovedTracks` | **Sin sustituto** salvo Pro | exportación de Last.fm hecha por el usuario | — | LB no importa loved sin MBID **[tercero]** |
| Liked → loved | `track.love`/`unlove` | **Sin sustituto** salvo Pro | LB *feedback* (otro servicio, no Last.fm) | Sí (token LB) | |
| Similares con peso | `artist.getSimilar` | **LB labs `similar-artists`** (normalizado) | Deezer `related`; YT Music `related` | No | MBID obligatorio; labs = frágil |
| Top pistas del artista | `artist.getTopTracks` | **LB `popularity/top-recordings-for-artist`** | Deezer `top`; YT Music `get_artist` | No | MBID |
| Etiquetas del artista | `artist.getTopTags` | **MusicBrainz tags/genres** | — | No | 1 req/s |
| Top pistas de una etiqueta | `tag.getTopTracks` | **Sin sustituto verificado** | LB Radio con prompt de etiqueta (no verificado) | No | Hueco real |
| Duración | `track.getInfo` | **MusicBrainz `recording.length`** o la duración que ya da YT Music al resolver | — | No | |
| Scrobble / now playing | Last.fm | **Last.fm** (libre) | LB `submit-listens` | Sí | |

---

## 4. Respuestas a las preguntas del encargo

### 4.1 Señales del usuario sin Last.fm

- **¿Basta el historial propio + likes + follows?** Para un usuario que **ya escucha en Melora**, sí para lo que hoy
  sale de `user.getTop*` y `user.getRecentTracks`: son agregaciones de escuchas, y Melora tiene las escuchas.
  **[inferido]** Además `personalization/profile.py` **ya recibe** el historial local junto a los mapas de Last.fm
  (`lastfm_overall`, `lastfm_month`, `lastfm_recent_30d` y `local_by_artist`) **[medido]**, así que el perfil ya
  mezcla las dos procedencias.
- **Lo que no basta:** el **arranque en frío** (usuario nuevo sin historial) y la **profundidad** (años de gusto).
- **Importar el histórico:**
  1. **Exportación de Last.fm** que el usuario descarga (o una herramienta suya) → subida a Melora. No usa la API
     de Last.fm desde Melora. El formato concreto de la exportación oficial **no está verificado**.
  2. **ListenBrainz:** el usuario conecta Last.fm en ListenBrainz («Connect music services → Last.fm») **[tercero]**,
     https://community.metabrainz.org/t/last-fm-import-conundrum-resolved/813986. **No sé si ese importador sigue
     funcionando tras el 1 de diciembre**, porque usa la API de Last.fm. Luego Melora leería **estadísticas** de LB
     (no paginar el histórico entero por `listens`: lo prohíbe la doc **[oficial]**; para el histórico, la exportación
     de LB).
  3. **Exportación de Spotify** (*extended streaming history*): ListenBrainz la importa desde 2025 **[tercero, blog
     GSoC]** https://blog.metabrainz.org/?p=12652.
- **Loved tracks:** sin Pro no hay forma por API; ListenBrainz **no** importa loved sin MBID **[tercero]**
  https://community.metabrainz.org/t/feature-request-import-loved-tracks-from-lastfm-to-listenbrainz-plus-questions-about-doing-it-manually/600732.

### 4.2 Pro

Ver §2. Resumen: **4,99 USD/mes o 49,99 USD/año [tercero]**; con Pro, todo como antes; «cubre a toda la instancia»
**[inferido]**; las instancias nuevas no pueden obtener clave sin Pro **[oficial]**.

### 4.3 Propuesta de arquitectura (una página)

| Pieza | Fuente |
|---|---|
| Señales | **Historial, likes y follows de Melora** (siempre). Last.fm `user.*` si hay Pro. ListenBrainz `stats` como opción del usuario (opt-in). |
| Grafo de similares | **Last.fm** si hay Pro; si no, **ListenBrainz labs `similar-artists`**. |
| Material por artista | Last.fm si hay Pro; si no, **ListenBrainz `top-recordings-for-artist`**. |
| Etiquetas | Last.fm si hay Pro; si no, **MusicBrainz**. |
| Material por etiqueta | Last.fm si hay Pro; si no, **hueco**: o se omite la estrategia de etiquetas o se prueba LB Radio. |
| Duraciones | La que ya da la resolución contra YouTube Music; MusicBrainz como respaldo. |
| Scrobble / now playing / vincular | **Last.fm**, gratis. |
| Loved ↔ Liked | **Sólo con Pro.** Sin Pro: suspendido con aviso. |

**¿Last.fm sólo para scrobbling?** Es lo que queda sin Pro y es razonable mantenerlo, **pero** no vale para
instalaciones nuevas, porque crear una clave exige Pro (§2).

**Riesgos:**
- **Fragilidad:** el similar-artists de ListenBrainz es de **labs** y sin compromiso de estabilidad; el algoritmo va en
  una cadena opaca que ya cambió una vez. YT Music y Deezer son la red de seguridad, sin pesos.
- **Identidad:** ListenBrainz va por **MBID**; el motor de Melora va por `artist_key` (nombre normalizado)
  **[medido en las tablas]**. Mapear nombre → MBID con MusicBrainz a 1 req/s es el **coste y el riesgo principal**:
  homónimos, artistas sin MBID, artistas sin canal de YouTube.
- **Términos:** el ToS de Last.fm vigente **no está leído**; las condiciones de Deezer sobre metadatos no están leídas;
  MetaBrainz pide `User-Agent` con contacto (usar un contacto genérico de la instancia, nunca datos del owner).
- **Caché:** 1 req/s en LB y MB obliga a cachear agresivamente el grafo (que es **compartido**, no por usuario).
- **Datos sensibles:** mandar el nombre de usuario de LB o escuchas a otro servicio es un **flujo nuevo de datos
  personales** y necesita **opt-in** explícito por usuario. El token de LB es un secreto por usuario, igual que el `sk`.

### 4.4 Cómo trata hoy Melora el error 33 y qué haría

**Lo medido en el código:**

- **Lecturas** (`providers/lastfm_client.py:454-470`): 33 no está en ninguna tabla → `UNREADABLE`.
  `lastfm/signal_turns.py:144-146` lo planifica como `"unreadable"`, reintento en **24 h**, sin parada. Y
  `worker/signal_reader.py:662` usa **la misma** `plan_read_error` para el grafo (`artist.*`, `tag.*`), así que **cada
  artista y cada etiqueta** se reintentan también cada 24 h. Efecto: cientos de llamadas diarias condenadas al 33, en
  silencio, y el usuario sólo ve que los mixes no se renuevan.
- **love/unlove** (`lastfm_client.py:473-485` + `lastfm/love_outcome.py:72`): 33 cae en «cualquier otro entero» →
  `PERMANENT` con `Delivery.REJECTED` → `LoveFate.REJECTED`, que **borra el elemento de la cola** (y con `love`, también
  `lastfm_love_sent`). **Es el hallazgo más grave: cada like dado desde el 1 de diciembre se pierde para Last.fm sin
  aviso y no se reenviará aunque el owner pague Pro.**
- `_checked_body` mira el `error` del cuerpo antes que el estado HTTP, así que el 403 con `error:33` **sí** se lee como
  código 33. **[medido]**

**Lo que haría (propuesta, sin código):**

1. **Un tipo propio `PRO_REQUIRED`** en las dos tablas (lectura y escritura). No reutilizar `INSTANCE_REJECTED` ni los
   `_GATE_CODES` de escritura: el 33 **no** afecta al scrobbling y esos caminos pausan la instancia o la clave entera;
   comprobar en `gate.py` antes de decidir, porque si la compuerta es común a scrobbles **pararía también el
   scrobbling** **[inferido; no he leído `gate.py`]**.
2. **Es un estado de la instancia, no del usuario ni de la señal.** Un 33 en cualquier lectura marca la capacidad
   «lecturas de Last.fm» como `pro_required` para toda la instancia; se paran **todas** las lecturas de todos los
   usuarios; una **sola sonda** (p. ej. cada 6-24 h, o al pulsar «Comprobar de nuevo» en Administración) decide cuándo
   reabrir. No suma fallos al usuario ni a la señal.
3. **love/unlove:** **no borrar**. Dejar el elemento en cola en un estado retenido («esperando Pro») y reenviarlo
   cuando la sonda confirme Pro. Decisión de producto pendiente: si al recuperar Pro se reenvía todo lo retenido o
   sólo el último estado de cada pista (coalescer love/unlove por pista evita ruido).
4. **Aviso claro** (lo pide el owner): en Administración, «La clave de Last.fm de esta instancia necesita Last.fm Pro
   para recomendaciones y loved; el scrobbling sigue funcionando»; al usuario, en su tarjeta de Last.fm, que las
   recomendaciones de Last.fm y la sincronización de loved están en pausa por la instancia, sin culparle.
5. **Registrar el 33 una vez**, no en cada llamada (patrón que adoptaron Melodex y replay-crate).
6. **Recuperar los likes ya perdidos:** tras activar Pro, una pasada que compare Liked de Melora con
   `user.getLovedTracks` reconstruye lo que no llegó. Es trabajo aparte.

---

## 5. Encaje como proveedor adicional

Marco fijado por el owner (2026-12-11): Last.fm **se queda**; sin Pro, se **avisa**; se **añade** otro proveedor de
forma aditiva.

### 5.1 Recomendación

**Añadir ListenBrainz (con MusicBrainz para identidad y etiquetas) como segundo proveedor de grafo y material, y el
historial propio de Melora como proveedor de señales que siempre está.**

Por qué ListenBrainz:
- Es el **único** candidato que da **similares con peso** y **top pistas por artista** sin cuenta del usuario, con
  código abierto, sin coste y con límites publicados.
- Comparte identificadores (MBID) con MusicBrainz, que Melora **ya** integra.
- Es lo que han elegido la mayoría de proyectos afectados **[tercero]**.
- Ofrece además, **opcionalmente**, estadísticas por usuario para quien tenga cuenta, que cubren el arranque en frío.

Alternativas, en orden:
1. **YouTube Music `related`** (ya integrado, devuelve material reproducible). Sin pesos, API no oficial. Buen
   **respaldo** del grafo y fuente de material; no lo pondría como primario porque sin `match` el motor pierde la
   ponderación del grafo.
2. **Deezer `related`/`top`.** Sin cuenta, sin coste, pero términos sobre metadatos y límites **no verificados**, sin
   pesos y con otro espacio de identificadores (ID de Deezer).
3. **Spotify:** descartado (endpoints retirados, Premium, 5 usuarios).

### 5.2 Lo medido sobre el acoplamiento actual

- La arquitectura escrita (ADR-0002 §2.4) define un `RecommendationProvider` orientado a señales, pero en el código el
  puerto del worker es `SignalGateway.read(method: str, params)` (`worker/signal_reader.py:121-124`), es decir **la
  forma de la API de Last.fm**, no un contrato neutro. **[medido]**
- El motor de mixes lee el grafo **directamente** de tablas `lastfm_*` por SQL:
  `lastfm_similar_artist`, `lastfm_artist_cache`, `lastfm_artist_top_track`, `lastfm_artist_tag`,
  `lastfm_tag_top_track`, `lastfm_track_duration` (`personalization/generation_snapshot_store.py:61-96`,
  `candidate_memory_store.py:53`). **[medido]**
- La generación **se activa sólo** para usuarios con `lastfm_link.status = 'linked'`
  (`generation_state_store.py:56-85`, `mix_publisher_store.py:70`, `generation_report.py:55`). **[medido]**
- `profile.py` ya combina señales de Last.fm con el historial local. **[medido]**

### 5.3 Interfaz o puerto común

Dos puertos, porque el grafo es compartido y las señales son por usuario (ADR-0002 regla 5: el dominio no conoce
proveedores):

- **`ListeningSignalSource`** (por usuario): top artistas/pistas por periodo y recientes, en `artist_key`/`title_key`
  de Melora con un recuento. Implementaciones: **local** (historial de Melora), **Last.fm** (`user.*`, con Pro),
  **ListenBrainz** (opt-in, nombre o token del usuario).
- **`MusicGraphSource`** (compartido): `similar(artist) -> [(artist, peso 0-1)]`, `top_tracks(artist)`,
  `tags(artist)`, `tag_top_tracks(tag)` (opcional: no todos lo tienen) y la capacidad declarada de cada uno.
  Implementaciones: **Last.fm** (con Pro), **ListenBrainz+MusicBrainz**, y quizá **YouTube Music**.
- Ambos con la taxonomía de errores común de ADR-0002 §5.3, añadiendo el equivalente de «requiere suscripción»
  (`Forbidden` con motivo), que es lo que sería el 33.
- La resolución nombre → MBID queda **dentro** del adaptador de ListenBrainz, con su propia caché; el motor nunca ve
  MBID.

### 5.4 Convivencia

- **Señales:** **mezcla**, no prioridad. El historial local entra siempre; Last.fm y ListenBrainz se suman si están
  disponibles para ese usuario, con la deduplicación que ya existe en `profile.py`. Riesgo a vigilar: un mismo
  scrobble contado dos veces si el usuario hace scrobbling a Last.fm y a LB desde fuera de Melora **[inferido]**.
- **Grafo:** **prioridad con *fallback* por capacidad**. Si Last.fm está sano (Pro activo), es el primario; si el
  estado de la instancia es `pro_required`, se usa ListenBrainz. Recomiendo **no mezclar pesos de dos grafos** en la
  misma arista: los `match` de Last.fm y las puntuaciones normalizadas de LB no son comparables **[inferido]**. Cada
  arista guarda su procedencia.
- **Capacidad sin sustituto** (material por etiqueta): la estrategia que depende de ella se declara no disponible, no
  se rellena con otra cosa en silencio (ADR-0002 §5.4).
- **Aviso:** con Last.fm sin Pro y ListenBrainz activo, el aviso de Administración sigue apareciendo, pero dice que
  los mixes usan la fuente alternativa.

### 5.5 Qué no cambia en el motor

- La **estrategia de mixes**, la puntuación, la selección, la resolución de candidatos contra YouTube Music, la memoria
  de candidatos y la publicación (`radio_mix.py`, `turn_logic.py`, `candidate_resolver.py`, `mix_publisher_store.py`
  en su lógica) **[inferido por lectura de nombres y de las consultas, no del código entero]**.
- El perfil (`profile.py`), que ya mezcla procedencias.
- El scrobbling y la vinculación de Last.fm.

### 5.6 Qué cambia, a grandes rasgos

- **Base de datos:**
  - Las tablas de grafo pasan de «de Last.fm» a «del grafo», con una columna de **procedencia** (o tablas paralelas
    por proveedor detrás de una vista); el *snapshot* deja de nombrar `lastfm_*`.
  - Una caché compartida **nombre → MBID** (artista y, si hace falta, grabación).
  - Un **estado de capacidad por proveedor e instancia** (`pro_required`, sano, degradado) y la marca de sonda.
  - Para ListenBrainz por usuario (opcional): vínculo con nombre y, si se escribe, token **cifrado** por usuario.
  - En la cola de love: un estado **retenido** que no borra.
- **API:**
  - Administración: estado de cada proveedor y aviso de Pro; quizá «Comprobar de nuevo».
  - Usuario: vincular/desvincular ListenBrainz (opt-in) y ver de qué fuente salen sus mixes.
  - La disponibilidad de los mixes deja de depender de `lastfm_link = linked`.

### 5.7 Decisiones de arquitectura que esto obliga a reabrir

- **ADR-0002 §2.4** dice: *«No hay fallback a "recomendaciones solo locales"»* y §4 rechaza las cadenas de prioridad
  entre fuentes. El marco del owner (proveedor aditivo, *fallback* cuando Last.fm no tiene Pro, mixes sin Last.fm
  vinculado) **contradice** ambas. Hace falta **enmendar ADR-0002** (y probablemente ADR-0014/0038 en lo que fijan
  sobre la puerta `linked`) antes de implementar. No lo diseño aquí.
- La retención de love/unlove y el reenvío al recuperar Pro son una decisión de producto (D-44 trata la sincronización
  bidireccional).

---

## 6. Abierto / no verificado

- Texto íntegro del ToS de Last.fm vigente y sus términos de caché (402).
- Precio de Pro desde fuente oficial (402) y en euros.
- Hilo «Free API tier for self-hosted scrobblers» y segunda página del hilo 121188 (posibles respuestas sobre
  instancias autoalojadas y `track.love`).
- Si el importador de Last.fm de ListenBrainz sigue funcionando tras el 1 de diciembre.
- Licencia de datos de ListenBrainz y si sus lecturas públicas piden token; sintaxis de los prompts de LB Radio.
- Términos y límites oficiales de Deezer para metadatos.
- `gate.py`: si la compuerta de escritura es común a scrobble y love.

## 7. Fuentes

Oficiales:
- https://support.last.fm/t/api-keys-will-require-pro-from-1st-december/121030
- https://support.last.fm/t/api-update-pro-will-not-be-required-to-use-scrobbling-methods/121188
- https://www.last.fm/api/tos (no legible hoy, 402)
- https://listenbrainz.readthedocs.io/en/latest/users/api/index.html
- https://listenbrainz.readthedocs.io/en/latest/users/api/statistics.html
- https://listenbrainz.readthedocs.io/en/latest/users/api/recommendation.html
- https://listenbrainz.readthedocs.io/en/latest/users/api/core.html
- https://listenbrainz.readthedocs.io/en/latest/users/api/popularity.html
- https://listenbrainz.readthedocs.io/en/latest/users/api/misc.html
- https://musicbrainz.org/doc/MusicBrainz_API/Rate_Limiting
- https://developers.deezer.com/guidelines
- https://ytmusicapi.readthedocs.io/en/stable/reference/browsing.html
- https://developer.spotify.com/blog/2024-11-27-changes-to-the-web-api
- https://developer.spotify.com/blog/2026-02-06-update-on-developer-access-and-platform-security
- https://developer.spotify.com/documentation/web-api/tutorials/february-2026-migration-guide

Terceros:
- https://github.com/pterw/ScrobbleScope/issues/293
- https://github.com/pixelg/replay-crate/issues/435
- https://github.com/Dextrd/Melodex/issues/290
- https://github.com/KenanSalar/Melodia/issues/216
- https://github.com/MuratBicici/Groovium/issues/4
- https://github.com/tsu-nera/dailybuild/issues/351
- https://github.com/go-christianharrel/scrobblehaus/issues/63
- https://www.smarthomeassistent.de/last-fm-api-pro-abo-pflicht/
- https://community.metabrainz.org/t/how-does-similar-artists-work/678642
- https://community.metabrainz.org/t/last-fm-import-conundrum-resolved/813986
- https://community.metabrainz.org/t/feature-request-import-loved-tracks-from-lastfm-to-listenbrainz-plus-questions-about-doing-it-manually/600732
- https://blog.metabrainz.org/?p=12652
- https://techcrunch.com/2026/02/06/spotify-changes-developer-mode-api-to-require-premium-accounts-limits-test-users/
