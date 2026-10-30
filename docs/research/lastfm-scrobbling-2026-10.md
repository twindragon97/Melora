# Scrobbling a Last.fm (M22): verificación del protocolo y comparativa

> **Fecha de consulta de todas las fuentes: 2026-10-30.** Autor: `integration-researcher`.
> Sólo lectura de páginas públicas. **Ninguna credencial, ninguna llamada a la API, no se inició sesión.**
> Base que este documento **no** repite: `docs/specifications/integrations/lastfm.md` §3-§5 y §7 (verificada
> 2026-09-12) y `docs/research/lastfm-link-2026-10.md` (firma MD5, POST, `sk`, códigos de autenticación, una clave por
> instancia). Aquí sólo va lo que se precisa, se corrige o es nuevo.

Marcas: **oficial** = `last.fm/api/*` o `support.spotify.com` · **oficial-deprecado** = protocolo antiguo de Last.fm ·
**tercero** = docs o código de otro proyecto, foros, artículos · **no verificado** = no encontrado o no comprobable ·
**propuesta propia** = decisión de Melora, no un estándar.

Límite de la evidencia: las páginas se leyeron con un extractor, así que las citas de Last.fm son las que devolvió al
pedirle el texto literal. **Los hilos de Spotify Community no se pudieron leer** (devuelven sólo el título): lo que se
cita de ellos viene de extractos de búsqueda, sin fecha ni autor comprobados. Tratarlos como indicio, no como hecho.

---

## 1. Criterio y momento de envío

| Hecho | Marca | Fuente |
|---|---|---|
| *"The track must be longer than 30 seconds."* y *"played for at least half its duration, or for 4 minutes (whichever occurs earlier.)"*. Coincide con D-167. | oficial | https://www.last.fm/api/scrobbling |
| *"As soon as these conditions have been met, the scrobble request may be sent at any time."* *"It is often most convenient to send a scrobble request when a track has finished playing."* Ambas opciones son válidas. | oficial | https://www.last.fm/api/scrobbling |
| *"Skipping or pausing the track is irrelevant as long as the appropriate amount has been played."* Es la **única** palabra oficial sobre pausa o salto, y está en un protocolo retirado. | oficial-deprecado | https://www.last.fm/api/submissions |
| `/api/scrobbling` no menciona pausa, salto, seek ni repetición. | oficial, por ausencia | https://www.last.fm/api/scrobbling |

**Para Melora:** ADR-0022 ya envía la escucha al cualificar, no al terminar. Es compatible con el protocolo. El
`timestamp` es el **inicio** (§2), así que una pausa larga no lo cambia.

**Seek y repetición: sin regla oficial.** Propuesta propia: contar tiempo realmente sonado (`played_ms` de ADR-0022, ya
apuntado en la spec §3.2), y que cada vuelta de una repetición sea una reproducción nueva con su propio `client_listen_id`
e inicio.

---

## 2. `track.scrobble`

