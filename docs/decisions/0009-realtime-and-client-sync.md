# ADR-0009: Transporte de tiempo real y sincronización de estado del cliente

- Status: Accepted
- Date: 2026-09-12
- **Enmienda de M27 (2026-10-25), al final del documento:** nuevo evento `artwork.changed` (llegada del BlurHash y de la portada), entregado sólo a las sesiones que tenían anotada la carátula, y relectura en lote del cliente al reconectar. Fuente: `docs/specifications/m27-artwork.md` §1.10 y §2.5, aprobada en **D-248**; es la mitad «por evento» de **D-246.1**. El transporte concreto lo enmienda también ADR-0027.
- **Revisión 2026-09-16 (D-89, D-94):** tras una restauración no sobrevive ningún stream, no se emiten eventos durante la reconciliación y el bloqueo de credenciales no viaja por este canal.
- **Revisión 2026-09-15 (D-87, nomenclatura):** `capabilities_version` pasa a **`permissions_version`** y el evento `account.capabilities_changed` a **`account.permissions_changed`**, alineados con el campo `permissions[]` de ADR-0011.
- **Revisión 2026-09-15:** incorpora **D-83** (el estado global de adquisición no es visible para quien no lo pidió) y la terminología de **D-84**. **Ya estaba cubierto:** `download.*` y `bulk_download.*` ya se entregaban solo al solicitante o al originador, sin atribución ni número de solicitantes (§9). **Corregido:** `catalog.availability_changed` se entregaba a usuarios *relacionados* por likes, playlists o biblioteca con el valor `Track.availability` de ADR-0001 §7, que incluye `acquiring`; eso revelaba a quien no había pedido la pista que otro la estaba descargando. Ahora transporta **solo la proyección compartida de ADR-0011 §8** (`metadata_only` | `available` | `unavailable`, derivada de assets y nunca de jobs) y **no se emite** cuando solo cambia el estado en vuelo. Se añade además, de forma explícita, la **regla de alcance del estado en vuelo**: `download.*`, `pick.*` de fuente y los eventos de bulk solo van a quien tiene **solicitud propia activa** y dejan de entregarse al cerrarla, y el resumen de bulk se calcula sobre la **proyección enmascarada** del originador (ADR-0011 §10.5). **D-84:** en este ADR `capabilities` significa siempre **permisos de usuario** (`capabilities_version`, `account.capabilities_changed`, filtros administrativos); `server_features[]` pertenece al handshake de ADR-0011 §5 y **no** viaja por el canal. Secciones afectadas: §2, §7.1, §9 y "Validation".
- **Revisión 2026-09-12 (b):** incorpora **D-82** en lo que le toca al canal. **Ya estaba cubierto:** el progreso por pista (`download.progress`), el cambio de estado por pista incluido `failed` (`download.state_changed`), la aparición de `needs_pick` (`pick.pending`) y el cierre de la solicitud propia (`download.request_closed`); también la privacidad, que ya prohíbe el broadcast y la atribución (§2, §3, frontera 4 de ADR-0003). **Corregido:** faltaba por completo el **resumen agregado de una lista o de un bulk**, así que se añaden dos tipos de evento en §9 —`bulk_download.summary_changed` (efímero) y `bulk_download.state_changed` (durable, con los estados terminales `completed`, `completed_with_errors`, `waiting_for_choices`, `partially_completed`, `cancelled`)— y una **regla de coalescencia por bulk** en §7 que impide que 500 pistas conviertan el canal en una manguera: el resumen **no se recalcula por byte**, se mantiene por contadores y se entrega como máximo **1/s por bulk**, y las transiciones masivas de admisión y de cancelación se entregan **como un evento de bulk**, no como 500 durables. Secciones afectadas: §5, §7, §9, "Consequences", "Qué queda abierto" y "Validation".
- **Revisión 2026-09-12:** incorpora **D-74**, **D-75** y **D-76**. D-75 **cierra UI-Q28 para v1**: no hay push, ni email, ni ningún sistema externo de notificación; en v1 las notificaciones y los eventos viven **dentro de MeloraClient y se sirven por SSE**, que es exactamente lo que este ADR ya decidía. D-76 deja el **control remoto de reproducción entre dispositivos fuera de v1** y, con ello, **confirma que SSE es suficiente y que WebSocket no es necesario**: el disparador de revisión hacia WebSocket deja de ser un pendiente de v1 y pasa a ser un **escenario futuro** explícito, con la arquitectura abierta para añadirlo. D-74 saca `personalizationReadiness` a **ADR-0014**: donde este documento decía "el ADR de personalización, aún sin numerar", ahora dice **ADR-0014**, y los estados pasan a ser **`insufficient` · `warming` · `ready`**, cuyo cruce **emite evento por SSE**. Secciones afectadas: §1, §6.6, §8, §9, "Consequences", "Qué queda abierto" y "Validation".
- **Nota de alineación de nombres (D-77):** los identificadores de permiso citados en §3 y §9 deben leerse con el catálogo revisado de **ADR-0006 §1 y §1.1**: `downloads.queue.read-global` → **`downloads.queue.read`**; la salud de proveedor pasa a filtrarse por **`server.status.read`**; `server.settings.read` y `audit.read` no cambian.
- Cierra: **UI-Q27** (WebSocket frente a SSE frente a polling), el residuo 3 de ADR-0003 §"Qué queda abierto" y el módulo 12 (Realtime) de ADR-0003 §2, cuyo transporte quedó explícitamente diferido a este número. Con D-75 y D-76, cierra además **UI-Q28 para v1** y la duda sobre WebSocket en v1.
- Decisiones vinculantes que lo condicionan: **D-09** (si ya se está descargando, se muestra progreso sin crear otro job), **D-13/D-14** (la personalización depende de un proveedor externo vinculado), **D-15** (al vincular o desvincular, el cliente invalida estado y refresca **sin reiniciar la app**), **D-23** (handshake público mínimo y rate limiting), **D-25** (autenticación siempre obligatoria; lista cerrada de endpoints públicos), **D-26/D-28** (access corto, refresh rotatorio, sesiones revocables), **D-33** ("Needs your pick" sin bloquear el resto), **D-34** (cada usuario ve solo sus solicitudes y no sabe quién más espera), **D-35** (control de cola propio frente a administrativo), **D-37** (datos honestos: sin ETA ni porcentaje inventados), **D-40** (fallo de proveedor visible, nunca silencioso), **D-45** (atribución solo administrativa), **D-46/D-47** (nada social; novedades personales), **D-48** (TLS), **D-49** (estado "Personalization warming up", refresco sin reiniciar, métrica de cobertura configurable), **D-54** (Python 3.12+), **D-55** (PostgreSQL obligatorio), **D-74** (`personalizationReadiness`: `insufficient`/`warming`/`ready`, umbrales en ADR-0014), **D-75** (sin notificaciones fuera de la app en v1), **D-76** (sin control remoto entre dispositivos en v1), **D-82** (progreso individual y resumen agregado de TrackList/bulk por SSE, sin recalcular por byte y sin salir del usuario), **D-83** (el estado en vuelo de un job solo llega a quien tiene solicitud propia y a administradores con permiso de descargas), **D-84** (`server_features[]` frente a `capabilities` de usuario; solo terminología en este ADR).
- Depende de: ADR-0003 (topología `melora-api`/`melora-worker`, frontera 4 "Realtime no hace broadcast"), ADR-0004 (`LISTEN/NOTIFY` como transporte interno de eventos), ADR-0005 (§11: progreso muestreado a 1/s y propagado `worker → fila → NOTIFY → api → canal dirigido`; **modelo de bulk y jobs compartidos de D-82**), ADR-0006 (§5 tokens opacos y caché de sesiones invalidada por `NOTIFY`, §9 tickets de media). Coordina con: ADR-0011 (contrato de API, **§8 proyección compartida de `track`, §10 `TrackListItem` y `TrackListDownloadSummary`**), ADR-0008 (streaming), ADR-0010 (runtime y framework), **ADR-0014 (personalización y generación de mixes)**.

