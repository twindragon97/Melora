# M14 · Estado del servidor en tiempo real en el cliente: investigación

Fecha de verificación: **2026-10-20**. Reglas aplicadas: `.claude/rules/look-at-spotify-first.md`
y la corrección del owner del mismo día: **la referencia principal son aplicaciones en las que
descarga el SERVIDOR** y un cliente sólo muestra el progreso. Las de streaming quedan como nota.
Etiquetas: **[OF]** documentación o código fuente oficial del proyecto · **[FS]** foros, blogs o
terceros · **[PROPIA]** conclusión mía. Sin código. Problema de partida: el cliente sondea cada
4–10 s, el progreso nunca se ve y los estados saltan.

## 1. Servidores que descargan y clientes que muestran el progreso (referencia principal)

| Aplicación | Transporte | Modelo de evento | Ritmo de progreso | Resincronización al reconectar | Fuente |
|---|---|---|---|---|---|
| **Lidarr / Sonarr / Radarr** | SignalR (`/signalr/messages`, transporte negociado) | El mensaje `queue` es una **señal sin datos**: el cliente vuelve a pedir la cola por REST. Sólo `queue/status` (contadores) lleva el recurso. `ModelAction.Sync` difunde sin cuerpo | Grueso. La consulta a los clientes de descarga es una tarea de **1 min**, más un *debounce* de **5 s** por evento | `onreconnected` vuelve a pedir artistas y comandos y llama a `repopulatePage()`. La reconexión espera `min(intentos,10)` s y marca «desconectado» a los 3 min | [OF] |
| **qBittorrent WebUI** | **Polling** HTTP | `sync/maindata?rid=N`: el servidor devuelve un **diff incremental** desde `rid` (`torrents`, `torrents_removed`…). Con `full_update=true` el cliente vacía y repinta | **1,5 s** (el `refresh_interval` del servidor, con suelo de 500 ms) | No hay socket. Un `rid` desfasado provoca `full_update`. Al volver la pestaña visible resincroniza a los 100 ms; tras un error reintenta cada 2 s fijos | [OF] |
| **Transmission** | Polling HTTP POST JSON-RPC | `torrent_get` con `ids: recently_active` devuelve sólo lo cambiado, más `removed` | Lo elige el cliente | Con una petición completa | [OF] |
| **SABnzbd / NZBGet** | Polling HTTP (`mode=queue`; JSON-RPC/XML-RPC) | Snapshot paginado (`start`/`limit`) con `percentage`/`timeleft` por elemento | Lo elige el cliente. No documentan push | No aplica | [OF] |
| **Jellyfin** | WebSocket `/socket` | El cliente envía `XxxStart` con `"dueTimeMs,periodMs"` y el servidor le **empuja lo que devuelva el listener** a ese ritmo (sesiones, tareas programadas). Además hay eventos sueltos como `LibraryChanged`. No verificado: si las sesiones incluyen el progreso de transcodificación | Lo **pide el cliente**. El código no impone mínimo | No verificado. El SDK conserva las suscripciones cuando cambian las credenciales o la URL. Tampoco verificado: cómo se autentica `/socket` | [OF] |
| **Plex** | WebSocket `/:/websockets/notifications` | `ActivityNotification` y `timeline` (estados 0–5, 9). Escaneos y transcodificación | No documentado | No documentado | [FS] (python-plexapi y un ejemplo de terceros) |
| **Immich** | socket.io + **polling** | Sala por usuario (`client.join(auth.user.id)`). La página de colas **sondea `getQueues()` cada 3000 ms**, y el evento `QueueUpdate` adelanta ese refresco | 3 s, o antes si llega el evento | El sondeo es la red de seguridad. No verificado: cómo pasan los eventos entre procesos | [OF] |
| **Nextcloud notify_push** | WebSocket (daemon aparte, Redis entre PHP y el daemon) | **Señales sin datos** (`notify_file`, `notify_activity`): el cliente vuelve a consultar. Dicen que es **best effort**: los clientes deben seguir comprobando periódicamente | No aplica | El cliente sigue sondeando, con menos frecuencia | [OF] |
| **MeTube** (interfaz web sobre yt-dlp) | socket.io (python-socketio) | Al conectar manda un **snapshot completo** `all`. Después, `added`/`updated`/`completed` con el **estado entero del elemento**, y `canceled`/`cleared` sólo con el id | El *hook* de yt-dlp **descarta ticks a menos de 0,5 s** del anterior. Según el comentario del código, sin eso salían «cientos de eventos por segundo». Los cambios de estado no pasan por ese filtro | Snapshot `all` en cada conexión | [OF] |
| **Tube Archivist** | **Polling** | `loadNotifications` **cada 1000 ms** con un `progress` por notificación. Deja de sondear cuando la lista viene vacía | 1 s | No aplica | [OF] |
| **Pinchflat** | Phoenix LiveView (`JobTableLive`) | No verificado: el componente está montado, pero no se ha visto por dentro | — | — | [OF], incompleto |
| **My.JDownloader** | `/events/subscribe` y `/events/listen?subscriptionid` con `polltimeout`/`maxkeepalive` (por la forma, long polling; no confirmado) | No documentado más allá de los nombres | — | — | [OF], incompleto |

