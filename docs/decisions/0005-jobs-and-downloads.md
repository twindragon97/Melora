# ADR-0005: Arquitectura de trabajos de adquisición y descargas

- Status: Accepted
- Date: 2026-09-12
- **Revisión 2026-09-16 (D-88, D-94):** purgas de reconciliación idempotentes y ejecutables sin worker, y exclusión del planificador de las solicitudes de un usuario desactivado.
- **Revisión 2026-09-15 (alineación con ADR-0011):** `CANCELLED` deja de ser un valor de la proyección por pista del §16.1 y pasa a proyectarse como `NOT_AVAILABLE`, porque D-82 fija siete estados por pista. Se conserva como estado de `BulkDownloadItem` y como contador del resumen agregado.
- **Revisión 2026-09-12:** incorpora **D-56** (fair scheduling por usuario; el owner **rechaza** las tres opciones que planteaba la versión anterior del §5 y exige documentar el **algoritmo concreto** antes de implementar), **D-57** (límite de solicitudes activas por usuario configurable en servidor, y acción "Pause my downloads" que solo afecta a las solicitudes propias) y **D-58** (retención de la atribución: **30 días** configurables por el Owner, que **sustituyen a los 90 días** propuestos). Secciones afectadas: §4, §5 (reescrita), §6, §7, §12, §13, §14 y "Qué queda abierto".
- **Revisión de consistencia 2026-09-12 (previa al Architecture Gate):** corrige que **el planificador de equidad no estaba especificado para `worker = 1..N`**. Tres correcciones: (1) se documenta la **semántica real de `LIMIT 1 … FOR UPDATE SKIP LOCKED`** en PostgreSQL y por qué el bucle de reintento con conjunto de exclusión es **obligatorio** y no una optimización (§5.2, reescrita); (2) se **cierra la carrera que permitía a un solo usuario ocupar todos los slots** bajo concurrencia, porque el cobro al reloj virtual solo es visible tras el commit —se adopta **serialización de la decisión de planificación con advisory lock** más un **tope de slots simultáneos por usuario** (§5.9 y §5.10, nuevas; §13 rectificado); (3) se **especifica el nivel de aislamiento** (`READ COMMITTED`), qué garantiza y qué no (§5.9). Se añade el §15 con los invariantes que **exigen pruebas de concurrencia reales**. Secciones afectadas: §5.2, §5.3, §5.4, §5.7, §9, §12, §13, §15 (nueva), *Consequences*, "Qué queda abierto" y *Validation*.
- **Revisión de consistencia 2026-09-12 (D-82, listas de canciones y descarga en lote):** el owner fija el principio **`TrackList → BulkDownloadRequest → relaciones de solicitud por pista → DownloadJobs compartidos`**, con **prohibición expresa de motores de descarga por pantalla**. Se añade el **§16** con el modelo de lote, el **estado de adquisición por pista** visible para el usuario (con `FAILED` y `NEEDS_PICK` como cosas distintas), la semántica idempotente de "Download all", la **consolidación de prioridades con lotes solapados** y el progreso agregado. Correcciones estructurales que esta revisión hace en el resto del ADR, porque el modelo anterior **no las soportaba**: (1) `job_requester.requester_rank` —un único rango por `(usuario, job)`— **deja de ser autoritativo** y se sustituye por `effective_rank`, **derivado** de las relaciones de lote activas del usuario (§1, §4, §5.2, §5.2.3, §16.6); (2) la cuota de D-57 se aclara para que **no** actúe como un límite encubierto al tamaño del lote (§5.7, §16.7); (3) la cancelación pasa a ser **por relación de lote**, no solo por job (§7, §16.11); (4) `ensurePlayable` recibe contexto de lote y una política explícita ante jobs `failed` (§3); (5) §13 se reescribe porque confundía "masiva" con "automática". Secciones afectadas: §1, §2, §3, §4, §5.2, §5.2.3, §5.7, §5.8, §7, §9, §11, §13, §14, §15, **§16 (nueva)**, *Rationale*, *Consequences*, "Qué queda abierto" y *Validation*.
- **Revisión de consistencia 2026-09-15 (D-83, D-84; revisión final del Architecture Gate):** (1) **enmascaramiento del estado global de adquisición** (D-83): en la proyección por pista del §16.1, `MATCHING`, `NEEDS_PICK`, `QUEUED` y `DOWNLOADING` **exigen relación propia** del usuario autenticado, con precedencia explícita (sin relación propia y sin audio ⇒ `NOT_AVAILABLE`, aunque haya un job en vuelo para otros); los contadores y el estado agregado del lote (§16.10) se calculan **sobre esa proyección enmascarada**, nunca sobre el estado global; §3, §5.8, §10, §16.3 y §16.4 se alinean con esa regla; (2) **pipeline único e idempotente `EnsureAvailability`** (D-84.8): el §3 nombra sus etapas y la idempotencia de cada una, y fija que su firma es **la única canónica** (ADR-0001 §8 deja de tener pseudocódigo propio); la comprobación de la pool pasa a ir **antes** que la cuota, como exigían el orden de etapas y §16.4; (3) **borrado de usuario** (D-84.9) precisado en §14: jobs compartidos que continúan, diferidas borradas, sin referencias colgantes ni jobs huérfanos. Secciones afectadas: §3, §5.8, §10, §14, §16.1, §16.3, §16.4, §16.10 y "Qué queda abierto".
- **Revisión 2026-10-14 (D-142):** un resultado externo de la búsqueda obtiene su `track_id` confirmado en un paso previo idempotente (`materializeSearchResult`) antes de `ensurePlayable`, así que §3 E1 y la regla de admisión no cambian y «Qué queda abierto» 14 queda cerrado para ese camino; ver ADR-0020.
- Cierra: el **modelo de job en detalle** (estados, prioridades, reintentos, cancelación, progreso y persistencia) que ADR-0003 y ADR-0004 dejaron abierto, **y el modelo de descarga en lote de D-82**.
- Decisiones vinculantes que lo condicionan: **D-02** (descargar es función central; comprobar la pool antes de descargar), **D-03** (pool global frente a biblioteca privada), **D-05/D-24** (permisos validados en cada petición), **D-09** (confirmación explícita; si ya se descarga, se muestra el progreso sin crear otro job), **D-16** (`AudioSource` admite fuentes futuras), **D-23** (rate limiting), **D-31** (la casilla de importación es la única descarga masiva automática), **D-33** ("Needs your pick" sin bloquear el resto), **D-34** (cola global, visibilidad por solicitante), **D-35** (control de cola: cancelar y repriorizar lo propio; pausar/reordenar/cancelar globalmente es administrativo), **D-36** (concurrencia y calidad como configuración de servidor), **D-37** (datos técnicos honestos, sin métricas inventadas), **D-39** (se guarda el stream original), **D-45** (atribución solo administrativa), **D-46/D-47** (nada social, novedades personales), **D-55** (PostgreSQL obligatorio; `SKIP LOCKED`), **D-56** (fair scheduling por usuario), **D-57** (límite de solicitudes activas y pausa propia), **D-58** (retención de la atribución), **D-82** (TrackList, lote y estado por pista), **D-83** (estado global de adquisición ≠ estado visible para el usuario), **D-84** (pipeline `EnsureAvailability`, borrado de usuario, Scheduler Concurrency Gate).
- Depende de: ADR-0001 (identidad canónica, transición candidato → mapeo confirmado y clave de convergencia), ADR-0002 (`AudioSource`, taxonomía de errores), ADR-0003 (`melora-api` + `melora-worker`, frontera 12: sin motores por pantalla), ADR-0004 (PostgreSQL, `SKIP LOCKED`, layout de medios).
- **Nota de numeración:** ADR-0003 §"Qué queda abierto" anticipaba este contenido como "ADR-0008" y el stack web como "ADR-0005". El owner ha fijado la numeración definitiva (D-62): **este documento es el modelo de jobs**; streaming, tiempo real, framework web y contrato de API se numeran a partir de ADR-0008. Las referencias cruzadas de ADR-0003/0004 deben leerse con esta corrección.

## Context

La adquisición es la única parte de Melora con trabajo largo, hostil y compartido entre usuarios. El owner exige un comportamiento concreto que Downtify no tiene en absoluto (`downtify-map.md` §7: cola en memoria, sin cancelación, sin reintentos, perdida al reiniciar, progreso difundido a todos los clientes sin autenticación):

1. Varios usuarios pueden pedir la misma canción y **no** deben producirse dos descargas (D-09, D-34).
2. Un job pertenece a la instancia, pero cada usuario solo ve **sus** solicitudes y no sabe quién más espera (D-34, D-46).
3. Debe haber prioridad de usuario, prioridad administrativa global, pausa y reanudación, reintentos, "Needs your pick", errores legibles y progreso (D-33, D-35, CAP-041/046/048/050/051).
4. Todo debe **sobrevivir a un reinicio de MeloraServer** y a la muerte de un worker.
5. La atribución existe, pero solo para administradores y solo en el módulo de adquisición (D-45, frontera 3 de ADR-0003), y **no es permanente** (D-58).
6. **Ningún usuario puede monopolizar la cola** (D-56, D-57). Esto es un requisito de producto sobre la convivencia en una instancia compartida, no una optimización.
7. **Toda lista de canciones del producto se descarga con el mismo mecanismo** (D-82). La UI real no tiene una "pantalla de descargas" y varias pantallas que descargan a su manera: tiene listas, y cada lista ofrece lo mismo. Esto es un requisito de arquitectura, no de UI.

El modelo conceptual lo fija el owner: **`TrackIdentity` → un único `DownloadJob` → varios `Requester`** (D-34, D-35, reafirmado por D-56), y **`TrackList` → `BulkDownloadRequest` → relaciones por pista → esos mismos jobs compartidos** (D-82). Este ADR lo convierte en estados, invariantes y protocolo.

**Marco de ejecución que la revisión de consistencia hace explícito:** ADR-0003 despliega **`melora-worker` 1..N** y ADR-0004 fija PostgreSQL. Por tanto el planificador de este ADR **no** es un algoritmo de proceso único: es un algoritmo distribuido cuya única memoria compartida es la base de datos. Toda garantía del §5 debe sostenerse **igual con un worker de 4 slots que con cuatro workers de 1 slot**, y debe demostrarse bajo contención real (§15), no razonando sobre una ejecución secuencial.

## Options considered

### A. Sustrato de la cola

1. **Cola en memoria dentro del API** (modelo Downtify). Rechazada: contradice ADR-0003 y el requisito 4; ya está descartada.
2. **Redis + un runner de tareas** (RQ/Arq/Celery). Evaluada en serio porque es el reflejo habitual. Rechazada:
   - El estado autoritativo (solicitantes, atribución, intentos, progreso, retención) tiene que vivir en PostgreSQL de todas formas, porque es estado de negocio y de privacidad. Con Redis habría **dos fuentes de verdad** que hay que reconciliar tras cada caída, que es justamente el fallo que queremos eliminar.
   - Redis no persiste con las mismas garantías por defecto; una cola "durable" en Redis exige AOF y cuidado operativo adicional en casa de alguien que se autohospeda.
   - Añade un cuarto servicio al `docker compose` de ADR-0004 sin resolver ningún problema que Postgres no resuelva.
   - **Perfil de carga real:** una instancia doméstica genera del orden de decenas a pocos miles de jobs al día; una importación grande de 500 pistas crea 500 filas de golpe, pero el ritmo de *claim* está limitado por la concurrencia configurada (D-36, valor de arranque 2–4). Es decir, el sistema necesita **menos de un claim por segundo** en régimen normal. `SELECT … FOR UPDATE SKIP LOCKED` sostiene varios órdenes de magnitud más.
3. **Broker AMQP** (RabbitMQ). Rechazada por los mismos motivos y con más coste operativo.
4. **Elegida: cola persistente en PostgreSQL** (ya decidida en ADR-0004 y confirmada por D-55), con workers persistentes, reclamación atómica con `SKIP LOCKED`, *lease* con heartbeat y despertar por `LISTEN/NOTIFY` con sondeo de respaldo.

**Conclusión explícita para el owner:** no se añade Redis ni ningún broker. El scheduler justo del §5 tampoco lo necesita: su estado son dos columnas en una tabla pequeña. Se revisa solo si se mide contención real (ver *Validation*).

### B. Relación job ↔ solicitantes

1. Un job por usuario y deduplicación del fichero al final. Rechazada: descarga N veces lo mismo, contradice D-02/D-09 y desperdicia la única superficie frágil (YouTube Music).
2. Un job global sin atribución. Rechazada: imposible cumplir D-34 (cada uno ve lo suyo), D-35 (cancelar lo propio) ni D-45 (atribución administrativa).
3. **Elegida:** un job por `(track_id, variant_key)` activo, con N filas de solicitante que portan la atribución, la prioridad y la visibilidad. **D-56 la reafirma explícitamente:** aunque el planificador sea justo por usuario, **sigue habiendo un único `DownloadJob` por track**. **D-82 la reafirma otra vez y añade una capa por encima**, no una alternativa: el lote agrupa solicitudes, nunca sustituye al job compartido (§16).

### C. Cómo se representa una descarga masiva (D-82)

1. **Un job "de playlist" que descarga N pistas.** Rechazada por el owner y por incompatibilidad estructural: un job monolítico no puede compartirse entre usuarios que pidieron listas distintas, no puede deduplicar pista a pista, no puede fallar parcialmente sin fallar entero y no tiene estado por pista. Es el modelo de Downtify y es justo lo que rompe D-02/D-09/D-53.
2. **Un motor por pantalla** (`PlaylistDownloadEngine`, `AlbumDownloadEngine`, …). **Prohibida explícitamente por D-82** y por la frontera 12 de ADR-0003: cada motor traería su cola, su orden y su criterio de deduplicación, y las garantías globales dejarían de existir.
3. **Elegida: `BulkDownloadRequest` como agrupador de solicitudes**, sin ejecución propia. El lote no descarga nada: crea relaciones por pista que convergen con los jobs compartidos del modelo B. Toda pantalla con una lista de pistas usa el mismo camino.

## Decision

### 1. Modelo conceptual y de datos

```
Track (ADR-0001)  --1:0..1-->  AcquisitionJob (activo)  --1:N-->  JobRequester --> User
                                      |                                 ^
                                      +--1:N--> JobAttempt   (historia de intentos)
                                      +--1:N--> JobEvent     (progreso y transiciones)
                                      +--0:1--> SourceSelection (candidato elegido / pick pendiente)
                                                                        |
User --1:N--> BulkDownloadRequest --1:N--> BulkDownloadItem -------------+   (D-82, §16)
User --1:1--> UserSchedulerState   (reloj virtual de equidad, §5)
```

`AcquisitionJob` (tabla `acquisition_job`, módulo Acquisition):
`id`, `track_id`, `variant_key`, `state`, `phase`, `admin_priority` (nullable), `attempts`, `next_attempt_at`, `locked_by`, `lease_expires_at`, `cancel_requested`, `bytes_done`, `bytes_total` (nullable), `progress_updated_at`, `failure_class`, `failure_reason` (texto legible, sin secretos), `created_at`, `first_eligible_at`, `terminal_at`, `resulting_asset_id` (nullable).

> **Cambio 2026-09-12 (D-56):** desaparece `priority_effective` como columna derivada de "una función de agregación por elegir". Ya no hay tal función: la prioridad global **no** se agrega desde los solicitantes (eso es justamente lo que el owner rechaza). Se sustituye por `first_eligible_at` (para la regla antiinanición del §5.6) y por el estado de equidad por usuario descrito en §5.

`JobRequester` (tabla `job_requester`): `job_id`, `user_id`, `origin`, `eff_local_rank`, `eff_bulk_created_at`, `eff_bulk_id`, `state` (`active` | `paused` | `cancelled` | ~~`fulfilled`~~, ver la nota de M13 más abajo), `requested_at`, `resolved_at`. **Aquí y solo aquí vive la atribución de D-45**, con la retención de D-58 (§14). Único parcial `(job_id, user_id)` con `state IN ('active','paused')`. Representa **el interés global del usuario en ese job**, sea cual sea el número de listas desde las que lo pidió.


> **Cambio 2026-10-11 (M13): `fulfilled` retirado del enum, conservado en el esquema.** `RequesterState.FULFILLED` estaba definido y **nadie lo escribía nunca**: al publicar un job, el solicitante se quedaba `active` para siempre. Eso tenía dos síntomas medidos, los dos de la misma forma —el servidor afirmando algo que no era—: `GET /me/downloads` listaba descargas terminadas de forma indefinida, y `mark_requester_cancelled` «cancelaba» con éxito una descarga ya en la pool.
>
> Los dos están tapados filtrando por el estado del **job** (`list_own_downloads` excluye los terminales; `mark_requester_cancelled` excluye `available` —sólo ése: cancelar un `failed` es lo que limpia el «te falló antes» de §5.6). El valor se retiró del enum de dominio en vez de escribirlo, porque escribirlo de verdad exigía repasar las seis consultas que distinguen vivo de cerrado.
>
> **El `CHECK` de la migración `0016` conserva `'fulfilled'`**, y es correcto: AT-11 exige que todo valor que el código produce esté en el esquema, nunca lo contrario. Una fila con ese estado no rompería nada —la única conversión al enum filtra antes por `('active','paused')`— y se leería como «no viva» en todas partes.
>
> **Y no se cierra desde el worker.** La versión inicial de esta corrección decía que hacía falta la transacción de publicación del worker; la auditoría de M13 lo desmintió: la migración `0016` no le concede ningún privilegio sobre `job_requester` —la atribución es dato privado— y ADR-0003 frontera 7 lo prohíbe. Si algún día se cierra, es desde el lado de la API.
> **Cambio 2026-09-12 (D-82): `requester_rank` desaparece como columna escribible.** La versión anterior asumía **un rango por `(usuario, job)`**, y con lotes solapados eso deja de ser cierto: la misma pista puede ocupar la posición 3 de una playlist y la 40 de otra, del mismo usuario. El rango pasa a ser **derivado** de las relaciones de lote activas, materializado en la tupla ordenable `effective_rank = (eff_local_rank ASC, eff_bulk_created_at DESC, eff_bulk_id ASC)` y **recalculado**, nunca sobrescrito con un valor del cliente. La derivación está en §16.6. Lo que el cliente escribe al arrastrar es la **posición dentro de un lote**, no el rango global.

`origin` ∈ `play_confirm` (D-09) · `explicit_download` · `download_all` (CAP-058) · `playlist_import` (D-31, única vía masiva automática) · `admin`. Es una etiqueta de procedencia heredada del lote (`BulkDownloadRequest.source_kind`), **nunca una rama de comportamiento** (ADR-0003 frontera 12). Ver las «Enmiendas de M14» (§16.2 en adelante) para cómo M14 hereda `origin` del lote y gana `external_album` como `source_kind`.

`BulkDownloadRequest` y `BulkDownloadItem` (D-82): definidos en **§16.2**. Son tablas de Acquisition y son **estado privado del usuario**.

`UserSchedulerState` (tabla `user_scheduler_state`, **nueva**, D-56): `user_id`, `virtual_time` (numérico, monótono no decreciente), `weight` (por defecto 1, ajustable por un administrador), `last_served_at`, `updated_at`. Es estado **técnico de planificación**, no historial de actividad: no dice qué pidió nadie ni cuándo, solo cuánto servicio ha consumido su cuota. Se borra con el usuario (D-24).