## Context

MeloraClient no puede quedarse con una pantalla desactualizada en los casos que el owner ya ha fijado como comportamiento visible:

1. **Progreso y finalización de descargas** (D-09, D-34, ADR-0005 §11). Un usuario que confirma una descarga espera ver avanzar algo y saber cuándo puede reproducir.
2. **"Needs your pick"** (D-33), en sus dos formas: pick de identidad sin job y pick de fuente con job aparcado (ADR-0005 §10).
3. **Cambios de estado de Last.fm** (D-15): vincular, desvincular, error de autorización, fin de la sincronización de loved tracks.
4. **Paso de `warming` a `ready`** (D-49, D-74): la Home debe dejar de mostrar el aviso y cargar los mixes **sin reiniciar la app**, y debe hacerlo cuando el servidor determine que hay señales suficientes, no cuando el usuario tenga la suerte de volver a entrar.
5. **Nueva sesión en la cuenta** y revocaciones (D-28, ADR-0006 §5/§6), incluida la detección de reutilización de refresh.
6. **Cambios administrativos**: permisos efectivos alterados, `downloads.request` retirado (D-35), cola global pausada, cambio de configuración de servidor, salud del proveedor degradada (D-40), usuario desactivado (D-24).
7. **Descarga masiva de una TrackList** (D-82, ADR-0011 §10): una lista cuya cabecera muestra "4 On your server · 1 Downloading · 1 Queued" tiene que actualizarse sola mientras el usuario la mira, y esa cabecera es un **agregado** de N estados individuales. Es el caso que más volumen de eventos puede generar del producto.

Dos restricciones estructurales acotan el diseño y no son negociables:

- **ADR-0003 frontera 4: nada de broadcast.** Todo evento va dirigido a un usuario concreto o a un canal administrativo con permiso. Difundir el progreso a todos los clientes es exactamente el fallo de Downtify (`downtify-map.md` §7) y la fuga de actividad ajena que D-34, D-46 y D-47 prohíben.
- **El despliegue objetivo es doméstico**: `api`, `worker`, `postgres` (ADR-0003 §1), decenas de usuarios, sin Redis ni broker (ADR-0004). Cualquier transporte que exija una pieza de infraestructura nueva parte con una desventaja que tendría que justificar con un beneficio funcional real.

## Options considered

### A. Polling periódico sobre la API

El cliente consulta `/me/downloads`, `/me/picks` y `/me/account` cada N segundos.

A favor: cero infraestructura nueva; reutiliza autenticación, rate limiting y observabilidad de la API tal cual; imposible de romper por un proxy intermedio; degrada perfectamente en Android cuando la app pasa a segundo plano.
En contra: para que el progreso de una descarga se perciba fluido haría falta un intervalo de 1–2 s, lo que multiplica peticiones autenticadas (cada una con validación de sesión y consultas) por usuario y por dispositivo, incluso cuando no pasa nada; y el caso 4 (D-49) llegaría con retraso arbitrario. Rechazada **como mecanismo principal**, conservada como **modo degradado obligatorio**.

### B. WebSocket

Canal bidireccional full-duplex tras un `Upgrade`.

A favor: bidireccional, latencia mínima, un solo socket para todo, es el reflejo habitual del sector.
En contra, para *este* sistema: **no hay ningún mensaje cliente→servidor que necesite el canal**. Todas las acciones del usuario (pedir, cancelar, repriorizar, resolver un pick, vincular Last.fm) son mutaciones con autorización por petición, auditables, idempotentes y ya definidas como endpoints de API (D-05: permisos validados **en cada petición**). Meterlas en un socket persistente obligaría a reimplementar sobre el socket la autorización, el rate limiting (D-23), la idempotencia (D-09) y la taxonomía de errores que la API ya resuelve, y crearía **dos superficies de mutación** con dos modelos de seguridad. Añade además framing, ping/pong y gestión de subprotocolo propios, y una ruta HTTP que muchos reverse proxies domésticos exigen configurar aparte. Rechazada para v1, **y D-76 confirma la premisa**: al quedar el control remoto entre dispositivos fuera de v1, no existe en v1 ninguna función genuinamente bidireccional que lo justifique. **D-82 no cambia esto**: reordenar un bulk (*drag to reprioritise*) es una mutación con autorización y `If-Match`, exactamente el tipo de operación que pertenece a la API (ADR-0011 §10.8), no a un socket.

### C. Server-Sent Events (SSE)

Respuesta HTTP `text/event-stream` de larga duración, unidireccional servidor→cliente, con `id:` por evento y reanudación por `Last-Event-ID`.

A favor: es **HTTP normal**, así que hereda sin esfuerzo TLS (D-48), la cabecera `Authorization` de ADR-0006, el rate limiting del módulo Platform, los logs y las métricas; el sentido del tráfico coincide exactamente con lo que el sistema necesita (notificar); la reanudación por cursor está en el propio protocolo, que es justo el problema difícil (eventos perdidos); una conexión inactiva es un socket y una tarea `async` en un proceso ASGI, sin coste medible en una instancia doméstica.
En contra: unidireccional (irrelevante aquí, ver B); un proxy que bufferice respuestas rompe la entrega si no se desactiva el buffering; el límite de 6 conexiones por origen de los navegadores no aplica porque los clientes de v1 son Flutter nativo en Android y Windows (D-07), pero sí aplicaría a un futuro cliente web sobre HTTP/1.1.

### D. Long-polling

Rechazada: la complejidad de servidor es la de SSE, la de cliente es mayor, y la eficiencia es peor. No aporta nada que SSE no dé.

## Decision

### 1. Transporte elegido: SSE, con polling como modo degradado obligatorio

**Un único endpoint autenticado de eventos**, `GET /api/v1/events` (`text/event-stream`), por sesión.

**WebSocket: fuera de v1, y no por falta de decisión (D-76).** D-76 deja el control remoto de reproducción entre dispositivos fuera de v1, así que **SSE es suficiente y WebSocket no es necesario**. Lo que en la revisión anterior figuraba como "disparador pendiente" queda registrado como **escenario futuro**: si algún día existe control remoto entre dispositivos, un cliente de TV (D-07) o una sesión de escucha sincronizada, se reevalúa el transporte. La arquitectura queda **abierta** para ello: sustituir SSE por WebSocket afecta al transporte y al envoltorio, **no** al catálogo de eventos, al modelo de alcance ni a la semántica de reanudación, porque ninguna mutación vive en el canal.

**Alcance de las notificaciones en v1 (D-75).** Todo lo que este ADR llama "notificación" ocurre **dentro de MeloraClient** y llega por SSE (o por el snapshot del modo degradado). **No hay push del sistema operativo, ni email, ni webhooks, ni ningún destino externo.** Si una descarga termina con la app cerrada, el usuario se entera al volver a abrirla; es una consecuencia aceptada, no un descuido.

