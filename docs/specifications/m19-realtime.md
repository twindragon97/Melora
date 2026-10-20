# M19 · Actualizaciones en tiempo real de las descargas

Fecha: 2026-10-20. Decisión de arquitectura: **ADR-0027** (canal, versión, progreso). Decisiones
del owner: D-222, D-223, D-224 y el requisito «el servidor es la única verdad» (roadmap,
sección M19). Investigación: `docs/discovery/m14-realtime-sync-research.md`. Este documento
no repite el porqué: dice qué construir, con qué forma y cómo se prueba.

## 0. Hechos de partida (medidos el 2026-10-20)

- `fastapi` 0.141.1 en `uv.lock` (suelo `>=0.115` en `pyproject.toml`): `fastapi.sse` existe.
- Cliente: `dio ^5.11.1`, `flutter_riverpod ^3.3.2`. **Sin dependencia nueva**: el SSE se lee
  con `ResponseType.stream` de dio y un parser propio.
- Worker: `ProgressThrottle` (0,5 s / 1 %, ya D-224) + `LatestProgressWriter`, que hoy
  **escribe** en `acquisition_job` (`_write_progress_without_dying`, `worker.py` ~894). El
  último punto descartado se envía al terminar (`last_dropped`).
- `GET /me/downloads` tiene tres vistas (`downloads.py` ~490): sin `view` (legada), `rows`
  (lista de M14, cuerpo `_download_list_row_body`) y `summary` (conteos por `row_state`).
- `bulk_reader.py:81` emite `"revision": None`.
- Tablas: `acquisition_job`, `job_requester` (0016), `match_resolution` (0011),
  `bulk_download_request`, `bulk_download_item` (0032). Siguiente migración: **0033**.
- Claves advisory en uso: 5, 6, 8, 9. M19 añade la **10**.
- El drenador corre en el *lifespan* de `api` (`interfaces/http/app.py`); una réplica de `api`.
- Sondeo del cliente hoy: `kLivePollInterval` (2 s), `kAlbumPollInterval`, `pollRampUpDelay`,
  `pollBackoffDelay`, épocas por controlador (`_downloadEpoch` en Liked y equivalentes) y la
  reconciliación de fin de lote de `external_album_live_rows.dart` / `external_album_bulk.dart`
  (`_isPostEndReadOwed`). Pausa por ciclo de vida: `polling_lifecycle.dart`.

## 1. Servidor: qué construir

### 1.1 Migración 0033 — contador y triggers (ADR-0027 §2)

- Tabla `user_download_version(user_id uuid PK REFERENCES app_user ON DELETE CASCADE,
  version bigint NOT NULL DEFAULT 0)`. Añadirla al `TRUNCATE` de
  `tests/integration/test_owner_bootstrap.py`.
- Función `melora_touch_download_user(uid uuid)`, en este orden:
  1. si el memo local `melora.dv_<uid sin guiones>` ya vale `'1'`, no hace nada;
  2. si el usuario ya no existe en `app_user` (borrado en cascada), no hace nada;
  3. si el memo `melora.dv_lock` no vale `'1'`: `pg_advisory_xact_lock(10, 0)` y lo marca;
  4. `INSERT … ON CONFLICT (user_id) DO UPDATE SET version = user_download_version.version + 1`;
  5. `pg_notify('melora_downloads', uid::text)` y marca el memo del usuario
     (`set_config(…, '1', true)`).
