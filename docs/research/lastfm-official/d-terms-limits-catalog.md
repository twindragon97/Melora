# Last.fm, documentación oficial. Área D: condiciones, límites, atribución y catálogo

Verificado el **2026-10-30**. Sin credenciales, sin sesión y sin llamadas a `ws.audioscrobbler.com`.

Marcas: **[LITERAL]** texto de la página · **[AUSENTE]** la página leída no lo trata · **[INFERENCIA]** lectura mía ·
**[CHOQUE]** contradicción con el repositorio. Esto no es consejo legal: se dice qué pone el texto, no qué obliga.

## 0. Límites de esta lectura (leer primero)

- **La herramienta no entrega el texto en bruto.** `WebFetch` pasa la página por un modelo pequeño, se negó a reproducirla
  entera y recorta cada cita a unos 125 caracteres. Así que **ninguna cláusula está aquí completa**: son fragmentos
  confirmados, y los números de cláusula y las listas de campos los da ese modelo. Donde `lastfm.md` conserva el texto
  largo del 2026-09-12 se remite a esa línea; los fragmentos de hoy coinciden con él.
- **Conviene que una persona abra la cláusula 5.1.8 antes de decidir nada sobre imágenes** (§1, H1). Se leyó en dos
  peticiones separadas con el mismo resultado, pero sigue siendo lectura indirecta.
- **No se pudieron leer:**
  - `https://www.last.fm/api/accounts` y `https://www.last.fm/api/account/create`: sin sesión muestran la página de login.
    Las condiciones del formulario de alta quedan **sin verificar**.
  - `https://www.audioscrobbler.net/data/webservices/`: el certificado no corresponde al host (`*.amlg.io`). No se forzó.
  - `https://www.last.fm/api/tools`, `https://www.last.fm/resources` y `/api/show/user.getRecommendedArtists`: HTTP 404.
- **Sin comprobar por no llamar a la API:** cabeceras HTTP de caché reales y campos reales de las respuestas. Las fichas de
  §4 describen **la documentación**, no el servicio.

## 1. Hallazgos que cambian la implementación

| # | Hallazgo | Evidencia |
|---|---|---|
| H1 | **El ToS excluye imágenes y artwork de la licencia, también las accesibles por la API.** El repositorio sólo prohíbe *persistirlas* y contempla pintarlas por URL. | §2.5, §5 C1 |
| H2 | **El `match` de `track.getSimilar` no está documentado como 0 a 1**, y el ranking de ADR-0014 lo multiplica como si lo estuviera. | §4, §5 C2 |
| H3 | **El tope de 100 MB habla de «any use, storage, publication…», no sólo de almacenamiento.** ADR-0012 y ADR-0014 siguen «sirviendo sin guardar» al pasarlo. | §2.3, §5 C3 |
| H4 | **Enlazar con la `url` de la API y descartar la `url` al persistir no pueden cumplirse a la vez** en un `mix_item`. | §2.4, §5 C5 |
| H5 | **Cláusulas ausentes de `lastfm.md` §7.2:** 5.1.6 (identificar a usuarios), 5.1.8 (imágenes), 7.x (marcas), 8.2 (publicidad) y 2.1 (incorpora los términos del sitio). | §2, §5 C8 |
| H6 | **`artist.getTopTags` no documenta peso ni `count`**: su ejemplo trae sólo `name` y `url`. El modelo de datos guarda `weight`. | §4, §5 C6 |
| H7 | **Los términos del sitio, incorporados por la 2.1, están fechados el 14 de septiembre de 2026**, después de la verificación de `lastfm.md` (2026-09-12), y no figuran entre sus fuentes. | §2.8, §5 C9 |

Lo que **no** cambia y hoy se reconfirma: no hay cifra de límite, `/resources` sigue en 404, no hay método de
recomendaciones y las páginas leídas no documentan HTTPS.

## 2. Qué dice el ToS sobre una app como Melora

Fuente: <https://www.last.fm/api/tos>. **[AUSENTE]** fecha o versión del acuerdo: sólo «Last.fm Limited © 2026».

### 2.1 Uso no comercial

- **[LITERAL]** 3.1: «You are permitted to use the Last.fm Data solely for non-commercial purposes and for no other purpose».
- **[LITERAL]** 3.2: «strictly conditional upon Your using the Last.fm Data for non-commercial purposes»; el uso comercial sin
  acuerdo es «material breach of this Agreement which shall entitle Last.fm to terminate».