**Modo degradado no opcional:** el cliente debe funcionar entero sin el canal. Si el stream falla tres veces consecutivas o el entorno lo bufferiza, MeloraClient pasa a sondear los endpoints de resincronización de ADR-0011 (`/me/state`, `/me/downloads`, `/me/picks`, **`/me/bulk-downloads` y el `GET` de la lista visible**) con un intervalo configurable (arranque: 10 s en pantallas dependientes de descarga, 60 s en el resto) y lo indica en la UI solo si degrada una expectativa visible. Ninguna función del producto puede depender exclusivamente del canal.

> **Y calibrar no es arreglar (D-118, 2026-10-12).** El owner dejó dicho al
> aprobar M13 que la sincronización de estados «no le convence del todo»
> aunque los números ya estén ajustados. Tiene razón y este ADR lo anticipaba:
> el sondeo es el **modo degradado**, y hoy es el único modo porque el canal es
> M19. Lo que sigue no es afinar más el intervalo.
>
> **Calibración medida (2026-10-11, M13).** Los 10 s eran un valor de arranque
> y §13 los dejaba «a calibrar con una instancia real». Ya hay instancia y ya
> hay medida: **cinco descargas reales de punta a punta tardaron 4,7 · 6,6 ·
> 6,9 · 7,2 y 8,2 segundos**. Es decir, **la descarga entera termina antes de
> que el sondeo pregunte ni una sola vez**.
>
> Lo que el owner vio al probarlo: quedándose en la pantalla, la fila salta de
> `queued` a su duración y **el estado `downloading` no se ve nunca**; y
> durante hasta 10 s la fila dice «Queued» con el fichero ya en la pool.
>
> **El techo sigue siendo 10 s.** Lo que cambia es cómo se llega a él: la
> primera consulta se hace pronto (~2 s) y el intervalo se espacia hasta el
> tope. Rápido cuando pasan cosas, tranquilo después; un intervalo corto fijo
> habría pedido igual de a menudo durante una descarga de once minutos.

### 2. Invariante que hace tolerable cualquier pérdida: los eventos transportan estado, no deltas

**Regla dura:** un evento durable describe el **estado actual** de una entidad identificada, nunca una operación incremental ("+1 like", "avanza 3 %"). Consecuencias:

- Recibir dos veces el mismo evento es inofensivo.
- Recibirlos desordenados converge al valor correcto si el cliente aplica un `revision`/`ts` monótono por entidad y descarta lo viejo.
- Perder eventos nunca corrompe: solo retrasa, y el snapshot de resincronización lo repara.

Esto vale también para los agregados de D-82: `bulk_download.summary_changed` transporta **el resumen completo** (`total`, `available`, `downloading`, `queued`, `needs_pick`, `failed`, `cancelled`), nunca un incremento de contador. Es lo que permite descartar los intermedios sin perder corrección.

**Regla dura complementaria (relación con ADR-0011):** todo estado alcanzable por un evento es alcanzable por una lectura de API. **No existe estado que solo viaje por el canal.**

**Qué NO viaja por el canal, nunca:** bytes (D-41), secretos (ADR-0006 §10), atribución de descargas a usuarios no administradores (D-45), identidad o número de otros solicitantes (D-34), ninguna actividad de otro usuario (D-46, D-47), **ni estado de adquisición en vuelo a un usuario sin solicitud propia activa sobre ese job** (D-83; §9, regla de alcance del estado en vuelo). Los eventos llevan **referencias y campos mínimos**; el cliente recupera el objeto completo por API, donde la autorización se evalúa una sola vez y en un solo sitio.

### 3. Autenticación, alcance y ciclo de vida del canal (ADR-0006)

- **Apertura:** `Authorization: Bearer <access token>` en la cabecera. **No se admite el token en la query string** (ADR-0006 §B.3) y **no se usan los tickets de media** del §9: aquellos existen para bytes consumidos por widgets nativos, y este stream lo abre el cliente HTTP de la app, que sí propaga cabeceras con fiabilidad.
- **Ligadura a la sesión:** el stream queda atado a `session_id`. La caché de sesiones de ADR-0006 §5 —invalidada por `NOTIFY`— se consulta **en la apertura y periódicamente** (arranque: cada 30 s). Revocar la sesión, desactivar o eliminar al usuario **cierra el stream en menos de un segundo**, igual que invalida sus access tokens y sus tickets de media.
- **Desajuste de duraciones:** el access token dura ~15 min (D-26) y el stream vive más. El stream **no** se cierra al expirar el access token que lo abrió: lo que se comprueba de forma continua es la validez de la **sesión**, que es lo autoritativo. A cambio, el stream tiene un **TTL máximo** (`stream_max_lifetime`, arranque 60 min, configurable): al alcanzarlo el servidor envía `reauthorize_required` y cierra, y el cliente reabre con un access token fresco. Así el canal no se convierte en una credencial de duración indefinida.
- **Cambio de permisos:** un cambio de `permissions_version` (ADR-0006 §1) altera el alcance de lo que ese stream puede recibir. En lugar de reevaluar el filtro en caliente, el servidor emite `account.permissions_changed` y **cierra el stream**; al reabrir, el alcance se calcula de nuevo desde cero. Un canal nunca sobrevive con un alcance obsoleto.
- **Alcance administrativo:** no hay un canal administrativo aparte. Los eventos administrativos se entregan **por el stream personal de cada administrador**, filtrados por capability (`downloads.queue.read`, `server.settings.read`, `server.status.read`, `audit.read`; nombres de ADR-0006 §1 revisado por D-77). Que dos administradores reciban el mismo hecho no es broadcast: es la misma evaluación de permiso hecha N veces.
- **Límites:** `max_streams_per_session = 1` (una reapertura desplaza a la anterior con `superseded`), `max_streams_per_user = 4` (arranque) y un techo de instancia `max_streams_total` (arranque 200). Superarlos devuelve `503` con `Retry-After` y el cliente cae al modo degradado del §1. La apertura del stream está sujeta al rate limiting autenticado de ADR-0011.
- **TLS:** D-48 se aplica igual que al resto de la API; no hay excepción para el canal.

### 4. Fan-out interno: de `NOTIFY` a un stream concreto

```
melora-worker / caso de uso en melora-api
        |  (misma transacción que el cambio de estado)
        v
 user_event (outbox por usuario)  --trigger/NOTIFY-->  canal 'melora_event'
        |                                                     |
        |                                       cada proceso melora-api
        |                                       mantiene 1 conexión LISTEN
        v                                                     v
   lectura por cursor                        filtro por usuarios conectados a ESE proceso
   (replay en reconexión)                                     |
                                                              v
                                             cola acotada por conexión -> SSE
```

- **Una conexión `LISTEN` por proceso `melora-api`**, no por usuario. El coste en conexiones a PostgreSQL es `O(procesos)`, no `O(usuarios)`. Esto es lo que hace viable el diseño en una máquina pequeña.
- La carga de `NOTIFY` lleva solo `{user_id, event_id, type}` (muy por debajo del límite de 8000 bytes); si el proceso tiene a ese usuario conectado, lee la fila del outbox y la entrega. Si no, la ignora. **El filtrado previo a cualquier E/S de socket es lo que materializa la frontera 4 de ADR-0003:** el fan-out interno dentro del proceso de confianza no es visibilidad entre usuarios.
- **Sondeo de respaldo** (arranque: cada 5 s) por si se pierde un `NOTIFY` durante una reconexión a la base de datos, idéntico al patrón ya adoptado en ADR-0005 §A.4.

### 5. Durabilidad: qué se persiste y qué no

