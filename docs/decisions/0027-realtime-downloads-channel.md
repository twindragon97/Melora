# ADR-0027: Canal en tiempo real de descargas (M19)

- Status: Accepted (diseño; pendiente de implementación en M19)
- Date: 2026-10-20
- Decisiones vinculantes: **D-222** (M19 justo después de M14), **D-223** (SSE, foto al conectar y
  estado completo al cambiar, como MeTube; `LISTEN/NOTIFY` del worker a la API; sondeo de
  respaldo a 30 s con canal y a 2-4 s sin él), **D-224** (progreso cada 0,5 s o 1 %, y en cada
  cambio de estado, por el aviso y en memoria), **requisito del owner del 2026-10-20** (el
  servidor es la única verdad; tras una acción manda su respuesta; versión monótona en
  eventos y lecturas; el cliente nunca aplica una versión más vieja), **D-83** (el estado en
  vuelo sólo llega a quien tiene solicitud propia), D-26/D-28 (access corto, sesiones
  revocables), D-37 (sin progreso inventado).
- Concreta y enmienda: **ADR-0009** (transporte), **ADR-0005 §11** (propagación del
  progreso), **ADR-0011** (campo `version`). Enmiendas al final.
- Investigación: `docs/discovery/m14-realtime-sync-research.md`. Especificación:
  `docs/specifications/m19-realtime.md`.

## Context

M14 entrega las descargas por sondeo (2 s con un lote vivo, `kLivePollInterval`) y el owner
midió dos fallos que ningún intervalo arregla: la barra no avanza en todas las filas y, tras
cancelar un «Download all», una lectura que salió antes de la cancelación llegaba después y
dejaba filas en «Matching». QF5 lo parcheó en la página del álbum externo con épocas de
cliente; cada controlador de lista lleva hoy su propia variante (`_downloadEpoch`,
`_isPostEndReadOwed`…), y `docs/improvements.md` §27.8–27.9 recoge sus restos.

ADR-0009 ya eligió SSE, pero sobre un outbox `user_event` con reproducción por
`Last-Event-ID`. D-223 elige el modelo más simple de todas las referencias que descargan en
el servidor (MeTube, Lidarr): **foto completa en cada conexión, sin historial**. Y nada de lo
que ADR-0009 describe está construido: ni outbox, ni canal, ni el `NOTIFY` del paso 8 de
ADR-0005 §5.

Hechos medidos (2026-10-20): `fastapi` bloqueado en **0.141.1** (`uv.lock`), así que
`fastapi.sse.EventSourceResponse` existe; el cliente usa **dio 5.11**, que lee respuestas en
streaming; el worker ya limita el progreso a 0,5 s / 1 % (`ProgressThrottle`,
`AcquisitionSettings.progress_min_*`) y lo **escribe en la fila del job** con
`LatestProgressWriter`; la fila que ve el usuario es una **proyección** de varias tablas
(`job_requester`, `acquisition_job`, `bulk_download_item`, pick propio, disponibilidad de la
pista; `m14-download-all.md` §3.5), no una entidad.

## Decision

### 1. Transporte

- **Un endpoint**: `GET /api/v1/events` (`text/event-stream`), servido con
  `fastapi.sse.EventSourceResponse`. Se sube el suelo de `pyproject.toml` a `fastapi>=0.135`.
  En M19 sólo transporta descargas; el resto del catálogo de ADR-0009 §9 llega cuando cada
  dominio lo necesite, por el mismo endpoint.
- **Auth**: `Authorization: Bearer <access>` en la cabecera, con la misma dependencia de
  autenticación que el resto de la API y el permiso de `GET /me/downloads`. **Nunca en la
  query string.** Flutter no es un navegador: no hace falta ticket ni token en la URL.
- **Vida del stream**: se revalida la sesión cada **30 s** con la misma función que usa la
  dependencia de auth; sesión revocada o usuario desactivado ⇒ se cierra. El stream **no
  sobrevive a su token**: a la expiración del access que lo abrió (tope 60 min) el servidor
  manda `reauthorize_required` y cierra; el cliente renueva y reconecta (y recibe foto).
- **Límites** (ADR-0009 §3, sin cambios): 1 stream por sesión (el nuevo desplaza al viejo),
  4 por usuario, 200 por proceso; superados ⇒ `503` + `Retry-After` y el cliente sondea.
- **Heartbeat**: el ping de 15 s de `EventSourceResponse`. El cliente reconecta si no recibe
  ningún byte en **45 s**.
