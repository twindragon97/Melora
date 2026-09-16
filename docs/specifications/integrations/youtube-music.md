# YouTube Music — especificación de integración

> **Fecha de verificación: 2026-09-12.**
> Decisiones vinculantes relacionadas: D-02, D-29, D-32, D-33, D-36, D-37, D-39, D-41.
> Alcance deliberadamente acotado: solo lo necesario para validar esas decisiones. No es un manual de ytmusicapi ni de yt-dlp.

## 0. Clasificación de la evidencia

**YouTube Music no tiene API pública oficial para este uso.** No existe documentación oficial de Google que respalde lo que hacemos: todo se apoya en APIs internas. Por tanto, aquí **no hay ninguna fuente [OFICIAL]** equivalente a la de Last.fm, y eso es en sí mismo el hallazgo principal.

| Marca | Significado |
|---|---|
| **[YTM-LIB]** | Documentado por **ytmusicapi** (MIT), consultado el 2026-09-12: `https://ytmusicapi.readthedocs.io/en/stable/reference/browsing.html`, `/reference/index.html`, `/setup/index.html` y los docstrings de `ytmusicapi/mixins/{browsing,search}.py` en `raw.githubusercontent.com/sigma67/ytmusicapi/main`. Es documentación de **librería**, no de Google. |
| **[YTDLP]** | Documentado por el proyecto **yt-dlp** (Unlicense): PO Token Guide del wiki, consultado el 2026-09-12. |
| **[DOWNTIFY]** | Comportamiento observado en el código de `downtify/` (read-only, no ejecutado). Evidencia `ruta:línea`. |
| **[NO VERIFICADO]** | No confirmado por ninguna de las anteriores. |

---

## 1. Metadata realmente disponible

### 1.1 `search()` **[YTM-LIB]**

Filtros admitidos: `songs`, `videos`, `albums`, `artists`, `playlists`, `community_playlists`, `featured_playlists`, `profiles`, `podcasts`, `episodes`. `scope` admite `library` y `uploads` (ambos requieren autenticación).

Campos devueltos por tipo de resultado:

| Tipo | Campos |
|---|---|
| Común | `category`, `resultType`, `title`, `thumbnails` |
| Song / Video | `videoId`, `artists[{name,id}]`, `album{name,id}`, `duration`, **`duration_seconds`**, `isExplicit`, `views`, `videoType` |
| Album | `browseId`, `playlistId`, `type`, `artist`, `year` |
| Artist | `browseId`, `shuffleId`, `radioId` |
| Playlist | `browseId`, `author`, `itemCount` |

### 1.2 `get_album(browseId)` **[YTM-LIB]**

`title`, `type` (Album/Single/EP), `thumbnails`, `description`, `artists[{name,id}]`, `year`, `trackCount`, `duration`, `duration_seconds`, `audioPlaylistId`, `other_versions[]`, y `tracks[]` con: `videoId`, `title`, `artists`, `album`, `duration`, `duration_seconds`, `trackNumber`, `isExplicit`, `isAvailable`, `likeStatus`, `inLibrary`.

`isAvailable` es especialmente útil para D-08 (discografía completa distinguiendo disponible/no disponible en origen).

### 1.3 `get_artist(channelId)` **[YTM-LIB]**

`name`, `description`, `descriptionRuns`, `channelId`, `shuffleId`, `radioId`, `views`, **`subscribers`**, **`monthlyListeners`**, `subscribed`, `thumbnails`, y secciones `songs` / `albums` / `singles` / `videos` / `related`, cada una con `results`, `browseId`, `params`.

### 1.4 `get_song(videoId)` **[YTM-LIB]**

`videoDetails` (`videoId`, `title`, `author`, `channelId`, `viewCount`, `lengthSeconds`), `microformat`, `playbackTracking` y `streamingData.adaptiveFormats`. En Melora **no** usaremos `streamingData` directamente: la extracción de streams la delegamos en yt-dlp (ver §3).