- *Constraint triggers* `AFTER … DEFERRABLE INITIALLY DEFERRED FOR EACH ROW`:
  - `job_requester`, `bulk_download_request` (`INSERT OR UPDATE OR DELETE`): usuario de la fila
    (`NEW` o `OLD`).
  - `bulk_download_item` (ídem): usuario de la fila, o el de su `bulk_download_request` si la
    fila no lo lleva (la pieza lo comprueba en 0032).
  - `match_resolution`: el usuario propietario que usa `track_download_state` para el «pick
    de identidad propio» (la pieza localiza la columna; si no hay propietario, no hay trigger
    y se dice en el informe).
  - `acquisition_job`: **dos triggers**, uno `AFTER INSERT` y otro `AFTER UPDATE` con
    `WHEN ((OLD.state, OLD.phase, OLD.attempts, OLD.failure_class, OLD.failure_reason) IS
    DISTINCT FROM (NEW.state, NEW.phase, NEW.attempts, NEW.failure_class, NEW.failure_reason))`
    (`OLD` no existe en `INSERT`; nombres de columna a confirmar en 0016). Recorre
    `SELECT user_id FROM job_requester WHERE job_id = NEW.id ORDER BY user_id` y toca a cada uno.
- Nada de esto lo llama el código de aplicación: ningún escritor cambia.
- **Hecho a verificar en esta pieza y decir en el informe**: que el worker escribe el asset y
  el estado terminal del job **en la misma transacción** (`_finish_success`). Si no, la fila
  de un solicitante podría proyectar `AVAILABLE` antes del incremento (ADR-0027 §8).

### 1.2 Lecturas con versión (ADR-0027 §4)

- Función de datos `read_download_version(connection, user_id) -> int` (0 si no hay fila).
- Las rutas de abajo leen **en una transacción `REPEATABLE READ, READ ONLY`**, versión
  **primero**, datos después, en la misma conexión. Si hoy una ruta reparte su lectura en
  varias sesiones, la pieza la junta en una.
- `version` en la raíz de: `GET /me/downloads` (las tres vistas), `GET /me/bulk-downloads`,
  `GET /me/bulk-downloads/{id}`, los `GET` de playlist, álbum de catálogo, Liked y álbum
  externo.
- Respuestas de acción: tras el `COMMIT`, una lectura nueva (misma regla) de lo que la
  respuesta ya devuelve, más `version`: `POST /me/downloads`, `POST /me/downloads/{id}/cancel`,
  `POST /me/bulk-downloads` (en S3); `POST /me/bulk-downloads/{id}/cancel`, resolver un pick
  y «Try again» (en S4).
- Las filas de `view=rows` y las filas de lista en `downloading` ganan `attempt` y
  `progress_seq` (nulos si el progreso viene de la fila y no de memoria, §1.4).

### 1.3 Worker — progreso por aviso (ADR-0027 §2, §5)

- `LatestProgressWriter` conserva su forma (uno en vuelo, gana el último); su escritura pasa
  a ser `SELECT pg_notify('melora_progress', :payload)` en una conexión **AUTOCOMMIT** propia.
- Payload JSON compacto: `{"j":"<job_id>","a":<attempt_no>,"s":<seq>,"b":<bytes_done>,
  "t":<bytes_total|null>,"p":"<phase>"}`; `seq` empieza en 1 por intento y sube en cada
  `submit`.
- Los bytes finales (`bytes_done`, `bytes_total`) se escriben **en la transacción del cambio de
  estado** que cierra la descarga (paso a `validating` o terminal); se quita la escritura por
  tick. El último punto descartado se sigue enviando (`last_dropped`).
- Un fallo de `pg_notify` se registra **con límite** (una línea por job y minuto; resto
  de §27.8) y no mata la descarga.

### 1.4 API — escucha y memoria de progreso

Módulo nuevo `melora/realtime/` (ADR-0003, módulo 12):
- `listener.py`: conexión **asyncpg dedicada** (DSN de la app, fuera del pool), `LISTEN
  melora_downloads` y `LISTEN melora_progress`, `add_termination_listener` ⇒ reconexión con
  backoff 1 → 30 s, nuevo `LISTEN` y `hub.mark_all_dirty()`. Arranque en el *lifespan*.
- **Apagado** (S6 deja el gancho, S9 lo usa): el *lifespan* cierra primero todos los streams
  (los hubs envían fin y sueltan sus tareas) y **después** cancela y espera la escucha. Sin
  esto, los streams abiertos bloquean el apagado de uvicorn hasta su plazo de gracia.
