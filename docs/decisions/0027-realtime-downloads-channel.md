# ADR-0027: Canal en tiempo real de descargas (M19)

- Status: Accepted (diseño; pendiente de implementación en M19)
- Date: 2026-10-20
- **Revisión 2026-10-20 (b):** aplica `docs/quality/m19-design-review.md` (auditoría y revisión
  del diseño, BLOCK): triggers `SECURITY DEFINER`, contador sembrado para todo usuario,
  apagado por la señal de uvicorn, transacción de lectura acotada al estado de descarga,
  sólo solicitantes `active`, regla de cliente de **un suelo por usuario**, revalidación por
  `session_id`, clave 10 con `lock_timeout`, identidad del intento, ciclo de vida del hub.
- **Revisión 2026-10-20 (c):** aplica la ronda 2 de la re-revisión técnica (R2-*) y los bajos
  RA-L1, RA-L2 y RA-L5 de la re-auditoría: el ayudante comprueba la fila de contador antes de
  pedir la clave 10 (sustituye a RA-H: el borrado **no** toma la clave 10); búsqueda e
  historial llevan `version`; la app sólo tiene `DELETE` además de `SELECT`; el arranque
  construye la app; `download.progress` sin `version`; fin `superseded` sin reconexión.
- **Enmienda 2026-10-25 (M27):** el canal transporta también `artwork.changed`, con su propio
  canal `melora_artwork` y un único emisor; y el estado en memoria de M27 es una razón más para
  la réplica única del §10. Al final, en «Enmiendas».
- Decisiones vinculantes: **D-222** (M19 justo después de M14), **D-223** (SSE, foto al conectar y
  estado completo al cambiar, como MeTube; `LISTEN/NOTIFY` del worker a la API; sondeo de
  respaldo a 30 s con canal y a 2-4 s sin él), **D-224** (progreso cada 0,5 s o 1 %, y en cada
  cambio de estado, por el aviso y en memoria), **requisito del owner del 2026-10-20** (el
  servidor es la única verdad; tras una acción manda su respuesta; versión monótona en
  eventos y lecturas; el cliente nunca aplica una versión más vieja), **D-225** (barra
  indeterminada en la fase sin progreso), **D-226** («Live updates paused» sólo tras más de
  3 min sin canal), **D-83**, D-26/D-28, D-37.
- Concreta y enmienda: **ADR-0009**, **ADR-0005 §11**, **ADR-0011**. Enmiendas al final.
- Investigación: `docs/discovery/m14-realtime-sync-research.md`. Especificación:
  `docs/specifications/m19-realtime.md`.

## Context

M14 entrega las descargas por sondeo (2 s con un lote vivo) y el owner midió dos fallos que
ningún intervalo arregla: la barra no avanza en todas las filas y, tras cancelar un
«Download all», una lectura que salió antes de la cancelación llegaba después y dejaba filas
en «Matching». Cada controlador de lista lleva su propia variante de épocas de cliente, y
`docs/improvements.md` §27.8–27.9 recoge sus restos.

ADR-0009 eligió SSE sobre un outbox `user_event` con reproducción por `Last-Event-ID`. D-223
elige el modelo más simple de las referencias que descargan en el servidor (MeTube, Lidarr):
**foto completa en cada conexión, sin historial**. Nada de ADR-0009 está construido.

Hechos medidos: `fastapi` 0.141.1 en `uv.lock` (`fastapi.sse.EventSourceResponse` existe);
cliente con dio 5.11 (lee en streaming); el worker limita el progreso a 0,5 s / 1 % y hoy lo
escribe en la fila; el worker publica el asset y el estado `available` en la misma
transacción; la fila que ve el usuario es una proyección de varias tablas
(`merge_download_rows`, `derive_row_availability`), no una entidad. El worker se conecta
como `melora_worker`, con permisos mínimos. El arranque usa hoy `factory=True`.

## Decision

### 1. Transporte

- **Un endpoint**: `GET /api/v1/events` (`text/event-stream`), con
  `fastapi.sse.EventSourceResponse`; suelo `fastapi>=0.135` en `pyproject.toml` y `uv.lock`
  regenerado. En M19 sólo transporta descargas.