- **[AUSENTE]** definición de «commercial». **[LITERAL]** sólo: «If you are unsure whether your use of the Last.fm Data
  constitutes non-commercial or commercial use», y remite a contactar.
- **[LITERAL]** <https://www.last.fm/api>: «If you are planning to use our API for commercial or research/academic purposes»
  pide contactar con `partners@last.fm`. <https://www.last.fm/api/intro> sólo nombra lo comercial.

### 2.2 Autoalojado, clave compartida y multiusuario

- **[AUSENTE]** self-hosted, instalación, distribución del software y compartir la clave de API.
- **[LITERAL]** 2.2: «You must be a registered User to have access to, retrieve and use the Last.fm Data.»
- **[LITERAL]** 2.6: «Last.fm will provide You with an API key from time to time to access and use the API.»
- **[LITERAL]** 4.4, único punto que toca el número de usuarios: «limiting the number of API requests that you may make or
  the number of users you may serve» (texto largo en `lastfm.md:512`).
- **[LITERAL]** 4.3.3: «You must not sub-license the Last.fm Data to a third party».
- **[INFERENCIA]** Una clave por servidor con varios usuarios no está prohibida ni autorizada por escrito. Que el
  licenciatario sea el admin de la instancia, y que empaquetar una clave común esté prohibido, son decisiones de Melora
  (`0012:134`, `lastfm.md:706`, `:711`), no texto de Last.fm. Tampoco dice el ToS si que los usuarios de una instancia vean
  esos datos es sublicenciar.

### 2.3 Caché, retención y cantidad

- **[LITERAL]** 4.3.4: «the licence granted to You is temporary and restricted to a small portion of Last.fm Data available via
  the API»; «is a maximum of 100 MB, as may be updated by Last.fm from time to time.»
- **[LITERAL]** 4.3.4: «Any use, storage, publication, distribution, communication, making available or otherwise», en exceso del
  tope, queda prohibido (texto largo en `lastfm.md:438`).
- **[LITERAL]** 4.3.4: «You will implement suitable caching in accordance with the HTTP headers sent with web service responses.»
- **[AUSENTE]** plazo de retención en días u horas; lista de qué se puede guardar; si el tope es por instancia o por usuario.
- **[LITERAL]** 2.3: «You may access, retrieve, store and use any Last.fm Data in accordance with the laws relating to the storage».
  Guardar está permitido en principio.
- **[LITERAL]** 4.6: «Last.fm may, from time to time, prevent certain Last.fm Data from being available via the API.»
- **[LITERAL]** definición: «any data, images, text, content or other information or materials made available to You by Last.fm
  through the API.»

### 2.4 Atribución, «Powered by» y marcas

- **[LITERAL]** 2.7: «use one of the buttons saying "powered by AudioScrobbler" from the page located at»
  `http://www.last.fm/resources`, que hoy da **HTTP 404**.
- **[LITERAL]** 2.7: los enlaces de artista, álbum o pista van a la página de catálogo; ejemplos
  `http://www.last.fm/music/<artistname>/<albumname>` y `http://www.last.fm/music/<artistname>/_/<trackname>`.
  Los de perfil, a la página del usuario. Texto largo en `lastfm.md:592`.
- **[LITERAL]** 4.2.2: «Crediting Last.fm in the form set out in Clause 2.7 where You have used Last.fm Data», también en obras
  derivadas que se comuniquen al público (`lastfm.md:596`).
- **[LITERAL]** 7.1: «Subject to the prior written approval of Last.fm in each case». 7.2: «You will not copy or use the Marks
  in any way not authorised by Last.fm in writing or this Agreement.» 7.3: «reserves the right to withdraw its consent».
- **[LITERAL]** 8.2: «You are not permitted to issue any publicity in connection with Your use of the Last.fm Data» sin
  «the prior written consent of Last.fm».
- **[AUSENTE]** kit de marca: `/api` no enlaza a ninguno. También cualquier alternativa textual al botón.
- **[INFERENCIA]** 8.2 podría alcanzar a un anuncio público del proyecto que presuma de la integración. Pregunta para
  Last.fm, sin resolver aquí.