| Clase | Se persiste en `user_event` | Reanudación | Ejemplos |
|---|---|---|---|
| **Durable** | Sí, en la **misma transacción** que el cambio de estado | Replay por cursor | fin de descarga, pick pendiente, vinculación de cuenta, cambio de estado de personalización, nueva sesión, cambio de permisos, **admisión y estados terminales de un bulk** (§9) |
| **Efímera** | **No** | Se recupera con un snapshot, no con replay | ticks de progreso de descarga, **resumen agregado de un bulk o de una lista**, progreso de importación y de sincronización de loved |
| **Control** | No | — | `hello`, `heartbeat`, `resync_required`, `reauthorize_required` |

`user_event`: `id` (bigserial), `user_id`, `type`, `payload` (JSONB), `created_at`. Retención **24 h** (configurable); un dato retenido más tiempo no aporta nada porque el snapshot siempre es más barato que un replay largo. La tabla es privada del módulo Realtime; nadie más la lee (ADR-0003 frontera 2).

Escribir el evento durable en la misma transacción que el cambio es lo que evita el fallo clásico de "el estado cambió pero el evento se perdió": o pasan las dos cosas o no pasa ninguna.

**Los ticks de progreso no se persisten** deliberadamente: ADR-0005 §11 ya limita la escritura de progreso a 1/s por job para no hinchar la cola; duplicar ese caudal en una tabla de eventos sería amplificación de escritura pura. Un cliente que se reconecta no quiere los 400 ticks que se perdió, quiere el estado actual.

**El resumen de un bulk tampoco se persiste** (D-82), por la misma razón y con una de más: es **puramente derivado** de los estados individuales, así que el snapshot de ADR-0011 §10.5 lo reconstruye siempre exacto. Persistirlo sería guardar una vista materializada en un outbox.

### 6. Reconexión, reanudación y eventos perdidos

1. El cliente reconecta con `Last-Event-ID: <id>` y backoff exponencial con jitter (arranque: 1 s → 30 s de techo).
2. El servidor responde:
   - **Cursor dentro de la retención** ⇒ replay de `user_event` con `id > last_id` (acotado a `max_replay = 500` eventos), después `hello { resume: "replayed" }`.
   - **Cursor desconocido, caducado o ausente** (primera conexión, cliente que estuvo días apagado, replay que supera el tope) ⇒ `hello { resume: "resync_required" }` y **ningún replay**.
3. `resume: "resync_required"` obliga al cliente a recargar su estado por API (ADR-0011 `/me/state` + los endpoints por dominio que sus pantallas activas necesiten) antes de confiar en lo que muestra.
4. **Riesgo de hueco por orden de commit:** dos transacciones concurrentes pueden asignar `id` en un orden y hacerse visibles en otro, de modo que un `id` mayor se entregue antes de que otro menor sea visible. Mitigación: el replay consulta `id > last_id OR created_at >= (última marca vista - ventana de gracia)` con ventana de arranque de 5 s, y el cliente **deduplica por `id`**. Esto es seguro precisamente por la invariante del §2: los eventos durables llevan estado, así que un duplicado es inofensivo y un reordenado converge.
5. **Heartbeat**: comentario SSE cada 15 s. Sirve para tres cosas a la vez: mantener vivos NAT y proxies, detectar un stream muerto en el cliente y darle al servidor una señal de conexión zombi.
6. **Android en segundo plano:** el sistema matará el socket. No se intenta evitarlo ni se mantiene un servicio en primer plano. Al volver al frente, el cliente reconecta y, si el cursor ya no sirve, resincroniza. **D-75 cierra UI-Q28 para v1: no hay notificaciones fuera de la app**, así que este comportamiento es el definitivo de v1 y no una situación provisional a la espera de push.

### 7. Backpressure

- **Cola acotada por conexión** (arranque: 100 eventos). Nunca se bloquea al productor: un cliente lento no puede frenar el fan-out ni, a través de él, al worker.
- **Política de desbordamiento, en este orden:**
  1. **Coalescencia de efímeros:** de los ticks de progreso se conserva **solo el último por `job_id`**, y del resumen de bulk **solo el último por `bulk_id`**. Un progreso viejo y un resumen viejo no tienen ningún valor. Límite adicional de entrega de 1 tick por job y segundo por conexión, alineado con el muestreo de ADR-0005 §11.
  2. **Descarte de efímeros** restantes.
  3. Si aun así se desborda con **durables**, se descarta la cola entera, se envía `resync_required` y el cliente recarga por API. Degradar a un snapshot correcto siempre es preferible a entregar una secuencia incompleta que el cliente creería completa.
- **Tope de eventos por usuario y minuto** (arranque: 600) para que una importación de 500 pistas no convierta el canal en una manguera: superado el tope, se agregan en un evento de resumen (`import.progress`) y se aplica coalescencia.

#### 7.1 Coalescencia por lista y por bulk (D-82) — regla explícita

Un `Download all` de 500 pistas es el peor caso de volumen del producto, y sin reglas propias reventaría los topes anteriores. Tres reglas, todas del lado del servidor:

1. **El resumen se mantiene por contadores, no por recálculo.** `TrackListDownloadSummary` (ADR-0011 §10.5) cambia **solo cuando una pista cambia de estado**. **Los bytes no cambian el resumen**, así que **un tick de progreso nunca genera un evento de resumen** ni obliga a recontar la lista. Recalcular el agregado por cada tick de 500 pistas es exactamente el fallo que esta regla prohíbe. **Los contadores son los de la proyección enmascarada del originador** (ADR-0011 §10.2 y §10.5), **nunca** los del estado global de los jobs (D-83): una pista del bulk cuya solicitud se canceló pero que otro usuario sigue descargando cuenta como `cancelled`, no como `downloading`, y su progreso deja de entregarse.
2. **Un evento de resumen por bulk y por segundo como máximo**, con coalescencia al último (§7.1 punto 1 de la política de desbordamiento). Varias transiciones dentro de la misma ventana producen **un** `bulk_download.summary_changed`, no N.
3. **Las transiciones masivas no se entregan pista a pista.** En la **admisión** de un bulk (N pistas `not_available → queued`) y en `Cancel Download All` (N relaciones canceladas), **no** se emite un `download.state_changed` por pista: se emite **un** `bulk_download.state_changed` más el resumen. Los estados individuales siguen siendo alcanzables por API (`GET` de la lista, ADR-0011 §9 y §10), que es la fuente de verdad; el cliente, al recibir el evento de bulk, recarga la página visible de la lista. Las transiciones **no masivas** —`downloading`, `available`, `failed`, `needs_pick`, cancelación individual— sí conservan su evento por pista, porque llegan de una en una y son las que el usuario mira.

**Volumen resultante de un bulk de 500 pistas** (orden de magnitud, con los topes de ADR-0005 §5.7 y §5.10):

| Momento | Sin estas reglas | Con estas reglas |
|---|---|---|
| Admisión | ~500 durables de golpe | **1** durable de bulk + 1 resumen |
| Régimen permanente | ~500 ticks/s si todas progresaran, más un resumen por tick | **≤ N ticks/s**, siendo N el tope de slots simultáneos por usuario (ADR-0005 §5.10, del orden de unidades) + **≤1 resumen/s** |
| Terminaciones | 1 durable por pista, a ráfagas | 1 durable por pista, pero **limitadas por el mismo tope de concurrencia**: llegan al ritmo al que se completan, no todas a la vez |
| `Cancel Download All` | ~500 durables | **1** durable de bulk + 1 resumen |
| Total durable en el outbox | ~1500 filas | **~500 + 2** filas, repartidas en el tiempo de vida del bulk |