- `progress_cache.py`: `job_id → último punto`; acepta sólo `(attempt, seq)` mayor; se borra la
  entrada cuando una lectura ve el job fuera de `downloading`.
- La proyección de filas (la de `view=rows` y la de las listas) toma `bytes_done`,
  `bytes_total`, `percent`, `phase`, `attempt`, `progress_seq` de la memoria si tiene un punto
  del intento actual del job; si no, de la fila.

### 1.5 API — hub por usuario (ADR-0027 §3)

- `UserHub` por usuario con stream: última foto enviada (filas por clave, lotes por `id`,
  `summary`, `version`) y conjunto `job_id` de sus filas `downloading`.
- Aviso `melora_downloads` ⇒ el hub queda sucio. Una tarea por hub: espera a estar sucio,
  relee, compara y emite `downloads.changed`, y no relee antes de **250 ms** desde la anterior.
- **Todo en una transacción `REPEATABLE READ`** (§1.2): versión, `view=rows`, lotes y el
  estado final de las filas salidas. Si el estado final se leyera aparte podría ser más nuevo
  que la versión que lleva.
- **Lotes en la relectura**: sólo los activos más los que ya estaban en la última foto (para
  ver su paso a terminal); no los terminales de los 30 días de retención.
- Las filas que estaban y ya no están se emiten en `removed` con su estado final, usando
  `track_download_state` para esas claves (`available` si la pista tiene asset, si no
  `not_available`).
- Aviso `melora_progress` ⇒ a la memoria (§1.4) y, a cada hub cuyo conjunto contenga ese
  `job_id`, un `download.progress`.
- Stream nuevo ⇒ el hub relee, envía `downloads.snapshot` al nuevo y `downloads.changed` a
  los que ya tenía si hubo cambios.
- **Clave de fila**: `(track_id, variant_key)` si `track_id`; si no,
  `("ext:" + external_video_id, variant_key)`.

### 1.6 Endpoint `GET /api/v1/events` (ADR-0027 §1)

- `EventSourceResponse`; dependencia de auth y permiso de `GET /me/downloads`.
- Orden: `hello`, `downloads.snapshot`, después eventos. Cola acotada por stream (100):
  al llenarse se fusiona el progreso (último por `job_id`); si aún no cabe un
  `downloads.changed`, se vacía la cola y se encola una foto nueva.
- Cada 30 s revalida la sesión; inválida ⇒ cierra. A la expiración del access (tope 60 min)
  ⇒ `reauthorize_required` y cierra.
- Límites 1/sesión (desplaza con `superseded`), 4/usuario, 200/proceso ⇒ `503` +
  `Retry-After: 10` en problem+json.
- Se engancha al apagado del §1.4.
- `pyproject.toml`: `fastapi>=0.135,<1.0`.

## 2. Formas exactas

Envoltorio (ADR-0009 §9, sin `id:`):

```
event: downloads.changed
data: {"v":1,"type":"downloads.changed","ts":"2026-10-20T18:00:00.250Z","data":{...}}
```

**Fila** (= `_download_list_row_body` de hoy + `attempt`, `progress_seq`):

```json
{"job_id":"9b1c…","track_id":"5e7a…","variant_key":"default","state":"downloading",
 "phase":"fetching","bytes_done":1048576,"bytes_total":5242880,"percent":20.0,
 "speed_bps":null,"eta_s":null,"failure_reason":null,"row_state":"downloading",
 "resolution_id":null,"external_video_id":"dQw4w9WgXcQ","failure_class":null,
 "display_snapshot":{"title":"…","artists":["…"],"duration":215000,"thumbnail":null},
 "attempt":1,"progress_seq":7}
```

**Lote** (el de `bulk_reader`, sin cambios de forma): `{"id","source":{"kind","id"},"state",
"created_at","item_count","download_summary":{…7 claves},"revision":null}`.