### 2.5 Imágenes y audio

- **[LITERAL]** 5.1.8: «You will not use any audio, audiovisual, images and/or artwork, whether or not accessible through the API,
  and all such content is expressly excluded from this Agreement».
- **[LITERAL]** resumen inicial: «This Agreement does not entitle you to stream music or other content available on the Last.fm Site.»
- **[LITERAL]** 5.1.8, primera frase: no usar los datos «in any way or on any website that is associated or promotes, encourages,
  facilitates or condones the illegal or unauthorised use or sharing of content».
- **[LITERAL]** 4.7: no usar los datos para «the unauthorised exploitation of intellectual property», «or for any other purpose
  which encourages, supports or is in any way associated with unauthorised exploitation.»
- **[INFERENCIA]** El ToS se tensa consigo mismo: la definición de Last.fm Data incluye «images» y la 5.1.8 las excluye. No lo
  resuelvo. Tampoco digo si pintar una imagen por URL es «use»: la lectura prudente es que puede serlo.
- **[INFERENCIA]** El **origen del audio de Melora** es un tema que estas dos cláusulas (5.1.8 primera frase y 4.7) tocan de
  lado, porque hablan de asociación con uso no autorizado de contenido. No me corresponde valorarlo; lo señalo al owner para
  que lo sepa al leer el ToS.

### 2.6 Recomendaciones y derivados

- **[AUSENTE]** «recommendation» como uso: la única aparición de la raíz es «LAST.FM RECOMMENDS THAT YOU OBTAIN INDEPENDENT LEGAL
  ADVICE.»
- **[AUSENTE]** prohibición de compilar bases de datos, entrenar modelos o crear un servicio competidor.
- **[LITERAL]** 4.1: licencia «worldwide, royalty-free, non-exclusive»; incluye «edit, modify, adapt or translate the Last.fm Data
  in any media to create a derivative work», «(i) copy the Last.fm Data» y «(iv) publish, distribute or otherwise communicate».
- **[LITERAL]** 4.5: «all rights in and to the Last.fm Data (including all copyright and database rights) remain vested in Last.fm».
- **[INFERENCIA]** Nada prohíbe calcular recomendaciones y la 4.1 da una base, pero no hay permiso expreso. Lo publicado
  arrastra el crédito de 4.2.2. **[AUSENTE]** si un derivado cuenta para los 100 MB: la definición de Last.fm Data y la 9.3 no
  mencionan derivados. Es lo que `0012:330` ya marca como [SUPOSICIÓN].

### 2.7 Datos de usuario, privacidad y borrado

- **[LITERAL]** 5.1.6: «You will not use the Last.fm Data for any purpose to enable You to personally identify or contact any User».
  **[AUSENTE]** excepción por consentimiento.
- **[LITERAL]** 2.8: estándares «as a minimum, as stringent as the standards set out in the Last.fm Privacy Policy».
- **[LITERAL]** 2.3: «provided that if You live in a country outside the European Economic Area» añade condiciones. 2.5: «You must
  not transmit, export, transfer, divert or send any Last.fm Data to any country without obtaining» autorización.
- **[LITERAL]** 2.9: «Last.fm may use technical measures to track Your use of the Last.fm Data».
- **[LITERAL]** 4.2.3: cumplir «any and all restrictions notified to You by Last.fm in relation to the treatment of any personal data».
- **[LITERAL]** 9.3: tras terminar, «as soon as reasonably possible delete all Last.fm Data in Your possession or control.»
  **[AUSENTE]** plazo.
- **[AUSENTE]** borrado a petición de un usuario individual y desvinculación. Lo confirma lo ya escrito en `0012:408`.
- **[INFERENCIA]** Guardar el `name` de Last.fm junto a un usuario de Melora (`0012:358`) lo ata a una persona de la instancia.
  Lo aporta el propio usuario al vincular, pero la 5.1.6 no prevé esa excepción y el repositorio no la cita. Queda como pregunta.

### 2.8 Terminación, cambios y términos incorporados

- **[LITERAL]** 9.2: Last.fm puede «at any time in its sole discretion... with or without cause terminate this Agreement».
- **[LITERAL]** 10.1: cambios «by sending a new or amended version of this Agreement to You by email». **[INFERENCIA]** el aviso
  llega al correo de quien registró la clave: el admin de la instancia, no Melora.