- **Auth**: `Authorization: Bearer <access>`, la misma dependencia de autenticación y el
  permiso de `GET /me/downloads`. **Nunca en la query string.**
- **Vida del stream**: al conectar se capturan `session_id` y la **caducidad del access**; el
  stream termina a esa hora (tope 60 min), nunca después, con `reauthorize_required`
  (`stream_ttl_s` = vida restante del token, tope 60 min). Cada **30 s** se revalida **por
  `session_id`** con el patrón de `MediaSessionLiveness` (`revoked_at`, `expires_at`,
  `app_user.status`) **y el permiso de descargas**; si falla ⇒ cierre. Si la base no responde
  en la revalidación ⇒ final **reintentable** (el cliente reconecta con backoff, sin renovar
  token).
- **Límites** (ADR-0009 §3): 1 stream por sesión, y **el nuevo desplaza al viejo** (sin `503`);
  4 por usuario y 200 por proceso superados ⇒ `503` + `Retry-After`. El stream desplazado
  recibe un fin con `reason: "superseded"` y el
  cliente **no reconecta** ante él (si no, dos dispositivos de la misma sesión se echarían en
  bucle).
- **Heartbeat**: ping de 15 s; el cliente reconecta tras **45 s** sin bytes.
- **Proxies**: `X-Accel-Buffering: no`, `Cache-Control: no-cache`; la guía de despliegue
  documenta `proxy_buffering off`, `proxy_read_timeout` > 15 s y la prueba con `curl -N`.
- **Reconexión del cliente**: backoff 1, 2, 4, 8 s, techo 10 s, con jitter. `401` ⇒ renovar
  y un reintento; si la renovación falla, la sesión está muerta.
- **Apagado**: uvicorn espera a que acaben las conexiones **antes** de llegar al *lifespan*,
  así que el *lifespan* no puede cerrar los streams. El arranque **construye la app él mismo**
  (`create_app(shutdown_event=…)`) y la pasa a `uvicorn.Config` sin `factory`; una subclase de
  `uvicorn.Server` con `handle_exit` activa ese evento; todo generador SSE lo vigila y
  termina, y `timeout_graceful_shutdown` queda acotado. Se conservan `proxy_headers=False`,
  `server_header=False` y el `log_config` sin tickets. Después, el *lifespan* cancela y
  espera la escucha del §2.

### 2. Del worker (y de cualquier escritor) a la API

- **Un contador por usuario**: `user_download_version(user_id PK → app_user ON DELETE CASCADE,
  version bigint)`. La migración crea primero un trigger `AFTER INSERT ON app_user` (no
  diferido) que inserta la fila con `ON CONFLICT DO NOTHING`, y después **siembra una fila por
  usuario existente** también con `ON CONFLICT DO NOTHING`. Los triggers de descargas **sólo
  hacen `UPDATE`**. Invariante: ninguna transacción que tenga `app_user FOR UPDATE` escribe
  tablas de descargas de otro usuario.
- **Lo hace la base**: *constraint triggers* `DEFERRABLE INITIALLY DEFERRED` sobre
  `job_requester`, `bulk_download_item` (usuario por su `bulk_download_request`),
  `bulk_download_request`, `match_resolution` (`requested_by_user_id`, nulable: nulo ⇒ nada)
  y `acquisition_job`, éste en `UPDATE` sólo si cambian `state`, `phase`, `attempts` o
  `failure_*`. El de `acquisition_job` toca sólo a los solicitantes **`active`** (y a
  `paused` únicamente en transiciones terminales), nunca a `cancelled`/`fulfilled`, por el
  índice parcial `ux_job_requester_live`. Una vez por usuario y transacción (memo local con
  `set_config(..., true)`). Ningún escritor cambia: API, drenador y worker quedan cubiertos.
- **Permisos** (patrón de 0007/0008): todas las funciones de trigger —también la del alta de
  usuario— son **`SECURITY DEFINER`, propiedad de `melora_owner`, con `SET search_path =
  pg_catalog, pg_temp`**, nombres cualificados (`public.…`) y `REVOKE ALL … FROM PUBLIC`. El
  ayudante que incrementa **no** es definer, es de `melora_owner`, lleva su propio
  `search_path` fijo y tiene `EXECUTE` revocado: `melora_app` y `melora_worker` no pueden
  llamarlo. Sobre `user_download_version` la app tiene **sólo `SELECT` y `DELETE`** (el
  borrado de usuario recorre `USER_SCOPED_TABLES`); `INSERT`/`UPDATE` son exclusivos de los
  triggers; el worker no tiene nada.