`hello`:
```json
{"session_id":"…","server_time":"…","event_schema_version":1,"heartbeat_s":15,"stream_ttl_s":840}
```

`downloads.snapshot`:
```json
{"version":412,"rows":[<fila>…],"summary":{"matching":1,"queued":3,"downloading":1,
 "needs_pick":0,"failed":0},"bulks":[<lote>…]}
```

`downloads.changed`:
```json
{"version":415,"upserts":[<fila>…],
 "removed":[{"track_id":"5e7a…","external_video_id":null,"variant_key":"default",
             "row_state":"available"}],
 "bulks":[<lote>…],"summary":{…}}
```
El cliente aplica **`removed` antes que `upserts`** (una fila externa que se materializa sale
por su clave `ext:` y entra por su `track_id`).

`download.progress`:
```json
{"version":415,"job_id":"9b1c…","track_id":"5e7a…","external_video_id":"dQw4w9WgXcQ",
 "variant_key":"default","attempt":1,"progress_seq":8,"phase":"fetching",
 "bytes_done":1572864,"bytes_total":5242880,"percent":30.0}
```

`reauthorize_required`: `{"reason":"token_expired"|"session_check"}`.

**REST**: las respuestas de §1.2 ganan `"version": <int>` en la raíz. Ejemplo:
`GET /me/downloads?view=rows` ⇒ `{"version":415,"items":[<fila>…]}` (la clave de la lista
es la que ya existe; sólo se añade `version`). `bulk.revision` sigue `null`: está reservado
para el `If-Match` de M15 y `version` no lo sustituye.

**Compatibilidad** (lección de la memoria «aditivo no basta si el parser discrimina»): antes
de añadir `version`, la pieza de servidor comprueba que ningún parser del cliente instalado
elige tipo por presencia de clave en estas respuestas; si alguno lo hace, se dice en el informe.

## 3. Cliente: qué construir

- **`RealtimeChannel`** (`lib/data/realtime/`): abre `GET /api/v1/events` con el dio
  autenticado y `ResponseType.stream`; parser SSE (líneas `event:`/`data:`, comentarios de
  ping, eventos multilínea); vigilante de 45 s sin bytes; backoff 1, 2, 4, 8, 10 s con
  jitter; `401` ⇒ renovar con `session_controller` y un reintento; `reauthorize_required` ⇒
  renovar y reconectar ya; se cierra y reabre según `shouldPausePolling`.
- **`DownloadSyncStore`** (provider único): filas por clave con su versión, entradas finales
  (`available`/`not_available`) de las filas salidas, lotes por `id`, `summary`, estado del
  canal. Reglas:
  1. carga con `version` < guardada para esa clave o lote ⇒ se descarta; `>=` ⇒ se aplica;
  2. foto ⇒ sustituye todo y fija `baseVersion`; las pantallas de lista visibles releen;
  3. progreso ⇒ sólo si la fila guardada es `downloading` del mismo `job_id` y
     `(attempt, progress_seq)` es mayor; la fila nueva de un cambio de estado lo sustituye;
  4. respuestas de acción y lecturas REST pasan por las mismas reglas.
- **Política de respaldo** (`SyncFallbackPolicy`): canal abierto ⇒ relectura de lo visible
  cada 30 s y al volver a primer plano; sin canal ⇒ 2 s con algo en vuelo, 4 s si no, sólo
  con pantalla de descargas visible.
- **Consumidores**: Downloads y badge leen del almacén; las cuatro listas superponen el estado
  del almacén sobre sus filas por `track_id` (y si no, `external_video_id`) cuando la versión
  del almacén para esa clave es ≥ la de su propia lectura; su cabecera (`download_summary`,
  `active_bulk`) se relee —con la regla de versión— cuando llega un lote de su `source` o una
  fila de una clave suya (retardo de 1 s, sólo la última).

## 4. Qué sustituye a cada pieza de sondeo de M14