**Lo que dicen las fuentes:**
1. **Ninguno transmite un flujo fino de deltas con reproducción del historial.** El patrón
   dominante es que **el push es una pista y el REST es la verdad**. El servidor manda una
   señal (Lidarr, Nextcloud) o el estado entero de un elemento (MeTube), y en cada
   (re)conexión el cliente **vuelve a pedirlo todo** (Lidarr `repopulatePage`, MeTube `all`).
2. **Los híbridos son lo normal.** Immich sondea cada 3 s y el socket sólo adelanta el
   refresco. Nextcloud exige seguir sondeando aunque haya push.
3. qBittorrent **sólo sondea**, pero cada 1,5 s y sobre un diff barato que el servidor mantiene
   al día. [PROPIA] Así que el polling por sí solo no explica que la barra no se mueva: lo que
   cuenta es que **el productor publique progreso** y que consultarlo sea barato.
4. **Throttle en el origen.** MeTube limita a 0,5 s en el *hook* de yt-dlp y deja pasar sin
   filtro los cambios de estado. Es la referencia más cercana a nuestro worker.

## 2. Spotify y otras apps de streaming (nota breve: el caso es distinto)

- **Spotify** [OF]: la página de ayuda «Listen offline» sólo describe dos estados, *descargado*
  (flecha verde) y *no descargado*. **No documenta ningún estado intermedio ni progreso.**
- [FS] Comunidad de Spotify: un moderador dice que la interfaz de descarga **sólo se actualiza
  al empezar y al terminar**, y hay usuarios que la ven atascada en «Download x of y». Según
  terceros, durante la descarga aparece un indicador circular.
- **Por qué no sirve de modelo de transporte:** en Spotify la descarga ocurre **en el propio
  dispositivo**, así que el progreso es estado local y no viaja por la red. En Melora descarga
  el servidor y el cliente sólo muestra. De Spotify sirve lo visual (icono por pista y contador
  por lista), que ya cubre `m14-download-all-ui.md`.
- **YouTube Music, subidas** [OF]: barra de progreso durante la subida y después una fase de
  «procesando» sin progreso hasta que la pista aparece en la biblioteca. Es el mismo patrón de
  dos fases que en Melora: *descargando* con progreso y *validando/transcodificando* sin él.
  Google Photos: no investigado.

## 3. Transportes servidor → cliente