- **Sin interbloqueos**: diferidos ⇒ corren en el `COMMIT`, después de los bloqueos de
  entidad. Entre contadores no basta (los diferidos se disparan en el orden de las filas), así
  que la **primera** invocación de cada transacción toma `pg_advisory_xact_lock(10, 0)`
  (**clave 10**, registrada en `advisory-lock-keys.md`) con **`lock_timeout` de 5 s** fijado en
  la propia función: todas las actualizaciones de contadores son una sección crítica que
  dura la fase de `COMMIT`. Si el plazo vence, **aborta la transacción del escritor**, que lo
  trata como fallo transitorio de base (API `503`, worker y drenador por su reintento).
- **Borrado de usuario frente a un escritor**: el **primer paso del ayudante, antes de pedir
  la clave 10, comprueba que existe la fila de contador** del usuario; si no, vuelve sin
  hacer nada. La transacción que borra ve su propio borrado y nunca pide la clave 10; un
  worker que ya tiene la clave 10 espera el cerrojo de fila, el borrado confirma y el worker
  actualiza 0 filas. El borrado **no** toma la clave 10.
- El mismo trigger hace `pg_notify('melora_downloads', '<user_id>')`: se entrega al confirmar
  y los idénticos de una transacción se fusionan (un «Cancel download» de 500 items = un aviso).
- **Progreso sin escribir en la base** (D-224): el worker publica con
  `pg_notify('melora_progress', json)` en una conexión **AUTOCOMMIT**. Payload ≤ 300 B:
  `job_id`, `attempt` (el `attempt_no`), `seq` (desde 1 en cada intento), `bytes_done`,
  `bytes_total`, `phase`. La escritura por tick en la fila se retira cuando el REST ya sirve
  el progreso desde memoria; los bytes finales se escriben una vez, en la transacción del
  cambio de estado que cierra la descarga.
- **Escucha en la API**: conexión asyncpg **dedicada, fuera del pool**, que **nunca abre
  transacción**. Parseo **estricto por mensaje** (`melora_downloads`: sólo un UUID;
  `melora_progress`: JSON ≤ 300 B con campos acotados); un mensaje malo se descarta y se
  registra con límite, sin eco del payload, sin salir del bucle. `add_termination_listener` ⇒
  reconectar con backoff, `LISTEN` otra vez y foto nueva a todos los streams.
  `pg_notification_queue_usage()` va sólo a registros o métricas internas, nunca a `/healthz` ni a rutas sin autenticar.
- **`NOTIFY` no está autenticado**: sus datos nunca deciden autorización ni visibilidad; sólo
  aportan valores de progreso y disparan relecturas, y la visibilidad sale siempre de la
  proyección leída de la base.

### 3. Modelo de eventos

- **Al conectar**: `hello` y `downloads.snapshot` (filas de `view=rows`, `summary`, lotes y
  `version`).
- **Después**: aviso ⇒ el hub del usuario queda sucio; la marca se limpia **antes** de
  releer; relee la misma consulta que el REST (≤ 1 lectura / 250 ms por usuario), compara y
  manda `downloads.changed` (filas completas, filas salidas con el `row_state` del servidor,
  lotes, `summary`). El resumen del lote sale de esa lectura, no del turno del drenador.
- **Ciclo de vida del hub**: existe mientras el usuario tenga algún stream; al cerrarse el
  último se descartan el hub y su último estado enviado. Cada foto reconstruye desde cero el
  conjunto de jobs a los que se enruta progreso.
- **`download.progress`**: la API guarda en memoria el último punto por job y lo entrega sólo a
  usuarios cuya última foto tiene una fila propia con `row_state` `downloading` de ese job.
- **Sin historial ni `Last-Event-ID`**; cada reconexión recibe foto.

### 4. La versión monótona