### 1.5 Identificadores

- `videoId` — identidad de la grabación en YouTube. Es el candidato natural de identidad de asset.
- `browseId` — identidad de álbum (`MPREb_…`) y de artista (canal).
- `playlistId` / `audioPlaylistId` — playlists y "álbum reproducible".
- **No hay ISRC, ni MBID, ni ningún identificador de industria en ninguna de estas respuestas. [YTM-LIB, por ausencia]**, confirmado además por **[DOWNTIFY]** (`downtify-map.md:88`: grep `isrc` = 0 en el pipeline). Esto es directamente relevante para la identidad canónica (DT-Q7), que `open-questions.md §0.1` marca como la primera decisión de arquitectura: **si la identidad canónica se apoyaba en ISRC, YouTube Music no lo proporciona.**

---

## 2. Artwork (D-41)

- Los objetos traen `thumbnails`: lista de `{url, width, height}` **[YTM-LIB]**.
- **Las URLs de miniatura llevan un sufijo de tamaño reescribible.** Downtify sustituye el sufijo por uno mayor con la expresión `=w{size}-h{size}-l90-rj` (`downtify/downtify/providers.py:128-134`) **[DOWNTIFY]**, y el comentario del propio código afirma que se obtiene resolución real (no upscaling) hasta aproximadamente 1200-1400 px según la imagen de origen (`providers.py:110-111`). **La cifra concreta es [NO VERIFICADO]**, pero el mecanismo de reescritura sí está evidenciado.
- Downtify toma la **última** miniatura de la lista como la mayor (`providers.py:164-166`) **[DOWNTIFY]**.

**Conclusión para D-41:** obtener artwork de alta resolución sin descargar el audio es viable, y el sufijo reescribible permite pedir un único tamaño canónico para toda la instancia (bueno para deduplicación por hash). Se confirma el estado "metadatos sí, artwork sí, audio no".

---

## 3. Formatos de audio (D-37 y D-39)

**No existe documentación oficial de Google sobre los formatos servidos.** Lo que sigue combina **[YTDLP]** y conocimiento público del proyecto yt-dlp; los itags concretos son **[NO VERIFICADO]** en el sentido de que Google no los garantiza y pueden cambiar sin aviso.

Realidad observada del ecosistema:

| Stream | Contenedor | Códec | Bitrate aprox. | Condición |
|---|---|---|---|---|
| itag 251 | WebM | **Opus** | ~128 kbps | Habitual, anónimo |
| itag 140 | MP4/M4A | **AAC** | ~128 kbps | Habitual, anónimo |
| itag 141 | M4A | AAC | ~256 kbps | **Requiere cuenta Premium** |
| Opus alto bitrate | WebM | Opus | ~256 kbps | **Requiere cuenta Premium** |

Hechos que sí importan para las decisiones:

1. **No hay lossless. No hay FLAC. No hay 24/96.** Esto **confirma D-37** (no prometer en la UI lo que la fuente no da) y **confirma el contexto de D-02** ("con YouTube Music como única fuente, FLAC y 24/96 no se pueden conseguir en v1").
2. **D-39 (guardar el original) es coherente y correcto:** con `bestaudio` sin postprocesador, el archivo resultante es `.webm`/`.opus` o `.m4a` según lo que sirva el origen. Transcodificar a MP3 sería una segunda pérdida, exactamente lo que D-39 evita. Downtify hace justo lo contrario (`'format': 'bestaudio/best'` + `FFmpegExtractAudio` a mp3 320 por defecto, `downtify/downtify/downloader.py:501-544`) **[DOWNTIFY]**, y por eso la matriz de reutilización lo clasifica como *Reimplement*.
3. **Consecuencia operativa de D-39:** los contenedores reales serán **Opus-en-WebM** y **AAC-en-M4A**. La compatibilidad de Opus/WebM en Android y Windows con el stack de reproducción elegido debe comprobarse antes de decidir el umbral de transcodificación — D-39 ya lo exige explícitamente y esta verificación lo respalda: **habrá dos contenedores distintos en la pool, no uno.**
4. **La calidad no es uniforme:** el mismo catálogo da ~128 kbps anónimo y ~256 kbps con Premium. Como la pool es global y D-36 prohíbe guardar variantes por preferencia de usuario, **la calidad almacenada depende de si la instancia tiene credenciales Premium configuradas**, no de quién pida la descarga. Esto conecta D-29 con D-36 y conviene dejarlo escrito: cambiar las credenciales de instancia cambia la calidad de las descargas futuras, pero no la de las ya almacenadas.