| | Short polling | Long polling | **SSE** | WebSocket | Push (FCM/APNs) |
|---|---|---|---|---|---|
| Dirección | cliente pregunta | cliente pregunta y el servidor retiene la respuesta | servidor → cliente | bidireccional | servidor → SO del móvil |
| Latencia | igual al intervalo | baja | baja | baja | variable |
| Reconexión | trivial | en cada respuesta | integrada en el estándar (`retry`, `Last-Event-ID`) [OF WHATWG] | a mano | no aplica |
| Auth con token corto | cabecera normal | cabecera normal | cabecera `Authorization` con `dart:io`/`http` | `IOWebSocketChannel.connect(headers:)` [OF] | no aplica |
| nginx | nada | `proxy_read_timeout` | `X-Accel-Buffering: no` o `proxy_buffering off`, y `proxy_read_timeout` (60 s por defecto) mayor que el ping [OF] | `Upgrade`/`Connection`, HTTP/1.1 [OF] | no aplica |
| FastAPI | ya está | trivial | `fastapi.sse.EventSourceResponse` (desde 0.135.0): ping cada 15 s, `Cache-Control: no-cache` y `X-Accel-Buffering: no` automáticos [OF]. También `sse-starlette` 3.5.0 [OF] | nativo en Starlette | servicio externo |
| Flutter | `http` | `http` | `http.Client.send` en streaming, o `eventflux` / `sse_channel` (reconexión y `Last-Event-ID`) [OF pub.dev] | `web_socket_channel` 3.0.3 con `pingInterval` [OF] | `firebase_messaging` |
| Autoalojado | sí | sí | sí | sí | [PROPIA] **no**: depende de Google/Apple y de un proyecto registrado |

**Autenticación** [OF Microsoft SignalR]: lo de meter el token en la query string es una
**restricción de los navegadores**, que no dejan poner `Authorization` ni en `EventSource` ni
en `WebSocket`. Los clientes que no son navegador mandan la cabecera, y además «muchos
servidores registran la query string» en sus logs. **Flutter móvil y escritorio no es un
navegador: Melora usa `Authorization: Bearer` en la cabecera.** Las alternativas (token en la
query, credenciales en el primer mensaje como Nextcloud, o su *pre-auth token* de un solo uso
válido 15 s) sólo harían falta si algún día hay cliente web.
**Expiración:** una conexión larga sobrevive al token de acceso. El token se valida al
conectar, el servidor corta la conexión al revocar o al caducar, y el cliente reconecta con un
token renovado. Ojo [OF WHATWG]: ante una respuesta distinta de 200, un `EventSource` **deja
de reconectar**, así que el 401 lo tiene que gestionar el paquete de Flutter o código propio.

**Proxies y red doméstica.** Comentario de *keepalive* cada ~15 s [OF WHATWG, FastAPI,
Navidrome]. Navidrome además pone `X-Accel-Buffering: no` y tiene un plazo de escritura de 20 s
[OF]. nginx respeta esa cabecera salvo que tenga `proxy_ignore_headers` [OF]. Hay informes de
otros proxies o de FastCGI que siguen almacenando en búfer [FS]. El estándar avisa de que los
clientes con un límite de conexiones por servidor pueden tener problemas con varios
`EventSource` [OF WHATWG]; afecta a navegadores, no a `dart:io`.
**HTTP/2** (conocimiento general, no verificado hoy): uvicorn sirve HTTP/1.1, y `dart:io`
`HttpClient` habla HTTP/1.1. nginx puede dar h2 hacia fuera y proxificar en HTTP/1.1 hacia
uvicorn, y SSE funciona igual en los dos casos. Para Melora, HTTP/2 no cambia nada.
**Móvil.** Android Doze **suspende el acceso a red** hasta la siguiente ventana de
mantenimiento [OF Android]. iOS suspende la app poco después de pasarla a segundo plano
(conocimiento general; la página de Apple no se pudo leer, **no verificado**). Consecuencia:
el stream sólo vive con la app en primer plano, y al volver se pide todo de nuevo.
**Batería** [PROPIA]: una conexión inactiva con un ping cada 15 s cuesta menos que un GET cada
4 s con respuesta completa.

## 4. Del worker a la API