- **Dónde vive**: el contador del §2. Toda carga de estado —foto, `downloads.changed`, `GET`
  de descargas, lotes, listas, `track-rows/lookup`, página de artista externo, búsqueda,
  historial y respuesta de acción— lleva `version` = contador leído en la **misma**
  transacción `REPEATABLE READ, READ ONLY` que sus lecturas de **estado de descarga**
  (contador primero). Lo demás (cabecera y elementos de una playlist con su `FOR SHARE`,
  metadatos, permisos, `user_state`) queda **fuera**, y la llamada al proveedor siempre va
  **antes** de abrir esa transacción. Así se materializa la «versión por entidad»: cada fila
  y lote heredan la versión de la carga.
- **Por qué es exacta**: el contador sube bajo bloqueo al confirmar, en orden de
  confirmación. Una lectura con versión V ve todas las transacciones ≤ V de ese usuario y
  ninguna posterior.
- **Por qué no una columna por entidad ni una secuencia global**: la fila es una proyección
  de varias tablas y el máximo de contadores independientes no es monótono; `nextval` se
  asigna al escribir y no al confirmar (falla en la carrera de cancelar); un contador por
  job compartido revelaría por sus saltos la actividad de otro usuario (D-83).
- **Regla del cliente: un suelo por usuario.** El cliente guarda la versión máxima vista; la
  **parte de estado de descarga** de cualquier respuesta o evento con `version` menor se
  descarta, y con `>=` se aplica y sube el suelo. El suelo se reinicia al cambiar de cuenta o
  cerrar sesión.
- **El cliente mapea, nunca recalcula**: la disponibilidad de una fila es su `row_state` tal
  cual; una fila salida toma el `row_state` que manda el servidor; la clave de fila es la de
  `merge_download_rows`.
- **Tras una acción**: su respuesta lleva la versión leída después del `COMMIT`; una lectura
  vieja lleva una versión menor y se descarta. Las épocas de cliente de M14 se retiran.
- **Progreso, fuera del suelo**: `download.progress` **no lleva `version`**. Se ordena sólo por
  `(attempt, progress_seq)` —el intento es el `job_attempt` abierto del job (o
  `MAX(attempt_no)`), y un nulo cuenta como menor que cualquier valor— y sólo se aplica sobre
  una fila del almacén en `downloading` con el mismo `job_id`. En REST, el progreso de memoria
  sólo se sirve a filas cuyo `row_state` propio sea `downloading`.

### 5. Progreso y reinicio de la API

El REST sirve el progreso de memoria si hay un punto del intento actual y la fila propia está
en `downloading`; si no, el de la fila. Tras reiniciar la API, último valor persistido o
indeterminado (D-225) hasta el siguiente tick (≤ 0,5 s). Sin `total`, indeterminado (D-37).

### 6. Aislamiento

Las filas salen de la misma proyección enmascarada que el REST (D-83): sólo las propias; un
job compartido sólo llega a sus solicitantes `active`; nada lleva `requested_by` ni número de
solicitantes. Del payload de `NOTIFY` **sólo salen campos validados y reserializados**
(valores de progreso), nunca el payload tal cual ni el `user_id`. El progreso se entrega por
fila propia `downloading`, lo que cierra «el que pausa ve el progreso compartido» (§27.8).

### 7. Sondeo de respaldo y retirada del de M14

- **Con stream**: relectura de lo visible cada **30 s** y al volver a primer plano.
- **Sin stream**: **2 s** con alguna fila en vuelo, **4 s** si no, sólo con una pantalla de
  descargas visible; se reintenta el stream con el backoff del §1. Tras **más de 3 min** sin
  canal, indicador discreto «Live updates paused» (D-226).
- Se retiran `kLivePollInterval`, `kAlbumPollInterval`, `pollRampUpDelay`, las épocas por
  controlador y la reconciliación de QF5/QF5b. Un único almacén alimenta Downloads, el badge,
  las cuatro listas, la búsqueda y el historial.

### 8. Límites aceptados

- Una pista que el usuario **no** pidió y pasa a `available` (por la descarga de otro) no
  sube su contador: con el canal abierto se ve en **≤ 30 s** (la relectura de respaldo).
  Para los solicitantes no hay hueco: asset y `available` van en la misma transacción.