`JobAttempt`: `job_id`, `attempt_no`, `worker_id`, `started_at`, `ended_at`, `source_ref` usado, `error_class`, `error_detail` (redactado), `bytes_done`.

`JobEvent`: append-only, acotado; transiciones y muestreo de progreso para auditoría y reconstrucción del historial de una descarga.

**Invariantes de base de datos** (ADR-0004 §5, aquí precisadas):
- Índice único parcial sobre `(track_id, variant_key)` para estados **no terminales** ⇒ convergencia estructural, no una comprobación de código. **Es la garantía de "un único `DownloadJob`" que D-56 y D-82 exigen mantener**, también cuando la pista aparece en varios lotes a la vez.
- `job_requester` único activo por `(job_id, user_id)` ⇒ pedir dos veces no duplica la atribución, **y pedir la misma pista desde dos listas distintas tampoco** (D-82).
- `bulk_download_item` único por `(bulk_id, track_id, variant_key)` ⇒ pulsar "Download all" N veces sobre la misma lista no duplica relaciones (§16.4).
- Un job sin ningún `job_requester` activo o pausado no puede estar en un estado ejecutable (comprobación de reconciliación).
- Ninguna tabla de Catalog o Media referencia `job_requester` **ni `bulk_download_*`** (frontera 3 de ADR-0003).
- `user_scheduler_state` **no** referencia jobs ni tracks: no puede convertirse en un historial encubierto.

### 2. Máquina de estados

Se conserva la secuencia canónica de `server.md` y ADR-0004 y se añaden dos estados **aparcados** (no terminales) que el owner exige funcionalmente (pausa y "Needs your pick") y que aquellas fuentes no enumeraban. Es una extensión aditiva, no una contradicción.

> **Precisión D-82 (2026-09-12):** esta es la máquina de estados **del job**, que es un objeto de instancia compartido. **No es lo que ve el usuario en una fila de una lista.** El estado por pista que ve el usuario es una proyección distinta, con sus propias acciones, y está en **§16.1**. Confundir ambos es lo que llevaba a exponer `awaiting_pick` y `failed` como si fueran la misma clase de problema.

| Estado | Significado | Reclamable por un worker |
|---|---|---|
| `requested` | Creado. Admisión: permiso `downloads.request`, **cuota del §5.7**, comprobación de la pool, convergencia con un job activo | no |
| `resolving` | Hay identidad (`Track`), falta elegir **qué stream de la fuente** se descarga (`AudioSource.probe`, ADR-0002 §2.2) | sí (trabajo corto) |
| `awaiting_pick` | La selección de fuente es ambigua ⇒ "Needs your pick" a nivel de job. **Aparcado: no consume slot ni bloquea la cola** (D-33) | no |
| `queued` | Listo para ejecutarse cuando `next_attempt_at <= now()` | sí |
| `paused` | Pausa global administrativa, o **todos** sus solicitantes están en pausa (D-57) | no |
| `downloading` | Reclamado, descargando, con lease vivo | (en curso) |
| `validating` | Bytes completos; verificación de duración/codec/hash e ingesta en Media | (en curso) |
| `available` | Terminal correcto: existe `AudioAsset` `available` enlazado (ADR-0001 §7) | no |
| `failed` | Terminal con error: agotados los reintentos o error no reintentable | no |
| `cancelled` | Terminal: sin solicitantes activos o cancelación administrativa | no |

Transiciones permitidas:

```
requested -> resolving -> queued -> downloading -> validating -> available
     |           |           ^  \                        \
     |           v           |   +--> (error reintentable) +--> queued (backoff)
     |      awaiting_pick ---+
     |           |
     +-----------+--------------> cancelled        (cancelación / sin solicitantes)
                 +--------------> failed           (error terminal o pick caducado)
   queued <-> paused                               (pausa global o de TODOS los solicitantes)
```

`phase` (campo aparte, para UI) detalla dentro de `downloading`: `probing`, `fetching`, `postprocessing` (ffmpeg si procede), `ingesting`.

**Los reintentos no son un estado**: un fallo reintentable devuelve el job a `queued` con `attempts += 1` y `next_attempt_at` en el futuro. Así la UI puede mostrar "reintentando en N min" sin un estado extra y la consulta de reclamación es una sola.

### 3. Pipeline único `EnsureAvailability`: creación, convergencia e idempotencia (D-02, D-09, D-34, D-82, D-84)

**Pipeline único (D-84, 2026-09-15).** Toda petición de disponibilidad de audio —la confirmación de reproducción de una pista no disponible (D-09), "Download" sobre una fila, "Download all" (§16.4), la casilla de importación (D-31), el reintento explícito (§8) y la solicitud administrativa— entra por **un único punto de entrada**: el pipeline **`EnsureAvailability`**. Ningún otro camino crea solicitudes, jobs ni picks de fuente, y ninguna pantalla tiene el suyo (ADR-0003 frontera 12). Su operación de entrada es `ensurePlayable` y su **firma canónica, la única válida en toda la arquitectura**, es la de abajo; ADR-0001 §8 remite aquí y no mantiene otra.

```
ensurePlayable(track_id, variant_key, user_id, origin, bulk_id, on_failed)
```

Etapas, en este orden. Cada una es **idempotente**: repetir la entrada con los mismos argumentos no duplica solicitudes, picks de identidad, picks de fuente ni jobs.

| Etapa | Qué hace | Puede aparcar | Por qué repetir no duplica |
|---|---|---|---|
| **E1. Resolver identidad** | Asegura que `(track_id, variant_key)` es un **mapeo confirmado** (ADR-0001 §5.1) y vigente, siguiendo `merged_into_id` / `TrackAlias` (ADR-0001 §9). Un `CandidateMatch` no puede entrar en el pipeline. Si la identidad solo existe como referencia externa, la produce la escalera de ADR-0001 §5, cuyo `NEEDS_PICK` es un **pick de identidad sin job** (§10) | Pick de identidad | Confirmar es idempotente por el único de `ExternalIdentity` (ADR-0001 §5.1). **Cómo entra por esta misma firma una petición que todavía no tiene `track_id`** está abierto ("Qué queda abierto" 14) |
| **E2. Comprobar pool** | `Track.availability = available` ⇒ `ALREADY_IN_POOL` (paso 2 de abajo) | — | Es una lectura: no crea nada |
| **E3. Crear o adjuntar solicitud y job** | Pasos 3–7 de abajo: cuota, política ante `failed`, convergencia con el job activo o creación, relación de lote | — | Únicos parciales `(track_id, variant_key)` sobre jobs no terminales, `(job_id, user_id)` sobre `job_requester` vivo y `(bulk_id, track_id, variant_key)` sobre items (§1) |
| **E4. Pick de fuente si hace falta** | Asíncrona, en el worker: el job en `resolving` pasa a `awaiting_pick` si ningún stream domina (§2, §10) | Pick de fuente | Como máximo una `SourceSelection` por job (§1); gana la primera respuesta, y la elección queda como `ExternalIdentity(matched_manual)`, así que la siguiente vez E1/R0 resuelven sin preguntar |

E1–E3 ocurren **en una transacción**, en este orden:

1. **Autorización**: `downloads.request` (D-35). Sin permiso ⇒ `403`, jamás un job silencioso.
2. **Pool primero** (D-02, etapa E2): si `Track.availability = available` ⇒ `ALREADY_IN_POOL`, sin job, **sin solicitud y sin consumir cuota**; dentro de un lote, el item queda `fulfilled` (§16.4). **No se toca la biblioteca privada del usuario** (D-03, §16.3).
   > **Corrección de orden 2026-09-15 (D-84):** en la versión anterior la cuota iba antes que la pool, así que un usuario en su límite habría recibido un rechazo, o una diferida, por una pista que ya estaba disponible, en contra del §16.4 ("ni consumo de cuota") y del orden de etapas del pipeline. El resto de pasos no cambia; el paso 4 conserva su número.
3. **Cuota** (D-57, §5.7): si el usuario ya está en su límite de solicitudes activas ⇒ para una petición suelta se rechaza con un error explícito y accionable, **nunca** en silencio; **dentro de un lote, la solicitud queda `deferred`** y el lote **no** falla (§5.7, §16.7).
4. **Política ante un job terminal `failed` previo del mismo usuario** (D-82, punto 4): si la relación de lote del usuario para esa pista está en `failed` y `on_failed = skip` (valor **por defecto** en admisión de lote), **no se crea ningún job**: la pista permanece visible como fallida y exige "Try again". Con `on_failed = retry` (reintento explícito del usuario o administrativo) se aplica el §8. **Sin esta regla, "Download all" reintentaría en silencio todo lo que falló, que es exactamente lo que el owner prohíbe**, y además el único parcial no lo impediría, porque no cubre estados terminales.
5. **Convergencia**: `INSERT … ON CONFLICT` contra el único parcial. Si ya hay job activo ⇒ se inserta/reactiva el `job_requester` y se devuelve **ese** job con su progreso (D-09: "se muestra el estado y el progreso, sin crear otra"). **Esto vale igual si hasta ese momento el usuario no veía el job** porque solo lo habían pedido otros (D-83).
6. Si no había job ⇒ se crea en `requested` con el primer solicitante y `first_eligible_at = now()`.
7. Si hay `bulk_id`, se crea o reactiva el `BulkDownloadItem` y se **recalcula** `effective_rank` del par `(usuario, job)` (§16.6).
8. `NOTIFY` para despertar a un worker ocioso.

**Idempotencia observable:** repetir la misma petición devuelve siempre el mismo `job_id` y no añade filas. La clave de convergencia es `(track_id, variant_key)` (ADR-0001 §8), no el título, ni el `videoId`, ni el hash del fichero: dos usuarios que llegan desde caminos distintos a la misma grabación convergen; la versión explicit y la clean **no** convergen nunca. **Con D-82 la idempotencia se extiende al lote**: pulsar "Download all" N veces sobre la misma lista no crea solicitudes, picks ni jobs duplicados (§16.4).

**Lo que el solicitante ve** (D-34): su propia fila (estado, fase, progreso, error, **posición dentro de su propia cola**). **Nunca** el número de solicitantes, su identidad, ni un contador global que permita inferirlos. La vista global con atribución existe solo con `downloads.queue.read` (D-45). Esta regla es la que obliga a que la equidad se exprese como "mi cola avanza", no como "posición global", que sería un canal lateral de actividad ajena.

**Enmascaramiento del estado global (D-83, 2026-09-15).** Quien **no** tiene relación propia con un job no ve **nada** de él: ni que existe, ni su estado, ni su progreso, ni su pick de fuente. Para ese usuario la pista es `NOT_AVAILABLE` con acción **Download** (§16.1). Si la pide, la etapa E3 lo **adjunta** al job existente sin crear otro (paso 5) y, desde ese momento, ve su estado y su progreso reales. `AVAILABLE` sí lo ve todo el mundo (§16.3).

### 4. Prioridad

Tres entradas, con precedencia estricta:

1. `admin_priority` — prioridad global administrativa explícita (D-35 y D-56: "los administradores sí pueden aplicar una prioridad global explícita cuando haga falta"). Domina, **acotada** por la reserva del §5.6. Nullable; `NULL` significa "sin intervención".
2. **Equidad entre usuarios** — el planificador del §5. Sustituye a la antigua `priority_effective` agregada desde los solicitantes.
3. `effective_rank` **dentro** de cada usuario, y `created_at` como desempate final determinista.

`effective_rank` **se persiste siempre** (materializado) y tiene **efecto real**: determina qué job del usuario ocupa su turno (§5.3). Ya no es un dato a la espera de una decisión.

> **Sustitución explícita (2026-09-12, D-56):** la consulta de reclamación de la versión anterior —un `ORDER BY admin_priority DESC NULLS LAST, priority_effective DESC, created_at ASC` sobre toda la cola— **queda sustituida** por el algoritmo del §5. La forma `ORDER BY` puro no puede expresar equidad entre usuarios; era precisamente el inconveniente que la opción B ya anticipaba.
>
> **Sustitución explícita (2026-09-12, D-82):** donde este ADR decía `requester_rank` —**un valor por `(usuario, job)` escrito por el cliente al arrastrar**— ahora dice `effective_rank`, **derivado** de todas las relaciones de lote activas de ese usuario sobre ese job (§16.6). Lo que el usuario arrastra es la posición dentro de **un** lote; el orden relativo de un lote **no** es la cola global y una pista **no** tiene una prioridad absoluta única si pertenece a varios lotes.

### 5. Fair scheduling por usuario (D-56) — DECIDIDO

#### 5.0 Qué decidió el owner y qué sustituye

La versión anterior de esta sección dejaba la decisión abierta con tres opciones (A: máximo de los solicitantes; B: equidad por usuario; C: rango privado sin efecto global) y sugería **C** como interino. **El owner rechaza las tres tal como estaban planteadas** y decide:

- **No** hay prioridad global derivada del máximo pedido por cualquier usuario (opción A): permitiría monopolizar la cola.
- La repriorización **no** puede ser meramente visual y sin efecto real (opción C, e interino sugerido): incumple la expectativa de D-35.
- Se adopta **fair scheduling por usuario**: cada usuario prioriza dentro de **sus propias** solicitudes y un scheduler global mantiene la equidad **entre** usuarios. Es la opción B, pero **el owner exige que este ADR documente el algoritmo concreto antes de implementar**, no solo el principio. Eso es lo que hacen §5.1–§5.10.

La tabla comparativa anterior se conserva como traza de la deliberación, no como opción viva:

| Opción | Regla | Estado |
|---|---|---|
| **A. Máximo de los solicitantes** | `priority_effective = max(requester_rank)` | **Rechazada por el owner (D-56):** un solo usuario podría anteponer todo su catálogo; además la reordenación de uno alteraría el orden que ven los demás, lo que roza la fuga de actividad ajena (D-46/D-47) |
| **B. Equidad por usuario** | rotación entre usuarios con trabajo pendiente, respetando el orden interno del usuario dentro del turno | **Elegida y desarrollada en §5.1–§5.10** |
| **C. Rango privado sin efecto global** | orden global FIFO; el rango solo desempata entre jobs del mismo usuario | **Rechazada por el owner (D-56):** repriorizar sería inerte |

#### 5.1 Algoritmo elegido: virtual-time fair queueing con déficit por usuario

Es la variante de *weighted fair queueing* adaptada a una cola de jobs de larga duración en Postgres. La idea en una frase: **cada usuario tiene un reloj virtual que solo avanza cuando se le sirve trabajo, y siempre se sirve al usuario cuyo reloj va más atrasado.**

Definiciones:

- `V_u` = `user_scheduler_state.virtual_time` del usuario `u`. Monótono no decreciente.
- `w_u` = `user_scheduler_state.weight`, por defecto **1**. Solo un administrador puede cambiarlo; es la única palanca de "este usuario vale más" y queda auditada.
- **Usuario activo** = usuario con al menos un `job_requester` en estado `active` (no `paused`) sobre un job **elegible**.
- **Job elegible** = `state = 'queued'` **y** `next_attempt_at <= now()` **y** al menos un solicitante `active` **y** la instancia no está en pausa global.
- `cost(job)` = coste de servicio que se cobra al servir el job. Modelo por defecto **`job_count`**: `cost = 1`. Modelo alternativo configurable **`bytes`**: se cobra 1 al reclamar y se **reconcilia** al terminar con `cost = max(1, bytes_done / fairness_bytes_reference)`, porque el tamaño no se conoce de antemano. `fairness_cost_model` es configuración de servidor.

#### 5.2 Regla de selección (lo que ejecuta el worker al reclamar un slot)

> **Reescrita en la revisión de consistencia 2026-09-12.** La versión anterior describía los pasos correctos pero **no explicaba por qué el paso 4 (reintentar excluyendo la fila) es obligatorio** ni **cómo se arrastra el conjunto de exclusión**. Un implementador que "simplificara" el bucle produciría un worker **ocioso con trabajo en cola**: el fallo no rompe ningún invariante, no lanza ningún error y solo aparece bajo concurrencia, así que es de los más caros de diagnosticar. La lógica de selección no cambia; se hacen explícitos su semántica SQL, su terminación y su contexto de aislamiento.

La selección ocurre **dentro de la sección serializada del §5.9**. Con esa serialización activa, los pasos 4a–4c de abajo son, en régimen normal, una comprobación defensiva que no llega a iterar; se especifican igualmente porque la corrección no debe depender de que la serialización esté siempre disponible (por ejemplo, durante una migración operativa o si un día se decide relajarla).

En una sola transacción, por cada slot libre:

1. **Reserva administrativa primero.** Si hay jobs elegibles con `admin_priority IS NOT NULL` **y** la cuota de la reserva del §5.6 no está agotada, se toma el de mayor `admin_priority` y, a igualdad, el de menor `created_at`. Estos jobs **no** cobran coste a ningún reloj virtual: son intervención de instancia, no consumo de cuota de nadie.
2. Se construye el **conjunto de cabezas**: para cada usuario activo `u` **que no esté en su tope de slots simultáneos (§5.10)**, su **job cabeza** es el job elegible en el que `u` participa con el menor `effective_rank` —es decir, el menor `(eff_local_rank ASC, eff_bulk_created_at DESC, eff_bulk_id ASC)`, §16.6—; a igualdad, el de menor `requested_at`; a igualdad, el de menor `job_id`. Es decir, **el orden interno del usuario decide qué job lleva su turno** — así "repriorizar lo mío" tiene efecto real y acotado a lo mío, **también cuando lo mío procede de varias listas a la vez**.
3. Se elige la cabeza cuyo **usuario portador** tenga el menor `V_u`. Desempates deterministas y en este orden: menor `V_u` → menor `first_eligible_at` del job → menor `job_id`.
4. Se **bloquea y reclama** esa fila. Si el bloqueo no se obtiene, se **repite desde el paso 2 con la fila añadida al conjunto de exclusión** (§5.2.2).
5. **Cobro:** se aplica el §5.3.

##### 5.2.1 Semántica real de `LIMIT 1 … FOR UPDATE SKIP LOCKED` y por qué el bucle es obligatorio

Dos hechos de PostgreSQL que la versión anterior daba por supuestos y que son **la razón de ser del paso 4**:

1. **`FOR UPDATE` no es compatible con `DISTINCT`.** La consulta conceptual de más abajo usa `DISTINCT ON (user_id)` para construir el conjunto de cabezas; PostgreSQL **rechaza** un `FOR UPDATE` sobre una consulta con `DISTINCT`, y tampoco permite bloquear desde el nivel externo las filas de una tabla que solo aparece dentro de una subconsulta o un `WITH`. Es decir: **la consulta conceptual no es ejecutable tal cual**. La forma real son **dos sentencias**: una de *selección* (calcula el `job_id` elegido, sin bloquear) y otra de *reclamación* (bloquea y actualiza esa fila concreta).
2. **En la sentencia de reclamación, "saltar" significa "cero filas", no "la siguiente".** La reclamación tiene la forma `… WHERE id = $1 AND state = 'queued' AND next_attempt_at <= now() FOR UPDATE SKIP LOCKED`: apunta a **una** fila. Si otro worker la tiene bloqueada, `SKIP LOCKED` la salta y la sentencia devuelve **cero filas**. No hay ninguna "siguiente fila" a la que caer, porque el candidato ya se fijó en la sentencia anterior.

Y aunque se forzase una única sentencia con `ORDER BY … LIMIT 1 FOR UPDATE SKIP LOCKED` sobre la tabla base, **tampoco sería correcto confiar en el salto**: con `LIMIT`, el comportamiento de las filas saltadas depende de la forma del plan (dónde queda el nodo de bloqueo respecto del nodo de límite), y PostgreSQL documenta explícitamente que una consulta con `LIMIT` y cláusula de bloqueo puede devolver menos filas de las que existen. **No es una garantía sobre la que se pueda construir un planificador.**