- **PostgreSQL `LISTEN/NOTIFY`** [OF PG]: el payload tiene que ser **menor de 8000 bytes**, y la
  documentación recomienda «guardar los datos en una tabla y **enviar la clave**». Se entrega
  **sólo a las sesiones que estén escuchando** en ese momento; lo emitido mientras nadie escucha
  se pierde. `LISTEN` entra en vigor al hacer commit. Patrón oficial: **LISTEN y commit,
  después leer el estado, después seguir con las notificaciones** (las primeras pueden estar
  repetidas y no pasa nada). **La notificación sólo sale cuando la transacción del emisor hace
  commit.**
- **asyncpg** [OF]: `add_listener(channel, callback)` admite corrutina y
  `add_termination_listener` avisa cuando se cae la conexión. **Al devolver una conexión al
  pool se quitan sus listeners**, así que hace falta una **conexión dedicada fuera del pool**.
  Al reconectar: volver a hacer `LISTEN` y resincronizar desde la tabla.
- **Sondear la BD desde la API** (cada ~1 s sobre los jobs activos): simple y robusto, pero
  añade latencia y carga constante aunque no haya nadie mirando.
- **Redis pub/sub**: Nextcloud lo necesita porque su daemon de push es un binario aparte de
  PHP [OF]. Bazarr avisa de que una avalancha de eventos por socket.io dejaba la interfaz sin
  responder [FS]. [PROPIA] Con PostgreSQL ya presente, Redis no está justificado y añadiría una
  dependencia (y un ADR).

## 5. Granularidad y amplificación de escrituras

- Throttle en el origen: MeTube, **0,5 s** [OF]. [PROPIA] Regla razonable: emitir si han pasado
  **≥1 s** o si el avance es **≥1 %**, y emitir siempre en cada cambio de estado.
- MeTube calcula el porcentaje como `downloaded_bytes / (total_bytes or total_bytes_estimate)`
  a partir del diccionario del *hook* [OF]. Si no hay total, se manda progreso indeterminado.
- **Escrituras** [PROPIA]: actualizar la fila del job cada segundo genera *dead tuples* y
  tráfico WAL por cada descarga activa. Opciones, de menos a más escrituras: (a) el progreso
  viaja **sólo en el payload del NOTIFY** (es pequeño y efímero) y la API lo guarda en memoria;
  (b) una tabla aparte `job_progress` con *upsert* limitado a 1/s; (c) la fila del job, y
  **sólo con cada cambio de estado**. Recomendación: (a) para el progreso y (c) para el estado.

## 6. Recomendación para Melora [PROPIA]

**Lo primero es separar el problema en tres piezas, porque cada una arregla un síntoma distinto:**

| Pieza | Arregla | Propuesta |
|---|---|---|
| **A. El worker publica progreso** | «el progreso nunca se ve» | **Comprobar primero** si hoy el worker guarda o emite progreso. Si no lo hace, throttle en el *hook* de yt-dlp: 1 s o ≥1 %, y siempre en cada cambio de estado (precedente: MeTube). Sin esto ningún transporte arregla nada: SSE sólo transmitiría los mismos saltos |
| **B. Del worker a la API** | latencia y carga del polling | `NOTIFY melora_jobs, '<job_id>|<estado>|<pct>'` (pocos bytes), **en autocommit o con commit en cada tick**. La API mantiene una **conexión asyncpg dedicada** con `LISTEN`, guarda el progreso en memoria y relee la fila cuando cambia el estado. En `termination_listener`: reconectar, `LISTEN`, y releer todos los jobs activos |
| **C. De la API al cliente** | «los estados saltan» | **SSE** `GET /me/downloads/events` con `Authorization: Bearer`, servido con `fastapi.sse.EventSourceResponse`, un único stream por cliente |

**Por qué SSE y no WebSocket:** la necesidad es sólo de servidor a cliente. Es HTTP normal
(la misma auth, el mismo proxy y el mismo TLS), FastAPI lo trae de serie con ping y cabecera
anti-búfer, y nginx lo respeta sin configuración de `Upgrade`. WebSocket no aporta nada que
Melora necesite hoy. La variante de Jellyfin (el cliente pide el ritmo con `dueTimeMs,periodMs`)
queda como opción si hiciera falta.