- Por lo mismo, **dos respuestas con la misma versión pueden diferir en lo que el contador no
  sigue** (la disponibilidad de pistas no pedidas); con `>=` gana la que llega después, y la
  siguiente relectura lo corrige.
- La comparación por usuario cuesta una lectura de `view=rows` por usuario sucio cada 250 ms
  como mucho; se revisa si una instancia real lo mide caro.

### 9. Móvil

En segundo plano (`shouldPausePolling`) se cierra el stream y se para el sondeo; al volver se
reabre y llega una foto. Sin servicio en primer plano ni push (D-75).

### 10. Una sola réplica de `api`

**Se mantiene**, pero ya no por el canal (el `NOTIFY` llega a todos los procesos y la versión
sale de la base): sólo por el estado en memoria del drenador (§27.1). Cada réplica suma una
conexión `LISTEN`.

## Consequences

**Positivas**: un mecanismo de orden (versión) sin outbox ni historial; ningún escritor puede
olvidarse de avisar; el progreso deja de escribir en la base; se borran cinco variantes de
sondeo con épocas.

**Negativas**: lógica en la base (triggers definer, a probar por tabla y por rol); un candado
global (clave 10) y una fila caliente por usuario en el `COMMIT`; dos caminos (stream y
sondeo); una conexión de PostgreSQL más por proceso `api`; el arranque de uvicorn pasa a ser
programático.

## Enmiendas

**ADR-0009 (2026-10-20, D-223, este ADR):** §1, modo degradado a 30 s con canal y 2-4 s sin él.
§4–§6, **sin outbox `user_event` ni `Last-Event-ID` en v1**: cada conexión recibe foto. §3,
revalidación por `session_id` cada 30 s (no «menos de un segundo»), con permiso, fin del
stream a la caducidad del access (tope 60 min) y fin `superseded` sin reconexión. §9, los
eventos de descarga de v1 son `downloads.snapshot`, `downloads.changed` y
`download.progress` (sustituyen `download.state_changed`, `download.request_closed`,
`bulk_download.*`); el resto del catálogo sigue como diseño. §2 y §7 no cambian.

**ADR-0005 §11 (2026-10-20, D-224):** el progreso no se escribe en la fila por tick: viaja por
`NOTIFY melora_progress` y vive en memoria de la API; la fila guarda los bytes en los cambios
de estado. Se registra la **clave advisory 10** (contadores de versión, `lock_timeout` 5 s).
El paso 8 de §5 (despertar al worker) sigue fuera de M19.

**ADR-0011 (2026-10-20):** campo aditivo **`version`** (entero) en la raíz de
`GET /me/downloads`, `GET /me/bulk-downloads[/{id}]`, los `GET` de playlist, álbum, Liked,
álbum externo y artista externo, `POST /catalog/track-rows/lookup`, **la búsqueda y el
historial**, y las respuestas de descarga, cancelación, lote, cancelación de lote, elección y
reintento. **No es el `revision` de §3** (`If-Match`): `version` ordena lecturas.
`bulk.revision` sigue reservado para el reordenado de M15 (§10.8); M19 lo deja `null`.

**Este ADR, §2 y §6 (2026-10-21, auditoría del código de 0033/0034):** dos cambios, decididos
por el orquestador porque son de arquitectura y no de producto.

- **`melora_downloads` va sin payload** (antes, el `user_id`). `LISTEN` no tiene control de
  privilegios en PostgreSQL: cualquier rol con `CONNECT` escucha cualquier canal. Como cada
  `COMMIT` del worker sobre `acquisition_job` avisaba con el uuid de cada solicitante,
  `melora_worker` podía saber quién pidió qué, que es justo lo que se le niega al quitarle
  `job_requester`. Ahora el aviso sólo dice «algo cambió» y la API, al recibirlo, lee en una
  transacción las versiones de los usuarios con stream abierto
  (`WHERE user_id = ANY(conectados)`, ≤ 200 filas) y marca sucios los que avanzaron; el
  retardo de 250 ms de §5 absorbe las ráfagas. Como PostgreSQL fusiona avisos idénticos de
  una transacción, una transacción que toque a varios usuarios emite **un** aviso. Por la
  misma razón, **`melora_progress` tampoco lleva `user_id`** (§2 de la spec ya no lo llevaba;
  queda como invariante). El ayudante sólo avisa si su `UPDATE` encontró la fila.
