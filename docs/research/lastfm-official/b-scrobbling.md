# Last.fm oficial, área B: scrobbling y Now Playing

> **Consulta: 2026-10-30.** Autor: `integration-researcher`. Para M22.
> Sin credenciales, sin llamadas a la API, sin iniciar sesión, sin abrir `.env`.

## 0. Cómo leer este documento

Marcas: **[LITERAL]** cita de `last.fm/api/*` · **[DEPRECADO]** cita de `/api/submissions`, protocolo retirado ·
**[AUSENCIA]** se preguntó a la página y no lo dice · **[INFERENCIA]** razonamiento mío, no de Last.fm ·
**[TERCERO]** código o foro ajeno, incluidos hilos de `support.last.fm` sin marca de personal.

**Límite de la evidencia, importante.** La herramienta de lectura **no devuelve la página tal cual**: el primer intento
resumió, y después citó con un tope de unos 125 caracteres por cita. Por eso:

- las citas son cortas y a veces trozos de una misma frase, unidos con `…`;
- los bloques XML se pidieron línea a línea; **las mayúsculas de sus etiquetas se comprobaron a propósito**, pero conviene
  contrastarlos a ojo en el navegador antes de fijar un parser;
- las **[AUSENCIA]** son respuestas del lector a una pregunta directa sobre la página, no una lectura mía de los bytes.
- `/api/show/track.scrobble` **no se ha podido citar entero** en `timestamp[i]`: el lector cortó la frase (§3).

Páginas leídas: `/api/scrobbling`, `/api/show/track.scrobble`, `/api/show/track.updateNowPlaying`, `/api/submissions`,
`/api/errorcodes`, `/api/show/track.getCorrection`, `/api/show/user.getRecentTracks`, `/api/authspec`, `/api/rest`,
`/api/intro`, `/api/show/track.love` (sólo su error 8). Todas se pudieron abrir.

Abreviaturas: **guía** = https://www.last.fm/api/scrobbling · **método** = https://www.last.fm/api/show/track.scrobble ·
**NP** = https://www.last.fm/api/show/track.updateNowPlaying · **REST** = https://www.last.fm/api/rest ·
**códigos** = https://www.last.fm/api/errorcodes · **firma** = https://www.last.fm/api/authspec.

---

## 1. Criterio y momento de envío

**[LITERAL, guía]**

- *"A track should only be scrobbled when the following conditions have been met:"*
- *"The track must be longer than 30 seconds."*
- *"And the track has been played for at least half its duration, or for 4 minutes (whichever occurs earlier.)"*
- *"As soon as these conditions have been met, the scrobble request may be sent at any time."*
- *"It is often most convenient to send a scrobble request when a track has finished playing."*
- *"For every track a user listens to the client should send a track.updateNowPlaying request and a track.scrobble request."*
- *"Do not attempt to determine a track's meta data from its filename."* *"Please only use meta data from well-structured
  sources such as ID3 tags."*

**[DEPRECADO, /api/submissions]** *"The track must be submitted once it has finished playing."* Diverge de la guía actual,
que permite enviar en cualquier momento; manda la actual. Lo único oficial sobre pausa o salto está aquí: *"Skipping or
pausing the track is irrelevant as long as the appropriate amount has been played."*

**[AUSENCIA, guía]** pausa, seek y repetición: no se mencionan. Qué significa «played» (tiempo sonado o posición) no se define.

**[INFERENCIA]** contar tiempo sonado y no posición es lectura de Melora, no regla oficial.

---

## 2. `track.updateNowPlaying`

**[LITERAL, guía]**

- *"The "Now Playing" service lets a client notify Last.fm that a user has started listening to a track."*
- *"This does not affect a user's charts, but will feature the current track on their profile page,"*
- *"This API method call is optional for scrobbling clients, but recommended."*
- *"Requests should be sent as soon as a user starts listening to a track."*
- *"Now Playing requests that fail should not be retried."*
- *"A scrobble or Now Playing request may be ignored if we detect bad meta data."*
- *"Do not use the corrections returned by the now playing service as input for the scrobble request, unless they have been
  explicitly approved by the user."*