| Pieza de M14 | Fichero | Sustituto en M19 |
|---|---|---|
| Sondeo de `GET /me/downloads` mientras Downloads o el badge están visibles | `server_downloads_controller.dart` | foto + `downloads.changed` + respaldo |
| Sondeo 2 s / álbum + épocas | `server_catalog_controller.dart` | superposición del almacén + relectura de cabecera |
| Ídem playlists | `playlists_controller.dart` | ídem |
| Ídem Liked, `_downloadEpoch`, `_appliedDownloads` | `liked_songs_controller.dart` | ídem; la versión sustituye a la época |
| Filas vivas del álbum externo, `kLivePollInterval` | `external_album_live_rows.dart` | superposición por `external_video_id` |
| Reconciliación de fin de lote, `_isPostEndReadOwed` (§27.9) | `external_album_bulk.dart`, `external_album_overlay.dart` | desaparece: la versión ordena y la foto repara |
| Escritura de progreso por tick | `worker.py` | `pg_notify` en AUTOCOMMIT |
| Registro sin límite del fallo de progreso (§27.8) | `worker.py` | registro limitado |
| El que pausa ve el progreso compartido (§27.8) | proyección | progreso por pertenencia de fila propia `downloading` |

Las constantes `kLivePollInterval`, `kAlbumPollInterval`, `pollRampUpDelay` se borran cuando
el último consumidor deja de usarlas (C8); `pollBackoffDelay` queda para el respaldo si sirve.

## 5. Pruebas

**Unitarias y de arquitectura en cada pieza** (servidor: `tests/unit tests/architecture`
juntas). Las de integración son piezas aparte (`agent-boundaries.md`). Toda prueba nueva se
entrega **vista en rojo** con la mutación revertida (regla 7 de `agent-boundaries.md`).

**Integración de servidor**
- **S1-IT** (triggers): cada tabla incrementa el contador **una vez** por transacción; el aviso
  sale al confirmar y no antes; un *rollback* no incrementa ni avisa; el *heartbeat* del lease
  no incrementa; un job compartido incrementa a sus dos solicitantes; cancelar un lote de 50
  items produce un aviso; **borrar un usuario con solicitudes vivas** funciona; dos
  transacciones concurrentes que tocan a X e Y en orden inverso (una por `job_requester` de Y y
  después el job de X e Y; otra por el job primero) confirman las dos sin interbloqueo.
- **S3-IT** (versión): una lectura empezada antes de una cancelación lleva versión menor que
  la respuesta de la cancelación (dos conexiones, la primera en `REPEATABLE READ` abierta
  antes del `COMMIT`).
- **S5-IT** (progreso): con una fuente falsa que emite 20 puntos en 5 s, la conexión que escucha
  recibe ≥ 8 avisos **repartidos en el tiempo** (no todos al final) y ninguna escritura de
  progreso en la fila.
- **S9-IT** (canal de punta a punta, con `httpx` en streaming): foto al conectar; cancelar ⇒
  `downloads.changed` con la fila fuera; usuario B no recibe nada del job de A; job compartido
  sólo a solicitantes vivos; el que pausó no recibe progreso; token caducado ⇒
  `reauthorize_required`; sesión revocada ⇒ cierre en ≤ 30 s; límites ⇒ `503`; apagar la app
  con un stream abierto termina sin esperar al plazo de gracia.
- **S10-IT** (reconexión de la escucha): `pg_terminate_backend` sobre la conexión `LISTEN` ⇒
  vuelve a escuchar y cada stream recibe una foto nueva.

**Cliente**: parser (fragmentos partidos, multilínea, ping), backoff y 401, reglas del almacén
(versión menor, igual, progreso desordenado, `removed` antes que `upserts`), política de
respaldo, ciclo de vida.