Consecuencia que hay que escribir sin rodeos: **cero filas no significa "no hay trabajo"; significa "el candidato que yo elegí me lo quitaron"**. Un worker que interprete cero filas como cola vacía y se vaya a dormir se queda **ocioso mientras hay jobs elegibles**, y la instancia parece "lenta" sin que ningún log indique nada. Por eso el bucle **no es opcional**.

##### 5.2.2 Especificación del bucle: conjunto de exclusión, cota y agotamiento

- **Conjunto de exclusión `E`**: lista de `job_id` descartados **en este intento de claim**. Empieza vacío. Cada vez que la reclamación devuelve cero filas, el `job_id` elegido se añade a `E`.
- **Dónde se aplica `E`**: en **el paso 2, dentro del cálculo de las cabezas** (`AND j.id <> ALL($E)`), no solo en la selección final. Es el detalle que hay que decir explícitamente: excluir la cabeza de un usuario **debe hacer que ese usuario presente su siguiente job**, no que el usuario desaparezca de la ronda. Aplicar `E` únicamente en el `ORDER BY … LIMIT 1` exterior produce un sesgo silencioso contra los usuarios cuya cabeza está en disputa.
- **`E` no se persiste jamás** y muere con el intento de claim. Si la transacción se reinicia, `E` se vacía: el estado pudo cambiar y las exclusiones anteriores ya no son información válida.
- **Cota de iteraciones**: `claim_scan_limit`, configuración de servidor, valor de arranque **16**. Cota conceptual suficiente: *(número de usuarios activos) + (slots en vuelo en la instancia)*; nadie puede quitarte más candidatos que filas haya realmente reclamadas en paralelo. El valor configurable existe para que un fallo de razonamiento no se convierta en un bucle infinito.
- **Al agotar la cota**: se **abandona este claim** (no es un error de job, no incrementa `attempts`, no marca nada como fallido), se registra el contador `claim_abandoned` y el worker espera un intervalo corto con jitter (**50–250 ms**) antes de volver a intentarlo desde cero con una transacción nueva. **Nunca** se duerme hasta el siguiente `NOTIFY`: eso reintroduciría exactamente la ociosidad que el bucle evita.
- **Señal operativa**: `claim_abandoned` sostenido (> 1/min) significa contención anómala y es motivo de revisión (ver *Validation*), no ruido a ignorar.

##### 5.2.3 Consulta conceptual

Sigue siendo **conceptual**: describe el orden lógico, no una sentencia ejecutable (ver §5.2.1, hecho 1). Los índices necesarios son `(state, next_attempt_at)` sobre `acquisition_job` y `(user_id, state, eff_local_rank ASC, eff_bulk_created_at DESC, eff_bulk_id ASC)` sobre `job_requester`.

```
-- Sentencia 1: selección (no bloquea)
cabezas := DISTINCT ON (jr.user_id)  j.id, j.first_eligible_at, jr.user_id
           FROM job_requester jr JOIN acquisition_job j ON j.id = jr.job_id
           WHERE jr.state = 'active' AND j.state = 'queued' AND j.next_attempt_at <= now()
             AND j.id <> ALL($E)                      -- conjunto de exclusión (§5.2.2)
             AND jr.user_id <> ALL($usuarios_en_tope)  -- tope por usuario (§5.10)
           ORDER BY jr.user_id,
                    jr.eff_local_rank ASC, jr.eff_bulk_created_at DESC, jr.eff_bulk_id ASC,
                    jr.requested_at ASC, j.id ASC      -- effective_rank (§16.6)

elegido  := cabezas JOIN user_scheduler_state s USING (user_id)
           ORDER BY s.virtual_time ASC, first_eligible_at ASC, id ASC
           LIMIT 1

-- Sentencia 2: reclamación (bloquea una fila concreta; cero filas ⇒ volver al paso 2 con E ∪ {elegido})
UPDATE acquisition_job SET state='downloading', locked_by=$worker, lease_expires_at=now()+$ttl
 WHERE id = $elegido AND state='queued' AND next_attempt_at <= now()
 RETURNING id
```

La sentencia 2 puede escribirse como `SELECT … FOR UPDATE SKIP LOCKED` seguida de `UPDATE`, o directamente como el `UPDATE … WHERE state='queued'` de arriba. Ambas formas son correctas y ambas devuelven **cero filas** cuando otro worker se adelantó (el `UPDATE` porque la condición de estado ya no se cumple, tras la reevaluación de `READ COMMITTED` descrita en §5.9). **La diferencia es que el `UPDATE` condicional espera al bloqueo en vez de saltarlo**, lo que con la serialización del §5.9 no puede ocurrir y sin ella degrada de forma predecible. Se prefiere el `UPDATE` condicional por ser más simple y no depender de la forma del plan.

#### 5.3 Job compartido por varios solicitantes: a quién se le cobra

Es la pregunta que la opción B dejaba sin cerrar. **Decisión: se cobra a TODOS los solicitantes activos del job, no solo al portador del turno.**

Al reclamar el job: para cada `u` con `job_requester.state = 'active'`, `V_u := V_u + cost(job) / w_u`.

Razón, que es de diseño y no de comodidad: si solo se cobrase al portador, cualquiera podría avanzar gratis "colgándose" de jobs que otros ya han pedido —bastaría con pedir siempre lo que la instancia ya tiene en cola para consumir servicio sin gastar cuota—. Cobrando a todos, un job compartido cuenta como servicio recibido por cada uno de los que lo esperaban, que es exactamente lo que ocurre: los N reciben la pista.

Corolarios:
- Un usuario que se **suma** a un job ya en curso (`downloading`) **no** paga: el servicio ya estaba pagado y el cobro ocurre en el momento de la reclamación. Es un caso raro, de importe pequeño y no explotable, porque no puede provocarlo a voluntad.
- Un usuario **pausado** (§6) no es solicitante activo, así que **ni lleva turno ni paga**.
- Un usuario que **cancela** antes de la reclamación no paga.
- **El cobro es por job y por usuario, no por relación de lote** (D-82): tener la misma pista en tres listas **no** triplica el coste ni triplica el servicio, porque hay un solo job y una sola fila `job_requester`.
- Con el modelo `bytes`, la reconciliación al terminar se reparte igual: se aplica a todos los que estaban activos en el momento de la reclamación, registrados en `JobAttempt`.

> **Aviso de visibilidad (revisión 2026-09-12), origen del fallo que corrige el §5.9:** el cobro es una escritura en `user_scheduler_state` y, como cualquier escritura, **solo es visible para otras transacciones después del commit**. Sin ninguna medida adicional, dos workers que seleccionan "a la vez" leen el **mismo** `V_u` sin el cobro del otro y pueden elegir **dos cabezas del mismo usuario** en el mismo instante. No es un caso teórico: es justo lo que pasa cuando `max_parallel_jobs` es 2–4 y llega una importación masiva, es decir, **en el momento de máxima contención, que es cuando D-56 más importa**. Alargar la transacción o "leer más tarde" no lo arregla; lo arregla serializar la decisión (§5.9) y acotar los slots por usuario (§5.10).

#### 5.4 Usuario nuevo, usuario que vuelve: la regla de anclaje

Un reloj virtual que empieza en 0 daría a un usuario nuevo (o a uno que lleva un mes sin pedir nada) un **crédito histórico infinito**: monopolizaría la cola hasta ponerse al día. Es el fallo clásico de este tipo de planificadores y hay que impedirlo explícitamente.

**Regla de anclaje**, aplicada en el instante en que un usuario pasa de inactivo a activo (crea su primera solicitud elegible, o reanuda tras una pausa):

```
V_u := max( V_u_persistido , V_min_activos )
```

donde `V_min_activos` es el menor `virtual_time` entre los usuarios actualmente activos. Si no hay ninguno activo, `V_u` se deja como está y, además, cuando la cola se vacía por completo se **renormalizan** todos los relojes restando el mínimo (evita crecimiento numérico ilimitado y hace que una cola vacía sea un punto de reinicio limpio).

> **Precisión 2026-09-12:** tanto el anclaje como la renormalización **leen un mínimo sobre el conjunto de usuarios activos y escriben en función de él**. Son, por tanto, exactamente la misma clase de operación *leer-decidir-escribir* que la selección, y **deben ejecutarse bajo el mismo advisory lock del §5.9**. Si no, dos anclajes simultáneos (o un anclaje concurrente con una selección) pueden fijar `V_u` a partir de un mínimo obsoleto y regalar cuota. El anclaje ocurre en la transacción de admisión (§3) o de reanudación (§6); la renormalización, en la reconciliación periódica (§9).

Efectos, todos deliberados:
- Un usuario **nuevo** entra **a la par** del que mejor va, no por delante: no puede adelantar a nadie por el simple hecho de existir.
- Un usuario que **vuelve** no arrastra crédito por el tiempo que estuvo ausente: la equidad es sobre el servicio **concurrente**, no sobre el histórico.
- Un usuario que se **fue por delante** (V alto) tampoco es castigado eternamente: en cuanto los demás lo alcanzan, `V_min_activos` sube y todos vuelven a competir en igualdad.
- La regla **nunca baja** un `V_u` por debajo de lo que ya tenía si sigue activo: `max` impide que pausar y reanudar sirva para resetear la cuota. Pausar no rebaja tu reloj (§6).
- **Crear un lote nuevo tampoco ancla nada** (D-82): un usuario ya activo que pulsa "Download all" no vuelve a pasar por la regla, así que abrir listas nuevas no es una forma de rebajar el reloj.

#### 5.5 Por qué no hay inanición dentro del pool justo

Por construcción: `V_u` solo crece cuando se sirve a `u`. Si `u` tiene trabajo pendiente y no se le sirve, su `V_u` se queda quieto mientras los demás suben, así que en un número acotado de reclamaciones `u` pasa a ser el mínimo y es elegido. El tiempo de espera de un usuario con trabajo pendiente está acotado por el número de usuarios activos y sus pesos, **con independencia de cuántas pistas haya pedido cada uno**. Una importación de 2 000 pistas no retrasa al resto más de un turno por reclamación: es exactamente lo que D-56 pide.

Dentro de un usuario, tampoco hay inanición: su `effective_rank` es un **orden total** sobre sus propias solicitudes (§16.6 demuestra que la derivación produce un orden total y determinista incluso con lotes solapados) y cada turno suyo consume su cabeza actual.

> **Alcance real del argumento (2026-09-12):** este razonamiento es válido **siempre que cada decisión de selección observe los cobros de todas las anteriores**. Es cierto trivialmente con un solo selector y **falso** con varios selectores concurrentes sin coordinación (§5.3, aviso de visibilidad). Es decir, §5.5 demuestra la ausencia de inanición **sobre la secuencia de decisiones**, y es el §5.9 el que garantiza que exista tal secuencia con `worker = 1..N`.

#### 5.6 Por qué no hay inanición frente a la prioridad administrativa

La prioridad global administrativa es estricta pero **acotada por una reserva**: como máximo `admin_priority_max_share` de los slots de concurrencia (configuración de servidor, valor de arranque **50 %**, mínimo garantizado al pool justo: **al menos un slot**) pueden estar ocupados por jobs con `admin_priority`. Superada la cuota, el planificador vuelve al paso 2 del §5.2 aunque queden jobs administrativos esperando.

Adicionalmente, una **regla de envejecimiento** garantiza un techo de espera: un job elegible cuyo `first_eligible_at` sea anterior a `now() - max_queue_wait` (configuración, valor de arranque **6 h**) se promueve al frente del pool justo, por delante de la selección por `V_u` y solo por detrás de la reserva administrativa. Es una red de seguridad frente a errores de configuración de pesos, no el mecanismo normal.

La cuota de la reserva se evalúa **contando los jobs administrativos en curso** (`downloading`/`validating`) en el momento de la selección, igual que el tope del §5.10, y por tanto es fiable por el mismo motivo: se lee dentro de la sección serializada, después de que los claims anteriores hayan confirmado.

#### 5.7 Límite de solicitudes activas por usuario (D-57)

**Configurable a nivel de servidor. No hay ningún valor rígido en código.** El ajuste es `max_active_requests_per_user`; la configuración distingue cuatro conjuntos que **no** deben confundirse:

| Conjunto | Definición | ¿Cuenta para el límite? |
|---|---|---|
| **Activas** | `job_requester.state = 'active'` sobre un job en `requested`, `resolving`, `queued`, `downloading` o `validating` | **Sí** |
| **En cola** | subconjunto de las activas cuyo job está en `queued` (o `awaiting_pick`/`paused`, que están aparcados) | Sí, son activas |
| **Diferidas** (D-82, §16.7) | `bulk_download_item.state = 'deferred'`: el lote las registró pero **todavía no existe** su fila `job_requester` | **No.** No hay fila, no hay job y no se ha consumido nada. Se admiten solas al liberarse huecos |
| **Históricas** | `job_requester.state = 'cancelled'`, **o job terminal** | **No.** Descargar mucho a lo largo del tiempo no consume cupo |

> La fila de arriba decía `IN ('fulfilled','cancelled')`. Tras retirar
> `fulfilled` (nota de M13 en §4), **lo que hace el trabajo es «o job
> terminal»**, que ya estaba escrito y ya estaba implementado:
> `count_active_requests` une contra `acquisition_job` y excluye los
> terminales desde antes de M13. Por eso un solicitante `active` perpetuo
> sobre una descarga acabada **no consume cupo** — comprobado al auditar.

Comportamiento al alcanzar el límite:
- Petición individual ⇒ rechazo explícito con motivo y con el número de huecos libres. Nunca un job silencioso, nunca un descarte mudo.
- **Cualquier lote** (D-82) —"Download all" sobre una playlist, un álbum, un mix, liked songs, una lista de artista o unos resultados de búsqueda— **y la importación masiva** (D-31, única vía masiva **automática**): **no se rechaza el lote ni se recorta**. Las pistas que exceden el límite quedan como **diferidas** del propio usuario y se admiten automáticamente conforme sus activas terminan, **en el orden del `effective_rank`** (§16.6), de modo que el orden que el usuario ve se respeta también al drenar. El lote se registra entero; lo que se regula es el ritmo de adquisición. Esto es coherente con D-53 (una lista no falla entera por un problema parcial).
  > **Corrección explícita 2026-09-12 (D-82, punto 7):** la versión anterior solo contemplaba el diferimiento para `playlist_import`, de modo que un "Download all" de 500 pistas con la cuota en 50 habría sido **rechazado o recortado**, convirtiendo `max_active_requests_per_user` en el "máximo 50 por Download all" que el owner **prohíbe**. Queda claro: **la cuota cuenta solicitudes activas, nunca el tamaño del lote**, y el excedente **se difiere, no falla**. Un lote de 500 con 2 descargas activas, 48 en cola y 450 diferidas es un estado **normal y correcto**.
- **Drenaje de diferidas:** se intenta (a) al cerrarse cada job del usuario, (b) al cancelar el usuario algo y (c) periódicamente desde el scheduler de `melora-worker` (ADR-0003 §1), siempre bajo el advisory lock por usuario. Un fallo del disparador (a) nunca deja un lote colgado, porque (c) lo recoge.
- El límite es una **cuota de admisión**, complementaria del planificador: el planificador garantiza que nadie monopolice el **servicio**; el límite evita además que nadie monopolice la **tabla** y el margen operativo.
- Un administrador puede elevar el límite de un usuario concreto; queda auditado.

> **Precisión de concurrencia 2026-09-12:** la comprobación de cuota es *contar-comparar-insertar*, y con `READ COMMITTED` dos peticiones simultáneas **del mismo usuario** pueden contar ambas por debajo del límite y superarlo. Para que D-57 sea un límite real y no aproximado, la transacción de admisión toma un **advisory lock por usuario** (`pg_advisory_xact_lock` con clave derivada de `user_id`, espacio de claves del §5.9) antes de contar. Es un bloqueo **por usuario**, no global: dos usuarios distintos no se estorban, y una importación masiva —o un "Download all" grande— serializa consigo misma, que es lo deseable. **El tope del §5.10 es lo que limita los slots; esto limita las filas.** No se confunden.

#### 5.8 Qué ve el usuario

- Su propia cola, ordenada por su `effective_rank`, y su posición **dentro de su cola**.
- Que reordenar un lote tiene efecto inmediato y observable sobre **cuál de sus pistas se descarga a continuación** (§16.5).
- El estado **por pista** dentro de cada lista, con su acción correspondiente (§16.1), y el **progreso agregado** de sus lotes (§16.10).
- **Nunca** la posición global, ni el número de usuarios activos, ni `V_u` de nadie, ni pistas de que un job es compartido (D-34, D-46, D-47). La equidad es una propiedad del sistema, no una información que se publique. **Tampoco ve los lotes de otros**, ni que su pista avanza porque otro la pidió.
- **Nunca que existe un job en vuelo para una pista que él no ha pedido** (D-83): esa pista la ve `NOT_AVAILABLE` con acción Download (§16.1), y solo al pedirla pasa a ver el estado y el progreso del job al que queda adjunto (§3).
- Una explicación honesta cuando su cola no avanza (D-37): "hay otras descargas en curso en esta instancia", sin cuantificar ni identificar a nadie, y "pausado por ti" o "pausado por el administrador" cuando corresponda.
- El tope del §5.10 se explica con el mismo criterio: "ya tienes el máximo de descargas simultáneas de esta instancia en curso", que habla **solo del propio usuario** y no revela nada de los demás. Lo mismo vale para las diferidas: "se irán pidiendo conforme terminen las tuyas".

#### 5.9 Nivel de aislamiento y serialización de la decisión de planificación — NUEVO (2026-09-12)

Esta sección corrige dos omisiones de la versión anterior: **el ADR no mencionaba el nivel de aislamiento en ningún sitio**, y la corrección del algoritmo depende de él.

**(a) Nivel de aislamiento: `READ COMMITTED` (el valor por defecto de PostgreSQL), explícitamente, para todas las transacciones de este ADR.** No se cambia el nivel por defecto de la conexión ni se usa `REPEATABLE READ` o `SERIALIZABLE` en ninguna transacción de adquisición.

Qué **garantiza** `READ COMMITTED` en este algoritmo:
- Cada sentencia ve un snapshot tomado **al inicio de esa sentencia**, y solo datos confirmados. Nunca lee escrituras sucias de otro worker.
- En `SELECT … FOR UPDATE` / `UPDATE`, si la fila objetivo fue modificada y confirmada por otra transacción mientras se esperaba el bloqueo, PostgreSQL **reevalúa la condición `WHERE` sobre la versión nueva** de la fila. Por eso `UPDATE … WHERE id = $1 AND state = 'queued'` **no puede** reclamar un job que otro worker acaba de pasar a `downloading`: devuelve cero filas. **Esta es la garantía que impide la doble reclamación, y no depende del planificador de equidad ni del advisory lock: es la última línea de defensa y debe conservarse siempre.**
- Las escrituras de la propia transacción son visibles para sus sentencias posteriores, lo que hace correcto el bucle de lote del §5.9(c): tras cobrar a un usuario, la siguiente iteración **de la misma transacción** ya ve el `V_u` actualizado.