- **Proxies**: `X-Accel-Buffering: no` y `Cache-Control: no-cache` (los pone FastAPI). La guía
  de despliegue documenta `proxy_buffering off` y `proxy_read_timeout` > 15 s, y la prueba
  con `curl -N` a través del proxy real.
- **Reconexión del cliente**: backoff 1, 2, 4, 8 s y techo 10 s, con jitter. Un `401` no es un
  fin: el cliente renueva el access con su refresh y reintenta una vez; si la renovación
  falla, la sesión está muerta y se trata como en el resto de la app.
- **Apagado**: el *lifespan* cierra primero todos los streams y después cancela y espera la
  escucha del §2; si no, los streams abiertos bloquean el apagado ordenado de uvicorn.

### 2. Del worker (y de cualquier escritor) a la API

- **Un contador por usuario**: tabla `user_download_version(user_id PK → app_user,
  version bigint)`. Cualquier transacción que cambie algo visible en las descargas de un
  usuario incrementa su contador **al confirmar**.
- **Lo hace la base, no cada escritor**: *constraint triggers* `DEFERRABLE INITIALLY
  DEFERRED` sobre `job_requester`, `bulk_download_item`, `bulk_download_request`, el pick de
  identidad propio y `acquisition_job` (este último, en `UPDATE`, sólo si cambian `state`,
  `phase`, `attempts` o `failure_*`: el *heartbeat* del lease no cuenta). Una vez por usuario
  y transacción (memo local con `set_config(..., true)`). El trigger de `acquisition_job`
  toca a **todos los solicitantes** del job.
- **Sin interbloqueos, y por qué**: diferidos ⇒ corren en el `COMMIT`, después de todos los
  bloqueos de entidad, así que quien tiene un contador no espera por ninguna entidad. Eso no
  basta entre contadores: los triggers diferidos se disparan en el orden en que se tocaron
  las filas, y una transacción que tocó al usuario Y y después un job de X e Y bloquearía
  Y→X mientras otra bloquea X→Y. Por eso la **primera** invocación de cada transacción toma
  `pg_advisory_xact_lock(10, 0)` (**clave 10**, nueva, junto a las 5/6/8/9 ya en uso) antes
  de tocar ningún contador: todas las actualizaciones de contadores forman una sección
  crítica global que dura sólo la fase de `COMMIT`, y quien la tiene no espera por nada más.
  A escala doméstica serializar esos `COMMIT` no se nota; se revisa si se mide.
- **Borrado de usuario**: la función no hace nada si el usuario ya no existe (cascada desde
  `app_user`), para no romper el borrado con una violación de FK en el `COMMIT`.
- El mismo trigger hace `pg_notify('melora_downloads', '<user_id>')`. PostgreSQL entrega el
  aviso **sólo al confirmar** y fusiona los idénticos de una transacción: un «Cancel download»
  de 500 items produce un aviso. Así **todo escritor queda cubierto sin acordarse**: API,
  drenador, worker y los que vengan.
- **Progreso, sin escribir en la base** (D-224): el worker sustituye la escritura de
  `LatestProgressWriter` por `pg_notify('melora_progress', json)` en una conexión
  **AUTOCOMMIT** (nunca dentro de la transacción del intento, o todos los avisos llegarían
  juntos al final). Payload ≤ 300 bytes: `job_id`, `attempt`, `seq` (monótono por intento en
  memoria del worker), `bytes_done`, `bytes_total`, `phase`. Los bytes finales se escriben en
  la fila **una vez**, en la transacción del cambio de estado que cierra la descarga.
- **Escucha en la API**: una **conexión asyncpg dedicada, fuera del pool** de SQLAlchemy (al
  devolverla al pool perdería sus listeners), abierta en el *lifespan*. `LISTEN` de los dos
  canales; `add_termination_listener` ⇒ reconectar con backoff, `LISTEN` otra vez y **marcar
  sucios a todos los usuarios con stream** (foto nueva para todos). Lo que se avisó mientras
  no escuchaba se pierde y no importa: la foto y el sondeo de 30 s lo reparan.

### 3. Modelo de eventos

- **Al conectar**: `hello` y después `downloads.snapshot` con todas las filas de
  `GET /me/downloads?view=rows`, su `summary` y los lotes del usuario, más `version`.
- **Después**: por cada usuario sucio, la API relee **la misma consulta que el REST** (ritmo
  máximo 1 lectura / 250 ms por usuario), la compara con lo último enviado y manda
  `downloads.changed` con las filas que cambiaron (estado completo, nunca deltas), las que
  salieron de Downloads con su estado final (`available` / `not_available`), los lotes que
  cambiaron y el `summary`. La comparación es por usuario, compartida por sus streams.