- **[LITERAL]** 2.1: incorpora «the Last.fm Site Terms of Use», la política de privacidad y, si se conceden, los Commercial Use Terms.
- <https://www.last.fm/legal/terms>, actualizados **«Monday 14 September 2026»**. **[LITERAL]** 6.3: prohíbe «any automated use of the
  system, such as scripts». 6.7: «spidering, "screen scraping," "database scraping,"». 5(e): «must not use any Last.fm Services or
  trademarks except as expressly permitted». **[INFERENCIA]** 6.3 no distingue la API, aunque la API ToS la permite por su lado.
- <https://www.last.fm/legal/privacy>, actualizada **«Tuesday 26 May 2026»**. **[AUSENTE]** apps de terceros que usan la API.
  Borrado ante Last.fm: «Ask us to delete your account and data», en `dp3@last.fm`.

### 2.9 Límites de uso

- **[LITERAL]** 4.4: «Last.fm sets and enforces limits on use of the API to prevent abuse and ensure reliability of service». «You agree
  to, and will not attempt to circumvent, such limitations.»
- **[LITERAL]** <https://www.last.fm/api/intro>: «Be reasonable in your usage of the API». «Your account may be suspended if your
  application is continuously making several calls per second». «Please use an identifiable User-Agent header on all requests.»
  «Use UTF-8 encoding when sending arguments to API methods.» Pide no golpear la API en la carga de página (`lastfm.md:507`).
- **[LITERAL]** <https://www.last.fm/api/errorcodes>: 29 «Rate Limit Exceded» (sic), «too many requests in a short period»; 26 «API Key
  Suspended».
- **[AUSENTE]** en ToS, intro, errorcodes y fichas: cifra, ventana, `Retry-After` y cabeceras de cuota. **Tampoco el «5 req/s».**
- **Foro oficial, no documentación:** <https://support.last.fm/t/big-issue-with-api-limitation/115469> y
  <https://support.last.fm/t/api-rate-limit-for-user-api/112610> no tienen respuesta de personal; sólo el cierre automático de `system`.
  Las cifras del primero son de un usuario.

## 3. Índice completo de métodos

Fuente: <https://www.last.fm/api>, **57 métodos**. M22 y M22b según D-293 (`open-questions.md:4577-4578`). La columna M23 sale de
`0014:74-81` y `:285-290`; lo marcado **candidato** es **[INFERENCIA]**, no está en ningún ADR.

| Grupo | Método | Sirve a |
|---|---|---|
| album | `getInfo` | M23 candidato (no aparece en 0012 ni 0014) |
| album | `getTopTags`, `getTags` | no asignado |
| album | `addTags`, `removeTag` | no (escritura de tags) |
| album | `search` | no (la búsqueda de Melora no es de Last.fm) |
| artist | `getSimilar`, `getTopTags`, `getTopTracks` | **M23** |
| artist | `getInfo` | M23 candidato (no aparece en 0012 ni 0014) |
| artist | `getCorrection` | M23 candidato, sólo para normalizar nombres |
| artist | `getTopAlbums`, `getTags` | no asignado |
| artist | `addTags`, `removeTag`, `search` | no |
| auth | `getToken`, `getSession` | ya en M21 (necesarios para M22) |
| auth | `getMobileSession` | no (`0012:39` lo rechaza) |
| chart | `getTopTracks`, `getTopArtists`, `getTopTags` | sin estrategia en 0014 (C10) |
| geo | `getTopTracks`, `getTopArtists` | sin estrategia en 0014 (C10) |
| library | `getArtists` | no asignado |
| tag | `getTopTracks` | **M23** |
| tag | `getSimilar` | M23 candidato (`lastfm.md:236` lo lista; 0014 no lo usa) |
| tag | `getInfo`, `getTopAlbums`, `getTopArtists`, `getTopTags`, `getWeeklyChartList` | no asignado |
| track | `scrobble`, `updateNowPlaying`, `love`, `unlove` | **M22** |
| track | `getSimilar` | **M23** (`0014:290`) |
| track | `getTopTags` | M23 candidato |
| track | `getCorrection` | M23 candidato; M22 ignora correcciones (D-293.15) |
| track | `getInfo`, `getTags` | no asignado (área de otro agente) |
| track | `addTags`, `removeTag`, `search` | no |
| user | `getLovedTracks` | **M22b**, y señal de M23 |
| user | `getTopArtists`, `getTopTracks`, `getTopTags`, `getRecentTracks` | **M23** |
| user | `getInfo` | otro agente |
| user | `getTopAlbums`, `getPersonalTags`, `getFriends` | no asignado (D-46 descarta lo social) |
| user | `getWeeklyAlbumChart`, `getWeeklyArtistChart`, `getWeeklyTrackChart`, `getWeeklyChartList` | no asignado (`lastfm.md:229` los lista; 0014 no) |