Qué **no** garantiza:
- **Nada sobre la coherencia entre sentencias.** El conjunto de cabezas y los `V_u` que lee un worker pueden quedar obsoletos antes de que reclame, porque otro worker confirmó entretanto. Es *read-write skew* clásico, y es exactamente el fallo del §5.3: dos workers eligen al mismo usuario porque ninguno vio el cobro del otro.
- **No hay lectura estable ni detección de conflicto.** `SERIALIZABLE` sí detectaría el conflicto, pero **no lo evitaría**: lo convertiría en un error `40001` que obliga igualmente a un bucle de reintento, con menos determinismo y peor diagnóstico. Subir el aislamiento **no es la solución** aquí, y conviene decirlo para que nadie lo intente como parche.
- Nota lateral que justifica no subirlo: la convergencia del §3 usa `INSERT … ON CONFLICT`, que en `READ COMMITTED` espera y resuelve limpiamente, mientras que en `REPEATABLE READ` levantaría errores de serialización. **`READ COMMITTED` es también lo que hace simple la admisión.**

**(b) Decisión: la selección del planificador se serializa con un advisory lock de PostgreSQL.**

Toda transacción que **decida a quién se sirve o que mueva un reloj virtual** toma primero `pg_advisory_xact_lock(<clave del scheduler de adquisición>)`. Esto cubre: la selección/reclamación del §5.2, el anclaje y la renormalización del §5.4, y la reconciliación de relojes del §9. **No** cubre la admisión ordinaria del §3, la creación de un lote ni la reordenación de un lote (§16), que usan su propio lock **por usuario** (§5.7), ni ninguna otra parte del sistema.

Reglas de uso, todas de corrección:
- **`pg_advisory_xact_lock`, nunca el de sesión.** Se libera automáticamente al commit, al rollback y **al morir la conexión**. Un worker que se muera con `kill -9` no puede dejar la cola atascada. Con un lock de sesión sí podría, y sería un fallo de disponibilidad total.
- **El lock se sostiene milisegundos y nunca durante la descarga.** La transacción que lo tiene hace: leer cabezas, elegir, `UPDATE` de una fila, cobrar a N filas de `user_scheduler_state`, commit. Cero E/S de red, cero ffmpeg. **La descarga ocurre fuera de la transacción, después del commit.** Esto es un requisito, no un detalle de implementación.
- **Claves registradas.** La clave del scheduler es distinta de la de migraciones (ADR-0004 §7) y de la de exclusión del scheduler periódico (ADR-0003 §55). Debe existir una tabla de constantes única en el código con todas las claves advisory y su propietario; dos usos que colisionen en la misma clave producen un interbloqueo lógico invisible.
- **Orden de adquisición.** Una transacción que necesite el lock por usuario **y** el del scheduler los toma siempre en el mismo orden (primero usuario, después scheduler). En la práctica ninguna transacción de este ADR necesita los dos, y se prefiere que siga siendo así.
- **Timeout.** `lock_timeout` corto (valor de arranque **5 s**) en esa transacción: si no se obtiene, se abandona el claim como en §5.2.2 y se reintenta con jitter. Nunca una espera indefinida.

**Coste, razonado con el dato que ya establece el §3 de este ADR y que no se reinventa:** el régimen normal es de **menos de un claim por segundo** (concurrencia de arranque 2–4, y cada job dura de segundos a minutos). La transacción de claim son unos pocos milisegundos. Con 1 claim/s y 5 ms de sección crítica, la **utilización del lock es del orden del 0,5 %**, y aun aceptando un orden de magnitud de margen (10 claims/s) seguiría por debajo del 5 %. Dicho con todas las letras: **serializar la decisión de planificación es viable con esta carga, con muchísimo margen, y elimina la clase entera de carreras en lugar de mitigar sus síntomas.** Es la opción recomendada precisamente porque convierte un algoritmo distribuido difícil de razonar en uno secuencial y fácil de probar, al precio de un cuello de botella que esta aplicación nunca va a alcanzar. El techo teórico (del orden de cientos de claims/s) queda dos órdenes de magnitud por encima del umbral que ya activaría la revisión de esta ADR (*Validation*: > 20 claims/s), así que el límite de escala no lo pone el lock. **Un lote grande no cambia este cálculo** (D-82): crear 500 filas es una transacción de admisión, no 500 claims.

Comparación honesta con la alternativa sin serialización (bucle con `SKIP LOCKED` y exclusiones, §5.2.2, sin lock):

| Criterio | F1: solo `SKIP LOCKED` + bucle | F2: advisory lock + bucle residual **(elegida)** |
|---|---|---|
| Doble reclamación del mismo job | Imposible en ambas (`UPDATE … WHERE state='queued'`, §5.9(a)) | Igual |
| Dos slots al mismo usuario por cobro no visible | **Posible**, y más probable cuanto mayor la contención | **Imposible**: las decisiones están totalmente ordenadas |
| Equidad con `worker = N` | Aproximada, degrada justo cuando importa | Idéntica a la de 1 worker |
| Determinismo / reproducibilidad en pruebas | Bajo: fallo dependiente del entrelazado | Alto: la decisión es secuencial y reproducible |
| Punto de serialización | Ninguno | Uno, con ~0,5 % de utilización a carga real |
| Complejidad de código | Menor a primera vista, mayor al razonar la corrección | Una línea de lock; el resto se simplifica |
| Riesgo operativo propio | Ociosidad silenciosa si alguien simplifica el bucle | Colisión de claves advisory (mitigada por registro de claves) y espera si alguien sostuviera el lock durante E/S (prohibido explícitamente) |

Con F2, el bucle del §5.2.2 **se mantiene** como residuo defensivo: bajo el lock no debería iterar nunca (las filas elegibles no pueden estar bloqueadas por otro selector), y si itera es señal de que algo se reclama fuera del camino previsto. Por eso `claim_abandoned` y "iteraciones por claim > 0" son métricas, no curiosidades.

**(c) Lote de slots.** Cuando un worker reclama varios slots a la vez (§13), toma el lock **una vez** y ejecuta el bucle de selección **k veces dentro de la misma transacción**, recalculando cabezas y `V_u` en cada vuelta. Como una transacción ve sus propias escrituras, el cobro de la vuelta *i* condiciona la vuelta *i+1*: **por eso un lote de N slots se reparte de verdad entre N usuarios distintos cuando los hay** (§13). Un worker único con 4 slots y cuatro workers de 1 slot producen la misma asignación. *(Aquí "lote" significa lote de slots del worker; no confundir con el `BulkDownloadRequest` del §16, que es un lote de solicitudes del usuario.)*

#### 5.10 Tope de slots simultáneos por usuario — NUEVO (2026-09-12)

El §13 anterior decía que un lote de N slots **puede** repartirse entre N usuarios; **no garantizaba que debiera**. Con un solo usuario activo, o con un usuario cuyo `V_u` está por debajo del resto, el algoritmo del §5.2 podía asignarle **todos** los slots. Con 2–4 slots eso es "la instancia entera descargando lo de uno", que es literalmente lo que D-56 prohíbe.

**Decisión:** existe un **tope de jobs simultáneos en curso por usuario**, evaluado dentro de la regla de selección.

- Ajuste: `max_concurrent_jobs_per_user`, **configuración de servidor** (D-36, permiso `downloads.settings.manage`), **sin cifra rígida en código**. Si no se fija, el valor efectivo se **deriva** de la concurrencia total: `max(1, floor(slots_totales × per_user_slot_share))`, con `per_user_slot_share` también configurable y valor de arranque **50 %**. Con 1 slot total el tope es 1 y el reparto es temporal, no simultáneo; es una degeneración inevitable y se documenta como tal.
- **Definición de "en curso"**: número de jobs en estado `downloading` o `validating` en los que el usuario figura como solicitante `active`. Se cuenta **dentro de la sentencia de selección** (paso 2 del §5.2, vía `$usuarios_en_tope`), no en una comprobación aparte: un usuario en su tope **no aporta cabeza a la ronda** y por tanto su turno pasa al siguiente `V_u`.
- **Fiabilidad del recuento:** es exacto porque la selección se ejecuta bajo el lock del §5.9, de modo que todo claim anterior ya está confirmado. Sin esa serialización, el recuento tendría el mismo problema de visibilidad que el cobro, y el tope sería tan aproximado como la equidad que pretende proteger. **Los dos mecanismos se sostienen mutuamente y por eso se adoptan juntos.**
- **Relajación por ausencia de competencia:** si al aplicar el tope **no queda ninguna cabeza** de ningún otro usuario, el tope **no se aplica** y el usuario puede ocupar los slots libres. Dejar la instancia ociosa para proteger a un competidor que no existe sería absurdo y el owner no lo ha pedido. El precio: cuando otro usuario aparece, los jobs ya en curso **no se abortan** (nunca se tira trabajo pagado, §6); la convergencia al reparto justo tarda, como mucho, **lo que dure el job en curso más largo**. Ese retraso acotado es el único efecto observable de la relajación y se acepta conscientemente.
- **El tope se aplica igual con 1 worker que con N**, porque es una propiedad de la instancia contada en la base de datos, no un contador en memoria del proceso. Esto es lo que hace que la garantía de D-56 no dependa del despliegue.
- **Los jobs administrativos (§5.6) no cuentan** para el tope de ningún usuario: no son consumo de cuota de nadie, coherente con que tampoco cobran `V_u`.
- Un administrador puede elevar el tope de un usuario concreto; queda auditado, igual que el peso y que la cuota del §5.7.

**Relación entre las tres palancas, para que no se confundan nunca:**

| Palanca | Qué limita | Dónde actúa | Decisión |
|---|---|---|---|
| `max_active_requests_per_user` (§5.7, D-57) | **Filas**: cuántas solicitudes abiertas puede tener a la vez. **Nunca el tamaño de un lote** (§16.7) | Admisión (§3) | D-57, precisada por D-82 |
| `max_concurrent_jobs_per_user` (§5.10) | **Slots**: cuántas descargas suyas corren a la vez | Selección (§5.2) | Esta revisión |
| `V_u` / fair queueing (§5.1–§5.5) | **Turno**: el reparto a lo largo del tiempo | Selección (§5.2) | D-56 |

Las tres son necesarias: la primera evita que uno llene la tabla, la segunda evita que uno ocupe la instancia **ahora**, la tercera evita que uno la ocupe **siempre**. **Ninguna de las tres limita cuántas pistas puede contener una lista** (D-82, §16.7).

### 6. Pausa y reanudación

- **Pausa global (administrativa, D-35, D-57):** ajuste de instancia `queue_paused`. Los workers dejan de reclamar; los jobs en curso **terminan** el intento actual (no se aborta trabajo ya pagado) y no se reclama nada nuevo. Los jobs `queued` se muestran como `paused` de forma derivada; no se reescriben masivamente las filas. **Sigue siendo una operación exclusivamente administrativa.**
- **"Pause my downloads" (D-57) — decidido, ya no pendiente del owner.** Es una acción del propio usuario sobre **sus** solicitudes: pone todas sus filas `job_requester` en `state = 'paused'` (o un subconjunto, si pausa una sola).
  - Un job es ejecutable si tiene **al menos un** solicitante `active`. **Si otros usuarios siguen requiriendo el job, el job NO se detiene**, tal como exige D-57 literalmente: mi pausa no puede detener lo que otro espera.
  - Solo si **todos** sus solicitantes quedan pausados el job pasa a `paused`.
  - Un usuario pausado **sale del conjunto de usuarios activos** del §5.2: no lleva turno y no paga coste.
  - **Pausar no rebaja `V_u`** y reanudar aplica la regla de anclaje del §5.4 —bajo el lock del §5.9, como toda escritura de reloj. Así, pausar y reanudar no sirve para resetear la cuota ni para ganar posiciones: no es un exploit del planificador.
  - Si el job estaba `downloading` y el que pausa es el único solicitante activo, se trata como una cancelación cooperativa del intento (§7.3), pero la fila del solicitante queda `paused`, **no** `cancelled`: al reanudar recupera su solicitud sin volver a pedirla.
  - **Pausar es una acción sobre el usuario, no sobre el lote** (D-82): pausa todas sus solicitudes, vengan de la lista que vengan. Las relaciones de lote no se tocan y el progreso agregado muestra sus pistas como `queued` con el matiz "pausado por ti" (§16.10).
- **Reanudar** revierte la condición y emite `NOTIFY`. Ni pausar ni reanudar pierde progreso de cola; los bytes parciales de un intento abortado **no** se reutilizan en v1 (no se asume soporte de descarga reanudable en la fuente; ver *Qué queda abierto*).

### 7. Cancelación por solicitante (D-35) y por lote (D-82)

1. Cancelar = `job_requester.state = 'cancelled'` del que cancela. **Nunca** toca a los demás.
2. Si quedan solicitantes activos ⇒ el job continúa y el que canceló deja de verlo y de recibir eventos.
3. Si no queda ninguno (ni activo ni pausado):
   - job no reclamado (`requested`/`resolving`/`queued`/`awaiting_pick`/`paused`) ⇒ `cancelled` inmediato.
   - job en `downloading` ⇒ `cancel_requested = true`; el worker comprueba la bandera en sus puntos de control y aborta cooperativamente (ADR-0003 §6), borra `/data/tmp/jobs/<job_id>` y cierra el job como `cancelled`.
   - job en `validating` ⇒ **no se aborta**. Los bytes ya están; validar e ingerir cuesta poco y el asset beneficia a toda la pool (D-03). El job termina en `available` sin notificar a nadie. Se registra como `completed_unattended`, un matiz de `JobEvent`, no un estado.
4. **Carrera cancelar/volver a pedir:** la inserción de un solicitante toma el bloqueo de la fila del job. Si el job ya es terminal, el único parcial no lo cubre y se crea un job nuevo. No hay estado intermedio observable donde una petición se pierda.
5. Cancelación administrativa global (`downloads.queue.manage`): cancela el job y marca a **todos** los solicitantes como `cancelled` con motivo administrativo; queda en auditoría con el **número** de solicitantes afectados, nunca su identidad (D-45, D-85; ADR-0006 §13).
6. Cancelar **no devuelve** el coste ya cobrado al reloj virtual: el servicio consumido no se deshace. Cancelar antes de la reclamación, en cambio, no cuesta nada (§5.3).
7. **Cancelar una pista es cancelar una relación, no necesariamente el interés (D-82, NUEVO).** La unidad que el usuario cancela dentro de una lista es el `BulkDownloadItem`. La fila `job_requester` del usuario solo pasa a `cancelled` **cuando el usuario deja de tener cualquier relación activa con ese job**. Si la misma pista sigue viva en otro lote suyo, **su solicitud sigue activa** y solo se recalcula el `effective_rank` (§16.6). El modelo anterior —una sola fila `job_requester` sin relaciones por lote— **no podía distinguir estos dos casos** y habría cancelado de más.
8. **"Cancel Download All" (D-82, NUEVO)** es el caso agregado de lo anterior: cancela **las relaciones del usuario pertenecientes a ese lote**, marca el lote como `cancelled` y, pista a pista, aplica la regla 7. Consecuencias que hay que leer juntas:
   - **No destruye jobs compartidos**: si otro usuario espera la pista, el job sigue (regla 2). El que cancela deja de verlo.
   - **No cancela el interés global del propio usuario** si la pista vive en otro lote suyo activo (regla 7).
   - Las pistas **diferidas** de ese lote se descartan sin haber consumido nada.
   - Los jobs que ya estaban en `validating` no se abortan (regla 3).
   - Es idempotente: cancelar dos veces el mismo lote no hace nada la segunda.

### 8. Reintentos, backoff y clasificación de errores

Sobre la taxonomía de ADR-0002 §5.3:

| Clase (ADR-0002) | ¿Reintentable? | Política |
|---|---|---|
| `Transient`, `Unavailable` | sí | Backoff exponencial con jitter |
| `RateLimited` | sí | Backoff con suelo alto y respeto del pacing por proveedor (ADR-0002 §5.7); no cuenta como intento "de calidad": se limita por separado para no agotar los intentos por culpa del proveedor |
| `UpstreamChanged` | **no** | Terminal `failed` + alarma de salud de proveedor (D-40, severidad alta). Reintentar es inútil hasta que se actualice yt-dlp/ytmusicapi |
| `NotFound` (vídeo borrado/no disponible) | no | Terminal `failed` con motivo legible; la `Track` sigue existiendo como `metadata_only` (D-08/D-38) |
| `Forbidden` (bloqueo geográfico, edad, anti-bot persistente) | no | Terminal `failed`; sugiere al admin revisar credenciales de instancia (D-29) |
| Validación fallida (duración fuera de tolerancia, codec imposible, hash de un fichero corrupto) | limitado | Se reintenta **con otro candidato de fuente** si lo hay; si no, `failed` con motivo "el audio obtenido no corresponde a la pista" |

Parámetros de arranque, **configurables de servidor** (D-36): `max_attempts = 5`, backoff `30 s × 2^(n-1)` con jitter ±20 %, techo `30 min`, suelo para `RateLimited` `5 min`.

- **Un reintento no vuelve a cobrar coste de equidad** por sí mismo: el cobro ocurre en cada reclamación efectiva, así que un job que falla y se reintenta consume servicio real y debe pagarlo. Lo que **no** se cobra es el backoff (tiempo de espera sin servicio). Es coherente: la cuota mide uso del recurso escaso, que son los slots de descarga.
- **Los reintentos automáticos de arriba ocurren dentro de un mismo job**, antes de llegar a terminal. Cuando el job llega a `failed`, **se acabó lo automático**: a partir de ahí solo hay reintento explícito (D-82, punto 4).
- **Reintento manual** (CAP-041, "Retry failed jobs" M:L1301, y **"Try again" por pista de D-82**): reencola un job `failed` poniendo `attempts = 0`; disponible para el solicitante sobre sus propios jobs y para un administrador de forma masiva. Vuelve a comprobar la pool antes de ejecutar: si entretanto otro camino consiguió el asset, el job se cierra como `available` sin descargar nada. Si el job terminal ya no admite reencolado (por ejemplo, ha sido purgado por retención), se crea uno nuevo por el camino normal del §3 con `on_failed = retry`. **Para el solicitante, enmendado en
  M24c-5 (ver «Enmienda 2026-11-11» al final):** ya no reencola, cierra sus filas y entra como petición nueva.
- **Job envenenado:** si un job supera `max_lease_recoveries = 3` (es decir, mata al worker tres veces por expiración de lease sin error registrado) pasa a `failed` con `failure_class = poison` y se alerta. Evita el bucle "job que reinicia workers eternamente".

### 9. Workers, leases y jobs huérfanos (persistencia tras reinicio)