---

## 4. Qué requiere credenciales y qué funciona anónimo (D-29)

### 4.1 Metadata y búsqueda

- **ytmusicapi funciona sin autenticación para búsqueda y navegación.** *"Further setup is only needed if you want to access account data using authenticated requests"* **[YTM-LIB]** `/setup/index.html`.
- Requieren autenticación: biblioteca del usuario, playlists propias, historial, likes, uploads (los uploads exigen específicamente autenticación por navegador; OAuth no sirve para uploads) **[YTM-LIB]**.
- **Confirmación práctica:** Downtify instancia `YTMusic()` **sin credenciales** (`downtify/downtify/providers.py:98`, recogido en `downtify-map.md:138`) y con eso resuelve búsqueda de canciones, álbumes, artistas, discografías y `get_artist` (`providers.py:437, 463, 505, 720`) **[DOWNTIFY]**.
- **Matiz sobre `get_artist`:** la página renderizada de la referencia de ytmusicapi llegó a indicar "Authentication: Required" para `get_artist`, pero el docstring en el código fuente **no** menciona requisito de autenticación, y Downtify lo llama sin credenciales. Tomamos como válido lo segundo. Si `monthlyListeners` solo apareciera autenticado, sería relevante para §5; ver [NO VERIFICADO] ahí.

Melora **no necesita** ninguna funcionalidad autenticada de ytmusicapi: no usamos biblioteca, playlists ni historial de una cuenta de YouTube. **Esto confirma la primera parte de D-29** ("intentar primero sin credenciales") para todo el subsistema de metadatos.

### 4.2 Descarga de audio: PO Tokens **[YTDLP]**

- Un **PO Token (Proof of Origin)** es un parámetro que YouTube exige a ciertos clientes para verificar el origen de la petición. Sin él: HTTP 403 o bloqueos de IP/cuenta.
- Se usan en tres contextos: **GVS** (streaming), **Player** (obtención de URLs de formato) y **Subs** (subtítulos). Actualmente se aplica sobre todo a GVS y Subs.
- **Clientes que los requieren:** `web`, `web_safari`, `mweb`, `tv_simply`, `web_music`, `web_creator`, `android`, `ios`.
- **Clientes que actualmente NO los requieren:** `android_vr` y `web_embedded`.
- Los tokens GVS/Player están **ligados al videoId**: hacen falta tokens nuevos por vídeo.
- **Los suscriptores de YouTube Premium no necesitan PO Token para GVS.**

**Lectura para D-29:** la decisión es correcta y realista — se puede empezar sin credenciales —, pero **el margen se estrecha con el tiempo**: el conjunto de clientes que funcionan sin PO Token se ha ido reduciendo. Por tanto, el camino "sin credenciales" debe tratarse como el **modo por defecto, no como una garantía permanente**, y la configuración cifrada de cookies/PO tokens que D-29 prevé debe existir desde v1 aunque empiece vacía.