**Escenarios de punta a punta** (cliente con servidor falso en C-IT; con servidor real en el
paquete del owner):
- **E1 — criterio heredado 1, la barra avanza**: un lote de 3 pistas; para cada fila, mientras
  está `downloading`, se ven ≥ 3 porcentajes crecientes distintos antes de `available`.
  Hasta M15 el worker descarga de una en una: «todas las filas» significa cada una en su turno.
- **E2 — criterio heredado 2, nada en «Matching» tras cancelar**: «Download all» de un álbum de
  YouTube Music → Downloads → buscador → artista → álbum → Cancel download. El servidor falso
  devuelve una lectura `view=rows` con versión 10 (filas `matching`) **después** de la respuesta
  de cancelación con versión 11 y del `downloads.changed` 11: ninguna fila queda en
  «Matching» en Downloads ni en la página del álbum. Variante: sin canal (respaldo 2 s).
- **E3 — «Needs your pick» desde Downloads**: fila `needs_pick` → elegir → la fila pasa a
  `matching`/`queued` sin volver a `needs_pick`.
- **E4 — «Try again»**: fila `failed` → Try again → `queued`, luego `downloading` con progreso.
- **E5 — reconexión**: cortar el stream con filas en vuelo; al volver, foto y estado correcto.
- **E6 — móvil**: a segundo plano cierra el stream; al volver, foto.

## 6. Seguridad

- Token sólo en `Authorization`; nunca en URL ni en registros. Revalidación de sesión cada
  30 s y TTL atado al access.
- Filas de la misma proyección enmascarada que el REST (D-83); prueba de aislamiento en
  S9-IT. Ningún campo nuevo revela a otros solicitantes; el contador es por usuario y no
  cuenta actividad ajena.
- El payload de `NOTIFY` lleva `user_id` y nunca sale del proceso.
- Límites de streams por sesión, usuario y proceso; cola acotada que no frena al productor.
- Los triggers corren con los permisos del rol de la app; la función no es `SECURITY DEFINER`.
- Errores del stream en problem+json sin detalles internos.

## 7. Piezas (una por encargo)

Orden de prioridad dentro de cada encargo: implementación → unitarias → informe. Las de
integración se hacen después, con el código ya puesto. Cliente y servidor pueden solaparse
(`model-policy.md` regla 7); dos del mismo lado, no.