- **Reclamación**: selección del §5.2 **bajo el advisory lock del §5.9 y en `READ COMMITTED`**, reclamación condicional (`… WHERE state='queued'`), `state = 'downloading'`, `locked_by = worker_id`, `lease_expires_at = now() + lease_ttl`, y cobro del §5.3 **en la misma transacción**. Si la transacción se revierte, el cobro y el lock se liberan con ella: no hay forma de pagar sin ser servido ni de ser servido sin pagar. **La descarga empieza después del commit, nunca dentro de la transacción.**
- **Heartbeat**: el worker renueva el lease cada `lease_ttl / 4`. Valores de arranque: `lease_ttl = 120 s`, heartbeat `30 s`. La renovación **no** toma el lock del scheduler: es una escritura sobre su propia fila.
- **Reaper** (dentro del scheduler de `melora-worker`, ADR-0003 §1): jobs con `lease_expires_at < now()` vuelven a `queued` con `attempts += 1`, clase `Transient`, backoff normal, y su `/data/tmp/jobs/<job_id>` se borra. **El reaper no devuelve el coste** ya cobrado (coherente con §7.6) y por tanto no necesita el lock del scheduler.
- **Arranque de `melora-api`:** no toca la cola. **Arranque de `melora-worker`:** limpia sus temporales, no reclama nada que no le haya expirado a otro.
- **Reinicio completo de MeloraServer:** ningún job se pierde. Los que estaban `downloading` se recuperan por expiración de lease en ≤ `lease_ttl` y se reintentan desde cero. Esto es exactamente lo que Downtify no hace. **El estado de equidad también sobrevive**, porque `user_scheduler_state` es una tabla, no memoria del proceso: un reinicio no regala cuota a nadie. **Los lotes también sobreviven**, con su orden y sus diferidas, porque son tablas (§16.2). Los advisory locks, en cambio, **no** sobreviven —ni deben—: son estado de coordinación, no estado de negocio.
- **Publicación atómica** (ADR-0004 §3): temporal → validación → `rename` → `state = available`. La pool nunca ve un asset a medias y un job interrumpido no deja basura visible.
- **Reconciliación periódica:** jobs no terminales sin solicitantes activos ni pausados ⇒ `cancelled`; jobs `available` cuyo asset resulta `missing` ⇒ se informa, no se borra identidad; `user_scheduler_state` de usuarios sin actividad ⇒ renormalización (§5.4), **bajo el advisory lock del §5.9**; **drenaje de solicitudes diferidas** (§5.7) y **verificación de que `effective_rank` coincide con su derivación** (§16.6), ambos bajo el lock **por usuario** y con reparación silenciosa si hay deriva.

### 10. "Needs your pick" y su relación con ADR-0001 (D-33, D-44)

Hay **dos** picks y no son lo mismo:

| Tipo | Dónde nace | ¿Hay job de descarga? |
|---|---|---|
| **Pick de identidad** | Resolution & Matching: `NEEDS_PICK(candidate_set_id)` de ADR-0001 §5 | **No.** Un loved track de Last.fm o una fila de importación puede quedar en "Needs your pick" sin que exista ni vaya a existir un job (D-44, tensión §0.1-2) |
| **Pick de fuente** | Job en `resolving`: la identidad está clara pero hay varios streams candidatos y ninguno domina | Sí: el job existe y queda **aparcado** en `awaiting_pick` |

**Los dos se proyectan a la misma cosa en la UI de una lista: el estado `NEEDS_PICK` con la acción "Choose version"** (D-82, §16.1). Es deliberado: al usuario no le importa de cuál de los dos mecanismos internos viene su duda, y **ninguno de los dos es un fallo**. Los dos son etapas del pipeline `EnsureAvailability` (§3: E1 y E4), y los dos exigen **relación propia** para verse (D-83): el pick de identidad solo lo ve el usuario que originó la resolución, y el pick de fuente solo lo ven los solicitantes del job, nunca un usuario que no lo ha pedido.

Reglas del pick de fuente:
- No consume slot de concurrencia ni bloquea la cola (D-33: "sin bloquear el resto"). Tampoco consume turno ni coste de equidad: un job aparcado **no es elegible**, así que no pasa por el planificador (§5.1) ni cuenta para el tope del §5.10. **Tampoco bloquea el resto del lote** (§16.10).
- Se le notifica a **cada solicitante por separado** (D-34). Cualquier solicitante con `downloads.request` puede resolverlo; **gana la primera respuesta**, que queda registrada en `JobEvent` con actor visible solo con permiso administrativo. Ningún solicitante ve que otro lo resolvió.
- La elección se persiste como `ExternalIdentity(confidence = matched_manual)` (ADR-0001 §2), de modo que la siguiente vez el nivel R0 resuelve solo.
- **Caducidad**: `pick_ttl` de arranque 14 días ⇒ `failed(reason = pick_expired)`, reintentable a mano.  Sin caducidad, la cola se llena de zombis. **Matiz de D-82:** aunque técnicamente el job queda `failed`, la pista **se le presenta al usuario otra vez como `NEEDS_PICK`** con la acción "Choose version", porque el problema sigue siendo de elección y no de intento fallido. Es la única `failure_class` cuya acción de remedio no es "Try again" (§16.1).
- La UI muestra banda `high`/`medium`/`low` y razones, nunca un porcentaje (D-33).

### 11. Progreso y observabilidad

- **Escrituras acotadas:** el worker actualiza el progreso como máximo **una vez por segundo y job**, o cada 5 % , lo que ocurra antes. Sin esta regla, la cola en Postgres sufre amplificación de escritura innecesaria; con ella, el coste es despreciable.
  - *Nota 2026-10-20 (D-224):* los umbrales pasan a **0,5 s o 1 %**, lo que ocurra antes (antes 1 s / 5 %), y se publica además en cada cambio de estado; al terminar la descarga se escribe el último punto descartado por el límite, de modo que el último progreso escrito es el último conocido. Las escrituras de un job salen por un único escritor de «último valor gana», así que una escritura vieja no puede confirmarse después de una nueva.
- **Propagación:** worker → fila del job → `NOTIFY` → `melora-api` → canal Realtime **dirigido a cada solicitante** (ADR-0003 frontera 4: nunca broadcast; el fallo de Downtify de difundir a todos está prohibido).
- **El progreso lo produce el servidor, nunca el cliente** (D-37, reafirmado por D-82 punto 9). Campos y su nombre en el contrato (ADR-0009 §"catálogo de eventos", ADR-0011), que es la fuente de verdad de nomenclatura:

  | Concepto de D-82 | Campo del contrato | Regla |
  |---|---|---|
  | `progress_percent` | `percent` | `null` si `bytes_total` es desconocido |
  | `downloaded_bytes` | `bytes_done` | siempre real |
  | `total_bytes` | `bytes_total` | `null` si la fuente no lo da |
  | `speed_bytes_per_second` | `speed_bps` | calculado en el servidor con deltas reales |
  | `eta_seconds` | `eta_s` | `null` si no hay `bytes_total`; **jamás estimado a ojo** |

- **Velocidad y ETA** (CAP-050/051) se calculan en el servidor a partir de deltas reales. Si `bytes_total` es desconocido (streams sin `Content-Length`), **ETA y porcentaje se devuelven `null`**, no un valor inventado (D-37). La UI muestra progreso indeterminado. **El cliente no interpola, no promedia y no rellena huecos**: si no hay dato, no hay dato.
- **Progreso agregado de un lote:** definido en §16.10. Se **deriva** de las relaciones del lote, no se almacena como contador duplicado, para que no exista una segunda fuente de verdad que se desincronice.
- **Métricas de instancia** (Administración): profundidad de cola por estado, antigüedad del más viejo, latencia de reclamación, tasa de fallo por `failure_class`, intentos por job, jobs recuperados por expiración de lease, salud del `AudioSource`, y **métricas de equidad**: dispersión de `virtual_time` entre usuarios activos, espera máxima observada y número de promociones por envejecimiento (§5.6). Sin datos por usuario en métricas agregadas; las métricas de equidad se publican como distribución, no como ranking nominal.
- **Métricas de concurrencia del planificador (añadidas 2026-09-12):** iteraciones por claim (§5.2.2), `claim_abandoned`, tiempo de espera del advisory lock del §5.9, tiempo de sostenimiento del lock, y **slots ocupados frente a jobs elegibles** —esta última es la que delata el fallo de ociosidad del §5.2.1, que de otro modo no produce ningún error visible.
- **Métricas de lote (D-82):** tamaño de lote (distribución), solicitudes diferidas por usuario y antigüedad de la diferida más vieja, lotes en `waiting_for_choices` y tasa de recálculo de `effective_rank`. Sin identificar usuarios en las agregadas.
- **Logs**: `job_id`, `track_id`, `attempt_no`, `error_class`. Nunca cookies, PO tokens, URLs firmadas ni `user_id` en logs de nivel informativo del worker (ADR-0003 frontera 7: el worker no conoce datos privados; la asociación con solicitantes la gestiona el módulo Acquisition). **Tampoco `bulk_id`**, que es dato privado del usuario.

### 12. Permisos implicados (catálogo formal en ADR-0006)

`downloads.request` (Listener por defecto, retirable, D-35) · `downloads.manage.own` (cancelar, repriorizar, reintentar y **pausar** las solicitudes propias; **incluye crear, reordenar y cancelar sus lotes**, D-82; consolida los antiguos `downloads.cancel-own`, `prioritize-own`, `retry-own` y `pause-own`, D-57) · `downloads.queue.read` (vista global con atribución, D-45) · `downloads.queue.manage` (cancelar y reordenar globalmente, fijar `admin_priority` y **pausar la cola global**; absorbe el antiguo `downloads.queue.pause`) · `downloads.settings.manage` (concurrencia, calidad de origen, cuota `max_active_requests_per_user`, **tope `max_concurrent_jobs_per_user` / `per_user_slot_share` (§5.10)**, `claim_scan_limit`, pesos de equidad, retención de atribución; D-36, D-57, D-58).

**No se crea ningún permiso nuevo para el lote** (D-82): "Download all" es exactamente `downloads.request` aplicado N veces, y su gestión es `downloads.manage.own`. Un usuario sin `downloads.request` no ve el botón **y el servidor rechaza igual la petición** (D-05).

> **Alineación de nombres (D-77, 2026-09-12):** esta lista sigue el catálogo revisado de **ADR-0006 §1 y §1.1**, que es la fuente de verdad. El renombrado debe completarse **antes** de congelar `/api/v1`, porque después sería un cambio incompatible.

### 13. Concurrencia, pacing y descargas masivas

- `max_parallel_jobs` es configuración de servidor (D-36), aplicada como número de slots por worker × número de workers; el worker reclama `min(slots libres, lote)`.
  > **Rectificación 2026-09-12.** La versión anterior decía que un lote de N slots "**puede** repartirse entre N usuarios distintos". Eso describía una posibilidad, no una garantía, y **no era suficiente para D-56**: nada impedía que los N slots fueran para el mismo usuario. Ahora: **cada slot se asigna con la regla del §5.2, dentro de la sección serializada del §5.9 y respetando el tope por usuario del §5.10**, de modo que un lote **se reparte** entre los usuarios activos disponibles y ningún usuario ocupa más de su tope, salvo la relajación explícita por ausencia de competencia (§5.10). La garantía es idéntica con un worker de N slots y con N workers de 1 slot.
- El pacing contra YouTube Music es **por proveedor y compartido entre usuarios** (ADR-0002 §5.7), porque la credencial es de instancia (D-29). Un `RateLimited` frena la instancia entera, no a un usuario. **La equidad no puede corregir esto**: es un límite del proveedor, no del planificador, y hay que decirlo así en la UI (D-37).
- **"Masiva" y "automática" no son lo mismo (rectificación 2026-09-12, D-82).** La versión anterior decía que "Download all" era una acción "explícita y **puntual**", lo que sugería que no era masiva y contradecía la UI real. La formulación correcta, que **no** altera §0.1-3:
  - **Automática** = el sistema crea solicitudes sin que el usuario las pida en ese momento. **La única vía automática de v1 sigue siendo la casilla de la importación** (D-31, §0.1-3), y Personalization **no puede crear jobs** en ningún caso (ADR-0003 frontera 6, D-13).
  - **Masiva** = una acción produce N solicitudes. **"Download all" (CAP-058) es masiva y explícita**: el usuario la pide sobre una lista concreta y ve el resultado por pista. Eso es exactamente D-82 y no es una descarga por sorpresa.
  - La confirmación de reproducción (D-09) es el caso de N = 1.
- Las altas masivas —**de cualquier lote**, no solo de importación— se insertan en un **lote transaccional** con el `origin` heredado del `source_kind` y respetan la cuota del §5.7, **difiriendo el excedente en vez de fallar o recortar** (§16.7). Gracias al planificador **y al tope del §5.10**, un lote grande **no puede monopolizar la cola** aunque la cuota sea generosa: como mucho ocupa su turno y su tope de slots.
- **Prohibido cualquier límite artificial al tamaño de una lista o de un lote justificado por concurrencia** (D-82, punto 7). Si una lista tiene 500 pistas, "Download all" registra 500. El caudal lo regulan la cuota (filas activas), el tope de slots y el planificador, nunca un recorte de la lista.

### 14. Retención

| Dato | Valor | Estado |
|---|---|---|
| **Atribución (`job_requester`)** | **30 días** tras el estado terminal del job, **configurable por el Owner** (`download_attribution_retention_days`) | **DECIDIDO (D-58).** **Sustituye a los 90 días** que proponía la versión anterior de este ADR |
| **Lotes (`bulk_download_request` / `bulk_download_item`)** | **La misma retención que la atribución**, contada desde que el lote es terminal (§16.10), y **nunca más larga**: un lote es una lista de lo que ese usuario pidió, es decir, atribución con estructura. Al vencer se **borra** (no admite `anonymize`: un lote anonimizado seguiría siendo un patrón de escucha reidentificable) | **DECIDIDO (D-82)** |
| Estado técnico del job (`acquisition_job` terminal) | retención propia, independiente y más larga si el administrador lo desea | decidido (D-58) |
| `JobAttempt` | igual que el job (dato técnico), con `user_id` nunca presente | propuesto |
| `JobEvent` (progreso) | 7 días tras el estado terminal; los eventos con actor identificable siguen la retención de la atribución | propuesto |
| `user_scheduler_state` | mientras el usuario exista; se borra con él (D-24) | decidido |
| `/data/tmp/jobs/<job_id>` | se borra al terminar, fallar o al arrancar el worker | decidido (ADR-0004 §4) |

**Separación explícita que exige D-58: el estado técnico del `DownloadJob` NO es la identidad de quien lo solicitó.** Son dos datos con dos ciclos de vida:

- El **estado técnico** (qué pista, qué fuente, cuántos intentos, qué error, qué asset resultó) es información de instancia, útil para diagnóstico y para no repetir trabajo. Puede conservarse indefinidamente si el administrador lo decide.
- La **atribución** (`job_requester.user_id`, `origin`, `requested_at`) **y el lote** son **datos privados del usuario** y caducan a los 30 días por defecto.

Al vencer el plazo, la asociación usuario → job se **elimina o se anonimiza**, a elección de la instancia (`download_attribution_retention_mode ∈ {delete, anonymize}`):
- `delete`: se borra la fila `job_requester`.
- `anonymize`: se conserva la fila sin `user_id` (y sin nada que permita reidentificar: ni `origin` de grano fino, ni marcas de tiempo con más resolución que el día), solo para poder decir "este job tuvo N solicitantes" en estadísticas agregadas. **Anonimizar significa que ya no se puede saber quién fue, ni siquiera con acceso administrativo.**

Consecuencia operativa que hay que aceptar: pasado el plazo, la vista administrativa de atribución (D-45) **deja de poder responder "quién pidió esto"** para jobs antiguos. Es el efecto buscado, no una carencia. **Consecuencia de producto añadida por D-82:** el historial de lotes del propio usuario ("qué descargas de golpe hice") también caduca; no es un historial permanente y no debe presentarse como tal.

**Borrado de usuario (D-24; precisado el 2026-09-15 por D-84.9).** Al eliminar un usuario, en una transacción y bajo su advisory lock por usuario (§5.7):

- Se borran **todas** sus filas `job_requester` (activas, pausadas e históricas), sus `bulk_download_request` con **todos** sus `bulk_download_item` —**incluidas las diferidas**, que no tienen `job_requester` y por eso se borran con el lote y no con la solicitud— y su `user_scheduler_state`. Son datos privados.
- Se borran sus **picks de identidad pendientes** (`MatchCandidateSet` con su `requested_by_user_id`, ADR-0001 §2). Los mapeos ya confirmados que produjeron (`ExternalIdentity`) son catálogo compartido, no llevan `user_id` y se conservan.
- Los `JobEvent` con actor identificable siguen la regla de la atribución: el vínculo con el usuario desaparece.
- **Un job compartido con otros usuarios continúa exactamente igual** (§7.2): no se cancela, no se reencola, no se reinicia y no pierde el progreso. Los demás solicitantes no perciben nada: su `effective_rank` es suyo y no se recalcula, y el coste de equidad que ya pagaron no cambia.
- **Un job que se queda sin solicitantes** se trata con el §7.3: `cancelled` si no se había reclamado, aborto cooperativo si está `downloading`, y termina en `available` si está `validating`. **No quedan jobs huérfanos ejecutables**; la reconciliación periódica (§9) lo verifica y lo corrige como red de seguridad.
- **Sin referencias colgantes:** ninguna tabla de Acquisition conserva el `user_id` eliminado. `acquisition_job` y `JobAttempt` no tienen `user_id` y se conservan como estado técnico; `bulk_download_item.job_id` desaparece con su item.
- **El audio de la pool no se toca jamás.** El outbox de scrobbles del usuario es de ADR-0012.

### 15. Scheduler Concurrency Gate: invariantes que exigen pruebas de concurrencia reales — NUEVO (2026-09-12)
> **Nombre formal (D-83, D-84):** esta sección es el **Scheduler Concurrency Gate**. Bloquea dar por buena la equidad del planificador, no el resto de MeloraServer. Se supera solo con pruebas contra **PostgreSQL real**; los valores de arranque aprobados en D-83 (`per_user_slot_share`, `claim_scan_limit`, `lock_timeout`) y los `classid` de `docs/specifications/advisory-lock-keys.md` se validan aquí.

Un planificador que falla **solo bajo contención** no se detecta con pruebas secuenciales: cada paso es individualmente correcto y el fallo vive en el entrelazado. Por eso los invariantes de abajo **no se dan por buenos con pruebas unitarias ni con mocks**. Condiciones mínimas de la prueba:

- **PostgreSQL real** (el de `docker compose`, ADR-0004), no SQLite ni un doble; `SKIP LOCKED`, advisory locks y `READ COMMITTED` son precisamente lo que se está probando.
- **Conexiones concurrentes reales** (procesos o conexiones independientes), ejecutando el camino de claim de producción. Una prueba que llame a la función de selección en bucle desde un solo hilo **no prueba nada de esta sección**.
- **Concurrencia ≥ 4 selectores** aunque el valor de arranque sea 2–4, y una variante con `worker = 1` de N slots y otra con `worker = N` de 1 slot, para verificar que la garantía **no depende del despliegue**.
- **Puntos de fallo inyectados**: `kill -9` de un worker con claim en vuelo, rollback forzado tras el cobro, y expiración de lease.