- **La clave 10 se pide siempre**, sin el memo `melora.dv_lock`: cualquier rol puede poner
  ese ajuste con `set_config` y el ayudante, que corre como `melora_owner`, se saltaría la
  serialización. Volver a pedirla en la misma transacción no cuesta nada. **El memo por
  usuario se queda**: abusarlo exige un rol interno comprometido y sólo retrasa a ese
  usuario hasta el siguiente sondeo de respaldo (≤ 30 s), mientras que quitarlo haría que
  cancelar un lote de 500 items subiera el contador 500 veces.

**Límite aceptado (misma auditoría, H1):** un rol interno comprometido puede retener la
clave 10 (`pg_advisory_lock` es de `PUBLIC`) y hacer que todos los `COMMIT` de descargas
aborten a los 5 s. Mitigarlo exige `ALTER ROLE … SET idle_in_transaction_session_timeout` /
`statement_timeout`, que una migración no puede hacer (requiere `CREATEROLE`) y que hay que
medir antes contra las transacciones reales del worker. Queda en `docs/improvements.md`.

### Enmienda M27 (2026-10-25): `artwork.changed` y el canal `melora_artwork`

Fuente: `docs/specifications/m27-artwork.md` §1.5, §1.10, §2.5 y §6 (tabla de §4, fila
«0009 / 0027»); aprobada en **D-248**. La llegada del BlurHash y de la portada por el canal es la
mitad «por evento» de **D-246.1** (opción c). Prevalece sobre el «en M19 sólo transporta
descargas» del §1.

- **Un canal propio, `melora_artwork`**, con el `artwork_id` como carga útil. **Un único emisor**:
  `media/artwork_notify.py` (`notify_artwork_changed(conn, ids)`), al que llaman el paso de la
  miniatura, el de la portada, el colapso por hash y el paso a `permanently_unavailable`. Ningún
  otro sitio hace `NOTIFY melora_artwork`. La escucha es de la API (pieza S11a), que no toca a
  los emisores.
- **No se confía en la carga** (como §2): la escucha relee las filas en lote cada 250 ms,
  resolviendo el alias del colapso. El `artwork_id` es de una fila **compartida** sin dueño, así
  que, aunque `LISTEN` no tenga control de privilegios (enmienda del 2026-10-21), el aviso no
  dice quién mira qué carátula: no repite el problema del `user_id` de `melora_downloads`.
- **Va por el mismo stream** `GET /api/v1/events`, como evento `artwork.changed`, con la forma de
  ADR-0009 (enmienda de M27). El cliente instalado descarta los eventos de nombre desconocido, así
  que es aditivo.
- **Entrega según el registro de interés por sesión**, en memoria de la API: el *hub* manda
  `artwork.changed` **sólo** a los streams cuya sesión tenía anotado el id, y firma la URL **en
  cada stream** con su usuario y su sesión. Nadie sabe qué carga otro usuario.
- **Reinicio de la API:** el registro se pierde y lo recupera el cliente, que al (re)abrir el
  stream relee en lote sus `pending` por la renovación de tickets (ADR-0011 §7.2, enmienda de
  M27). Sin canal, el cliente recurre al *fetch-through*; ninguna carátula se sondea en bucle.
- **§10, una razón más para la réplica única.** M27 añade estado «de la instancia» en memoria: el
  registro de interés, el limitador de hosts de imagen y el *single-flight* de miniaturas,
  portadas y derivados. Es correcto porque la API es **un solo proceso** (`uvicorn.Config` sin
  `workers`, spec §0). **Si algún día se añaden `workers` o réplicas**, esas piezas pasan a ser
  por proceso y hay que revisar spec §1.9, §1.10 y [DA-5] además del drenador.

## Validation / revisit trigger

Se revisa si: una lectura vieja se aplica sobre una más nueva; un escritor cambia estado
visible sin subir el contador; vence el `lock_timeout` de la clave 10 o aparece un
interbloqueo en el `COMMIT`; los clientes pasan más tiempo en sondeo que con stream tras
proxies reales; o hacen falta varias réplicas de `api`.