| Parámetro | Obligatorio | Descripción **[LITERAL, NP]** |
|---|---|---|
| `artist` | Sí | *"The artist name."* |
| `track` | Sí | *"The track name."* |
| `album` | No | *"The album name."* |
| `trackNumber` | No | *"The track number of the track on the album."* |
| `context` | No | *"Sub-client version (not public, only enabled for certain API keys)"* |
| `mbid` | No | *"The MusicBrainz Track ID."* |
| `duration` | No | *"The length of the track in seconds."* |
| `albumArtist` | No | *"The album artist - if this differs from the track artist."* |
| `api_key`, `api_sig`, `sk`, `method` | Sí | Autenticación, POST, todo en el cuerpo |

No lleva `timestamp`, `chosenByUser` ni `streamId`.

**[AUSENCIA, NP y guía]** caducidad del estado; método para retirarlo. El lector confirma que NP no menciona caducidad.

---

## 3. `track.scrobble`: parámetros

**[LITERAL, método]** *"Used to add a track-play to a user's profile."* *"Tracks are passed to the service using array
notation for each of the below params,"* … *"up to a maximum of 50 scrobbles per batch [0<=i<=49]."* *"If you are only
sending a single scrobble the array notation may be ommited."* (sic) *"Parameter names are case sensitive."*

| Parámetro | Oblig. | Descripción **[LITERAL, método]** | Nota para M22 |
|---|---|---|---|
| `artist[i]` | Sí | *"The artist name."* | |
| `track[i]` | Sí | *"The track name."* | |
| `timestamp[i]` | Sí | *"The time the track started playing, in UNIX timestamp format"* … *"This must be in the UTC time zone."* | Frase cortada por el lector. Segundos: lectura habitual y coherente con las muestras (`1287140447`), no cita completa |
| `album[i]` | No | *"The album name."* | |
| `albumArtist[i]` | No | *"The album artist - if this differs from the track artist."* | **Sólo si difiere.** D-293 no fija la regla: §11.1 |
| `duration[i]` | No | *"The length of the track in seconds."* | Melora tiene ms. Tipo y redondeo: **[AUSENCIA]** |
| `trackNumber[i]` | No | *"The track number of the track on the album."* | |
| `mbid[i]` | No | *"The MusicBrainz Track ID."* | Si equivale al *recording* de MusicBrainz no lo aclara: **[AUSENCIA]** |
| `streamId[i]` | No | *"The stream id for this track received from the radio.getPlaylist service, if scrobbling Last.fm radio"* | No aplica |
| `chosenByUser[i]` | No | *"Set to 1 if the user chose this song, or 0 if the song was chosen by someone else"* … *"Assumes 1 if not specified"* | §7 |
| `context[i]` | No | *"Sub-client version (not public, only enabled for certain API keys)"* | No aplica |
| `api_key` | Sí | *"A Last.fm API key."* | |
| `api_sig` | Sí | *"A Last.fm method signature."* | §4 |
| `sk` | Sí | *"A session key generated by authenticating a user via the authentication protocol."* | |

Envío **[LITERAL, guía]**: *"requests must be sent as HTTP POST requests to http://ws.audioscrobbler.com/2.0/"* … *"with form
urlencoded parameters in the body of the request."* *"The text encoding must be UTF-8."* *"Requests must be authenticated."*
**[AUSENCIA]** la guía no nombra la cabecera `Content-Type`. El método no lista `format` entre sus parámetros, aunque sí el
error 5 *"Invalid format"*.

---

## 4. Firma con arrays

**[LITERAL, método]** *"Note: Extra care should be taken while calculating the signature when using array notation"* … *"as
the parameter names MUST be sorted according to the ASCII table (i.e., artist[10] comes before artist[1])."*