| # | Invariante | Por qué es de concurrencia |
|---|---|---|
| I1 | Nunca dos `acquisition_job` no terminales con el mismo `(track_id, variant_key)` | El único parcial solo se pone a prueba con inserciones simultáneas |
| I2 | Ningún job es reclamado por dos workers: para cada `job_id` y `attempt_no` hay un solo `JobAttempt` iniciado | Es la garantía de `READ COMMITTED` del §5.9(a); si alguien cambia la reclamación por una no condicional, solo se ve aquí |
| I3 | **Ningún worker queda ocioso mientras haya jobs elegibles**: con K slots y M ≥ K elegibles, los K slots se ocupan en un tiempo acotado | Es el fallo del §5.2.1. No produce error ni log; solo se detecta midiendo ocupación frente a elegibles |
| I4 | **Ningún usuario supera `max_concurrent_jobs_per_user`** con ≥ 2 usuarios activos | Es el fallo del §5.3/§5.10: aparece justo cuando dos selectores deciden a la vez |
| I5 | **Equidad bajo contención**: usuario A con 2 000 jobs y usuario B con 1, B es servido en un número acotado de claims (≤ número de usuarios activos, más el margen de la relajación del §5.10) | Es el requisito literal de D-56 y es exactamente lo que una prueba secuencial siempre pasa |
| I6 | Cobro y servicio son atómicos: tras la prueba, para cada usuario, nº de cobros = nº de claims que le correspondieron; ningún cobro sin claim ni claim sin cobro, incluso con rollbacks y kills | Solo aparece con fallos en el medio de la transacción |
| I7 | Un job compartido cobra **exactamente una vez** a **cada** solicitante activo en el momento del claim | Requiere reclamar el mismo job mientras otros se suman en paralelo (§5.3) |
| I8 | Pausar/reanudar en bucle **no** mejora la cuota obtenida frente a no hacerlo | El anclaje (§5.4) es una lectura-escritura del mínimo; su corrección depende del lock |
| I9 | La cuota `max_active_requests_per_user` **no se supera** con N peticiones simultáneas del mismo usuario | Es el *contar-comparar-insertar* del §5.7 |
| I10 | Matar un worker (`kill -9`) con el advisory lock tomado **no** detiene la cola: otro worker reclama en un tiempo acotado | Es la razón de usar `pg_advisory_xact_lock` y no el de sesión (§5.9) |
| I11 | Tras recuperación por expiración de lease, el reintento **no** vuelve a cobrar el mismo claim dos veces ni pierde el cobro | Cruza reaper (§9) y cobro (§5.3) |
| **I12** | **Idempotencia del lote (D-82):** pulsar "Download all" **N veces en paralelo** sobre la misma lista deja exactamente un `bulk_download_item` por pista, una fila `job_requester` por job y ningún job duplicado | Dos pulsaciones simultáneas es el caso real (doble toque, reintento del cliente); el único parcial de `(bulk_id, track_id, variant_key)` solo se prueba así |
| **I13** | **Lotes solapados (D-82):** con la pista X en dos lotes activos del mismo usuario hay **un** job, **una** fila `job_requester` y **dos** relaciones; cancelar un lote deja la solicitud **activa** y solo recalcula `effective_rank`; cancelar los dos la cancela | Es el fallo que el modelo anterior no podía ni representar (§7.7) |
| **I14** | **Derivación del rango:** tras reordenaciones concurrentes de dos lotes solapados, `effective_rank` es **igual a su derivación** (§16.6) para todas las filas, y el orden resultante es un **orden total** sin ciclos ni empates no deterministas | Es *leer-decidir-escribir* sobre varias filas; sin el lock por usuario se pierde una actualización y el orden queda incoherente con lo que el usuario ve |
| **I15** | **Diferidas (D-82/D-57):** un lote de tamaño ≫ cuota se admite **entero**, no falla ninguna pista por cuota, y las diferidas se drenan en orden de `effective_rank` hasta agotarse, incluso si el disparador por evento se pierde | Cruza admisión, cierre de jobs y scheduler periódico; sin el drenaje de respaldo el lote queda colgado para siempre |

**Criterio de cierre:** la equidad no se declara correcta hasta que I3, I4, I5 y I6 pasen de forma repetida (no una sola ejecución afortunada) en las dos topologías de worker. **El lote no se declara correcto hasta que I12, I13, I14 e I15 pasen en las mismas condiciones.** Mientras esas pruebas no existan, "nadie puede monopolizar la cola" y "Download all es idempotente" son intenciones de diseño, no garantías verificadas.

### 16. TrackList, descarga en lote y estado por pista (D-82) — NUEVO (2026-09-12)

#### 16.0 Principio vinculante

```
TrackList  →  BulkDownloadRequest  →  relaciones de solicitud por pista  →  DownloadJobs compartidos
```

**Un único mecanismo reutilizable** para playlists, mixes, álbumes, liked songs, listas de artista, resultados de búsqueda, selecciones manuales y cualquier lista futura. **Están prohibidos los motores por pantalla** (`PlaylistDownloadEngine`, `AlbumDownloadEngine`, …): ADR-0003 frontera 12 lo convierte en una prueba de arquitectura que falla la build.

Tres consecuencias que se derivan y que conviene leer antes que el detalle:

1. **El lote no ejecuta nada.** Es un agrupador de solicitudes con orden. Quien descarga es el job compartido de siempre (§1, opción B).
2. **La pista suelta es el caso degenerado.** "Download" sobre una fila y la confirmación de reproducción (D-09) son un lote de tamaño 1 (`source_kind = single`). No hay dos caminos de código.
3. **El lote es privado del usuario** (D-03). Nada de lo que hay en él llega a Catalog, a Media ni a otro usuario.

#### 16.1 Estado de adquisición **por pista** (lo que el usuario ve en una lista)

El job tiene la máquina de estados del §2. Lo que la UI pinta en cada fila es **otra cosa**: una proyección por usuario, calculada en el read model del API (ADR-0003 §2) a partir de tres fuentes —disponibilidad compartida en Catalog, relación **propia** del usuario con el job, y pick pendiente **propio** en Resolution— y con **una acción por estado**.

**Enmascaramiento del estado global (D-83, corrección 2026-09-15).** La versión anterior derivaba `MATCHING`, `QUEUED` y `DOWNLOADING` (y también `NEEDS_PICK`) **directamente del estado del job**, sin exigir que el usuario lo hubiera pedido. Como el job es compartido, eso permitía a cualquier usuario deducir qué estaban descargando otros. Queda corregido: **el estado global del job nunca es por sí solo una entrada de esta proyección**; solo se lee **a través de una relación propia** del usuario autenticado.

*Relación propia* es cualquiera de: un `bulk_download_item` del usuario —toda petición, también la suelta, es un lote (§16.0)— o un pick de identidad originado por él (ADR-0001 §2). Es **viva** si el item está en `deferred`, `active` o `needs_pick` o el pick de identidad está en `awaiting_pick`; si no, está en `failed` o `cancelled`.

**Precedencia**, evaluada en este orden; gana la primera regla que se cumple:

1. `Track.availability = available` ⇒ **`AVAILABLE`**, para todos (§16.3).
2. **Sin relación propia y sin audio en la pool ⇒ `NOT_AVAILABLE`**, aunque haya un job en vuelo, un pick de fuente pendiente o un fallo **para otros usuarios**.
3. Relación propia viva ⇒ `NEEDS_PICK`, `DOWNLOADING`, `QUEUED` o `MATCHING`, según la tabla.
4. Relación propia `failed` ⇒ `FAILED`, o `NEEDS_PICK` si `failure_class = pick_expired` (§10).
5. Relación propia `cancelled` y ninguna viva ⇒ `NOT_AVAILABLE` (la cancelación no es un octavo estado por pista; D-82, ADR-0011 §10.2).

| Estado por pista | Se deriva de | Acción que ofrece | No confundir con |
|---|---|---|---|
| `NOT_AVAILABLE` / `REMOTE` | Sin audio en la pool (`Track.availability ≠ available`) **y** sin relación propia, **sea cual sea el estado global del job** | **Download** | No significa que nadie la esté descargando: significa que **tú** no la has pedido |
| `MATCHING` | **Relación propia viva** y job en `requested`/`resolving`, o resolución de identidad **originada por el usuario** en curso | (ninguna; se puede cancelar) | No es un error |
| `NEEDS_PICK` | **Relación propia viva** y pick de identidad **propio** (ADR-0001 §5) **o** job en `awaiting_pick`; **o** relación propia `failed` con `failure_class = pick_expired` (§10) | **Choose version** | **No es `FAILED`** |
| `QUEUED` | **Relación propia viva** y job `queued`/`paused`, **o** relación propia `deferred` por cuota (§16.7) | Cancel · arrastrar para reordenar | — |
| `DOWNLOADING` | **Relación propia viva** y job `downloading`/`validating` | Cancel · progreso real (§11) | — |
| `AVAILABLE` | `Track.availability = available` (hay asset en la pool). **Es el único estado que no exige relación propia** | **Play** | **No significa "está en mi biblioteca"** (§16.3) |
| `FAILED` | Relación propia en `failed`: un **intento** que falló (proveedor, red, yt-dlp, validación; §8) | **Try again** | **No es `NEEDS_PICK`** |
| *(solicitud cancelada)* | La relación propia fue cancelada (§7.7) y no queda ninguna viva, **aunque el job siga en curso para otros**. **Se proyecta como `NOT_AVAILABLE`**: D-82 y ADR-0011 §10.2 enumeran siete estados por pista y `CANCELLED` no es uno de ellos. `cancelled` existe solo como estado de `BulkDownloadItem` y como contador del resumen (§16.10) | **Download** otra vez | No es un octavo estado |

**`FAILED` ≠ `NEEDS_PICK` es la distinción que el owner exige y que el ADR no exponía a nivel de pista.** El §2 tenía `awaiting_pick` y `failed` como estados **del job**, y el §10 ya separaba pick de identidad y pick de fuente, pero **en ninguna parte se decía qué ve el usuario en una fila ni qué acción le corresponde**. Queda fijado:

- **`FAILED`** = *lo intentamos y salió mal*. Causa técnica con `failure_class` (§8) y `failure_reason` legible. Acción: **Try again**. **Nunca se reintenta solo** al pulsar "Download all" (§16.4).
- **`NEEDS_PICK`** = *no sabemos con suficiente confianza cuál es la versión correcta*. No ha fallado nada. Acción: **Choose version**, con banda `high`/`medium`/`low` y razones, nunca un porcentaje (D-33).
- Presentarlos con el mismo icono, el mismo color o la misma acción es un defecto, no una simplificación.

La proyección es **por usuario**: sobre la misma pista sin audio, un usuario puede verla `NOT_AVAILABLE` y otro `DOWNLOADING` sin que ninguno sepa nada del otro (D-34, D-46, D-83). **`AVAILABLE` es la excepción**: cuando el audio está en la pool, todos lo ven igual. Solo los administradores con `downloads.queue.read` ven el estado global y la atribución (D-45).

#### 16.2 Modelo de datos del lote

`BulkDownloadRequest` (tabla `bulk_download_request`, módulo Acquisition, **privada del usuario**):
`id`, `user_id`, `source_kind`, `source_ref` (opaco: id de playlist, de álbum, de mix, hash de la consulta de búsqueda… **nunca** un dato de otro usuario), `created_at`, `state` (`active` | `cancelled`), `cancelled_at`, `item_count`.

`source_kind` ∈ `playlist` · `album` · `artist` · `mix` · `liked` · `search_result` · `manual_selection` · `playlist_import` · `single`. **Es una etiqueta de procedencia y nada más**: no cambia estados, ni prioridades, ni política de reintentos (ADR-0003 frontera 12). Se usa para (a) el `origin` de la atribución, (b) los textos de la UI y (c) las métricas.

`BulkDownloadItem` (tabla `bulk_download_item`): `bulk_id`, `track_id`, `variant_key`, `position` (entero denso; orden relativo dentro del lote), `job_id` (nullable), `state`, `failure_class` (nullable), `created_at`, `resolved_at`.

`BulkDownloadItem.state` ∈ `deferred` (admitida en el lote, sin fila `job_requester` todavía por cuota, §5.7) · `active` (hay `job_requester` activo) · `needs_pick` · `failed` · `fulfilled` (la pista está en la pool) · `cancelled`.

Restricciones:
- Único `(bulk_id, track_id, variant_key)` ⇒ idempotencia estructural de "Download all" (§16.4).
- `bulk_download_item.job_id` referencia `acquisition_job`; **no** referencia `job_requester`, que ya es único por `(job_id, user_id)`.
- `bulk_download_request.user_id` es el **único** vínculo con un usuario; ninguna tabla de Catalog, Library o Media referencia estas dos (ADR-0003 frontera 3).
- `item_count` es el tamaño registrado del lote en el momento de crearlo. **Un lote es una foto, no una suscripción**: si la playlist crece después, el lote no crece. Volver a pulsar "Download all" crea un lote nuevo con lo que falte (y es idempotente respecto a las solicitudes ya vivas).

#### 16.3 `AVAILABLE` es la pool, no la biblioteca (D-03)

`AVAILABLE` significa **exactamente** que existe un `AudioAsset` disponible en la pool global y que la pista se puede reproducir. **No implica** que esté en la biblioteca privada del usuario, ni que le haya dado a like, ni que la haya pedido él, ni que aparezca en su "recently added".

- El lote **nunca escribe en Library**. "Download all" sobre una playlist ajena o sobre unos resultados de búsqueda no añade nada a la biblioteca de nadie.
- A la inversa, quitar algo de la biblioteca **no** borra el audio de la pool: el asset es compartido (D-03) y puede estar sirviendo a otros.
- Que una pista esté `AVAILABLE` **no revela quién la descargó** (D-45, D-46): es exactamente el mismo dato que tendría si la hubiera pedido cualquier otro, y por eso la disponibilidad puede vivir en Catalog sin filtrar actividad. **Por la misma razón, la disponibilidad compartida del catálogo no lleva estado de adquisición en vuelo** (ADR-0001 §7, D-83): eso sí revelaría actividad ajena.
- Corolario de producto: la UI no debe usar "descargado" y "en mi biblioteca" como sinónimos.

#### 16.4 "Download all": qué hace exactamente, estado por estado

"Download all" **no crea un job monolítico**. Crea **un `BulkDownloadRequest` y N relaciones**, y por cada pista invoca `ensurePlayable` (§3) con `bulk_id` y `on_failed = skip`.

La primera columna es la **proyección enmascarada del propio usuario** (§16.1), no el estado global del job.

| Proyección del usuario al pulsar (§16.1) | Qué hace | Qué **no** hace |
|---|---|---|
| `AVAILABLE` (ya en la pool) | Registra el item como `fulfilled`. Cuenta para el total del lote | **Nada más**: ni job, ni `job_requester`, ni consumo de cuota, ni escritura en Library |
| `DOWNLOADING` | El usuario **ya** es solicitante: reutiliza su solicitud sobre el job en curso y, si la pista entra desde un lote nuevo, añade la relación y recalcula `effective_rank` (§16.6) | No crea un segundo job ni reinicia el que hay |
| `QUEUED` | **Reutiliza** el job y su solicitud; si la pista entra desde un lote nuevo, añade la relación (§16.6) | No duplica la fila ni "sube" la pista por el hecho de repetir |
| `NEEDS_PICK` | Se **mantiene pendiente** de elección | No fuerza una elección, no elige por él, no falla |
| `FAILED` | **No se reintenta automáticamente.** El item queda `failed`, visible, exigiendo **Try again** | No crea un job nuevo ni resetea `attempts` |
| `NOT_AVAILABLE` / `REMOTE` | **Crea la solicitud**: job nuevo, o **adhesión a un job en vuelo que hasta ese momento no veía** porque solo lo habían pedido otros (§3 paso 5, D-83). Desde ese momento ve su estado real (`MATCHING`, `QUEUED`, `DOWNLOADING` o `NEEDS_PICK`) | No crea un segundo job |
| Solicitud propia cancelada antes | Se trata como `NOT_AVAILABLE`: el usuario está pidiéndolo otra vez explícitamente | — |

**Idempotencia total (requisito literal de D-82):** pulsar "Download all" N veces **no crea solicitudes, ni picks, ni jobs duplicados**. Está garantizado por tres cosas que ya existen y una que se añade:

1. Único parcial `(track_id, variant_key)` sobre jobs no terminales ⇒ un solo job (§1).
2. Único parcial `(job_id, user_id)` sobre `job_requester` activo/pausado ⇒ una sola solicitud por usuario (§1).
3. `ensurePlayable` es idempotente por construcción y devuelve el job existente con su progreso (§3, D-09).
4. **Nuevo:** único `(bulk_id, track_id, variant_key)` ⇒ una sola relación por lote, y `on_failed = skip` por defecto ⇒ **las fallidas no resucitan solas**, que era el único camino por el que una repetición habría creado jobs nuevos (porque el único parcial no cubre estados terminales, §3.4).

Pulsar dos veces seguidas es, por tanto, **una operación sin efecto** salvo que entretanto haya cambiado algo real (una pista nueva en la lista, o una que el usuario canceló y vuelve a querer).

#### 16.5 Orden visible, arrastre y qué significa "prioridad"

- **El orden visible de la lista define el orden relativo inicial del lote**: `position` se asigna al crear el lote copiando el orden que el usuario está viendo (incluido el resultado de un "shuffle" si eso es lo que ve).
- **Arrastrar cambia ese orden** reescribiendo las `position` de **ese** lote, y tiene efecto real e inmediato sobre cuál de sus pistas se descarga a continuación (§5.2 paso 2, D-35).
- **El orden relativo de un lote NO es la cola global.** Ser la primera de una playlist no significa ser la primera de la instancia: entre usuarios manda la equidad (§5), y la posición global ni se muestra ni existe como número estable (§5.8).
- **Una pista no tiene una prioridad absoluta única.** Si pertenece a varios lotes, tiene **una posición en cada uno**; lo que el planificador usa es una consolidación derivada y documentada (§16.6).
- Reordenar un lote **no** toca a los demás usuarios, ni sus lotes, ni el reloj virtual de nadie.

#### 16.6 Lotes solapados: consolidación de prioridades sin duplicar el job

**El caso:** el usuario U tiene la pista X en la posición 3 de la playlist A y en la posición 40 de la playlist B. Debe haber **un solo `DownloadJob`** y **varias relaciones de lote**. El modelo anterior guardaba **un `requester_rank` por `(usuario, job)`**, así que la segunda escritura habría **sobrescrito** la primera —exactamente la "regla simplista" que el owner prohíbe— y el orden de una lista habría alterado silenciosamente el de la otra.

**Decisión: el rango deja de escribirse y pasa a derivarse.**

Para cada usuario `u` y job `j`, sea `R(u,j)` el conjunto de **relaciones de lote activas** de `u` que apuntan a `j` (items en `deferred`, `active` o `needs_pick` de lotes en `state = 'active'`). Se define:

```
rank_key(item)      = ( item.position ,  -bulk.created_at ,  bulk.id )      -- lexicográfico
effective_rank(u,j) = min_lex { rank_key(item) : item ∈ R(u,j) }
```

Materializado en `job_requester` como `(eff_local_rank, eff_bulk_created_at, eff_bulk_id)` y ordenado por `eff_local_rank ASC, eff_bulk_created_at DESC, eff_bulk_id ASC`.

**Por qué `min` y no "la última gana":**
- `min` es una **derivación sobre el conjunto actual de relaciones**, no una escritura destructiva: al cancelar el lote A, la clave se **recalcula** y la pista recupera el rango que le da B. Una sobrescritura habría perdido esa información para siempre.
- Es **determinista, total y reversible**: no depende del orden en que se crearon los lotes ni de quién escribió el último.
- Semánticamente dice lo correcto: *"la urgencia de una pista para un usuario es la mayor de las urgencias que él mismo le ha dado"*. Si la puso la tercera en una lista, la quiere pronto, aunque en otra lista esté la 40.

**Por qué esto no reabre la opción A rechazada en §5.0:** aquella agregaba prioridades **entre usuarios distintos** y por eso permitía monopolizar la cola. Esta agrega **dentro de un mismo usuario**, y **no puede afectar a nadie más**: cuánto servicio recibe `u` lo fijan `V_u` (§5.1–§5.5) y el tope de slots (§5.10), sea cual sea su orden interno. El orden interno solo decide **cuál de sus pistas** va primero. La distinción es la clave de todo el §5 y por eso se escribe aquí explícitamente.