- **El resumen del lote se recalcula en la API** en esa misma lectura, no espera al turno de
  5 s del drenador: deriva de la proyección enmascarada (ADR-0005 §16.10), que ya refleja el
  estado del job en cuanto el worker confirma.
- **`download.progress`**: la API guarda en memoria el último punto por job (gana el mayor
  `(attempt, seq)`) y lo entrega sólo a los usuarios cuya última foto tiene **una fila propia
  `downloading` de ese job**. Sin consulta por tick.
- **Sin historial ni `Last-Event-ID`**. El `id:` SSE no se emite; cada reconexión recibe foto.

### 4. La versión monótona

- **Dónde vive**: el contador por usuario del §2. Cada carga útil —foto, evento, cada `GET`
  de descargas, de lote y de las cuatro listas, y la respuesta de cada acción— lleva
  `version` = valor del contador **leído en la misma instantánea que los datos**
  (`REPEATABLE READ, READ ONLY`, contador primero). Cada fila y cada lote de esa carga
  heredan esa versión: así se materializa la «versión por entidad» que pide el owner.
- **Por qué es exacta**: el contador se incrementa bajo bloqueo al confirmar, así que su orden
  es el orden de confirmación. Una lectura con versión V ve **todas** las transacciones ≤ V
  de ese usuario y **ninguna** posterior. Dos cargas con la misma versión describen el mismo
  estado de sus descargas (con la salvedad del §8).
- **Por qué no una columna por entidad ni una secuencia global** (alternativas descartadas):
  la fila es una proyección de varias tablas; el máximo de contadores independientes no es
  monótono cuando cambia la entidad que domina, y `nextval` se asigna al escribir, no al
  confirmar, así que dos cargas distintas podrían salir con la misma versión justo en la
  carrera de cancelar. Un contador por job compartido revelaría además, por sus saltos, que
  otro usuario actuó sobre él (D-83). El contador por usuario sólo cuenta lo suyo.
- **Regla del cliente**: por clave de fila y por lote guarda la versión mayor vista; aplica
  una carga si `version >= guardada` y la descarta si es menor. Igual se acepta porque lo
  único que el contador no cubre es la disponibilidad de una pista que el usuario no pidió
  (§8), y con `>` estricto una fila podría quedarse para siempre en `not_available`.
- **Tras una acción**: su respuesta lleva la versión leída **después** del `COMMIT`, que es ≥
  la que la acción provocó; cualquier lectura que salió antes y ve el estado viejo lleva una
  versión menor y se descarta. **La regla «manda la respuesta de la acción» sale de la
  versión**: las épocas de cliente de M14 se retiran.
- **Progreso**: se ordena por `(attempt, seq)` dentro de una fila `downloading` del mismo
  `job_id`; un cambio de estado lo reinicia. Un tick de una fila que el cliente no tiene en
  `downloading` se ignora.

### 5. Progreso y reinicio de la API

`GET /me/downloads` y las listas sirven el progreso de la memoria de la API si tiene un punto
del intento actual, y si no, el de la fila (el último escrito en un cambio de estado). Tras
reiniciar la API la memoria está vacía: la fila muestra el último valor persistido o
indeterminado, y el siguiente tick (≤ 0,5 s si descarga) lo repone. Sin `total` no hay
porcentaje (D-37): indeterminado.

### 6. Aislamiento

Las filas salen de la misma proyección enmascarada que el REST (D-83): un usuario sólo ve las
suyas, un job compartido sólo llega a sus solicitantes con solicitud propia viva, nada lleva
`requested_by` ni número de solicitantes. El payload interno de `NOTIFY` lleva `user_id` y
**nunca se reenvía**: el filtrado ocurre en el proceso antes de escribir en ningún socket. El
progreso se entrega por pertenencia de fila propia `downloading`, lo que además cierra el
resto de §27.8 «el que pausa sigue viendo el progreso del job compartido».

### 7. Sondeo de respaldo y retirada del de M14

- **Con stream abierto**: una relectura de las pantallas visibles cada **30 s** y al volver a
  primer plano, sometida a la regla de versión.
- **Sin stream** (antes de la primera conexión, `503`, error repetido): **2 s** mientras haya
  alguna fila en vuelo y **4 s** si no, sólo con una pantalla de descargas visible; se
  reintenta el stream con el backoff del §1 y se vuelve a 30 s al reconectar.