**[LITERAL, firma]** *"Sign your authenticated calls by first ordering the parameters sent in your call alphabetically by
parameter name"*, *"concatenating them into one string using a `<name><value>` scheme"*, *"You must not include the format and
callback parameters."*, *"append your secret to this string"*, *"generate an md5 hash of the resulting string"*, *"Ensure
your parameters are utf8 encoded."* **[AUSENCIA, firma]** no menciona arrays.

**Choque oficial menor:** «alfabéticamente» (firma) frente a «tabla ASCII» (método). Para arrays manda el método.

**[INFERENCIA, calculada con la tabla ASCII]** dos trampas:

- `artist[10]` antes que `artist[1]`, porque `0` (0x30) < `]` (0x5D).
- **`albumArtist[0]` antes que `album[0]`, y `trackNumber[0]` antes que `track[0]`**, porque la mayúscula (`A` 0x41, `N` 0x4E)
  va antes que `[` (0x5B). Un orden sin distinguir mayúsculas lo invertiría.

**Comprobación contra el código, no ejecutada:** `MeloraServer/src/melora/providers/lastfm_client.py:86` usa `sorted(params)`,
orden por punto de código, que para claves ASCII es el exigido. Y `format` se añade después de firmar (l.133-134) y además se
excluye (l.47), como pide la firma. El firmante debería valer tal cual. **No revisé si alguna prueba lo ejercita con un lote.**

---

## 5. Forma de la respuesta

### 5.1 XML: es lo único que Last.fm muestra

**[LITERAL, método]**, una pista (dos pistas: mismo bloque `<scrobble>` repetido, `accepted="2"`):

```xml
<?xml version='1.0' encoding='utf-8'?>
<lfm status="ok">
  <scrobbles accepted="1" ignored="0">
    <scrobble>
      <track corrected="0">Test Track</track>
      <artist corrected="0">Test Artist</artist>
      <album corrected="0"></album>
      <albumArtist corrected="0"></albumArtist>
      <timestamp>1287140447</timestamp>
      <ignoredMessage code="0"></ignoredMessage>
    </scrobble>
  </scrobbles>
</lfm>
```

**[LITERAL, NP]** `<lfm status="ok"><nowplaying>` con `track`, `artist`, `album`, `albumArtist` (estos cuatro con `corrected`) e
`ignoredMessage code="0"`. Sin contadores ni `timestamp`.

**[LITERAL, guía]** ejemplos de filtrado y de corrección, **con otras mayúsculas**:

```xml
<scrobbles accepted="0" ignored="1">
  <scrobble>
    <track corrected="0">Test Track</track>
    <artist corrected="0">Unknown Artist</artist>
    <album corrected="0"></album>
    <albumartist corrected="0"></albumartist>
    <timestamp>1288728940</timestamp>
    <ignoredmessage code="1">
      Artist name failed filter: Unknown Artist
    </ignoredmessage>
  </scrobble>
</scrobbles>
```

**Contradicción oficial:** la guía usa `albumartist`/`ignoredmessage`, método y NP usan `albumArtist`/`ignoredMessage`.
El lector confirmó las dos por separado. Cuál devuelve el servidor: **no verificable sin credenciales**.

Error **[LITERAL, guía]**: `<lfm status="failed"><error code="6">Missing required parameter artist</error></lfm>`.

### 5.2 JSON: Last.fm no lo documenta para estos métodos

ADR-0012 l.93 y `lastfm_client.py:134` usan `format=json`. Lo que hay:

- **[AUSENCIA]** la guía no menciona JSON nunca; método y NP sólo muestran XML; `/api/intro` no da esquema (*"will respond in
  Last.fm idiom xml by default"*).
- **[LITERAL, REST]**, reglas genéricas de conversión:
  - *"Attributes are expressed as string member values with the attribute name as key."*
  - *"Element child nodes are expressed as object members values with the node name as key."*
  - *"Text child nodes are expressed as string values, unless the element also contains attributes"*, y entonces *"the text node
    is expressed as a string member value with the key `#text`."*
  - *"Repeated child nodes will be grouped as an array member with the shared node name as key."*
- **[AUSENCIA, REST]** no menciona `@attr`, y no dice qué es un hijo **único**.
- **[LITERAL, REST]** error: *"JSON errors do not follow the same transformation rules as success errors"*, forma
  `{"error": 10, "message": "Invalid API Key"}`. No trae `status`. **[AUSENCIA]** REST no habla de códigos HTTP.

**Choque entre regla oficial y lo observado por terceros:**

| | Por las reglas de REST **[INFERENCIA]** | Por código ajeno **[TERCERO]** |
|---|---|---|
| Contadores | `scrobbles.accepted` | `scrobbles["@attr"].accepted` (entero en la estructura de Navidrome) |
| Una pista | sin definir | `scrobbles.scrobble` objeto |
| Varias | `scrobbles.scrobble` array | no comprobado: Navidrome tipa `scrobble` como un único objeto |
| Texto de `ignoredMessage` | `{code, "#text"}` | `{code, "#text"}` |

Tercero: Navidrome, [responses.go](https://github.com/navidrome/navidrome/blob/master/adapters/lastfm/responses.go), que por eso
**no prueba la forma de un lote**. `ferrous` cita en su plan de pruebas *"the single-object result shape"* y *"batches of 50"* sin
describirlos, [PR 137](https://github.com/Tiaxi/ferrous/pull/137). Un usuario de
[support.last.fm](https://support.last.fm/t/backfill-via-api-not-appearing-scrobbles-accepted-but-not-visible/116523)
(Spencer170A, 2025-10-12, sin marca de personal) dice: *"The JSON file was not returning ignored / accepted attributes"*.
Sin más detalle: no se sabe si es la API o su cliente.

**Forma JSON no verificable sin credenciales.** Hay que medirla en la primera prueba real, con una pista y con lote, ambos con un
filtro. **[INFERENCIA]** hasta entonces, parser tolerante: `@attr` o atributos directos, objeto o array, `#text` vacío o ausente,
y números como cadena. Y la decisión de JSON o XML en este cliente es de Melora, con XML como única forma con ejemplo oficial.

### 5.3 Correspondencia pista a pista

**[AUSENCIA, guía y método]** ninguna página dice que las entradas de la respuesta vengan **en el orden de la petición**, ni que
`accepted + ignored` sume lo enviado. **[INFERENCIA]** tampoco se puede cruzar por contenido: `corrected` cambia nombres, y la
muestra oficial de dos pistas repite `timestamp` en ambas (`1287141093`). Los estados por fila de ADR-0012 l.152 y l.155
**dependen de suponer correspondencia por posición**. A medir con lo anterior.

### 5.4 Atributos

- `accepted`, `ignored`: número de aceptados e ignorados **[método]**.
- `corrected`: *"'1', if this track, artist or album name was automatically corrected, '0' otherwise"* **[LITERAL, NP]**.
  *"Its value will contain the corrected version (so the value will differ from that in the request)."* **[LITERAL, guía]**.

---

## 6. Filtros y códigos ignorados

**[LITERAL, guía]** *"This is not treated as an error condition, so if filtering takes place the response will have an "ok"
status."* *"The server will return an ignored message with an associated ignored code."* *"This information is useful if the
client wants to show information about why a track was not added to the user's profile."* *"In the case of batch scrobble
requests, each scrobble is filtered separately."* *"We may add additional ignored codes in the future."*

| Código | Guía **[LITERAL]** | Método y NP **[LITERAL]** |
|---|---|---|
| 0 | *"None (the request passed all filters)."* | No en su lista; sí en las muestras |
| 1 | *"Filtered artist."* | *"Artist was ignored"* |
| 2 | *"Filtered track."* | *"Track was ignored"* |
| 3 | *"Timestamp too far in the past."* | *"Timestamp was too old"* |
| 4 | *"Timestamp too far in the future."* | *"Timestamp was too new"* |
| 5 | *"Max daily scrobbles exceeded."* | *"Daily scrobble limit exceeded"* |

**[AUSENCIA, guía]** ninguna cifra para 3, 4 ni 5. Tampoco qué es un «día» para el 5 (zona, ventana móvil), ni si conviene
reintentar un ignorado: las reglas de reintento hablan de *errores*, y el filtrado no lo es.

**[TERCERO]** el texto del ignorado puede venir vacío con código distinto de 0: *"often returns an empty ignoredMessage text for a
non-zero code"*, [scrobble-backfill PR 102](https://github.com/wesback/scrobble-backfill/pull/102). Decide el código.

### Correcciones

**[LITERAL, guía]** *"Corrections are indicated by a corrected="1" attribute."* *"This information could optionally be used by
the client to suggest track meta data (ID3 tags, etc) corrections to the user."* *"They should not be applied automatically."*
*"Most clients will simply ignore corrections."*

`track.getCorrection` **[LITERAL]**: *"Use the last.fm corrections data to check whether the supplied track has a correction to a
canonical track"*, sin autenticación, atributos `artistcorrected`/`trackcorrected`. Ninguna relación documentada con el envío.

---

## 7. Radio o reproducción no elegida

**[LITERAL, guía]** *"This parameter is used to indicate when a scrobble comes from a source that the user doesn't have "direct"
control over."* *"In most cases where a user is scrobbling their own music you can safely ignore this parameter."* *"However, if the
user is listening to music that is effectively chosen by someone other than themselves"* *"(e.g. from a Last.fm radio stream; from
some other recommendation service; or radio show put together by a DJ or host)"*, *"should be set to "false"."* *"If there is any
ambiguity or doubt then don't send this value."*

**Contradicción oficial, para M23:** la guía dice `"false"`; el método dice `1`/`0`. Qué acepta el servidor: no verificable.

**[DEPRECADO]** códigos de fuente del protocolo antiguo: `P` *"Chosen by the user"*, `R` *"Non-personalised broadcast"*,
`E` *"Personalised recommendation except Last.fm"*, `L` Last.fm. Ayuda a entender la intención; no se usa.

**[AUSENCIA]** efecto real de `chosenByUser=0` en perfil o recomendaciones; si cuentan la reproducción automática o los mixes.

---

## 8. Errores, caché, orden y reintentos

**[LITERAL, guía]**

- *"you must inspect the content of the response"*; un no-200 se registra *"but it does not indicate how to handle it."*
  *"Additionally a HTTP status of 200 OK does not mean the request was successful."*
- *"If the lfm status is "ok" then the request succeeded."*
- *"Lfm error codes that indicate a scrobble request should be retried are:"* **11** y **16**.
- *"this lfm error code indicates that the client should reauthenticate"*, **9**.
- *"All other error codes indicate the scrobble request was incorrectly formed in some way and should not be retried."* …
  *"retrying without modifying the request will always give the same response."*
- *"It is recommended that clients hold scrobbles that need be retried in a local cache."* *"This cache should survive client
  restarts"*. *"Scrobbles should be sent in order, therefore cached scrobbles should be sent before new scrobbles."*
  *"Scrobbles can be sent in batches of up to 50 scrobbles per request."*
- La causa que contempla: *"Since the server connectivity may be variable (either because of network outage, or server failure),"*.

| Código | Texto **[LITERAL]** | ¿Reintentar según la guía? |
|---|---|---|
| 8 | códigos: *"Most likely the backend service failed. Please try again."* · método: *"Something else went wrong"* · track.love: *"Server Error. Please try again later."* y *"Something else went wrong"* | **Contradicción oficial.** La guía no lo nombra, luego «no» |
| 9 | *"Invalid session key - Please re-authenticate"* | Tras reautenticar |
| 11 | *"Service Offline - This service is temporarily offline. Try again later."* | Sí |
| 16 | *"The service is temporarily unavailable, please try again."*; el método lo lista **dos veces**, también como *"There was a temporary error processing your request. Please try again"* | Sí |
| 26 | *"API Key Suspended - This application is not allowed to make requests to the web services"* | No |
| 29 | *"Rate Limit Exceded - Your IP has made too many requests in a short period, exceeding our API guidelines"* (sic) | **La guía no lo nombra.** Luego «no», aunque no sea mal formada |
| 4, 5, 6, 7, 10, 13 | p. ej. 6 *"Invalid parameters - Your request is missing a required parameter"*, 13 *"Invalid method signature supplied"* | No |

**[TERCERO]** un usuario cita otro texto, *"Too many scrobbles in a short period. Please try again later."*, tras editar scrobbles a
mano: [support.last.fm](https://support.last.fm/t/rate-limit-exceeded/112980), 2025-06-22, sin marca de personal. Es **distinto del
29 documentado**: quizá otro límite. Anécdota; la duración que se dice allí es una conjetura de otro usuario.

---

## 9. Lo que la documentación no dice

Todo **[AUSENCIA]**, en las páginas leídas:

1. **Duplicados:** si se deduplica un `(artist, track, timestamp)` idéntico. El lector responde que la guía no los menciona.
2. **Idempotencia:** ni clave, ni identificador de scrobble devuelto (las muestras no lo traen).
3. **Orden entre dispositivos:** qué pasa si se envía después uno con `timestamp` anterior a otro ya aceptado. *"in order"* es todo lo que hay.
4. **Ventana de antigüedad y futuro:** ninguna cifra para 3 y 4.
5. **Límite diario:** ninguna cifra para 5.
6. **Fallo a nivel de lote:** sólo consta que el *filtrado* es por pista. Que un `error` afecte a toda la petición es **[INFERENCIA]**.
7. **Correspondencia de entradas** de la respuesta con la petición (§5.3).
8. **Timeout sin respuesta:** si reenviar. La guía sólo habla de fallos conocidos.
9. **Intervalos de reintento:** backoff, `Retry-After`, cabeceras de cuota. El lector confirma que no hay ninguno en la guía.
10. **Caducidad y retirada de Now Playing** (§2).
11. **Pausa, seek y repetición** en la guía actual (§1).
12. **`user.getRecentTracks` como verificación:** el lector responde «no» a retardo de propagación, orden, verificación de envíos y
    perfiles privados. **[LITERAL]**: *"Get a list of the recent tracks listened to by this user."*, `from`/`to` en UNIX, *"Defaults
    to 50. Maximum is 200."*, *"This service does not require authentication."* Que marque `nowplaying="true"` me llegó en un
    resumen, no en cita. **[INFERENCIA]** sirve para mirar a mano, no es una confirmación contractual, y sin identificador tampoco
    resuelve un `unconfirmed`.

Sobre 4 y 5, **sólo terceros**, sin cambio de estado: dos usuarios más dan la ventana de dos semanas (marc2k3 *"there is a 2 week
window for backdated scrobbles"*, hjbardenhagen *"older than 14 days"*, 2025-10-11, ninguno con marca de personal), y el autor lo
resolvió con fechas recientes: [hilo](https://support.last.fm/t/backfill-via-api-not-appearing-scrobbles-accepted-but-not-visible/116523).
Más indicios, **sigue sin ser oficial**. De los 2800 al día no encontré nada nuevo.

---

## 10. Contraste con `docs/research/lastfm-scrobbling-2026-10.md`

Sólo sus §1-§4; §5-§8 son de otras áreas y no se revisaron.

| Línea | Afirmación | Veredicto |
|---|---|---|
| l.23-24 | Criterio y envío en cualquier momento | **Confirma** |
| l.25-26 | Pausa sólo en lo deprecado; la guía calla | **Confirma** |
| l.43-48 | `timestamp` UTC, `chosenByUser`, `context`, `streamId`, ASCII, nombres de fichero | **Confirma**, `timestamp` con frase cortada (§3) |
| l.52 | Elementos de la respuesta | **Precisa:** faltaban las mayúsculas en conflicto (§5.1) y la forma JSON (§5.2) |
| l.54-59 | Filtrado no es error, códigos 0-5, códigos futuros, correcciones | **Confirma**. Añade dos juegos de textos |
| l.65 | 14 días | **Sigue sin oficial;** dos indicios más (§9) |
| l.66 | 2800 al día | **Sigue en una sola fuente;** no se pudo reforzar |
| l.67 | Código 4 sin umbral | **Confirma** |
| l.77-79 | Sin idempotencia ni deduplicado conocido | **Confirma** |
| l.82 | Orden | **Confirma** |
| l.92-96 | Now Playing | **Confirma**. Añade que también se puede ignorar |
| l.107-111 | Reintentos: 11, 16, 9; el resto no | **Confirma** |
| l.117 | 29 fuera de la guía | **Confirma** |
| l.118 | Contradicción del 8 | **Confirma y amplía:** el propio método dice *"Something else went wrong"*, y track.love trae dos textos |
| l.122-124 | HTTP y caché | **Confirma** |
| l.127 | Error de lote afecta a toda la petición | **Sigue inferencia** |
| l.97, l.128-129 | Navidrome no reintenta NP; 11 y 16 | **No revisado** aquí |
| l.79-81 | Citas de `multi-scrobbler` y `mpdas` | **No revisado** aquí |

**Nuevo respecto de aquel documento:** §5.1 (mayúsculas), §5.2 (reglas JSON de REST frente a `@attr`), §5.3 (correspondencia),
§4 (`albumArtist[0]`/`trackNumber[0]`), `"false"` frente a `0` (§7), texto vacío en ignorados (§6).

---

## 11. Choques con lo decidido y el diseño

Nada de esto propone cambiar una decisión del owner. Lo que se le plantee sería una **propuesta nueva**, y se dirá como tal.

### 11.1 Decisiones del owner

| Decisión | Frente a lo oficial |
|---|---|
| **D-167** `open-questions.md:3535-3537` | **Coincide** con el criterio literal (§1) |
| **D-293.2** `:4580-4582`, Now Playing al primer `playing`, sin reintentos | **Coincide.** «Una vez por reproducción» y «sin envíos al pausar»: la doc calla. No retirable: por ausencia |
| **D-293.3** `:4583-4584`, `unconfirmed` sin reenvío | **Sin choque literal, sí tensión.** La guía cuenta la caída de red entre los motivos para guardar y reintentar, sin distinguir si la petición llegó (§8, §9.8). Es decisión consciente del owner sobre un caso que Last.fm no trata |
| **D-293.6** `:4588`, ventana de 14 días | **No se apoya en lo oficial, sino en terceros** (§9). No choca. Si el umbral real fuera menor, ya lo recoge ADR-0012 l.528 |
| **D-293.9** `:4592`, cada vuelta es un scrobble | **Sin regla oficial** en ningún sentido |
| **D-293.10** `:4593`, no enviar `chosenByUser` | **Coincide** para música propia. M23 tiene que leer «some other recommendation service» (§7) |
| **D-293.11** `:4594`, descartar al desvincular | La doc calla |
| **D-293.15** `:4598-4599`, nombres de Melora, sin correcciones | **Coincide** con *"Most clients will simply ignore corrections"*. Dos flecos: **`albumArtist` necesita regla**, oficial «sólo si difiere», y que un título de YouTube Music sea una fuente *"well-structured"* es **[INFERENCIA]** que Last.fm no resuelve; su filtro sólo habla de *"bad meta data"* |
| **D-293.16** `:4600-4601`, ignorado sólo en registros | **Coincide:** mostrarlo es opcional, *"if the client wants to show"* |

### 11.2 Diseño: ADR-0012 y spec

Del ADR se leyó hasta l.341; de ahí en adelante, sólo las líneas que salieron buscando scrobble (l.494, 507, 512, 519-528). `spec` =
`docs/specifications/integrations/lastfm.md`.

| Fichero:línea | Qué dice | Oficial | Tipo |
|---|---|---|---|
| `0012:93`, `lastfm_client.py:134` | `format=json` | Forma JSON no documentada para estos métodos (§5.2) | **Riesgo, cambia implementación** |
| `0012:155`, `0012:152` | Confirmación y estado por pista desde la respuesta | Correspondencia no documentada (§5.3) | **Riesgo, cambia implementación** |
| `spec:127` | `ignoredMessage` | Dos mayúsculas en páginas oficiales (§5.1) | Incompleto |
| `0012:163`, `spec:146-152` | Códigos 1-5 | Falta el 0 y *"We may add additional ignored codes"*: uno desconocido no debe romper | Incompleto |
| `0012:188`, `0012:309`, `spec:289`, `spec:572` | 8 se reintenta, consume intentos | Guía: no. Códigos: sí. Contradicción oficial (§8) | **Decisión de Melora**, marcarla así |
| `0012:308`, `spec:267`, `spec:571` | 29 con backoff | La guía no lo nombra (§8) | **Decisión de Melora**. `spec:267` es un requisito «derivado» bajo un epígrafe [OFICIAL] (`spec:260`): no leerlo como oficial |
| `0012:64`, `spec:422` | Sólo HTTPS (D-63) | La guía exige literal `http://ws.audioscrobbler.com/2.0/` (§3) | **Conocido y decidido**; el POST sobre TLS sigue sin medir (`0012:71`) |
| `0012:153`, `spec:139` | «FIFO estricto», «deben», «parte del contrato» | Literal: *"should"*, y *"recommended"* para la caché (§8) | **Fuerza exagerada**. Además, «FIFO» no dice si por llegada o por `started_at` y Last.fm no ayuda (§9.3) |
| `spec:138`, `0012:156` | «Deben guardarse» | *"It is recommended"* | Fuerza exagerada, sin efecto práctico |
| `0012:142-146` | Bajo [VERIFICADO-DOC], «tiempo acumulado, no posición final» | «played» no se define (§1) | Mezcla literal con inferencia |
| `0012:163` | 5 detiene «el resto del día» y reanuda | «Día» sin definir, reintentar sin documentar (§6) | Inferencia sin marcar en el tratamiento |
| `0012:188` | `retries_exhausted`: «el FIFO avanza» | Sin regla oficial | Sin choque |

**No chocan con lo oficial, pero están desfasadas respecto de D-293** (sólo por si el plan las copia): `spec:160` y `spec:374`, timeout
**PENDIENTE**, resuelto en D-293.3; `0012:507` y `0012:512`, pendientes de confirmar, resueltos en D-293.3 y D-293.6; `spec:532`, *«no tolera
pérdida»*, y `spec:565`, *«Cola, nunca descarte»*, frente a `unconfirmed` y a la ventana; `spec:655`, *«u ofrecer un envío final»*, frente a
D-293.11; `spec:73` y `spec:290`, *«limpiar estado dependiente»*, frente a `0012:136`, *«avisa sin borrar»*.

**Confirmado sin choque:** lote de 50 y `[i]` omitible (`spec:126`), POST y cuerpo (`spec:122`), Now Playing sin reintento ni refresco
(`0012:167`, `spec:168-169`), correcciones de NP (`spec:170`), sin identificador devuelto (`0012:148`).

---

## 12. Para el plan de M22

**Requiere medir en la primera prueba real con credenciales del owner** (ningún documento lo sustituye):

1. JSON de `track.scrobble` con una pista y con lote: `@attr`, objeto o array, tipos.
2. Mayúsculas reales de `ignoredMessage` y `albumArtist` en JSON.
3. Orden de las entradas respecto de la petición.
4. JSON de error y su código HTTP.
5. POST sobre HTTPS (`0012:71`).

**[INFERENCIA]** pruebas unitarias de firma con `artist[10]`, `albumArtist[0]`, `trackNumber[0]`, y parser con las variantes de §5.2.