| # | Lado | Pieza | Depende de | Prioridad interna |
|---|---|---|---|---|
| S1 | servidor | Migración 0033: tabla, función (clave 10, memo, usuario borrado) y triggers (§1.1) + `TRUNCATE` + verificar `_finish_success` | — | triggers de `job_requester`/`acquisition_job` → resto de tablas → memo |
| S1-IT | servidor (test-verifier) | Integración de triggers (§5) | S1 | aviso al confirmar → una vez por tx → multiusuario e interbloqueo → borrado |
| S2 | servidor | `read_download_version` + `version` y transacción `REPEATABLE READ` en `GET /me/downloads` y lotes | S1 | `view=rows` → `summary` → legada → lotes |
| S3 | servidor | `version` en las cuatro listas y en `POST` de descarga, cancelación y lote | S2 | cancelaciones → listas → crear |
| S4 | servidor | `version` en elegir pick, Try again y cancelación de lote | S2 | cancelar lote → pick → reintento |
| S3-IT | servidor (test-verifier) | Lectura vieja frente a acción (§5) | S3, S4 | — |
| S5 | servidor | Worker: progreso por `pg_notify` AUTOCOMMIT, bytes finales en el cambio de estado, registro limitado | — | notify → bytes finales → registro |
| S5-IT | servidor (test-verifier) | Avisos repartidos, sin escrituras (§5) | S5 | — |
| S6 | servidor | `realtime/listener.py` + `progress_cache.py` + *lifespan* (con gancho de apagado) | S5 | escucha → reconexión → caché |
| S7 | servidor | Progreso de memoria en `view=rows` y listas (§1.4) | S6, S2 | `view=rows` → listas |
| S8 | servidor | `UserHub`: suciedad, 250 ms, comparación en una transacción, `removed`, lotes acotados, enrutado de progreso | S6, S2 | comparación → `removed` → progreso |
| S9 | servidor | `GET /api/v1/events`: auth, `hello`, foto, cola, sesión 30 s, TTL, límites, apagado, `fastapi>=0.135` | S8 | foto + cambios → auth/TTL → apagado → límites → cola |
| S9-IT | servidor (test-verifier) | Canal de punta a punta y aislamiento (§5) | S9 | aislamiento → cancelación → TTL → apagado |
| S10-IT | servidor (test-verifier) | Reconexión de la escucha (§5) | S9 | — |
| C1 | cliente | `RealtimeChannel`: parser, vigilante, backoff, 401, ciclo de vida | contrato §2 | parser → reconexión → 401 → ciclo de vida |
| C2 | cliente | Modelos con `version` (parser tolerante) + `DownloadSyncStore` y sus reglas | contrato §2 | reglas de versión → progreso → foto |
| C3 | cliente | `SyncFallbackPolicy` (30 s / 2 s / 4 s) | C1, C2 | — |
| C4 | cliente | Downloads y badge sobre el almacén (`server_downloads_controller`) | C2, C3 | Downloads → badge |
| C5 | cliente | Playlists y Liked: superposición + relectura de cabecera; fuera épocas | C4 | Liked → playlists |
| C6 | cliente | Álbum de catálogo (`server_catalog_controller`) | C4 | — |
| C7 | cliente | Álbum externo: `live_rows`, `overlay`, `bulk`; fuera la reconciliación de §27.9 | C4 | filas → cabecera → borrar reconciliación |
| C8 | cliente | Limpieza: constantes y código de sondeo sin uso | C5, C6, C7 | — |
| C-IT1 | cliente (test-verifier) | E2 con el recorrido completo y servidor falso, con y sin canal | C7, C8 | con canal → sin canal |
| C-IT2 | cliente (test-verifier) | E1, E3, E4, E5 con servidor falso | C8 | E1 → E3 → E4 → E5 |
| D1 | docs (orquestador) | `overview.md` (realidad construida), guía de proxy, `server.md`, clave 10 junto a las demás | S9, C8 | — |

Luego `code-reviewer` y `security-auditor` sobre el diff completo, y sólo después el paquete
de prueba del owner con E1–E6 contra servidor real (imagen de Docker reconstruida).

## 8. Fuera de M19

Otros eventos del catálogo de ADR-0009 (Last.fm, sesiones, personalización, admin); despertar
al worker por `NOTIFY`; varias réplicas de `api` (§27.1); progreso agregado del lote en la
cabecera (M16); `speed_bps`/`eta_s` reales.

## Preguntas para el owner

1. **Qué muestra una fila en la fase sin progreso** (validar/convertir después de bajar, o una
   descarga sin tamaño conocido). Hoy la barra se queda quieta.
   - **Recomendado: (a)** barra indeterminada animada, como el «procesando» de YouTube Music
     tras una subida [OF, investigación §2].
   - (b) barra llena al 100 % con el texto «Processing».
   - (c) dejar la barra en el último porcentaje sin animación.
2. **Avisar cuando la app cae al modo de respaldo** (sin canal, actualizando cada 2-4 s).
   - **Recomendado: (a)** no mostrar nada: el usuario sigue viendo el estado correcto, sólo
     algo más tarde; ADR-0009 §1 pide avisar sólo si se degrada algo visible.
   - (b) un indicador discreto en Downloads («Live updates paused»).
   - (c) aviso sólo si el canal lleva más de 3 minutos caído (como Lidarr).

## Respuestas del owner (2026-10-20)

- Pregunta 1 → **barra indeterminada animada** en la fase sin progreso (D-225).
- Pregunta 2 → **avisar sólo si el canal lleva más de 3 minutos caído** (D-226), con un
  indicador discreto («Live updates paused»); el texto exacto, propio y revisable.