**Comportamiento observable con lotes solapados** (conviene conocerlo antes de implementarlo): las cabezas de todos sus lotes activos empatan en `position = 0` y el desempate `-created_at` sirve primero la del **lote más reciente** —lo que el usuario acaba de pedir—, luego la del anterior, y así sucesivamente. El resultado es un **entrelazado estable** entre sus listas en vez de "una lista bloquea a la otra", y ninguna sufre inanición porque dentro de cada lote las posiciones son distintas y avanzan.

**Alternativas consideradas y descartadas:**

| Alternativa | Por qué no |
|---|---|
| Sobrescribir el rango con el del último lote | **Prohibida por el owner.** Pierde información, hace que reordenar una lista altere otra y no es reversible |
| Sumar o promediar posiciones | No es un orden estable: añadir un lote cambia el orden de pistas que el usuario no ha tocado |
| Normalizar la posición por el tamaño del lote (`position / item_count`) | Más "justo" entre listas de tamaños distintos, pero **inestable**: el rango de una pista cambia cuando cambia el tamaño de la lista, y es imposible de explicar en la UI. Queda como revisión futura si el entrelazado resulta molesto |
| Duplicar el `job_requester` por lote | Rompe el único parcial, duplica la atribución (D-45), rompe el cobro de equidad (§5.3) y volvería a permitir servicio gratis |

**Recálculo y concurrencia:** `effective_rank` se recalcula, dentro de la misma transacción que provoca el cambio y **bajo el advisory lock por usuario** (§5.7), al: crear o reactivar un item, cancelar un item, cancelar un lote, reordenar un lote, o cerrar un job. El lock por usuario es necesario porque dos reordenaciones simultáneas de lotes solapados son *leer-decidir-escribir* sobre el mismo conjunto de filas (I14). **No** se toma el lock del scheduler: un `effective_rank` momentáneamente antiguo solo puede alterar **cuál de las pistas del propio usuario** se sirve primero, nunca la equidad entre usuarios, y se corrige en el siguiente claim. La reconciliación periódica (§9) verifica que el valor materializado coincide con su derivación y lo repara.

#### 16.7 Lista grande ≠ concurrencia grande

Cuatro magnitudes distintas que la UI y la configuración **no** deben mezclar:

| Magnitud | Qué es | Quién la limita |
|---|---|---|
| **Tamaño del lote** | cuántas pistas registra un "Download all" | **Nadie.** Prohibido cualquier tope artificial justificado por concurrencia (D-82) |
| **Solicitudes diferidas** | items admitidos sin fila `job_requester` todavía | El excedente sobre la cuota; se drenan solas (§5.7) |
| **Solicitudes activas** | filas `job_requester` activas del usuario | `max_active_requests_per_user` (§5.7, D-57) |
| **Jobs suyos en curso** | descargas simultáneas reales | `max_concurrent_jobs_per_user` (§5.10) y `max_parallel_jobs` de la instancia (§13) |

**Un lote de 500 pistas con 2 descargas activas y 498 esperando es un estado normal y correcto**, no una anomalía ni un fallo de configuración. La UI debe poder expresarlo sin alarmar.

**Choque real detectado con D-57 y cómo queda:** tal como estaba escrito, el §5.7 solo difería el excedente para `playlist_import`; cualquier otro lote habría sido **rechazado** al alcanzar la cuota. Con `max_active_requests_per_user = 50`, "Download all" sobre una playlist de 500 se habría comportado como el "máximo 50 por Download all" que D-82 prohíbe. **Corregido en §5.7:** la cuota cuenta **solicitudes activas**, nunca el tamaño del lote; el excedente queda `deferred` y se admite solo, en orden de `effective_rank`, conforme se liberan huecos. **Ninguna pista del lote falla por cuota** y el usuario ve "en cola", no un error.

#### 16.8 La equidad global se mantiene

Un lote grande no cambia nada de lo decidido en §5, y conviene dejar escrito por qué:

- El lote no crea slots: crea filas. Los slots los reparte el planificador (§5.2).
- 500 pistas de un usuario **no pueden monopolizar la cola** (D-56): su `V_u` sube con cada claim y el turno pasa a otro (§5.5); además no puede tener más de `max_concurrent_jobs_per_user` en curso (§5.10).
- El cobro es **por job y usuario**, no por relación de lote (§5.3): tener la pista en tres listas no da ni quita servicio.
- Un lote grande **sí** ralentiza al propio usuario, que es lo correcto y lo esperable.

#### 16.9 Progreso por pista

Producido por el backend, nunca inventado por el cliente: `percent`, `bytes_done`, `bytes_total`, `speed_bps`, `eta_s`, **cuando estén disponibles**, con `null` honesto cuando no lo estén (§11, D-37). Se entrega por el canal Realtime **a cada solicitante por separado** y siempre existe el `GET` de resincronización para el modo degradado (ADR-0009, ADR-0011).

#### 16.10 Progreso agregado del lote

Se **deriva** de los items (nunca contadores duplicados, §11) y contiene: `total`, `completed`, `available`, `downloading`, `queued` (incluye diferidas y pausadas), `needs_pick`, `failed`, `cancelled`.

**Base de cálculo (D-83, 2026-09-15):** todos los contadores y el estado derivado del lote se calculan **sobre la proyección enmascarada por pista del §16.1 del propio usuario**, **nunca sobre el estado global del job**. Por ejemplo: un item que el usuario canceló cuenta en `cancelled` aunque el job siga descargando para otros, y **no** cuenta en `downloading`. Ninguna consulta de este ADR que llegue a un usuario sin `downloads.queue.read` se calcula sobre el estado global.

**`NEEDS_PICK` y `FAILED` no bloquean el resto del lote** (D-33, D-53): las demás pistas siguen su curso y el lote sigue progresando.

Estado conceptual del lote, **derivado** y evaluado en este orden de precedencia:

| Estado | Condición |
|---|---|
| `in_progress` | queda algún item en `deferred`, `active` o descargando |
| `cancelled` | el usuario canceló el lote (§7.8) y no queda nada en curso |
| `waiting_for_choices` | nada en curso y **queda al menos un** `needs_pick` (tiene prioridad sobre los fallos porque es lo accionable: al resolverlo, el lote vuelve a `in_progress`) |
| `completed_with_errors` | nada en curso, sin picks pendientes, **al menos un** `failed` |
| `partially_completed` | nada en curso, sin picks ni fallos, **al menos un** `cancelled` individual |
| `completed` | todos los items `fulfilled` |

Todos menos `in_progress` son **terminales a efectos de retención** (§14) y de presentación, pero **reversibles por acción del usuario**: resolver un pick o pulsar "Try again" devuelve el lote a `in_progress`. Es deliberado: un lote no se "cierra" a espaldas del usuario mientras él pueda hacer algo útil con él.

#### 16.11 "Cancel Download All"

La semántica completa está en **§7.8** y se resume aquí porque es el punto más fácil de implementar mal:

1. Cancela **las relaciones del usuario pertenecientes a ese lote**, no "sus descargas".
2. **No destruye jobs compartidos**: si otro usuario espera esa pista, el job continúa (§7.2) y el que canceló deja de verlo.
3. **No cancela el interés global del propio usuario** si la pista sigue viva en otro lote suyo: solo desaparece la relación del lote cancelado y se recalcula `effective_rank` (§7.7, §16.6).
4. Las diferidas del lote se descartan sin haber consumido cuota.
5. Los jobs en `validating` no se abortan (§7.3): los bytes ya están y el asset beneficia a la pool.
6. Es idempotente y no devuelve coste de equidad ya cobrado (§7.6).

### Reconciliación tras restaurar y usuarios desactivados (D-88, D-94)

**Operaciones expuestas como API de módulo, idempotentes y ejecutables sin el worker** (ADR-0003, frontera 13; fase 6 de ADR-0010):
- purgar `job_requester`, `bulk_download_request` y sus ítems, las solicitudes diferidas y el `user_scheduler_state` de un usuario eliminado;
- recalcular `effective_rank` de los usuarios afectados;
- cancelar los jobs que queden **sin ningún solicitante vivo**.

Se mantiene la regla ya establecida: **un job compartido continúa para los demás**, y solo se cancela cuando no queda nadie esperándolo. Ejecutar la purga dos veces no cambia nada: es idempotente por construcción, porque opera sobre la ausencia de filas, no sobre un contador.

**Usuario desactivado (D-24).** Mientras una cuenta está desactivada, **sus solicitudes quedan excluidas del planificador**: sus filas `job_requester` pasan a no elegibles, igual que en una pausa propia (§6), y **el job no se cancela para los demás**. Al reactivarla vuelven a ser elegibles conservando su `effective_rank`, así que no pierde su sitio por haber estado desactivada.

Es la consecuencia directa de que una cuenta desactivada no puede usar el servicio (D-24): si sus descargas siguieran avanzando, la desactivación sería cosmética. **Si el owner prefiere además cancelar sus solicitudes al desactivar, es una decisión suya**, no una consecuencia de lo ya decidido.

## Rationale

- El modelo `TrackIdentity → job → requesters` es el único que satisface a la vez D-09 (no duplicar), D-34 (ver solo lo mío), D-35 (cancelar y priorizar lo mío), D-45/D-58 (atribución administrativa y caduca) y D-56 (equidad) sin poner atribución en el catálogo.
- **El lote de D-82 se coloca encima de ese modelo y no dentro de él.** Un `BulkDownloadRequest` agrupa solicitudes y guarda el orden que el usuario ve; la ejecución sigue siendo del job compartido. Así "Download all" hereda gratis la deduplicación, la equidad, la cancelación cooperativa y la privacidad, en vez de reimplementarlas por pantalla —que es justamente lo que el owner prohíbe y lo que Downtify hacía.
- **`FAILED` y `NEEDS_PICK` son problemas distintos con remedios distintos**, y mezclarlos es una pérdida de información para el usuario: uno se arregla reintentando y el otro decidiendo. El ADR tenía los dos estados en el job pero no decía qué ve el usuario; §16.1 cierra ese hueco.
- **La consolidación de prioridades con lotes solapados es el punto técnicamente delicado de D-82.** Guardar un rango por `(usuario, job)` era una simplificación válida mientras cada pista llegara por un único camino; con listas solapadas deja de serlo. Derivar el rango con un `min` lexicográfico documentado mantiene un solo job, no pierde información, es reversible y es explicable en una frase. Y es seguro precisamente porque agrega **dentro** de un usuario, no entre usuarios: lo que reparte servicio sigue siendo `V_u`.
- **Separar el tamaño del lote de la concurrencia** evita el error más habitual en este tipo de sistemas: convertir una cuota de admisión en un tope de producto. Una lista de 500 se pide entera; lo que se regula es el ritmo, no el deseo.
- Poner la cola en PostgreSQL no es conformismo: es que el estado que de verdad importa (solicitantes, atribución, lotes, intentos, retención, relojes de equidad) ya está allí y debe ser transaccional con la creación del job y con la reclamación.
- **La equidad tenía que ser por usuario y no por job**, porque el recurso escaso no es el job sino el slot de descarga, y el abuso posible no es "pedir una pista muy prioritaria" sino "pedir dos mil". El reloj virtual mide exactamente eso.
- **Cobrar a todos los solicitantes de un job compartido** es lo que impide el único ataque no trivial contra un planificador justo con jobs deduplicados: obtener servicio gratis sumándose a lo que ya está pedido.
- **La regla de anclaje** es la diferencia entre un planificador justo y uno que regala la cola al primero que vuelve de vacaciones. Sin ella, `V_u = 0` sería un privilegio.
- **Serializar la decisión de planificación (§5.9) es la decisión de diseño central de la revisión de consistencia.** Un planificador justo es, por definición, una secuencia de decisiones que dependen unas de otras a través de un estado compartido. Con `READ COMMITTED` y varios selectores, ese estado se lee obsoleto justo cuando hay contención. Se puede pelear con la carrera (reintentos, condiciones extra, `SERIALIZABLE` con `40001`) o **eliminar la clase entera** imponiendo un orden total sobre las decisiones.
- **El tope por usuario (§5.10) existe porque la equidad temporal no es equidad instantánea.** El reloj virtual reparte a lo largo del tiempo, pero con 2–4 slots "a lo largo del tiempo" puede significar "toda la instancia descargando lo de uno durante veinte minutos".
- **Documentar la semántica de `SKIP LOCKED` con `LIMIT` no es pedantería.** El modo de fallo —worker ocioso con cola llena, sin error, sin log— es de los que se depuran durante días.
- Separar *pick de identidad* de *pick de fuente* resuelve la tensión §0.1-2 sin casos especiales: "Needs your pick" existe con y sin job, como exige D-44, y se proyecta igual en la UI.
- Los estados aparcados (`awaiting_pick`, `paused`) evitan el patrón de Downtify de que una pista dudosa simplemente falle, y evitan también que bloquee la cola o el lote.
- La cancelación por solicitante con continuación del job, y ahora **por relación de lote**, son la consecuencia directa de tener una pool compartida y listas solapadas: el trabajo ya iniciado sirve a todos y cancelar una lista no es renunciar a la pista.
- Retener la atribución 30 días y no 90 es coherente con el resto del proyecto: la atribución existe para operar, no para vigilar. El lote hereda esa retención porque es atribución con estructura.

## Consequences

### Positive
- Los jobs sobreviven a reinicios, a caídas de worker y a actualizaciones de yt-dlp. **Los lotes también**, con su orden y sus diferidas.
- Nada se descarga dos veces; la convergencia es un índice, no un `if`. **Pulsar "Download all" dos veces no hace nada**, por construcción y no por una comprobación en el cliente.
- **Una sola implementación de descarga sirve a todas las pantallas actuales y futuras**: basta que la pantalla sepa producir una lista ordenada de pistas.
- La privacidad entre usuarios es estructural: lo que ve un solicitante sale de su propia fila, y la equidad no publica posiciones globales. Los lotes son privados y nadie ve los de otro.
- **Nadie puede monopolizar la cola**, ni pidiendo mucho (planificador + cuota), ni pidiendo lo que otros ya pidieron (cobro a todos los solicitantes), ni pausando y reanudando (anclaje), ni aprovechando la concurrencia para ocupar todos los slots a la vez (serialización + tope por usuario), **ni pidiendo listas enormes (diferimiento, no rechazo)**.
- **La garantía de equidad es independiente del despliegue**: el mismo comportamiento con un worker de N slots que con N workers de un slot, y es comprobable (§15).
- "Repriorizar lo mío" tiene un efecto real y explicable, **también con listas solapadas**, y sin filtrar nada a los demás.
- El usuario distingue por fin *"falló"* de *"elige tú"*, que son acciones distintas.
- Tres servicios siguen bastando (`api`, `worker`, `postgres`); el lote son dos tablas y una derivación.
- La atribución caduca sola: la instancia no acumula un historial de quién pidió qué ni de qué listas descargó de golpe.

### Negative / trade-offs
- La cola vive en la base de datos transaccional: el progreso genera escrituras y obliga a la regla de muestreo del §11 y a vigilar el *bloat* de la tabla (autovacuum).
- **Dos tablas más y una columna derivada.** `effective_rank` hay que recalcularlo y verificarlo (§9); una derivación materializada siempre puede quedar desincronizada y por eso existe I14 y la reparación periódica. La alternativa —calcularlo en cada claim con un `JOIN` a los items— evitaría la desincronización pero metería el coste en la sección serializada del §5.9, que es justo donde no se quiere.
- **La reclamación deja de ser un `ORDER BY` puro.** Es una consulta con `DISTINCT ON` por usuario más un `JOIN`, y escribe en `user_scheduler_state` en cada claim.
- **Se introduce un punto de serialización explícito** (§5.9), más un lock por usuario que ahora también cubre la creación y reordenación de lotes. Una importación grande y un "Download all" del mismo usuario se serializan entre sí; es lo deseable, pero significa que dos acciones masivas suyas no corren en paralelo.
- **La selección es una consulta de dos sentencias**, no una sola atómica, porque `FOR UPDATE` no convive con `DISTINCT`.
- **El tope por usuario puede dejar slots ociosos** si se configura mal; se mitiga con la relajación por ausencia de competencia, que a su vez introduce un retraso acotado.
- **Hay tres palancas configurables que se parecen** (cuota de solicitudes, tope de slots, pesos) y un administrador puede confundirlas; ahora además hay que explicarle que **ninguna limita el tamaño de una lista**.
- **El entrelazado entre lotes solapados (§16.6) puede sorprender**: un usuario que pulsa "Download all" en dos playlists verá avanzar las dos a la vez, no una y luego la otra. Es coherente con el `min` y con lo que él pidió, pero hay que redactarlo bien en la UI.
- **Un lote es una foto, no una suscripción**: si la lista crece después, hay que volver a pulsar. Evita un mecanismo de sincronización que nadie ha pedido, a costa de una expectativa posible.
- **Las diferidas son un estado nuevo que explicar**: "pedido pero aún no en cola" es una distinción real y sutil; mal redactada parece un fallo.
- **Las pruebas se encarecen**: los invariantes del §15 exigen PostgreSQL real y concurrencia real en CI, con inyección de fallos, ahora también para el lote (I12–I15).
- Un job interrumpido se reintenta **desde cero**: sin reanudación parcial se gasta ancho de banda repetido en ficheros grandes.
- `awaiting_pick` introduce trabajo humano en un pipeline automático; sin la caducidad se acumularía indefinidamente, y con ella aparece el caso raro del `pick_expired` que se presenta como pick y no como fallo.
- La equidad es **difícil de explicar en la UI**: un usuario puede ver que su cola no avanza aunque él haya puesto una pista la primera.
- El modelo de coste por defecto (`job_count`) trata igual una pista de 3 minutos y una de 20.
- La regla de no abortar en `validating` significa que una cancelación en el último segundo consume igualmente CPU y disco.
- Con varios workers, `max_parallel_jobs` es un producto, no un techo absoluto: hay que documentarlo para no sorprender al admin.
- La atribución de 30 días implica que un incidente detectado tarde puede ser ya inauditable a nivel de "quién".

## Qué queda abierto