**Diseño del evento (precedente: Lidarr, MeTube):**
- Al conectar, el primer evento es un **`snapshot`** con los jobs activos visibles para el usuario.
- Después, **`job` con el estado completo de ese job** (`job_id`, `track_id`, `state`, `progress`
  0–1 o `null`, `updated_at`). Es idempotente: el cliente sustituye y no suma. Nada de deltas.
- **Sin registro de eventos ni reproducción con `Last-Event-ID`.** En cada reconexión se pide
  todo de nuevo (snapshot o el REST actual). Es lo que hacen todas las referencias y evita
  tener que guardar historial. Se puede mandar un `id` monótono sólo para diagnóstico.
- **Ámbito por usuario** (invariante del proyecto): el stream emite sólo los jobs que el usuario
  tiene derecho a ver, como las salas por usuario de Immich. La pool compartida no debe revelar
  quién pidió qué. El filtrado se hace en la API, nunca en el cliente.
- **Contrapresión:** cola acotada por conexión. Si se llena, se descartan los eventos de
  progreso intermedios (Navidrome usa un búfer de 1 y descarta [OF]). Los cambios de estado no
  se descartan: si no caben, se marca la conexión para mandarle un snapshot.

**El polling se queda como red de seguridad (precedente: Immich, Nextcloud):**
- Con el stream conectado: refresco REST de respaldo cada 30 s y al volver la app a primer plano.
- Sin stream (proxy que no lo soporta, error repetido): se vuelve al polling actual, a 2–4 s
  mientras haya jobs activos, y se reintenta el stream con *backoff* (como Lidarr: hasta 10 s,
  y «desconectado» a los 3 min).
- En móvil, el stream se cierra al pasar a segundo plano y se reabre (con snapshot) al volver.

**Riesgos principales:**
1. **NOTIFY dentro de una transacción larga:** si el worker envuelve toda la descarga en una
   transacción, todos los NOTIFY de progreso llegan de golpe al final [OF PG: se entregan al
   commit]. Esto anularía el diseño sin dar ningún error.
2. **Varios procesos de uvicorn:** cada uno necesita su propia conexión `LISTEN`. Funciona,
   pero hay que contarla en el límite de conexiones de PG.
3. **Notificaciones perdidas** mientras la API no escucha: el snapshot al reconectar y el
   refresco de 30 s lo tapan.
4. **Proxies del owner que no sean nginx** (Caddy, Traefik, NPM) y timeouts de NAT: el ping
   de 15 s y la vuelta al polling lo cubren. Hay que probarlo con `curl -N` a través del proxy real.
5. **Token caducado con el stream abierto:** cerrar desde el servidor y reconectar con un
   token renovado. Hay que probar el 401.
6. **Se escapa información de la pool compartida** si el filtrado por usuario está mal. Necesita
   prueba de integración y revisión de seguridad.
7. **Fase sin progreso** (validar/transcodificar): mostrar un estado indeterminado, como el
   «procesando» de YouTube Music, en vez de dejar la barra parada.
8. Es dependencia y arquitectura nuevas (un endpoint de streaming y un canal NOTIFY):
   **requiere un ADR** antes de implementar.

## Fuentes