Conocimiento operativo adicional **[DOWNTIFY]** (útil como referencia, no como código a copiar): Downtify expone `DOWNTIFY_YT_PLAYER_CLIENTS`, `DOWNTIFY_YT_PO_TOKEN`, `DOWNTIFY_COOKIES_FILE`, `DOWNTIFY_COOKIES_FROM_BROWSER` y `DOWNTIFY_FORCE_IPV4` (`downloader.py:106,118,548,560,563`), y su comentario indica que el cliente `web` por defecto es el más agresivamente bloqueado por el check "Sign in to confirm you're not a bot" en IPs de datacenter (`downloader.py:518-521`). Además activa `remote_components: ['ejs:github']` (`downloader.py:533`), es decir, **yt-dlp descarga en runtime su solver EJS desde GitHub** — eso es ejecución de código remoto en el pipeline y debe ser una decisión consciente en Melora (enlaza con DT-Q10, abierta).

> Recordatorio de seguridad: `downloader.py:508` fija `'nocheckcertificate': True`. Melora **no** puede replicarlo (`.claude/rules/security.md`, D-48).

---

## 5. Qué NO está disponible de forma fiable (D-32)

D-32 obliga a eliminar de la UI lo que YouTube Music no dé de forma fiable, citando "ciertas estadísticas sociales". Verificación caso por caso:

| Dato del prototipo | Veredicto | Evidencia |
|---|---|---|
| **"1.4M monthly listeners"** | **Matiz importante: `monthlyListeners` SÍ existe** como clave de `get_artist` en ytmusicapi | **[YTM-LIB]**, docstring de `get_artist` |
| Subscribers del artista | Existe (`subscribers`) | **[YTM-LIB]** |
| Views | Existe (`views`), pero **como cadena ya formateada** | **[YTM-LIB]** + **[DOWNTIFY]**: `providers.py:1991` usa el patrón `[\d.,]+[KMB]? views?` para reconocer textos tipo "1.2B views" |
| **ISRC** | **No disponible** | §1.5 |
| **Género** | **No disponible de forma fiable**; Downtify lo obtiene de la **iTunes Search API**, no de YTM | **[DOWNTIFY]** `downtify/itunes.py:fetch_genre` |
| Fecha de lanzamiento exacta | Solo `year` en la mayoría de objetos; no día/mes | **[YTM-LIB]** |
| Créditos, compositor, sello | No presentes en las respuestas documentadas | **[YTM-LIB]**, por ausencia |
| Popularidad comparable entre pistas | No existe un índice numérico estable | **[YTM-LIB]**, por ausencia |
| Letras | Existen vía `get_lyrics` (llamada aparte); Downtify usa lrclib en su lugar | **[YTM-LIB]** / **[DOWNTIFY]** `downtify/lyrics.py` |

### 5.1 Hallazgo que matiza D-32

**D-32 da por hecho que las estadísticas sociales del prototipo no existen. Al menos "monthly listeners" sí está documentado por ytmusicapi.** Pero con tres salvedades que impiden tratarlo como dato fiable sin más:

1. Procede de una **API interna no oficial**, sin ninguna garantía de Google.
2. **[NO VERIFICADO]:** que `monthlyListeners` esté presente de forma anónima y para **todos** los artistas. Downtify nunca lee ese campo (grep `monthly` en `downtify/downtify/` = 0 coincidencias relevantes), así que no hay evidencia observada que lo respalde.
3. Los contadores llegan **preformateados y potencialmente localizados** ("1.2B views"), no como enteros. Parsearlos a número es frágil y dependiente del idioma de la respuesta.

**Recomendación (decisión del owner):** en vez de "eliminar el dato" o "mostrarlo siempre", aplicar la regla de D-32 en su versión honesta — **mostrarlo solo cuando el `MetadataProvider` lo devuelva, sin inventar ni estimar, y ocultar la línea entera cuando falte**, tratando el campo como opcional en el contrato. Nunca formatear un número a partir de una cadena que no hayamos podido parsear con seguridad.

---

## 6. Fragilidad conocida y ritmo de roturas