Parámetros y lote de 50: spec §3.1, **sin cambios** (https://www.last.fm/api/show/track.scrobble). Precisiones:

| Hecho | Marca | Fuente |
|---|---|---|
| `timestamp[i]`: inicio de la reproducción, UNIX en segundos. *"This must be in the UTC time zone."* | oficial | /api/show/track.scrobble |
| `chosenByUser[i]`: 1 lo eligió el usuario, 0 no (p. ej. una radio). **Por defecto 1.** | oficial | /api/show/track.scrobble |
| Enviar `false` cuando la música no la eligió el oyente: radio de Last.fm, servicio de recomendación, programa de un DJ. *"If there is any ambiguity or doubt then don't send this value."* | oficial | /api/scrobbling |
| `context[i]`: *"not public, only enabled for certain API keys"*. No usar. `streamId[i]`: sólo para radio de Last.fm. No aplica. | oficial | /api/show/track.scrobble |
| **La firma ordena por ASCII**, así que `artist[10]` va antes que `artist[1]`. Trampa real en lotes de más de 10: no vale un orden numérico. | oficial | /api/show/track.scrobble |
| No inferir metadatos del nombre de fichero; usar fuentes estructuradas. | oficial | /api/scrobbling |

### 2.1 Respuesta

- `<scrobbles accepted="N" ignored="M">` y, por pista, `track`, `artist`, `album`, `albumArtist`, `timestamp` e
  `ignoredMessage` con `code`. **Oficial**, /api/show/track.scrobble.
- Filtrar **no es un error**: *"This is not treated as an error condition"*, el estado sigue siendo `ok`, y en un lote
  cada scrobble se filtra por separado. **Oficial**, /api/scrobbling.
- Códigos: 0 ninguno, 1 artista, 2 pista, 3 demasiado antiguo, 4 demasiado nuevo, 5 límite diario.
  *"We may add additional ignored codes in the future."* **Oficial**. Consecuencia: un código desconocido se trata como
  ignorado, no como fallo de parseo (la spec §3.4 no recoge ni el 0 ni esta advertencia).
- Correcciones: `corrected="1"` sustituye el valor. *"They should not be applied automatically."* **Oficial**, /api/scrobbling.

### 2.2 Umbrales: siguen sin ser oficiales

| Umbral | Valor | Marca | Fuente |
|---|---|---|---|
| Demasiado antiguo (código 3) | **14 días.** *"will not accept scrobbles that are timestamped as older than 2 weeks"*; dicen que no está documentado pero que lo han confirmado moderadores del foro de Last.fm | tercero | https://foxxmd.github.io/multi-scrobbler/configuration/clients/lastfm |
| Límite diario (código 5) | **2800 al día.** Una sola fuente | tercero | https://github.com/nayru088/Last.fm-Scrubbler-WPF |
| Demasiado nuevo (código 4) | No encontrado | no verificado | |

**Choque con lo ya decidido, que hay que resolver en el plan:** ADR-0022 deja al cliente encolar **30 días** y al servidor
aceptar `started_at` de hasta 30 días. Una escucha que llegue a los 20 días es válida para el historial y Last.fm la
ignorará con código 3. Además, el outbox de scrobbles (valores de arranque propuestos: 14 días y 10 intentos,
`docs/discovery/open-questions.md` l.1006) debe contar desde `started_at` y no desde que entró al outbox, o enviará lo que
ya no se puede aceptar.

### 2.3 Idempotencia y orden

- Sin mecanismo de idempotencia en el protocolo: spec §3.5, sigue vigente. Que Last.fm deduplique un
  `(artist, track, timestamp)` idéntico: **no verificado**. Lo contrario está sugerido: *"will happily accept almost any
  scrobble data"* (**tercero**, extracto de https://github.com/FoxxMD/multi-scrobbler/discussions/582).
- Un cliente que da por perdida una petición lenta puede duplicar, atribuido a personal de Last.fm pero **de segunda mano**
  (**tercero**, https://github.com/hrkfdn/mpdas/issues/16). Refuerza la recomendación de spec §3.5.
- *"Scrobbles should be sent in order, therefore cached scrobbles should be sent before new scrobbles."* **Oficial**.
  **Límite para Melora:** dos dispositivos, uno sin conexión, entregan fuera de orden al servidor. Propuesta propia:
  ordenar cada lote por `started_at`; qué hace Last.fm con un scrobble anterior a otro ya enviado: **no verificado**.

---

## 3. `track.updateNowPlaying`

Parámetros: spec §4, **sin cambios** (https://www.last.fm/api/show/track.updateNowPlaying). Precisiones:

- Una petición por pista, al empezar; opcional pero recomendada; no afecta a las listas. **Oficial**, /api/scrobbling.
- *"Now Playing requests that fail should not be retried."* **Oficial**. Un fallo no afecta al scrobble.
- La respuesta también trae `ignoredMessage` y `corrected`; *"Do not use the corrections returned by the now playing
  service as input for the scrobble request"*. **Oficial**.
- Caducidad del estado: **no verificado** (spec §4). En lo revisado no hay método para retirar un «now playing». **Oficial, por ausencia.**
- Navidrome tampoco reintenta: `NowPlaying` devuelve siempre `ErrUnrecoverable`. **Tercero**,
  https://github.com/navidrome/navidrome/blob/master/adapters/lastfm/agent.go.

**Hueco de arquitectura.** ADR-0022 sólo envía escuchas **ya cualificadas** por `POST /me/listens`. El servidor no se entera
de que una pista **empieza**, así que Now Playing necesita un evento nuevo del cliente (D-43 ya lo prevé, el contrato no).

---

## 4. Errores y reintentos

**La premisa «se reintentan 11, 16 y 29» no es lo que dice la documentación.** Literal de /api/scrobbling:

> *"Lfm error codes that indicate a scrobble request should be retried are:"* **11** Service Offline, **16** temporarily unavailable.
> *"Additionally this lfm error code indicates that the client should reauthenticate to get a new session key before retrying the request:"* **9**.
> *"All other error codes indicate the scrobble request was incorrectly formed in some way and should not be retried."*

| Código | Qué dice Last.fm | Marca | Tratamiento para Melora |
|---|---|---|---|
| 11, 16 | Reintentar | oficial | Backoff; el scrobble sigue en cola |
| 9 | Reautenticar y luego reintentar | oficial | `auth_error` de M21; **conservar la cola** para enviarla al revincular (propuesta propia; el protocolo pide reintentar, no descartar) |
| **29** | **No aparece en /api/scrobbling.** Sí en /api/errorcodes: *"Your IP has made too many requests in a short period"* | oficial | Leído al pie de la letra, no se reintenta; pero no es una petición mal formada. Reintentarlo es **inferencia de Melora**, ya escrita en spec §7.1 (backoff, global por instancia) |
| **8** | **Contradicción oficial.** /api/errorcodes: *"Most likely the backend service failed. Please try again."* /api/show/track.love: *"Please try again later."* /api/scrobbling: lo engloba en «no reintentar» | oficial | Decisión técnica (§9) |
| 26 | Clave suspendida | oficial | Parar **toda la instancia**, no reintentar, avisar al admin (propuesta propia) |
| Resto (2-7, 10, 13) | No reintentar | oficial | Registrar y apartar. Reintentar sin cambios *"will always give the same response"* |

- **Hay que mirar el cuerpo siempre:** *"a HTTP status of 200 OK does not mean the request was successful"*; y un no-200 *"does
  not indicate how to handle it"*. **Oficial**, /api/scrobbling. O sea que decide `lfm status` + `error code`, no el HTTP.
- **Caché:** *"This cache should survive client restarts"*, en orden, en lotes de hasta 50. **Oficial**. No hay valores
  oficiales de backoff en la API actual; el protocolo retirado pedía 1 minuto doblando hasta 120 **para el handshake**
  (**oficial-deprecado**, /api/submissions). Referencia, no regla.
- **Un error de lote afecta a la petición entera** (inferencia: el error es del documento, los filtros son por pista).
- Comparativa: Navidrome reintenta **sólo 11 y 16** y todo fallo de red; el resto es irrecuperable; el 29 lo mapea en otra
  capa, que no se leyó. **Tercero**, agent.go, enlace arriba.

---

## 5. Límites y condiciones

Lo general: spec §7 y `lastfm-link-2026-10.md` §1.1 y §3. Nuevo o relevante aquí:

- **ToS 4.4:** Last.fm puede poner límites, incluidos *"the number of API requests that you may make or the number of users
  you may serve"*, y no se pueden esquivar. **Es la cláusula que toca a una clave compartida por todos los usuarios de una
  instancia.** No hay cifra publicada. **Oficial**, https://www.last.fm/api/tos.
- ToS 4.3.4: caché *"in accordance with the HTTP headers"*; 100 MB de *Reasonable Usage Cap*. Afecta a guardar loved tracks,
  no a enviar scrobbles. **Oficial**.
- **El ToS no habla de scrobbling.** **Oficial, por ausencia.** Tampoco de claves compartidas (`lastfm-link-2026-10.md` §3).
- Error 29 es por IP y un 26 cae sobre la clave. **Una instancia entera es un solo cliente para Last.fm**: un usuario que
  vuelque su cola puede frenar a los demás. Refuerza el limitador global de spec §7.1.

---

## 6. «Me gusta»: `track.love`, `track.unlove`, `user.getLovedTracks`

Métodos, ausencia de identificador y análisis de sondeo: spec §5, sigue vigente. Precisiones:

| Hecho | Marca | Fuente |
|---|---|---|
| `track.love`/`unlove`: `track`, `artist`, `api_key`, `api_sig`, `sk`, POST. Sin `mbid`, sin `album`. Sólo artista + título. | oficial | https://www.last.fm/api/show/track.love, https://www.last.fm/api/show/track.unlove |
| `user.getLovedTracks`: `user`, `limit` (por defecto 50), `page`, `api_key`, **sin autenticación**; cada entrada trae `date uts`. | oficial | https://www.last.fm/api/show/user.getLovedTracks |
| El ejemplo oficial **no** muestra `page`, `perPage`, `totalPages` ni `total`. | oficial, por ausencia | idem |
| `@attr` con `total`/`page`/`perPage` y tope de 1000 por página. Código de un tercero; `limit` máximo sigue **no verificado**. | tercero | https://glama.ai/mcp/servers/@elcachorrohumano/lastfm_mcp/blob/b623fea01b552892c945851b6324ff5c4c1bbec1/src/endpoints/user.py |

### 6.1 Cómo lo resuelven otros

Estructura: **ninguno de los proyectos revisados hace sincronización bidireccional completa con propagación de unlove.** D-44
pide más de lo que hemos encontrado hecho.

- **Navidrome:** PR #2058 reenvía estrellas a Last.fm, desactivado por defecto, **sin fusionar** (última actividad septiembre de 2026). Su
  mantenedor: *"There are no plans to support two-way sync, as both Last.fm and ListenBrainz APIs do not expose timestamps."*
  **Tercero**, https://github.com/navidrome/navidrome/pull/2058. **Ojo: es inexacto para los loves**, el ejemplo oficial trae
  `date uts`. El obstáculo real es el de spec §5.2: un **unlove no deja rastro**.
- **NaviSync:** Last.fm → Navidrome con coincidencia difusa, dos umbrales (mínimo de candidato y aceptación automática),
  confirmaciones en caché y remapeo de artistas; el sentido inverso va apagado por defecto. No documenta conflictos de
  loved ni el unlove. **Tercero**, https://github.com/zeroquinc/NaviSync. Encaja con «Needs your pick» de D-44.
- **Plex:** no sincroniza, es una petición abierta de 2022. **Tercero**, https://forums.plex.tv/t/sync-last-fm-loved-tracks-with-plex/816036.
- **Jellyfin plugin:** archivado el 2026-02-01; un extracto decía que su sincronización de loved es *"subpar"*, pero al abrir el README
  no se encontró. **No verificado**. https://github.com/jesseward/jellyfin-plugin-lastfm.
- **Pano Scrobbler:** amar desde la notificación. Si descarga loves: **no verificado**. **Tercero**, https://github.com/kawaiiDango/pano-scrobbler.
- **multi-scrobbler:** su documentación de Last.fm no trata los loved. **Tercero**.
- **Spotify:** no se encontró que sincronice «Me gusta» con Last.fm. **No verificado**.

### 6.2 Riesgos para el diseño (propuesta propia, no estándar)

1. **Correcciones:** Last.fm puede devolver un nombre distinto del enviado (si la lista de loved lo hace: **no verificado**).
   Una comparación ingenua vería una diferencia falsa y el anti-bucle de D-44 fallaría. Guardar lo enviado y lo recibido.
2. **Borrar por ausencia es peligroso:** un unlove se detecta porque una pista **no está** en la lista completa. Una respuesta
   parcial o un fallo a mitad de paginación quitaría «Me gusta» reales. Sólo inferir unloves de una pasada completa y correcta.
3. **Sin marca temporal del unlove no hay «gana el último»** en ese caso. Hace falta una regla explícita (§9).
4. **Coste:** la pasada completa por usuario consume el cupo compartido de la instancia (§5).

---

## 7. Spotify y otros: pausas, repetir, saltar, sin conexión

**Spotify no documenta nada de esto.** La conexión se hace desde Last.fm (`lastfm-link-2026-10.md` §4.1). Todo lo siguiente es **tercero y débil**.

| Caso | Lo encontrado | Marca |
|---|---|---|
| **Sin conexión** | **Fuentes en conflicto.** Unos hilos dicen que lo escuchado offline no se scrobblea; otro que la integración compara historiales y añade lo que falta. Existe un hilo en *Implemented Ideas*, ilegible | tercero, extractos: https://community.spotify.com/t5/iOS-iPhone-iPad/spotify-no-longer-scrobbles-to-last-fm-tracks-listened-to-in/m-p/791427/highlight/true, https://community.spotify.com/t5/Implemented-Ideas/Last-fm-Scrobble-Tracks-played-offline/idi-p/18033/page/3 |
| **Duplicados** | Vienen de dos caminos activos a la vez (vínculo de cuenta + app de Last.fm) | tercero, https://community.spotify.com/t5/Other-Partners-Web-Player-etc/Last-fm-double-scrobble/m-p/4536787 |
| **Pausa, repetir, saltar en Spotify** | **No encontrado** | no verificado |
| **Pausa, en otros** | Quejas en Plex de que reanudar duplica el scrobble: se ve como **defecto** | tercero, https://forums.plex.tv/t/plex-music-last-fm-hitting-pause/216449 |
| **Repetir, en otros** | En Simple Last.fm Scrobbler, que una pista en bucle no cuente se reporta como **defecto**. Indica la expectativa de contar cada vuelta, no es regla | tercero, https://www.github.com/simple-last-fm-scrobbler/sls/issues/584 |
| **Umbrales configurables** | Pano Scrobbler deja ajustar tiempo y porcentaje. Melora ya fijó D-167 | tercero, https://sspai.com/post/66715 |

Consecuencia: Melora puede entregar lo escuchado sin conexión porque la cola de ADR-0022 ya existe, y eso es lo que pide el protocolo (§4), **no lo que se pueda afirmar de Spotify**.

---

## 8. Sesión privada

- **Spotify, oficial:** *"Your listening doesn't appear in Friends Activity"*, no actualiza artistas recientes, no personaliza
  recomendaciones; termina a las 6 horas o al reiniciar la app. **No menciona Last.fm ni a terceros.** https://support.spotify.com/us/article/private-listening/
- **Terceros, en conflicto:**
  - *"If you start a Private Session on Spotify, Last.fm scrobbling is also suspended."* MakeUseOf, actualizado 2021-06-30: https://www.makeuseof.com/tag/scrobble-spotify-last-fm/.
  - Respuesta de foro (extracto): el *Spotify Scrobbling* de Last.fm *"does not support private sessions"*, y el título de un hilo lo corrobora: https://community.spotify.com/t5/Desktop-Windows/Last-FM-keeps-scrobbling-while-private-and-when-logged-out-in/td-p/4360088.
  - Lectura razonable, **inferida**: la integración antigua dentro de Spotify respetaba la sesión privada; la actual, del lado de Last.fm, quizá no. **No verificado.**

**Para Melora, el scrobble ya está resuelto:** ADR-0022 punto 4 nunca encola una reproducción que estuvo en privado antes de cualificar, así que no llega al servidor ni a Last.fm. Es decisión propia y más estricta que lo observado.

**Lo que ADR-0022 no cubre, porque es anterior a M22:**
1. **Now Playing:** el evento nuevo (§3) no debe enviarse en privado.
2. **Activar privada a mitad de pista:** el «now playing» ya salió y no se puede retirar (§3). Hay que asumirlo.
3. **Discrepancia a revisar:** ADR-0022 dice «por dispositivo (como Spotify)» y la página oficial hoy dice que la sesión *aplica a todos los dispositivos, incluidos TV y altavoces*. No es de M22, pero afecta a lo que se promete sobre privacidad.

---

## 9. Decisiones

### De producto, para el owner

1. **Escuchas de más de 14 días** (sin conexión mucho tiempo). Last.fm las ignorará según terceros, y el historial de Melora las acepta hasta 30. ¿Se pierden para Last.fm en silencio, o con aviso? Con `ui-feedback.md`, recomendable marca persistente.
2. **`chosenByUser=0`:** ¿mixes, reproducción automática y recomendaciones lo envían? Lo oficial cita «servicio de recomendación», pero pide no enviarlo si hay duda.
3. **Repetir una pista:** ¿cada vuelta cualificada es un scrobble? Sin regla oficial; lo indicado es que sí.
4. **«Me gusta», conflictos (D-44):** si se quita en un lado y sigue en el otro, sin fecha de unlove, ¿quién gana? Y ¿cada cuánto la pasada completa?
5. **Primer vínculo:** D-44 importa los loved. ¿Se suben también los «Me gusta» previos de Melora? Puede ser mucho y es público en su perfil.
6. **Escuchas anteriores a vincular:** ¿se envían las de los últimos 14 días, o sólo desde el vínculo? Recomendable sólo desde el vínculo.
7. **Scrobble ignorado o fallido:** ¿visible para el usuario (ignorado por artista, límite diario), o sólo registrado?
8. **Correcciones de Last.fm:** no se aplican solas (oficial). ¿Se ofrecen al usuario, o se ignoran? Recomendable ignorarlas en M22.

### Técnicas, para el plan o un ADR

- 29: reintentar con pausa global de instancia (inferencia, §4). 8: **elegir**, la doc se contradice; recomendación: número corto de reintentos.
- Código 5: retener hasta el día siguiente si sigue dentro de los 14 días, o ignorar. Reintentar no está documentado.
- Contrato de Now Playing (§3), antigüedad del outbox desde `started_at` (§2.2), orden entre dispositivos (§2.3).
- Enmendar ADR-0022 o escribir el nuevo: la spec §3.4 y §4 pueden citar este documento.