**Oficiales [OF]**
- Lidarr `SignalRConnector.js`: https://github.com/Lidarr/Lidarr/blob/develop/frontend/src/Components/SignalRConnector.js
- Sonarr `DownloadMonitoringService.cs`, `TaskManager.cs`, `RestControllerWithSignalR.cs`, `QueueController.cs`: https://github.com/Sonarr/Sonarr/tree/develop/src
- qBittorrent WebUI API (`sync/maindata`): https://github.com/qbittorrent/qBittorrent/wiki/WebUI-API-(qBittorrent-5.0) · `client.js`: https://github.com/qbittorrent/qBittorrent/blob/master/src/webui/www/private/scripts/client.js
- Transmission RPC: https://github.com/transmission/transmission/blob/main/docs/rpc-spec.md
- SABnzbd API: https://sabnzbd.org/wiki/configuration/4.5/api · NZBGet API: https://nzbget.com/documentation/api/
- Jellyfin `BasePeriodicWebSocketListener.cs`: https://github.com/jellyfin/jellyfin/blob/master/MediaBrowser.Controller/Net/BasePeriodicWebSocketListener.cs · SDK: https://kotlin-sdk.jellyfin.org/guide/websockets.html
- Immich `server/src/repositories/websocket.repository.ts` y `web/src/lib/managers/queue-manager.svelte.ts`: https://github.com/immich-app/immich
- Nextcloud notify_push y `DEVELOPING.md`: https://github.com/nextcloud/notify_push
- MeTube `main.py` y `ytdl.py`: https://github.com/alexta69/metube/tree/master/app
- Tube Archivist `frontend/src/components/Notifications.tsx`: https://github.com/tubearchivist/tubearchivist · Pinchflat: https://github.com/kieraneglin/pinchflat
- My.JDownloader API: https://my.jdownloader.org/developers/
- Navidrome `server/events/sse.go`: https://github.com/navidrome/navidrome/blob/master/server/events/sse.go
- Spotify «Listen offline»: https://support.spotify.com/us/article/listen-offline/ · YouTube Music, subidas: https://support.google.com/youtubemusic/answer/9716522
- WHATWG SSE: https://html.spec.whatwg.org/multipage/server-sent-events.html
- FastAPI SSE: https://fastapi.tiangolo.com/tutorial/server-sent-events/ · sse-starlette: https://pypi.org/project/sse-starlette/
- Microsoft, autenticación de SignalR: https://learn.microsoft.com/aspnet/core/signalr/authn-and-authz
- nginx `proxy_buffering`/`proxy_read_timeout`: https://nginx.org/en/docs/http/ngx_http_proxy_module.html
- PostgreSQL NOTIFY: https://www.postgresql.org/docs/current/sql-notify.html · LISTEN: https://www.postgresql.org/docs/current/sql-listen.html
- asyncpg API: https://magicstack.github.io/asyncpg/current/api/index.html
- Android Doze: https://developer.android.com/training/monitoring-device-state/doze-standby
- `web_socket_channel`: https://pub.dev/packages/web_socket_channel · `eventflux`: https://pub.dev/documentation/eventflux/3.0.2/ · `sse_channel`: https://pub-web-s1.flutter-io.cn/packages/sse_channel

**Terceros [FS]**
- Comunidad de Spotify, el indicador no avanza: https://community.spotify.com/t5/Android/Download-progress-indicator-is-not-updating/m-p/5225612
- python-plexapi, AlertListener: https://python-plexapi.readthedocs.io/en/latest/modules/alert.html
- Bazarr, changelog (socket.io, avalancha de eventos): https://newreleases.io/project/github/linuxserver/docker-bazarr/release/v0.9.6-ls123
- SSE detrás de nginx: https://oneuptime.com/blog/post/2025-12-16-server-sent-events-nginx/view · lista de correo de nginx (el búfer persiste): https://mailman.nginx.org/pipermail/nginx/2019-May/057864.html

## Requisito añadido por el owner tras la prueba de M14 v2 (2026-10-20)

Cancelar un «Download all» dejaba filas en «Matching»: una lectura en vuelo antes de la
cancelación llegaba después con datos viejos y la app la aceptaba. El owner pide que «el
cliente se quede a la espera de lo que le conteste el servidor». Decisión técnica para el
ADR del canal en tiempo real (no bloquear la UI, sino ordenar las verdades):

1. **El servidor es la única fuente de verdad del estado**; tras una acción, la respuesta
   de esa acción manda y se descarta toda lectura que empezó antes de ella.
2. **Versión monótona por entidad** (job, item, lote): cada evento SSE y cada lectura REST
   lleva su revisión; el cliente guarda la mayor vista y descarta lo anterior. El orden de
   llegada deja de importar (como `rid` en qBittorrent; foto completa al reconectar como
   MeTube).
3. En M14 se aplica sólo el punto 1 a la página del álbum externo (QF5); el punto 2 es
   requisito del milestone del canal.