**[AUSENTE]** en el índice: método de recomendaciones, de revocar sesión y de borrar un scrobble. `user.getRecommendedArtists`: HTTP 404.

## 4. Fichas de catálogo

Común a las once, **[LITERAL]**: «This service does not require authentication»; `api_key` obligatorio. Errores listados: 2, 3, 4, 5, 6, 7,
8, 9, 10, 11, 13, 16, 26, 29. `format=json` aparece en los ejemplos y en <https://www.last.fm/api/rest>, no en la lista de parámetros.
Por defecto, XML. **[AUSENTE]** en todas: máximo de `limit` y cuota. «m|a» = `mbid` puede sustituir a los nombres.

| Método | Descripción literal | Parámetros (además de `api_key`) | Devuelve según el ejemplo |
|---|---|---|---|
| [`artist.getSimilar`](https://www.last.fm/api/show/artist.getSimilar) | «Get all the artists similar to this artist» | `artist` m\|a, `mbid`, `limit`, `autocorrect` | `name`, `mbid`, `match`, `url`, `image`, `streamable`. **`match`: «between 0 (not similar) and 1 (very similar)»** |
| [`artist.getInfo`](https://www.last.fm/api/show/artist.getInfo) | «Get the metadata for an artist.» «Includes biography, truncated at 300 characters.» | `artist` m\|a, `mbid`, `lang`, `autocorrect`, `username` (añade su playcount) | `name`, `mbid`, `url`, `image`, `streamable`, `stats` (`listeners`, `plays`), `similar`, `tags`, `bio`. Tamaño de `similar` y `tags` no indicado |
| [`artist.getTopTracks`](https://www.last.fm/api/show/artist.getTopTracks) | «Get the top tracks by an artist on Last.fm, ordered by popularity» | `artist` m\|a, `mbid`, `autocorrect`, `page`, `limit` (50) | `rank`, `name`, `mbid`, `playcount`, `listeners`, `url`, `image` |
| [`artist.getTopTags`](https://www.last.fm/api/show/artist.getTopTags) | «Get the top tags for an artist on Last.fm, ordered by popularity.» | `artist` m\|a, `mbid`, `autocorrect` | `name`, `url`. **Sin `count` en el ejemplo** |
| [`track.getSimilar`](https://www.last.fm/api/show/track.getSimilar) | «Get the similar tracks for this track on Last.fm, based on listening data.» | `track`+`artist` m\|a, `mbid`, `autocorrect`, `limit` | `name`, `mbid`, `match`, `url`, `streamable`, `artist`, `image`. **Sin sección de atributos; ejemplo `<match>10.95</match>`** |
| [`track.getTopTags`](https://www.last.fm/api/show/track.getTopTags) | «Get the top tags for this track on Last.fm, ordered by tag count.» | `track`+`artist` m\|a, `mbid`, `autocorrect` | `name`, **`count`**, `url` |
| [`album.getInfo`](https://www.last.fm/api/show/album.getInfo) | «Get the metadata and tracklist for an album on Last.fm using the album name or a musicbrainz id.» | `artist`+`album` m\|a, `mbid`, `autocorrect`, `username`, `lang` | `name`, `artist`, `id`, `mbid`, `url`, `releasedate`, `listeners`, `playcount`, `image`, `toptags`, `tracks` (`rank`, `name`, `duration` en segundos, `mbid`, `url`, `streamable`, `artist`) |
| [`tag.getTopTracks`](https://www.last.fm/api/show/tag.getTopTracks) | «Get the top tracks tagged by this tag, ordered by tag count.» | `tag`, `limit` (50), `page`. Sin `autocorrect` | `rank`, `name`, `mbid`, `url`, `streamable`, `artist`, `image` |
| [`tag.getSimilar`](https://www.last.fm/api/show/tag.getSimilar) | «Search for tags similar to this one.» | `tag`. Sin `limit` ni `page` | `name`, `url`, `streamable` |
| [`chart.getTopTracks`](https://www.last.fm/api/show/chart.getTopTracks) | «Get the top tracks chart» | `page`, `limit` (50) | `page`, `perPage`, `totalPages`, `total`; `name`, `playcount`, `listeners`, `mbid`, `url`, `streamable`, `artist` |
| [`geo.getTopTracks`](https://www.last.fm/api/show/geo.getTopTracks) | «Get the most popular tracks on Last.fm last week by country» | `country` («A country name, as defined by the ISO 3166-1 country names standard»), `location` («A metro name…»), `limit` (50), `page` | `rank`, `name`, `playcount`, `mbid`, `url`, `streamable`, `artist`, `image` |

Nota: `country` pide **nombre** de país, no código. `tag.getTopTracks`, `tag.getSimilar`, `chart.*` y `geo.*` no aceptan `autocorrect`.

## 5. Contraste con el repositorio

`0012` = `docs/decisions/0012-lastfm-integration.md`, `0014` = `docs/decisions/0014-personalization-and-mix-generation.md`,
`lastfm.md` = `docs/specifications/integrations/lastfm.md`.

**Comprobación pedida, `0012:355`:** dice «**No se persiste el historial crudo.** Se consume en streaming para calcular agregados y se
descarta». Confirmado con un matiz: **prohíbe el crudo, no toda persistencia derivada**, porque los agregados sí se guardan (`0014:78`,
`:88`; `lastfm.md:484`). Y **es decisión de Melora** (D-64, `open-questions.md:599`; `lastfm.md:376`), no texto de Last.fm: **[AUSENTE]**
cualquier cláusula específica sobre historial, al que sólo aplica lo general (4.3.4, 2.8). «Recently scrobbled» de D-293.8 sale de Melora y
no choca.

| # | Repositorio | Oficial | Tipo |
|---|---|---|---|
| C1 | `0012:357` y `lastfm.md:473`, `:488`: imágenes no se persisten, pero «se referencian en tiempo de render». `0014:107` sólo prohíbe persistir. `0012:326` cita la definición con «images» sin más | ToS 5.1.8: imágenes excluidas «whether or not accessible through the API» | **[CHOQUE]** Falta decidir. Interpretación abierta (§2.5). Grep de `image\|bio\|artwork` en `MeloraServer/src/**/*lastfm*`: 0 resultados, así que hoy no parece haber código afectado |
| C2 | `0014:301`: «`match ∈ [0,1]` de Last.fm» para `artist.getSimilar` **y** `track.getSimilar`. `0014:347` multiplica `affinity` por él | Rango sólo documentado en `artist.getSimilar`. `track.getSimilar`: ejemplo 10.95, sin atributos. `lastfm.md:233` está bien | **[CHOQUE]** Medir la escala real en M23, sin suponerla |
| C3 | `0012:342`, `0014:111`: pasado el tope, «se sigue sirviendo» desde memoria o red. `0012:29`, `lastfm.md:276`, `open-questions.md:597`: el tope cubre lo almacenado | ToS 4.3.4: «Any use, storage, publication, distribution, communication, making available or otherwise» | **[CHOQUE]** de lectura. «in total at any time» admite más de una. Con el objetivo de 50 MB no se llega; afecta a qué hacer en el techo |
| C4 | `0012:354`, `0014:77`: conjunto completo de loved mientras dure la vinculación, sin caducidad | ToS 4.3.4: licencia «temporary», «small portion». **[AUSENTE]** plazo | Tensión, no choque literal. Toca a M22b. D-64 (`open-questions.md:599`) ya dice que no se guarda indefinidamente todo, y loved es la excepción declarada |
| C5 | `0012:371`, `0014:417`, `lastfm.md:608`: enlazar con la `url` de la API, no construida a mano | `0014:79`, `:107`, `0012:357`, `lastfm.md:488` descartan `url`; `0014:103`: `mix_item` sólo lleva `track_id`. Y **ToS 2.7 muestra el patrón de URL** | **[CHOQUE]** interno. No hay de dónde sacar el enlace al pintar un mix |
| C6 | `lastfm.md:234` «tags con su peso»; `0014:79` `weight`; `0012:352` `(nombre, peso)` | `artist.getTopTags`: ejemplo sólo `name` y `url`. `track.getTopTags` sí trae `count` | **[CHOQUE]** con la doc. Ver la respuesta real; alternativa documentada: el orden («ordered by popularity») |
| C7 | `0014:87`: «Se usa `autocorrect=1` en las llamadas de Last.fm» | `tag.*`, `chart.*`, `geo.*`: sin ese parámetro | Precisión menor |
| C8 | `lastfm.md:271-280`: la tabla de ToS omite 2.1, 5.1.6, 5.1.8, 7.x y 8.2. `:278` cita «You must only use…», y el texto es «You agree to only use Last.fm's web services as documented on the following pages». `:698` omite «research/academic», presente en `/api` | §2 | Spec incompleta; cita inexacta |
| C9 | `lastfm.md:21-24`: sus fuentes no incluyen `/legal/terms`. Verificación del 2026-09-12 | ToS 2.1 los incorpora; actualizados el 14-09-2026 | Hueco. **No se pudo comparar** con la versión anterior |
| C10 | `0014:118`, `0012:356`, `lastfm.md:487`: cuota y política para charts. `0014:285-290`: **ninguna estrategia usa** `chart.*` ni `geo.*`; grep de ambos en 0012 y 0014: 0 | D-14 y D-49 descartan relleno no personal | Interno: 5 MB reservados sin consumidor, o estrategia sin escribir |
| C11 | `0012:306-314`: sin tratamiento para el error 27 «Deprecated» | `/api/errorcodes` | Menor |
| C12 | `docs/discovery/m22-scrobbling-inventory.md:114`: `S:providers/lastfm_client.py:50-53` agrupa el 15 como `TOKEN_INVALID` | `/api/errorcodes`, 15: «This item is not available for streaming.» | A contrastar con `auth.getSession` (área de otro agente; no leída aquí ni tampoco el fichero de servidor) |

**Coincide y se mantiene:** 100 MB y su cita; no comercial; `/resources` en 404 (`0012:368`); sin cifras (`0012:297`); 9.3 sólo a la terminación de la
instancia (`0012:408`); sin endpoint de recomendaciones (`0012:267`); sin HTTPS documentado (`0012:70`; hoy `/api/intro` y `/api/rest` sólo muestran
`http://`). **Sigue sin archivarse** una respuesta de Last.fm sobre el botón (`0012:377`).

## 6. Partes de la documentación que parecen obsoletas

- `/api/radio` y `/api/playlists`: **[LITERAL]** «DEPRECATED», «This functionality is no longer supported.» Siguen en el menú de guías.
- `/api/tools`: en el menú y HTTP 404.
- ToS 2.7 apunta a `/resources` (404). ToS 2.6 apunta a `audioscrobbler.net/data/webservices/` (certificado de otro host, no legible).
- `/api/errorcodes`: 12, 15, 17, 18 y 20 a 25 hablan de radio y streaming. **[INFERENCIA]** de esa época. 27 «Deprecated». No hay 28.
- `streamable` sigue en los ejemplos. **[INFERENCIA]** resto, dado que el ToS no da derecho a reproducir.
- `/api/rest` describe `format` con el texto «A Last.fm API Key» (errata aparente). Todos los ejemplos usan `http://`.
- `track.getSimilar` da `match` 10.95 frente al 0 a 1 de `artist.getSimilar`: una de las dos páginas puede estar desfasada.
- Ni el ToS ni las guías llevan fecha o versión. Sólo los términos del sitio y la privacidad.

## 7. Preguntas que sólo Last.fm puede responder

1. ¿Se puede pintar una imagen devuelta por la API, dada la 5.1.8?
2. ¿Es válido el crédito textual en lugar del botón de 2.7? (ya abierta en `lastfm.md:616-620`)
3. ¿El tope de 4.3.4 limita lo guardado o todo lo usado? ¿Es por clave?
4. ¿Encaja una instancia autoalojada multiusuario con una clave en el uso no comercial, y con la 4.3.3 al mostrar datos a sus usuarios?
5. ¿Afecta la 5.1.6 a guardar el nombre de Last.fm que el propio usuario aporta al vincular?