Con eso, el caudal en régimen permanente queda en el orden de **unos pocos eventos por segundo por usuario**, muy por debajo del tope de 600/min del §7, y el outbox crece de forma lineal y lenta en vez de a ráfagas de cientos de filas. El `max_replay = 500` del §6 sigue siendo suficiente para un bulk normal; si se supera, el camino previsto es `resync_required`, que es correcto por construcción.

- **Coste de conexiones abiertas.** Cada stream inactivo es un socket TLS más una tarea `async` y su cola: del orden de decenas de KiB. Una instancia familiar (20 usuarios × 2 dispositivos = 40 streams) está muy por debajo de lo que un proceso ASGI en Python 3.12 (D-54) sostiene sin esfuerzo. El recurso que de verdad hay que vigilar no son los streams sino las **conexiones a PostgreSQL**, y por eso el `LISTEN` es por proceso (§4). Los topes del §3 existen para que un cliente con un bucle de reconexión defectuoso no agote descriptores.

### 8. Invalidación reactiva y refresco sin reiniciar (D-15, D-49, D-74)

El patrón es **genérico para cualquier integración**, como exige D-15, no específico de Last.fm.

| Evento | Qué invalida el cliente | Resultado visible |
|---|---|---|
| `account.link_changed { provider, state: linked }` | Estado de cuentas vinculadas, Home, Browse/Discover, mixes, radio, recomendaciones, Perfil y Ajustes | El aviso "Vincula Last.fm" desaparece; las pantallas se recargan **sin reiniciar** (enmendado 2026-12-12, ver final) |
| `account.link_changed { state: unlinked }` | Lo mismo, además de purgar cachés locales derivadas de ese proveedor | Vuelta al estado "Vincular Last.fm" (D-15) (enmendado 2026-12-12, ver final) |
| `account.link_changed { state: auth_error \| needs_reauth }` | Estado de la cuenta | Aviso de revinculación, **sin** borrar datos |
| `personalization.status_changed { state: insufficient }` | Home y pantallas personalizadas | Home explica que aún no hay señales suficientes y presenta biblioteca reciente, álbumes guardados, artistas seguidos, historial propio y accesos a búsqueda y biblioteca, **sin presentarlos como personalizados** y **sin fabricar mixes de relleno** (D-49, D-74) |
| `personalization.status_changed { state: warming }` | Home y pantallas personalizadas | Mismo trato honesto, con el aviso explícito **"Personalization warming up"** (D-49): hay señales, todavía no bastantes para generar mixes de calidad |
| `personalization.status_changed { state: ready }` | Home, mixes, Browse, radio | Melora ya ha generado la personalización y la UI la carga **sin reiniciar la app** (D-49) |
| `personalization.invalidated { scope[] }` | Solo el ámbito indicado (`home`, `mixes`, `browse`, `radio`) o los `mix_ids` listados | Regeneración periódica de mixes (D-13) sin tocar el resto |
| `bulk_download.state_changed` | La TrackList afectada (`track_list_ref`) y su cabecera | La lista recarga su página visible y la cabecera muestra el nuevo resumen; en estados terminales, el aviso correspondiente (D-82) |
| `account.permissions_changed` | Permisos, menús administrativos, disponibilidad de acciones | El stream se cierra y se reabre (§3); si se retiró `downloads.request` (D-35), la acción desaparece **y el servidor la rechaza igual** (D-05) |
| `account.status_changed { disabled }` | Todo | Sesión cerrada por el servidor; el cliente vuelve a "Authentication required" |

**`personalizationReadiness` (D-74) vive en ADR-0014.** Este ADR solo fija **cómo se observa**:

- Los estados son **`insufficient` · `warming` · `ready`**. Sustituyen a la tripleta provisional `not_linked | warming_up | available` que figuraba en la revisión anterior de este documento; el caso "sin cuenta vinculada" deja de ser un estado y pasa a ser un **`reason_code`** (`not_linked`) dentro de `insufficient`, porque la falta de vinculación es una causa de cobertura insuficiente, no una dimensión distinta. (enmendado 2026-12-12, ver final)
- **El cruce de umbral emite `personalization.status_changed` por SSE**, y es lo que permite que la Home cambie **sin reiniciar la app** (D-49).
- El evento transporta `state` y `reason_code`, **nunca un porcentaje de cobertura** (D-37): no se muestran métricas inventadas ni se expone la métrica interna.
- **`reason_code` registrados (revisión 2026-09-15, D-84):** `initial_generation_pending` acompaña a `state: warming` desde que el usuario cruza el umbral de ADR-0014 hasta que se publica su **primer** mix. El evento con `state: ready` se emite **solo al publicarse ese primer mix**, nunca al cruzar el umbral, para que el cliente no muestre personalización disponible sin contenido que enseñar (D-49). La generación inicial se escalona según ADR-0014 §3.3; este ADR solo transporta el estado.
- **La métrica compuesta de cobertura, sus señales y sus umbrales los define ADR-0014** (D-74), que además prohíbe los "números mágicos" tipo "20 scrobbles = listo" y prohíbe generar mixes mientras el estado sea `insufficient`. Este ADR no los inventa.
- El servidor evalúa el umbral cuando cambian las señales del usuario (fin de la sincronización de loved, scrobbles nuevos, likes) y en el ciclo del scheduler.

### 9. Catálogo de eventos (forma, no implementación)

**Envoltorio común** de todo evento durable o efímero:

```
id:    <bigint, solo en durables; es el cursor de Last-Event-ID>
event: <type>
data:  { "v": 1, "type": "...", "ts": "<RFC3339 UTC>", "data": { ... } }
```

`v` es `event_schema_version`, anunciado en `hello` y versionado de forma **aditiva** bajo las mismas reglas que la API (ADR-0011 §5). El cliente **debe ignorar tipos y campos desconocidos sin fallar**.