- **Toda la integración depende de APIs internas no documentadas.** No hay compromiso de estabilidad ni versionado.
- **yt-dlp publica versiones muy a menudo** precisamente por estas roturas; Downtify fija `yt-dlp 2026.8.19` y `ytmusicapi 1.12.2` (`downtify-map.md:42-43`) **[DOWNTIFY]**.
- El CHANGELOG de Downtify evidencia roturas recurrentes del pipeline de descarga, p. ej. la incidencia #247 "fails to download YouTube Music", que obligó a activar el solver EJS remoto (`downloader.py:525-533`) **[DOWNTIFY]**.
- Vectores de rotura conocidos: cambios en los player clients aceptados, endurecimiento de los PO Tokens, SABR, cambios de esquema en las respuestas internas que rompen el parseo de ytmusicapi, y el propio solver de challenges JS.
- **Requisito operativo derivado:** la política de actualización de yt-dlp/ytmusicapi es un problema de despliegue de primer orden, no un detalle. Sigue abierto como **DT-Q10** y debe resolverse en un ADR. Fijar versiones en una imagen inmutable y no poder actualizarlas rápido **es** el modo de fallo probable.

---

## 7. Implicaciones para los contratos de Melora

| Contrato (D-02, D-32) | Lo que esta verificación fija |
|---|---|
| `YouTubeMusicMetadataProvider` | Puede construirse sobre ytmusicapi **anónimo**. Debe exponer los campos de §1 y tratar `views`/`subscribers`/`monthlyListeners` como **opcionales y no numéricos garantizados** |
| `YouTubeMusicDownloadProvider` | Sobre yt-dlp. Debe devolver, junto al asset, los **datos técnicos reales** (códec, bitrate, sample rate, canales, contenedor) que D-37 quiere mostrar en el reproductor |
| Identidad canónica (DT-Q7) | **No puede basarse en ISRC**: YouTube Music no lo da. `videoId` es el identificador fuerte disponible |
| Artwork (D-41) | Obtenible sin descargar audio; tamaño canónico mediante reescritura del sufijo de la URL |
| Matching (D-33) | Los campos útiles verificados son: `title`, `artists[]`, `album`, `duration_seconds`, `isExplicit`, `videoType` (`MUSIC_VIDEO_TYPE_ATV` = audio oficial frente a `…_OMV` = videoclip, `providers.py:1416-1417`) **[DOWNTIFY]**, `year` y `trackNumber` |

---

## 8. Riesgos

| # | Riesgo | Severidad |
|---|---|---|
| R1 | Toda la integración se apoya en APIs internas sin garantías; las roturas son cuestión de cuándo, no de si | Alta |
| R2 | Endurecimiento progresivo de PO Tokens: el modo anónimo de D-29 puede dejar de bastar | Alta |
| R3 | Sin ISRC ni MBID: la identidad canónica queda atada a `videoId` y al matching | Alta |
| R4 | Dos contenedores distintos (Opus/WebM y AAC/M4A) conviviendo en la pool (D-39) | Media |
| R5 | Calidad dependiente de las credenciales de instancia (~128 vs ~256 kbps) con pool global y sin variantes (D-36) | Media |
| R6 | Estadísticas preformateadas y localizadas: parseo frágil (D-32) | Baja |
| R7 | `remote_components: ['ejs:github']` implica descargar y ejecutar código en runtime | Media |
| R8 | Riesgo de ToS de YouTube, ya aceptado explícitamente por el owner en D-02/DT-Q4 | Aceptado |

### Preguntas abiertas para el owner

1. **`monthlyListeners`:** ¿se muestra cuando el proveedor lo devuelva (campo opcional) o se elimina de la UI por principio, aunque exista? (§5.1)
2. **Credenciales Premium de instancia:** ¿se contempla que un admin configure una cuenta Premium para obtener ~256 kbps, sabiendo que cambia la calidad de la pool global a partir de ese momento?
3. **DT-Q10 (sigue abierta):** política de actualización de yt-dlp/ytmusicapi y aceptación del solver EJS remoto.