- Se retiran `kLivePollInterval`, `kAlbumPollInterval`, `pollRampUpDelay`, las épocas por
  controlador y la reconciliación de fin de lote de QF5/QF5b. Un único almacén de
  sincronización alimenta Downloads, el badge y las cuatro listas.

### 8. Límites aceptados

- Una pista que el usuario **no** pidió y pasa a `available` no incrementa su contador: la
  lista lo verá en su siguiente lectura, y con `>=` el orden de llegada decide entre dos
  lecturas de la misma versión. Sólo afecta a la transición `not_available → available`,
  que es monótona en la práctica, y la siguiente lectura la cura. Para los **solicitantes**
  no hay hueco siempre que el asset y el estado terminal del job se escriban en la misma
  transacción (a verificar en la pieza S1).
- La comparación por usuario cuesta una lectura de `view=rows` por usuario sucio cada
  250 ms como mucho. Con un job a la vez (hasta M15) son ~4 lecturas por segundo en el peor
  caso; se revisa si una instancia real lo mide caro.

### 9. Móvil

En segundo plano (`shouldPausePolling` de `polling_lifecycle.dart`) se cierra el stream y se
para el sondeo; al volver se reabre y llega una foto. Sin servicio en primer plano ni push
(D-75).

### 10. Una sola réplica de `api`

**Se mantiene**, pero ya no por el canal: el `NOTIFY` llega a todos los procesos que escuchan,
cada proceso guarda su progreso y compara por usuario por su cuenta, y la versión sale de la
base. La restricción sigue sólo por el estado en memoria del drenador
(`docs/improvements.md` §27.1). Cada réplica futura suma una conexión `LISTEN` al límite de
PostgreSQL.

## Consequences

**Positivas**: un mecanismo de orden para todo (versión), sin outbox ni historial; ningún
escritor puede olvidarse de avisar; el progreso deja de escribir en la base; se borran cinco
variantes de sondeo con épocas.

**Negativas**: triggers diferidos (lógica en la base, a probar con integración por cada
tabla); un candado global (clave 10) y una fila caliente por usuario en la fase de `COMMIT`;
dos caminos (stream y sondeo) que probar; una conexión de PostgreSQL más por proceso `api`.

## Enmiendas

**ADR-0009 (2026-10-20, D-223, este ADR):** §1, el modo degradado pasa a 30 s con canal y
2-4 s sin él (sustituye 10 s / 60 s y la rampa de M13). §4–§6, **sin outbox `user_event` ni
reproducción por `Last-Event-ID` en v1**: cada conexión recibe foto; `hello.resume` siempre
equivale a `resync_required`; el fan-out es el del §2-§3 de este ADR. §3, revalidación de
sesión cada 30 s (no «menos de un segundo») y TTL = vida del access, tope 60 min. §9, los
eventos de descarga de v1 son `downloads.snapshot`, `downloads.changed` y
`download.progress` (sustituyen `download.state_changed`, `download.request_closed`,
`bulk_download.*`); el resto del catálogo sigue vigente como diseño. §2 y §7 no cambian.

**ADR-0005 §11 (2026-10-20, D-224):** el progreso no se escribe en la fila por tick: viaja por
`NOTIFY melora_progress` y vive en memoria de la API; la fila guarda los bytes sólo en los
cambios de estado. Se registra la **clave advisory 10** (contadores de versión, ADR-0027 §2).
El paso 8 de §5 («`NOTIFY` para despertar a un worker») sigue sin implementarse y no forma
parte de M19: el aviso `melora_downloads` lo cubriría si se quisiera.

**ADR-0011 (2026-10-20):** campo aditivo **`version`** (entero) en la raíz de
`GET /me/downloads`, `GET /me/bulk-downloads[/{id}]`, los `GET` de playlist, álbum, Liked y
álbum externo, y las respuestas de `POST` de descarga, cancelación, lote, cancelación de lote,
elección y reintento. **No es el `revision` de §3** (concurrencia optimista con `If-Match`):
`version` ordena lecturas y no se acepta en `If-Match`. El `bulk.revision` (hoy `null`)
**sigue reservado** para el `If-Match` del reordenado de M15 (§10.8); M19 lo deja `null` y
`version` no lo sustituye.

## Validation / revisit trigger

Se revisa si: una prueba encuentra una lectura vieja aplicada sobre una más nueva; un
escritor cambia estado visible sin incrementar el contador; el `COMMIT` del worker espera de
forma medible por la clave 10 o el contador; aparece un interbloqueo en el `COMMIT`; los
clientes pasan más tiempo en sondeo que con stream tras proxies reales; o hacen falta varias
réplicas de `api`.