| Tipo | Clase | Alcance | Disparador | Campos de `data` |
|---|---|---|---|---|
| `hello` | control | sesión | apertura | `session_id`, `server_time`, `resume`, `stream_max_lifetime_s`, `permissions_version`, `event_schema_version` |
| `heartbeat` | control | sesión | cada 15 s | — (comentario SSE) |
| `resync_required` | control | sesión | cursor inválido o desbordamiento de durables | `scopes[]` |
| `reauthorize_required` | control | sesión | TTL de stream agotado | `reason` |
| `download.progress` | efímero | solicitante **con solicitud propia activa** | tick ≤1/s (ADR-0005 §11) | `job_id`, `track_id`, `state`, `phase`, `bytes_done`, `bytes_total\|null`, `percent\|null`, `speed_bps\|null`, `eta_s\|null` |
| `download.state_changed` | durable | solicitante **con solicitud propia activa** | transición de estado del job **que no forme parte de una transición masiva de bulk** (§7.1.3) | `job_id`, `track_id`, `state`, `failure_class?`, `failure_reason?`, `retry_at?` |
| `download.request_closed` | durable | solicitante cuya solicitud se cierra | su solicitud queda `cancelled`/`fulfilled` (incluida cancelación administrativa, D-35) | `job_id`, `outcome`, `reason_code` |
| `bulk_download.state_changed` | durable | **originador** | admisión del bulk y estados terminales (D-82) | `bulk_id`, `track_list_ref` (`kind`, `id`), `state` (`active`\|`completed`\|`completed_with_errors`\|`waiting_for_choices`\|`partially_completed`\|`cancelled`), `summary` |
| `bulk_download.summary_changed` | efímero | **originador** | cambio del `TrackListDownloadSummary` **enmascarado del originador** (ADR-0011 §10.5), coalescido a ≤1/s por `bulk_id` (§7.1) | `bulk_id`, `track_list_ref`, `summary` (`total`, `available`, `downloading`, `queued`, `needs_pick`, `failed`, `cancelled`) |
| `pick.pending` | durable | pick de fuente: solicitantes **con solicitud propia activa** · pick de identidad: el usuario u originador cuyo flujo lo generó | pick de identidad (sin job) o de fuente (ADR-0005 §10) | `pick_id`, `kind` (`identity`\|`source`), `origin`, `subject_ref`, `band` (`high\|medium\|low`, **nunca porcentaje**, D-33) |
| `pick.resolved` | durable | mismos destinatarios | resuelto, caducado o descartado | `pick_id`, `outcome` (**sin revelar quién lo resolvió**, D-34/D-45) |
| `catalog.availability_changed` | durable | usuarios **relacionados** | cambia la **proyección compartida** de `Track.availability` (ADR-0011 §8). **No se emite** al entrar o salir de `acquiring` si la proyección no cambia | `track_id`, `availability` (`metadata_only`\|`available`\|`unavailable`; **nunca `acquiring`**, D-83) |
| `library.changed` | durable | usuario | cambio en su estado privado desde otro dispositivo | `scope` (`likes`\|`playlists`\|`saved_albums`\|`follows`), `entity_id`, `revision` |
| `playlist.artwork_changed` | durable | usuario | mosaico regenerado (D-41, ADR-0007) | `playlist_id`, `artwork_ref` |
| `import.progress` | efímero | originador | importación de Spotify (D-30) | `import_id`, `done`, `total`, `phase` |
| `import.completed` | durable | originador | fin de importación | `import_id`, `playlist_id`, `summary` (encontradas, descargadas, ya existentes, pendientes, needs-pick, fallidas) |
| `lastfm.loved_sync.progress` | efímero | usuario | sincronización de loved (D-44) | `sync_id`, `done`, `total\|null` |
| `lastfm.loved_sync.completed` | durable | usuario | fin | `sync_id`, `summary`, `pending_resolution_count` (se reemite con valor 0 cuando se resuelve la última pista pendiente; ADR-0012 §5, punto 7) |
| `account.link_changed` | durable | usuario | vincular/desvincular/error (D-15) | `provider`, `state` |
| `personalization.status_changed` | durable | usuario | cruce de umbral definido en ADR-0014 (D-49, D-74) | `state` (`insufficient`\|`warming`\|`ready`), `reason_code` |
| `personalization.invalidated` | durable | usuario | regeneración de mixes (D-13) | `scope[]`, `mix_ids?` |
| `session.created` | durable | usuario | inicio de sesión en otro dispositivo (D-28) | `session_id`, `device_name`, `platform`, `created_at` (**sin IP ni geolocalización**) |
| `session.revoked` | durable | usuario | cierre remoto o revocación en cascada | `session_id`, `reason_code` |
| `security.refresh_reuse_detected` | durable | usuario | ADR-0006 §6 | `session_id`, `detected_at` |
| `account.permissions_changed` | durable | usuario | cambio de rol o de concesiones (D-24) | `permissions_version` |
| `account.status_changed` | durable | usuario | desactivación/reactivación | `status` |
| `admin.queue_changed` | durable | `downloads.queue.read` | pausa global, reordenación, cancelación administrativa (D-35) | `change`, `queue_paused`, `counts_by_state` |
| `admin.settings_changed` | durable | `server.settings.read` | cambio de configuración (D-36) | `keys[]` |
| `admin.provider_health_changed` | durable | `server.status.read` | `UpstreamChanged` u otra degradación (D-40, ADR-0002) | `provider`, `health`, `error_class` |
| `system.notice` | durable | usuario o capability | mantenimiento, reinicio previsto | `code`, `severity` |

**Cobertura de D-82 en esta tabla, explícita:** cambio de estado por pista ⇒ `download.state_changed`; progreso por pista ⇒ `download.progress`; aparición de `needs_pick` ⇒ `pick.pending`; `failed` ⇒ `download.state_changed` con `failure_class`/`failure_reason` (**distinto tipo de evento que el pick, de modo que el cliente nunca puede confundir "Try again" con "Choose version"**); cambio del resumen ⇒ `bulk_download.summary_changed`; estados terminales del bulk ⇒ `bulk_download.state_changed`.

**Regla de alcance del estado de adquisición en vuelo (D-83).** Un usuario normal **no puede deducir por el canal qué se descarga para otros**:

- `download.progress`, `download.state_changed`, `pick.pending`/`pick.resolved` de **fuente** y los eventos `bulk_download.*` se entregan **solo** a usuarios con **solicitud propia activa** sobre el job (o, en los de bulk, al originador, cuyo resumen ya está enmascarado). Tener la pista en likes, playlists o biblioteca **no** da derecho a recibirlos.
- Un usuario que **se une** a un job existente (ADR-0011 §4a, `joined`) empieza a recibirlos **desde ese momento**; no hay replay de la historia del job anterior a su solicitud.
- Al cerrarse su solicitud (`download.request_closed`), el servidor **deja de entregarle** eventos de ese job aunque siga en curso para otros; su fila vuelve a `not_available` y así lo refleja la lectura por API.
- El único evento que llega a usuarios sin solicitud propia es `catalog.availability_changed`, y transporta la proyección compartida, que **no depende de jobs**. Por eso `available` sí llega a todos los relacionados (que el audio exista no revela quién lo pidió) y `acquiring` no llega a nadie.
- El estado global en vuelo y la atribución solo viajan a administradores, por `admin.queue_changed` con `downloads.queue.read` (D-45).

**Regla de alcance de los eventos de bulk (D-34, D-45, D-46):** `bulk_download.*` se entrega **solo al usuario que creó el bulk**. Un job compartido por dos usuarios produce eventos **en el stream de cada uno según su propia solicitud**; **el progreso de un bulk ajeno no viaja jamás**, ni agregado ni por pista, y ningún evento lleva `requested_by` ni número de solicitantes. Que dos usuarios reciban eventos derivados del mismo job no es broadcast: es el mismo hecho evaluado dos veces contra dos alcances (§3).

**Regla de alcance de `catalog.availability_changed`** (D-47, D-46, D-83): se envía **solo** a usuarios para los que esa pista es relevante por su propio estado —la solicitó, o está en sus likes, sus playlists o su biblioteca— y **solo cuando cambia la proyección compartida** de ADR-0011 §8. Un job de otro usuario que empieza, avanza o falla sin producir asset **no altera esa proyección y no genera evento**. Difundir cambios de disponibilidad del catálogo a todo el mundo, o difundir el estado en vuelo a los relacionados, convertiría la pool compartida en un feed de la actividad ajena, que es exactamente lo que D-47 y D-83 prohíben.

**Ningún evento de este catálogo sale de MeloraClient** (D-75): no hay puente a push, a email ni a un servicio externo. `system.notice` es un aviso **dentro de la app**, no una notificación del sistema operativo.

**Terminología (D-84, precisada por D-87):** en este catálogo los permisos de usuario viajan como `permissions_version` (en `hello`) y `account.permissions_changed`, alineados con el campo `permissions[]` de `/me/bootstrap`. `server_features[]` es un campo del handshake y de `/me/bootstrap` (ADR-0011 §5) y **no** viaja por el canal: un cambio de funciones de instancia implica una actualización del servidor, que cierra los streams, y el cliente lo descubre al releer el handshake al reconectar.

### Tras una restauración (D-89, D-94)