1. ~~Función de agregación de prioridades~~ — **CERRADO por D-56** (fair scheduling por usuario, algoritmo en §5). ~~Tope de solicitudes activas por usuario~~ — **CERRADO por D-57** (§5.7). ~~Pausa por usuario en la UI~~ — **CERRADO por D-57** (§6). ~~Comportamiento del planificador con `worker = 1..N`~~ — **CERRADO por la revisión de consistencia 2026-09-12** (§5.2, §5.9, §5.10, §15). ~~Modelo de descarga en lote y estado por pista~~ — **CERRADO por D-82** (§16).
2. ~~Retención de jobs terminales y de la atribución~~ — **CERRADO por D-58** (30 días configurables, §14). Queda por fijar el valor por defecto de la retención del **estado técnico** del job, que D-58 desacopla de la atribución.
3. **Valores de arranque de la equidad** que el owner puede querer revisar cuando haya una instancia real: `admin_priority_max_share` (50 %), `max_queue_wait` (6 h), `fairness_cost_model` (`job_count`), `max_active_requests_per_user` (sin valor por defecto en código; debe fijarse en la configuración de despliegue), `per_user_slot_share` (50 %) y `max_concurrent_jobs_per_user` (derivado si no se fija), `claim_scan_limit` (16), `lock_timeout` del claim (5 s) y los pesos por usuario.
4. **Descargas reanudables**: depende de si `AudioSource`/yt-dlp ofrece rangos fiables en la práctica. Fuera de v1; se mide antes de decidir.
5. **Matriz real de codecs en Android y Windows** (D-39) para decidir cuándo el job debe producir además una transcodificación de ingesta o dejarlo todo a la caché de streaming. Va a ADR-0008 (Streaming and Audio, D-62).
6. **Política de sustitución de asset** si aparece una fuente mejor (residuo 5 de ADR-0001).
7. **Notificaciones de finalización** fuera de la app (UI-Q28) y su relación con `JobEvent`; con D-82, el evento natural es "lote terminado", no "pista terminada".
8. **Cuotas de almacenamiento por usuario o por instancia** (residuo de ADR-0004). Distinto de la cuota de solicitudes del §5.7 y del tope de slots del §5.10.
9. **Valores definitivos** de `lease_ttl`, `max_attempts`, backoff, `pick_ttl` y concurrencia, que se calibran con una instancia real.
10. **Registro central de claves de advisory lock** — **CREADO el 2026-09-12**: `docs/specifications/advisory-lock-keys.md`. Enumera los cinco usos conocidos (migraciones de ADR-0004 §7, exclusión de `api` de ADR-0006 §7, scheduler periódico de ADR-0003 §55, scheduler de adquisición de §5.9 y cuota por usuario de §5.10), fija las reglas de uso y deja los valores de `classid` como asignación propuesta. **Pendiente de actualizar** para hacer explícito que el lock **por usuario** cubre ahora también la creación, reordenación y cancelación de lotes (§16.6), y el orden de adquisición del §5.9(b).
11. **Contrato HTTP y eventos del lote (D-82), fuera de este ADR.** ADR-0011 solo define `POST /me/downloads` por pista y ADR-0009 solo eventos `download.*` por job. Faltan: el recurso del `BulkDownloadRequest`, su progreso agregado, la reordenación, "Cancel Download All" y el evento de lote (con coalescencia, porque un lote de 500 no puede producir 500 eventos independientes). La **semántica ya está decidida aquí** y esos ADR solo deben expresarla; hay que hacerlo **antes de congelar `/api/v1`**.
12. **Estabilidad del `source_ref` de los lotes efímeros** (`search_result`, `manual_selection`): qué se guarda exactamente para que la UI pueda decir de dónde salió un lote sin conservar la consulta completa. No afecta al algoritmo.
13. **Normalización del rango por tamaño de lote** (§16.6, alternativa descartada): se revisa solo si el entrelazado entre lotes solapados resulta molesto en uso real.
14. **Entrada en `EnsureAvailability` de peticiones que todavía no tienen `track_id`** (añadido 2026-09-15, D-84). La firma canónica del §3 recibe `(track_id, variant_key)`, pero una fila de importación (D-31) o un loved track (D-44) pueden llegar solo con una referencia externa y quedarse en un pick de identidad **antes** de que exista `Track`. Además, `bulk_download_item.track_id` no admite nulos, mientras que §16.1 proyecta picks de identidad dentro de un lote (`playlist_import`). Hay que decidir cómo entra ese caso por el mismo punto de entrada sin crear una segunda firma, **antes de congelar `/api/v1`**. Queda reportado como bloqueo de la revisión final; este ADR no lo resuelve.

## Validation / revisit trigger

Se revisa esta decisión si:
- se mide contención real en la reclamación (p. ej. > 20 claims/s sostenidos, o latencia de claim > 1 s con la cola caliente), único escenario que justificaría un broker o Redis;
- **la espera por el advisory lock del §5.9 deja de ser despreciable** (p. ej. p95 > 100 ms, o utilización sostenida > 20 %), lo que obligaría a repartir el lock por partición de usuarios o a volver a una selección optimista con reintentos;
- **el lock por usuario se convierte en el cuello de botella de la admisión** de lotes grandes (p. ej. crear un lote de 500 tarda más de unos pocos segundos), lo que llevaría a trocear la admisión en páginas dentro de la misma transacción lógica;
- **`claim_abandoned` o las iteraciones por claim dejan de ser ~0**, señal de que hay reclamaciones fuera del camino serializado;
- **se observa ocupación de slots inferior al número de jobs elegibles** de forma sostenida: es la firma del fallo del §5.2.1 y debe tratarse como incidente, no como lentitud;
- **la reconciliación de `effective_rank` (§9) encuentra deriva con frecuencia**, señal de que hay escrituras de relaciones fuera del camino con lock por usuario;
- **las solicitudes diferidas dejan de drenarse** (antigüedad de la diferida más vieja creciendo), señal de que el disparador por evento y el de respaldo fallan juntos o de que la cuota está mal dimensionada;
- la consulta de selección justa del §5.2 resulta ser el cuello de botella de la reclamación, lo que llevaría a materializar el conjunto de cabezas en vez de calcularlo en cada claim;
- se observa que la promoción por envejecimiento (§5.6) se dispara con frecuencia, señal de que la reserva administrativa o los pesos están mal configurados;
- **la relajación del tope por ausencia de competencia (§5.10) se activa casi siempre**, lo que indicaría que el tope está mal dimensionado o que la instancia es de un solo usuario activo y el tope sobra;
- se observa que la dispersión de `virtual_time` entre usuarios activos crece de forma sostenida, lo que indicaría que el modelo de coste `job_count` no refleja el servicio real y hay que pasar a `bytes`;
- la tabla de jobs muestra bloat o carga de autovacuum atribuible al progreso, lo que obligaría a mover el progreso a una tabla desacoplada o a memoria con persistencia periódica;
- la proporción de `awaiting_pick` hace que la cola dependa del usuario para avanzar (síntoma de umbrales mal calibrados en ADR-0001);
- **los usuarios reordenan lotes solapados y el resultado les resulta incomprensible**, lo que reabriría la normalización por tamaño de lote (§16.6) sin tocar el resto del planificador;
- aparecen jobs envenenados recurrentes, lo que indicaría que el aislamiento del worker es insuficiente;
- los usuarios reportan que la equidad es incomprensible en la UI, lo que afectaría a la redacción de §5.8 pero no al algoritmo;
- aparece una segunda `AudioSource` (D-16), que introduciría selección de fuente y fallback dentro del job.

## Enmiendas de M14 (2026-10-19, `docs/specifications/m14-download-all.md` §11)

### §16.0 punto 2

**Enmienda M14 (2026-10-19).** La pista suelta **no** se persiste como lote de 1. «No
hay dos caminos» se cumple en `ensure_playable`, que es el único que crea solicitudes
y jobs. Por eso la «relación propia» del §16.1 es: `job_requester` vivo **o** item de
lote vivo sin solicitud (`deferred`, `needs_pick`) **o** pick de identidad propio.
Cancelar un lote retira la solicitud sólo si no queda otro item vivo del usuario y
`origin = download_all` (`m14-download-all.md` §3.3).

### §3 (firma)

**Enmienda M14.** La implementación de M14 no pasa `bulk_id` a `ensure_playable`: el
lote enlaza item → job con el `job_id` devuelto, y comparte transacción y clave 5
mediante un núcleo que recibe la conexión de quien llama (`m14-download-all.md` 1j).

### §16.2

**Enmienda M14.** `source_kind` gana `external_album` (`source_ref = ytmusic:<browseId>`);
`liked` usa `source_ref = 'liked'`. `bulk_download_request.state` ∈ `active` ·
`finished` · `cancelled`, con único parcial `(user_id, source_kind, source_ref)` sobre
`active`, y `created_session_id`. **Repetir con un lote activo se une a él** (D-217);
sólo cuando terminó se crea uno nuevo. Item: `track_id` nulo con `external_video_id`,
`deferred_reason` ∈ `quota`·`identity`·`materialization`·`daily_cap`,
`display_snapshot`, `resolution_id`, `attempts`, `next_attempt_at`. Las pistas ya
disponibles en la foto no generan item. `eff_*` se crean en M15.

### §5.7 «Drenaje de diferidas» (sustituye el apartado (c))

**Enmienda M14.** El drenaje (identidad, materialización, cuota, tope diario) lo hace
una tarea de `melora-api` con exclusión por `classid 9` sostenida todo el turno, no
`melora-worker`: lee y escribe datos privados y la frontera 7 de ADR-0003 lo prohíbe
al worker (0016). El disparador (a) pasa a ser «en el siguiente turno del drenador».

### §16.10

**Enmienda M14.** `fulfilled`/`failed` del item se derivan al leer del estado del job y
el drenador los asienta como caché; la convergencia de D-217 recalcula «en curso» en
línea. «Try again» por el camino suelto no reabre el lote (deuda).

## Enmienda 2026-10-21 (M15, ADR-0028)

- **§5.1:** el coste es `job_count` (D-231); el modelo `bytes` sale del alcance y no hay peso por usuario
  (`weight` no existe).
- **§5.2, §5.9, §9:** la selección, la reclamación, el cobro, el intento (`job_attempt`), el ritmo y la
  lectura del freno corren en `public.melora_claim_jobs` (`SECURITY DEFINER`, clave 4, una transacción
  corta; ADR-0028 §2.3). El cobro va a la instantánea de solicitantes `active` tomada con `FOR SHARE`.
  Orden total de bloqueos: clave 4 → `acquisition_scheduler` → `job_requester` → `user_scheduler_state`
  → `acquisition_job` → `job_attempt` → clave 10 (al confirmar); la reclamación toma todas las filas con
  `NOWAIT` (el anclaje, con `SKIP LOCKED`) y no espera ninguna; la pausa y la reanudación escriben sus
  solicitudes antes que `paused_at` (ADR-0028 §2.5). **§5.2.2 cambia:** cuando un candidato de las
  cabezas falla, se salta a su usuario entero en esa llamada en vez de presentar su siguiente job; uno
  de la reserva admin se excluye como job (ADR-0028 §3.4). El worker trata `55P03` y `40P01` como
  «vacío, reintentar tras el sondeo». Con ritmo > 0 se reclama una pista por llamada; el lote de slots
  de §5.9(c) sólo opera con ritmo 0. `lease_expires_at`, `next_attempt_at`, `terminal_at` y `ended_at`
  los escribe la base con su reloj; el latido es `melora_renew_lease` y el worker no escribe
  `locked_by` ni `lease_expires_at` (ADR-0028 §2.1, §2.6). Informe, latido y cierre van atados al
  `attempt_no` del intento, que es lo que distingue dos slots del mismo proceso (ADR-0028 §2.4).
  `melora_worker` tiene `idle_in_transaction_session_timeout` 10 s y `statement_timeout` 30 s, fijados
  fuera de las migraciones (ADR-0028 §2.7).
- **§5.2 (envejecimiento y tope):** el envejecimiento se evalúa sobre la cabeza de cada usuario, así que
  un item de lote viejo no adelanta a la suelta del mismo usuario; el tope por usuario se aplica también
  a los envejecidos (ADR-0028 §3.4).
- **§5.4:** el anclaje se hace en la reclamación, con `user_scheduler_state.was_active`, no en la
  admisión ni al reanudar (ADR-0028 §3.3). Usuario activo = al menos una solicitud `active` sobre un job
  `queued`, `downloading` o `validating`, sin mirar `next_attempt_at` ni el tope. Las filas que el anclaje escribe se toman con `FOR UPDATE SKIP LOCKED`: un usuario con la fila ocupada no se re-ancla en esa llamada, y la renormalización sólo se hace si se consiguen todas. Ninguna transacción toma las claves 4 y 5 a la vez.
- **§5.7:** sin cuota de solicitudes activas por defecto (D-231). El drenador salta a los usuarios con
  pausa propia, y «Resume all» lo despierta con la señal por evento de la enmienda M14.
- **§6:** la pausa propia (D-229) es `user_scheduler_state.paused_at` más `job_requester.state =
  'paused'` en todas las solicitudes `active` del usuario en el momento de pausar. Lo que ya descarga
  termina porque la elegibilidad sólo se mira al reclamar; si falla y vuelve a cola, no se reclama hasta
  reanudar. Una petición nueva durante la pausa nace `active` y arranca (D-234). Mientras está pausado, toda pista suya con la solicitud `paused` se le proyecta igual mientras el job no termine, esté en cola o descargándose porque otro la pidió: «Paused by you», sin `#n`, sin `reprioritize_own`, sin progreso ni avisos de progreso, y rotarla da siempre `409 conflict.not_queued` (D-233, ADR-0028 §1). El freno deja terminar lo que ya descarga (D-235).
  `acquisition_job.state = 'paused'` no se escribe. La pausa global es
  `acquisition_scheduler.admin_paused_at`. Las tres pausas son independientes (ADR-0028 §1). Pausar o
  reanudar en el estado ya pedido no escribe nada; los endpoints tienen limitador por usuario.
- **§8:** se retira el suelo de 5 min de `RateLimited`; lo sustituye el freno de instancia (D-230,
  ADR-0028 §4). «This content isn't available» y `402` pasan a `RateLimited`. El texto, `HTTP Error NNN:`
  incluido, se busca sólo en las líneas de stderr que empiezan por `ERROR:`. El freno lo escribe
  `melora_scheduler_report`, atado al job, a la lease y al intento, un informe por intento; las señales
  de intentos reclamados antes del fin del último freno se absorben. Una señal de bloqueo de un job que
  ya dio otra frena sólo a nivel base; escalar exige señales de ≥ 2 jobs distintos. La racha de «video
  is unavailable» no cuenta reintentos de algo ya `NOT_FOUND`, exige ≥ 2 usuarios distintos con
  solicitud `active` o `paused` en el momento del informe y frena a nivel base. `brake_level` vuelve a 0
  una hora después del fin del freno sin señales, nunca con el freno activo (D-236, ADR-0028 §4.2).
- **§13:** `max_parallel_jobs` es de instancia, contado en la base; se añade el ritmo global entre
  arranques (~20 s ±25 %, D-230) y el freno automático.
- **§15:** «reclamación confirmada» = fila de `job_attempt` confirmada, que crea la propia reclamación.
  I3 se reformula con el ritmo; I6 cuenta reclamaciones confirmadas por usuario respecto a la instantánea
  de solicitantes y no afirma `virtual_time`; I4 e I16 se miden sobre `job_attempt` con el reloj de la
  base; se añaden I16 (ritmo), I17 (freno, olvido, informe único, job repetido, racha), I18 (tres pausas y pausa concurrente con la reclamación, cero `40P01`) e I19 (slot viejo vivo con el mismo `worker_id`); I13 cubre D-237 con un segundo usuario; I14 se prueba contra la rotación. Cierre: I3-I6 e I16-I19 en las dos topologías (ADR-0028 §8).
- **§16.5:** el arrastre se sustituye por **tocar una fila en cola, que rota su lote** (D-227,
  enmienda D-82 §8). Tocar la primera no escribe nada. Las sueltas (también las que están en un lote)
  no rotan. Ver ADR-0028 §5.1.
- **§16.6:** las solicitudes sueltas (`loose_requested_at`) tienen rango `-1` y van antes que todo
  lo de lotes, entre sí por orden de petición (D-228).

## Enmienda 2026-10-24 (M15, revisión final)

- **§1 (`origin`, línea «nunca una rama de comportamiento»): excepción declarada.** `store.LOOSE_ORIGINS`
  (`play_confirm`, `explicit_download`) decide si una solicitud es **suelta** (rango −1, D-228) y, con
  D-239, si volver a pedir una pista en pausa la reanuda. Es la única rama por origen; una vez escrita,
  lo que gobierna el comportamiento es la columna `loose_requested_at`, no el origen. Ver ADR-0028
  §5.2 y su sección «Enmiendas de la implementación y de la revisión final».
- **§15, I4:** el tope por usuario lo fija el **portador** de la cabeza; un co-solicitante de un job
  compartido puede superarlo (ADR-0028, M-1).
- **§5.7 (despertar del drenador):** no hay señal por evento de M14; «Resume all» despierta al drenador
  con un `asyncio.Event` en el proceso de la API y el sondeo sigue de respaldo.

## Enmienda 2026-11-11 (M24c-5, D-345 Q0): reintento manual de un job `failed` compartido

Sustituye, **para el solicitante**, la frase del §8 «Reintento manual … reencola un job `failed` poniendo
`attempts = 0`».

**La regla.** El «Try again» de un solicitante **ya no reencola** el job `failed`. En la misma transacción:

1. **Cierra sus propias filas.** Cierra (`cancelled`, `resolved_at = now()`) **todas** las filas `active` o
   `paused` de ese usuario sobre jobs `failed` de la misma `(track_id, variant_key)`, no solo la del fallo más
   reciente.
   - Esto se hace también cuando converge en un job vivo de otro usuario.
   - Si quedara alguna, reaparecería como fila fallida cuando terminara el intento nuevo.
2. **Entra como petición nueva por el pipeline del §3.** Es decir:
   - crea un job;
   - o, si pierde la carrera o ya había uno vivo, converge con él pasando por **su** cuota.
3. **Reapunta sus items de lote.** Los items de lote del usuario que sigan `active` sobre el job viejo pasan al
   job destino.
   - Sin esto, en la ventana hasta que el drenador los asienta, el lote se cerraría como fallido mientras el
     reintento corre.
   - Los items ya `failed` no se tocan: son historia del lote, y la fila que ve el usuario la gana el job vivo
     por precedencia (`merge_download_rows`).

**Lo que no cambia para los demás.** El job `failed` se queda como está para los demás solicitantes:
- conservan su «Try again»;
- su contador de versión no sube;
- no vuelven a contar en la cuota (§5.7) ni en la equidad (§5).

Si el intento nuevo acaba en `available`, la pista pasa a la pool para todos (§3, D-83), lo que no delata a nadie.

**Por qué.** Reencolar el job de todos cambiaba la fila de otros usuarios sin acción suya (fuga de D-34/D-83) y los
devolvía a la cuota y a la equidad sin pasar por su admisión (`docs/improvements.md` §28.13).

**El reencolado del mismo job** queda reservado al reintento **administrativo** (M24c-6), que afecta a la vez y a
propósito a todos los solicitantes. `store.retry_failed_job` se retira con este cambio, y M24c-6 escribe el suyo.

**Consecuencias aceptadas:**
- `GET /me/downloads/{job_id}` y la cancelación sobre el `job_id` viejo dejan de encontrarlo para quien reintentó.
  El cliente ya casa las filas por pista y variante, y el reintento externo sondea el `job_id` de la respuesta.
- El contador `failed` de la cola de admin no baja si al job viejo le quedan otros solicitantes.
- Una solicitud que venía de un lote pasa a ser suelta (rango −1, D-228), como cualquier petición suelta.

Especificación: `docs/specifications/m24c-downloads.md` §5.

**Precisión 2026-11-11 (M24c-6, `m24c-downloads.md` §6.3.1).** El reintento administrativo **tampoco** reencola
el job `failed`. Por cada F crea un job nuevo, o converge con el vivo, y le mueve los solicitantes no cancelados de F
con su estado (`active` o `paused`), su `origin` y sus marcas de petición. Después cierra las filas de F, que se queda
`failed`.

Así, la frase de arriba sobre «el reencolado del mismo job» deja de valer: **ningún camino reencola un `failed`**.

Motivos:
- cualquier cuenta puede crear un job vivo para la misma variante en cualquier momento, y reencolar en sitio chocaría
  con el índice único parcial y abortaría el lote;
- el reencolado en sitio no avisaba a los solicitantes en pausa (trigger de 0034).

Efecto para los demás: el reintento del admin, que es a propósito para todos, les cambia la fila a la cola. Coste
aceptado: el histórico de `failed` crece (mejoras §48m.1).