**No sobrevive ningún stream.** Al revocarse todas las sesiones (D-89), cualquier canal SSE queda cerrado. Los clientes **se reautentican** y resincronizan con `GET /api/v1/me/bootstrap` (ADR-0011), que es el mismo camino ya previsto para `resync_required`.

**Durante la reconciliación no se emite ningún evento.** No hay API sirviendo ni sesiones a las que enviar nada: la fase corre con la instancia cerrada al tráfico (ADR-0010). El outbox `user_event` que venga en el backup **no se reenvía a nadie**, porque los cursores de los clientes quedan invalidados junto con sus sesiones.

**`CREDENTIAL_RESET_REQUIRED` no viaja por este canal.** Es una respuesta del contrato de login (ADR-0011) y **no se añade ningún evento** para comunicarlo: un usuario bloqueado no tiene sesión, así que por definición no hay stream por el que avisarle.

## Rationale

- El tráfico que este producto necesita es **unidireccional**: el servidor avisa, el cliente actúa por API. SSE encaja con esa forma; WebSocket resolvería un problema que Melora no tiene —y D-76 confirma que en v1 ese problema no existe— a cambio de duplicar la superficie de mutación y de autorización.
- Ser HTTP corriente hace que el canal herede sin código nuevo el esquema de ADR-0006 (cabecera `Authorization`, sesión autoritativa, invalidación por `NOTIFY` en menos de un segundo), el rate limiting del módulo Platform y TLS de D-48. Un protocolo aparte habría obligado a reimplementar las tres cosas.
- Mantener las notificaciones dentro de la app (D-75) evita en v1 una cadena completa de dependencias externas —servicios de push, proveedor de correo, tokens de dispositivo, consentimiento y privacidad de qué se anuncia en una pantalla de bloqueo— a cambio de una limitación acotada y explicable.
- El problema difícil no es el transporte sino **qué pasa con lo que te perdiste**. La combinación outbox transaccional para lo durable + snapshot para lo efímero + "los eventos llevan estado, no deltas" resuelve pérdida, duplicación y reordenación con una sola idea, en vez de con tres mecanismos.
- **El agregado del bulk es efímero y derivado por decisión, no por descuido** (D-82): como se reconstruye exactamente desde los estados individuales que sí son consultables por API, persistirlo solo añadiría escrituras y la posibilidad de que outbox y realidad discrepen.
- **Coalescer las transiciones masivas en un evento de bulk** es lo que hace que una lista de 500 pistas no sea un caso especial del transporte: el caudal deja de depender del tamaño de la lista y pasa a depender del tope de concurrencia por usuario, que ya está acotado en ADR-0005.
- Exigir que el producto funcione en modo degradado por polling evita el fallo de diseño más caro: que una casa con un proxy que bufferiza respuestas se quede sin poder usar Melora.
- Filtrar por usuario **antes** de escribir en el socket convierte la frontera 4 de ADR-0003 en una propiedad del código de fan-out, no en una convención que alguien pueda olvidar.
- Separar "cómo se observa la personalización" (aquí) de "cómo se calcula" (ADR-0014) evita que este ADR fije umbrales que no le corresponden y deja el evento estable aunque la métrica cambie.
- El coste real en una instancia doméstica lo marcan las conexiones a PostgreSQL, no los sockets de cliente; por eso `LISTEN` es por proceso.

## Consequences

### Positive
- Ninguna pieza de infraestructura nueva: siguen siendo `api`, `worker`, `postgres`.
- Un solo modelo de autenticación y autorización para API y eventos.
- La reanudación por cursor está en el protocolo, no inventada.
- El progreso no genera escrituras extra: los ticks no se persisten, y el resumen del bulk tampoco.
- **Una lista de 500 pistas no es un caso especial**: el caudal de eventos queda acotado por el tope de concurrencia por usuario, no por el tamaño de la lista (§7.1).
- D-15 y D-49 se cumplen con eventos explícitos, así que "refrescar sin reiniciar" es una ruta de código con nombre y no un efecto colateral.
- El modo degradado hace que el producto no dependa de que la red del usuario se porte bien.
- v1 no depende de ningún servicio externo de notificación (D-75), lo que elimina una dependencia, un coste y una superficie de privacidad.
- Sustituir SSE por WebSocket más adelante toca el transporte y el envoltorio, no el catálogo de eventos ni la semántica de reanudación (D-76: la puerta queda abierta).

### Negative / trade-offs
- SSE es unidireccional: la primera función bidireccional obligará a revisar la decisión, no a extenderla.
- Un proxy que bufferiza degrada silenciosamente a polling si el operador no desactiva el buffering; hay que documentarlo en el despliegue.
- El outbox `user_event` es una tabla más que escribir, vaciar y vigilar (retención y vacuum).
- Mantener dos caminos (stream y polling) significa dos caminos que probar y que pueden divergir.
- El replay con ventana de gracia entrega duplicados ocasionales; es seguro, pero obliga a que el cliente sea idempotente de verdad.
- Cerrar el stream ante cada cambio de permisos causa una reconexión visible; es el precio de no arrastrar alcances obsoletos.
- **Coste de la coalescencia de bulk:** al no emitir un evento por pista en la admisión y en la cancelación masiva, el cliente **debe recargar la lista visible** al recibir el evento de bulk. Es una lectura de API más en un momento puntual, a cambio de no recibir cientos de eventos.
- **Dos caminos para el mismo hecho** (evento por pista para lo individual, evento de bulk para lo masivo) exigen una prueba que verifique que ningún estado queda sin llegar por ninguno de los dos.
- **Consecuencia aceptada de D-75:** con la app cerrada no hay ningún aviso; una descarga terminada solo se descubre al volver a abrir MeloraClient. Es una limitación conocida de v1, no un defecto pendiente de arreglar.
- **Consecuencia aceptada de D-76:** no se puede controlar la reproducción de un dispositivo desde otro; quien lo espere de una app tipo Spotify notará la ausencia.

## Qué queda abierto

1. ~~Notificaciones push del sistema (UI-Q28)~~ — **cerrado por D-75 para v1**: no hay push, email ni sistema externo. Si en el futuro aparece una necesidad concreta, **complementarían** al canal, nunca lo sustituirían, y no cambiarían el catálogo de eventos.
2. ~~Control remoto de reproducción entre dispositivos~~ — **cerrado por D-76 para v1**: no existe, y por eso SSE basta. Queda como **escenario futuro** y sigue siendo el disparador principal para reevaluar WebSocket cuando y si se decida como producto.
3. **Valores definitivos** de heartbeat, TTL de stream, retención de `user_event`, tamaño de cola, topes por usuario e intervalos del modo degradado, a calibrar con una instancia real. **Se añade el ritmo máximo de `bulk_download.summary_changed`** (arranque: 1/s por bulk) y **cuántos bulks activos por usuario** se admiten antes de que el agregado deje de ser barato.
4. **Métrica y umbrales de `personalizationReadiness`**: los define **ADR-0014** (D-74). Este ADR fija que el estado es `insufficient`/`warming`/`ready`, que el umbral es configuración de servidor y que su cruce emite `personalization.status_changed` por SSE.
5. **Qué señales exactas cuentan** para pasar de `warming` a `ready` y qué muestra Home mientras tanto más allá de lo que D-49 enumera: también **ADR-0014** (D-74 lista las señales candidatas: top artists, loved tracks, historial y scrobbles, variedad de artistas, artistas similares resolubles, tags o géneros).
6. **Un futuro cliente web** reintroduciría el límite de conexiones por origen y la ausencia de cabeceras en `EventSource`, lo que obligaría a revisar el §3.
7. ~~**Retención y auditoría** de `security.refresh_reuse_detected` y `system.notice` (residuo 7 de ADR-0006).~~ **Cerrado el 2026-09-15:** `security.refresh_reuse_detected` se registra como entrada de auditoría y sigue su retención y su seudonimización (ADR-0006 §13.5); `system.notice` no es auditoría y su retención es la del outbox de este ADR (§5).
8. **Nombres definitivos de los estados terminales del bulk.** Este ADR los transporta tal como los enumera D-82 (`completed`, `completed_with_errors`, `waiting_for_choices`, `partially_completed`, `cancelled`); **la máquina de estados que los produce es de ADR-0005** y, si allí se renombran, este catálogo los sigue de forma aditiva antes de congelar `event_schema_version`.
9. **Si el cliente necesita, además del resumen, saber qué filas concretas cambiaron** en una transición masiva sin recargar la lista. Hoy no: recarga la página visible (§7.1.3). Si se midiera que eso es caro en listas largas, se añadiría un evento con la lista de `item_id` afectados, que sería **aditivo**.

## Validation / revisit trigger

Se revisa esta decisión si:
- **se decide como producto el control remoto entre dispositivos, un cliente de TV (D-07) o una sesión de escucha sincronizada**, que es el escenario futuro que D-76 dejó abierto y el único motivo serio para WebSocket;
- **se decide como producto notificar fuera de la app**, lo que reabriría D-75 y añadiría un destino nuevo sin tocar el catálogo de eventos;
- se mide que los clientes pasan más tiempo en modo degradado que con el stream vivo en despliegues reales tras un proxy doméstico;
- el outbox `user_event` muestra bloat o coste de vacuum atribuible a eventos durables de alta frecuencia;
- **un `Download all` real genera ráfagas de durables por pista**, lo que significaría que la coalescencia del §7.1.3 no se está aplicando y exigiría corrección inmediata más prueba de regresión;
- **el resumen de un bulk se recalcula por tick de progreso** en la implementación, que es el fallo de rendimiento que el §7.1.1 prohíbe explícitamente;
- los `resync_required` se vuelven frecuentes, síntoma de retención demasiado corta o de colas demasiado pequeñas;
- el número de streams simultáneos se acerca a los topes en una instancia real, lo que obligaría a revisar el modelo de procesos antes que el transporte;
- **ADR-0014 necesita transportar por el canal algo más que `state` y `reason_code`** (por ejemplo, una métrica), lo que chocaría con D-37 y obligaría a revisar el §8;
- se detecta que algún evento entrega a un usuario información derivada de la actividad de otro —incluido el progreso de un bulk ajeno—, lo que sería un fallo de la frontera 4 de ADR-0003 y exigiría corrección inmediata;
- **se detecta que un usuario sin solicitud propia activa recibe cualquier señal de adquisición en vuelo** —`acquiring` en `catalog.availability_changed`, un `download.*`, un `pick.*` de fuente o un resumen que cuente pistas ajenas como `downloading`/`queued`—, lo que incumpliría D-83 y exigiría corrección inmediata más prueba de regresión;
- se añade un cliente web, que cambia las premisas de §3 y §7.

## Enmienda de M27 (2026-10-25): `artwork.changed`

Fuente: `docs/specifications/m27-artwork.md` §1.9, §1.10, §2.5 y §3.6 (C7); tabla de §4, fila «0009 /
0027»; aprobada por el owner en **D-248**. Es la mitad «por evento» de **D-246.1** (opción c): lo que
la espera acotada de las respuestas no alcanza (ADR-0007, enmienda de M27 al §10) llega por aquí. El
transporte concreto (canal `melora_artwork`, emisor único, réplica única) está en ADR-0027,
«Enmiendas». Se añade al catálogo del §9 de forma aditiva; el cliente instalado descarta los eventos de
nombre desconocido.

| Tipo | Clase | Alcance | Disparador | Campos de `data` |
|---|---|---|---|---|
| `artwork.changed` | efímero | **sesiones que tenían anotada la carátula** | una carátula gana su BlurHash, su portada, pasa a `unavailable` o se fusiona por hash | `items[]`, cada uno con `artwork_id`, `state`, `blurhash`, `url`, `expires_at` |

```json
{"data": {"items": [
  {"artwork_id": "…", "state": "available", "blurhash": "…", "url": "…{profile}?ticket=…",
   "expires_at": "…"}
]}}
```

- **Forma:** la del objeto `artwork` de ADR-0011 §7 (enmienda de M27) **sin `inherited`**, que es de la
  referencia y no de la carátula. Es también la forma de los elementos de la renovación de tickets.
  Como manda el §2, transporta **estado completo**, no deltas: recibirlo dos veces es inofensivo.
- **Tamaño:** **50 elementos por evento como mucho** (~450 B cada uno, ~22 KB un evento lleno, por
  debajo del tope de 64 KiB del cliente). Si hay más, se mandan varios.
- **Alcance, sin broadcast (frontera 4 de ADR-0003):** se anota por sesión, en memoria de la API, cada
  carátula que sale en una respuesta sin `blurhash` o en `pending`, y las que pide la renovación; cada
  anotación dura 10 min, con un máximo de 2000 ids por sesión. El evento va **sólo** a los streams cuya
  sesión tenía anotado el id, y el id se borra del registro cuando el estado es definitivo (`available`
  o `unavailable`). La URL se firma **en cada stream** con su usuario y su sesión. Nadie recibe ni
  deduce qué carátulas carga otro usuario.
- **Alias:** tras un colapso por hash puede llegar el id de un **alias** con el estado y la URL de su
  superviviente; la URL firma el id del alias y la ruta de bytes resuelve el salto.
- **No es durable y no hay replay** (ADR-0027 ya retiró el outbox en v1). **Tras reconectar o tras un
  reinicio de la API** el registro de interés puede haberse perdido: el cliente, al (re)abrir el stream,
  **relee en lote** sus carátulas `pending` por `POST /api/v1/media/tickets` con `kind: "artwork"`
  (ADR-0011 §7.2, enmienda de M27), una vez por reconexión, y esa llamada vuelve a anotarlas. Así se
  cumple la regla del §2: el mismo estado es alcanzable por lectura de API.
- **Sin canal (modo degradado del §1):** el cliente recurre al *fetch-through* de la ruta de bytes,
  respetando `Retry-After` y con 3 intentos como mucho por carátula y sesión de la app; con el canal
  conectado sólo hace una petición de respaldo a los 5 s. **Ninguna carátula se sondea en bucle.**
- **`playlist.artwork_changed`** (mosaicos) sigue siendo diseño: llega con los mosaicos, M28 (D-248).

## Enmienda 2026-12-12 (D-462/D-463/D-464)

Contexto y decisiones en ADR-0002 E.11-E.12; diseño en `docs/plans/listenbrainz-graph-provider.md` §1.8-§1.9.

- **§8, `account.link_changed` (`linked`/`unlinked`):** el evento sigue recargando las pantallas sin reiniciar, pero
  vincular o desvincular Last.fm ya no abre ni cierra la personalización: mixes, radio y recomendaciones existen para todo
  usuario con historial, y desvincular no borra mixes. Los avisos «Vincula Last.fm» de Inicio y radio se sustituyen;
  Last.fm pasa a ser una opción.
- **§8, `reason_code = not_linked`:** la falta de vínculo deja de ser puerta de la personalización. `reason_code` se
  deriva al servir, sin migrar el CHECK. Usuario sin historial (o con el historial apagado) y sin Last.fm: Inicio muestra
  un mensaje explicado en el lugar de los mixes (D-464.4).
