# M19 · Actualizaciones en tiempo real de las descargas

Fecha: 2026-10-20. Decisión de arquitectura: **ADR-0027** (canal, versión, progreso). Decisiones
del owner: D-222, D-223, D-224, D-225, D-226 y el requisito «el servidor es la única verdad»
(roadmap, sección M19). Investigación: `docs/discovery/m14-realtime-sync-research.md`.
**Revisión 2026-10-20 (b):** aplica todas las filas de `docs/quality/m19-design-review.md`.

## 0. Hechos de partida (medidos el 2026-10-20)

- `fastapi` 0.141.1 en `uv.lock` (suelo `>=0.115` en `pyproject.toml`): `fastapi.sse` existe.
- Cliente: `dio ^5.11.1`, `flutter_riverpod ^3.3.2`. **Sin dependencia nueva**: el SSE se lee
  con `ResponseType.stream` de dio y un parser propio.
- Worker: `ProgressThrottle` (0,5 s / 1 %, ya D-224) + `LatestProgressWriter`, que hoy
  **escribe** en `acquisition_job` (`_write_progress_without_dying`, `worker.py` ~894).
- **El worker publica el asset y el estado `available` en la misma transacción**
  (`worker.py:1023-1058`, verificado por el orquestador).
- El worker se conecta como `melora_worker` (permisos mínimos); las funciones definer de
  0007/0008 son el patrón para triggers que cruzan permisos.
- **`bulk_download_item` no tiene `user_id`**: el usuario sale de su `bulk_download_request`.
- **`match_resolution.requested_by_user_id` es nulable con `ON DELETE SET NULL`.**
- `job_requester` tiene el índice parcial `ux_job_requester_live` (0016).
- Funciones reales de la proyección: `merge_download_rows` (`download_rows.py`, clave
  `("track", track_id, variant_key)` o `("external", external_video_id)`),
  `derive_row_availability` (`track_row.py`), `load_track_projections`
  (`local_track_search.py`), `load_list_bulk_info` (`list_bulk.py`).
- `GET /me/downloads` tiene tres vistas (`downloads.py` ~490): legada, `rows`
  (`_download_list_row_body`) y `summary`. `bulk_reader.py:81` emite `"revision": None`.
- `get_playlist` lee con `FOR SHARE` + `lock_timeout` (incompatible con `READ ONLY`).
- Revalidación de sesión existente: `MediaSessionLiveness` (`melora/media/session_liveness.py`).
- Registro de tablas por usuario: `USER_SCOPED_TABLES` (`melora/data/user_scoped_tables.py`),
  vigilado por `test_user_scoped_tables_registry`. Claves advisory:
  `docs/specifications/advisory-lock-keys.md` (en uso 5, 6, 8, 9; M19 añade la 10).
- Siguiente migración: **`0033_user_download_version`**.
- Sondeo del cliente hoy: `kLivePollInterval` (2 s), `kAlbumPollInterval`, `pollRampUpDelay`,
  `pollBackoffDelay`, épocas por controlador y la reconciliación de fin de lote
  (`_isPostEndReadOwed`). Pausa por ciclo de vida: `polling_lifecycle.dart`.

## 1. Servidor: qué construir

### 1.1 Migración `0033_user_download_version` (ADR-0027 §2)

- Tabla `user_download_version(user_id uuid PK REFERENCES app_user ON DELETE CASCADE,
  version bigint NOT NULL DEFAULT 0)`. **Relleno**: una fila por cada `app_user` existente.
  **Alta**: trigger `AFTER INSERT ON app_user` que crea la fila.
- Registro en `USER_SCOPED_TABLES` y en el `TRUNCATE` de `test_owner_bootstrap.py`.
- Ayudante `public.melora_bump_download_version(uid uuid)` (**no** definer, `EXECUTE`
  revocado a `PUBLIC`), en este orden:
  1. si el memo local `melora.dv_<uid sin guiones>` vale `'1'`, nada;
  2. si el memo `melora.dv_lock` no vale `'1'`: `pg_advisory_xact_lock(10, 0)` con
     `lock_timeout` de **5 s** (cláusula `SET lock_timeout = '5s'` de la función) y lo marca;
  3. `UPDATE public.user_download_version SET version = version + 1 WHERE user_id = uid`
     (0 filas si el usuario ya no existe: sin FK, sin error);
  4. `pg_notify('melora_downloads', uid::text)` y marca el memo del usuario.
- Funciones de trigger **`SECURITY DEFINER`, propiedad de `melora_owner`, `SET search_path =
  pg_catalog, pg_temp`**, nombres `public.…` cualificados, `REVOKE ALL … FROM PUBLIC`.
  *Constraint triggers* `AFTER … DEFERRABLE INITIALLY DEFERRED FOR EACH ROW`:
  - `job_requester`, `bulk_download_request` (`INSERT OR UPDATE OR DELETE`): usuario de la fila.
  - `bulk_download_item` (ídem): usuario de su `bulk_download_request`.
  - `match_resolution` (ídem): `requested_by_user_id`; nulo ⇒ nada.
  - `acquisition_job`: dos triggers, `AFTER INSERT` y `AFTER UPDATE` con `WHEN ((OLD.state,
    OLD.phase, OLD.attempts, OLD.failure_class, OLD.failure_reason) IS DISTINCT FROM (NEW.…))`.
    Toca a los solicitantes **`active`** del job (por `ux_job_requester_live`) y, sólo si
    `NEW.state` es terminal, también a los `paused`; nunca a `cancelled`/`fulfilled`.
    Recorre en orden de `user_id`.
- **Permisos**: app y worker **sin DML** sobre `user_download_version`; la app, `SELECT`.
- **Invariante** (escrito en el docstring de la migración y en `advisory-lock-keys.md`):
  ninguna transacción que tenga `app_user FOR UPDATE` escribe tablas de descargas de otro
  usuario.
- **Clave 10** registrada en `advisory-lock-keys.md` en esta pieza: propósito, `lock_timeout`
  5 s y consecuencia (aborta la transacción del escritor, que lo trata como fallo transitorio
  de base: API `503`, worker y drenador por su reintento).
- **Bajada**: quita los triggers, las funciones y la tabla.

### 1.2 Lecturas con versión (ADR-0027 §4)

- Función de datos `read_download_version(connection, user_id) -> int`.
- **Sólo la versión y las lecturas de estado de descarga** comparten una transacción
  `REPEATABLE READ, READ ONLY` (versión primero). Cabecera y elementos de playlist, metadatos,
  permisos y `user_state` van fuera. **La llamada al proveedor siempre antes** de abrirla.

| Ruta | Dentro de la transacción | Fuera |
|---|---|---|
| `GET /me/downloads` (legada, `rows`, `summary`) | versión + entradas de `merge_download_rows` (jobs vivos, items, picks, fallidos) | metadatos de catálogo para `display_snapshot` |
| `GET /me/bulk-downloads`, `/{id}` | versión + lotes y su resumen derivado | — |
| `GET` playlist | versión + `load_track_projections`/`derive_row_availability` + `load_list_bulk_info` | cabecera y elementos (`FOR SHARE` + `lock_timeout`), metadatos, permisos, `user_state` |
| `GET` álbum de catálogo, Liked | ídem | ídem |
| `GET /external/albums/{id}` | versión + proyecciones por `external_video_id` + `load_list_bulk_info` | proveedor (antes), metadatos |
| `GET /external/artists/{id}` | versión + proyecciones de `top_tracks` | proveedor (antes), metadatos |
| `POST /catalog/track-rows/lookup` | versión + proyecciones | — |
| Relectura del hub (§1.5) | versión + `view=rows` + lotes + `row_state` de filas salidas | metadatos |
| Respuestas de acción | tras el `COMMIT`, una transacción nueva: versión + estado de descarga de lo devuelto | — |

- `version` en la raíz de todas esas respuestas. Acciones: `POST /me/downloads`,
  `POST /me/downloads/{id}/cancel`, `POST /me/bulk-downloads` (S3b);
  `POST /me/bulk-downloads/{id}/cancel`, elegir pick, «Try again» (S4).
- Filas de `view=rows` y de lista en `downloading` ganan `attempt` y `progress_seq` (§1.4).

### 1.3 Worker — progreso por aviso

- `LatestProgressWriter` conserva su forma; su escritura pasa a
  `SELECT pg_notify('melora_progress', :payload)` en una conexión **AUTOCOMMIT** propia.
- Payload `{"j":"<job_id>","a":<attempt_no>,"s":<seq>,"b":<bytes_done>,"t":<bytes_total|null>,
  "p":"<phase>"}` ≤ 300 B; `seq` se reinicia a 1 en cada intento.
- Bytes finales en la transacción del cambio de estado que cierra la descarga; se quita la
  escritura por tick; `last_dropped` se sigue enviando.
- Fallo de `pg_notify`: registro limitado (una línea por job y minuto), no mata la descarga.

### 1.4 API — escucha y memoria de progreso

Módulo nuevo `melora/realtime/`:
- `listener.py`: conexión asyncpg **dedicada, fuera del pool, que nunca abre transacción**.
  `LISTEN melora_downloads` y `melora_progress`. **Parseo estricto por mensaje**:
  `melora_downloads` sólo un UUID; `melora_progress` JSON ≤ 300 B con `j` UUID, `a` y `s`
  enteros ≥ 1 acotados, `b`/`t` enteros ≥ 0 o nulo, `p` de la enumeración de fases. Mensaje
  inválido ⇒ se descarta, registro limitado **sin eco del payload**, el bucle sigue.
  `add_termination_listener` ⇒ backoff 1 → 30 s, `LISTEN` otra vez, `hub.mark_all_dirty()`.
  `pg_notification_queue_usage()` en el informe de salud.
- `progress_cache.py`: `job_id → último punto`, gana el mayor `(attempt, seq)`; un nulo es
  menor que cualquier valor. Se borra cuando una lectura ve el job fuera de `downloading`.
- **Identidad del intento**: el `job_attempt` abierto del job, o `MAX(attempt_no)`. La
  proyección toma bytes, `percent`, `phase`, `attempt`, `progress_seq` de memoria **sólo si**
  el punto es de ese intento **y** el `row_state` propio es `downloading`; si no, de la fila.

### 1.5 API — hub por usuario

- `UserHub` mientras el usuario tenga algún stream; **al cerrarse el último, se descartan el
  hub y su último estado enviado**.
- Aviso `melora_downloads` ⇒ sucio. Tarea del hub: espera a estar sucio, **limpia la marca**,
  relee (transacción de §1.2), compara y emite `downloads.changed`; no relee antes de 250 ms.
- Lotes en la relectura: los activos más los que estaban en la última foto.
- Filas salidas ⇒ `removed` con su `row_state` calculado con `derive_row_availability` dentro
  de la misma transacción.
- Aviso `melora_progress` ⇒ memoria y `download.progress` a cada hub con una fila propia
  `downloading` de ese job. **Cada foto reconstruye desde cero** ese conjunto de jobs.
- Stream nuevo ⇒ relee, `downloads.snapshot` al nuevo, `downloads.changed` a los demás.
- **Clave de fila**: la de `merge_download_rows`.

### 1.6 Endpoint `GET /api/v1/events`

- `EventSourceResponse`; dependencia de auth y permiso de `GET /me/downloads`.
- Orden: `hello`, `downloads.snapshot`, eventos. Cola acotada (100): se fusiona el progreso por
  job; si no cabe un `downloads.changed`, se vacía y se encola una foto.
- Al conectar se capturan `session_id` y la caducidad del access; a esa hora (tope 60 min)
  ⇒ `reauthorize_required {"reason":"token_expired"}` y cierre.
- Cada 30 s: revalidación **por `session_id`** (patrón `MediaSessionLiveness`: `revoked_at`,
  `expires_at`, `app_user.status`) **y permiso de descargas**. Inválida ⇒
  `reauthorize_required {"reason":"session_invalid"}` y cierre. **Base caída** ⇒
  `stream_closing {"reason":"server_unavailable","retryable":true}` y cierre.
- Límites 1/sesión (`superseded`), 4/usuario, 200/proceso ⇒ `503` + `Retry-After: 10`.
- **Apagado**: el arranque usa `uvicorn.Server` con `handle_exit` que activa un evento de la
  app (`app.state.shutting_down`); cada generador SSE lo vigila y termina;
  `timeout_graceful_shutdown` = 10 s. Después el *lifespan* cancela y espera la escucha.
- `pyproject.toml`: `fastapi>=0.135,<1.0`; **`uv lock`** y `uv.lock` en el mismo cambio.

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

**Lote** (el de `bulk_reader`, sin cambios): `{"id","source":{"kind","id"},"state",
"created_at","item_count","download_summary":{…7 claves},"revision":null}`.

`hello`: `{"session_id":"…","server_time":"…","event_schema_version":1,"heartbeat_s":15,
"stream_ttl_s":840}`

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
`removed` se aplica antes que `upserts`.

`download.progress`:
```json
{"version":415,"job_id":"9b1c…","track_id":"5e7a…","external_video_id":"dQw4w9WgXcQ",
 "variant_key":"default","attempt":1,"progress_seq":8,"phase":"fetching",
 "bytes_done":1572864,"bytes_total":5242880,"percent":30.0}
```

`reauthorize_required`: `{"reason":"token_expired"|"session_invalid"}`.
`stream_closing`: `{"reason":"server_unavailable","retryable":true}`.

**REST**: `"version": <int>` en la raíz de las respuestas de §1.2, p. ej.
`GET /me/downloads?view=rows` ⇒ `{"version":415,"items":[<fila>…]}`. `bulk.revision` sigue
`null` (reservado para M15).

**Compatibilidad**: antes de añadir `version`, la pieza comprueba que ningún parser del
cliente instalado elige tipo por presencia de clave en estas respuestas.

## 3. Cliente: qué construir

- **`RealtimeChannel`** (`lib/data/realtime/`): `GET /api/v1/events` con el dio autenticado y
  `ResponseType.stream`; parser SSE; vigilante de 45 s; backoff 1, 2, 4, 8, 10 s con jitter;
  `401` ⇒ renovar y un reintento; `reauthorize_required` ⇒ renovar y reconectar;
  `stream_closing` reintentable ⇒ backoff sin renovar; ciclo de vida por `shouldPausePolling`.
- **`DownloadSyncStore`** (provider único): filas por clave de `merge_download_rows`, filas
  salidas con su `row_state`, lotes, `summary`, estado del canal y **un suelo por usuario**
  (`floor` = versión máxima vista). Reglas:
  1. la **parte de estado de descarga** de cualquier respuesta o evento con `version < floor`
     se descarta; con `>=` se aplica y `floor` sube;
  2. **mapea, nunca recalcula**: estado de fila = `row_state` tal cual;
  3. foto ⇒ sustituye todo; las listas visibles releen;
  4. progreso ⇒ sólo sobre fila `downloading` del mismo `job_id`, con `(attempt, progress_seq)`
     mayor (nulo es menor);
  5. una respuesta de lista por debajo del suelo conserva su parte no descargas y programa una
     relectura.
- **`SyncFallbackPolicy`**: canal abierto ⇒ 30 s y al volver a primer plano; sin canal ⇒ 2 s con
  algo en vuelo, 4 s si no, sólo con pantalla de descargas visible; **más de 3 min sin canal ⇒
  indicador discreto «Live updates paused»** en Downloads (D-226; texto propio revisable).
- **Fase sin progreso** (validando o sin `total`): barra indeterminada animada (D-225).
- **Consumidores**: Downloads y badge leen del almacén; las cuatro listas superponen el
  `row_state` del almacén sobre sus filas por la clave de `merge_download_rows`; su cabecera
  (`download_summary`, `active_bulk`) se relee cuando llega un lote de su `source` o una fila
  suya (retardo de 1 s, sólo la última).

## 4. Qué sustituye a cada pieza de sondeo de M14

| Pieza de M14 | Fichero | Sustituto en M19 |
|---|---|---|
| Sondeo de `GET /me/downloads` con Downloads o badge visibles | `server_downloads_controller.dart` | foto + `downloads.changed` + respaldo |
| Sondeo 2 s / álbum + épocas | `server_catalog_controller.dart` | superposición del almacén + relectura de cabecera |
| Ídem playlists | `playlists_controller.dart` | ídem |
| Ídem Liked, `_downloadEpoch`, `_appliedDownloads` | `liked_songs_controller.dart` | ídem; el suelo sustituye a la época |
| Filas vivas del álbum externo, `kLivePollInterval` | `external_album_live_rows.dart` | superposición por clave |
| Reconciliación de fin de lote (§27.9) | `external_album_bulk.dart`, `external_album_overlay.dart` | desaparece |
| Escritura de progreso por tick | `worker.py` | `pg_notify` en AUTOCOMMIT |
| Registro sin límite del fallo de progreso (§27.8) | `worker.py` | registro limitado |
| El que pausa ve el progreso compartido (§27.8) | proyección | progreso sólo a fila propia `downloading` |

`kLivePollInterval`, `kAlbumPollInterval`, `pollRampUpDelay` se borran en C8.

## 5. Pruebas

Unitarias y de arquitectura en cada pieza (servidor: `tests/unit tests/architecture`
juntas). Integración en piezas aparte. Toda prueba nueva se entrega **vista en rojo** con la
mutación revertida.

**Integración de servidor**
- **S1a-IT**: `job_requester`/`acquisition_job` suben el contador una vez por transacción; aviso
  al confirmar, no antes; *rollback* sin efecto; *heartbeat* del lease no sube; job compartido
  sube a sus dos solicitantes `active`; **el contador de un solicitante cancelado no se mueve**;
  **un cambio de estado confirmado como `melora_worker`** funciona; **escritor bloqueado antes
  del `COMMIT` → borrado del usuario confirmado → el escritor confirma sin error**; dos
  transacciones que tocan a X e Y en orden inverso confirman sin interbloqueo; usuario nuevo
  tiene fila; la app no puede escribir en la tabla.
- **S1b-IT**: lotes e items (500 items cancelados = un aviso), `match_resolution` con y sin
  `requested_by_user_id`.
- **S2-IT** (coherencia): leer contador → otra conexión confirma un cambio del usuario → leer
  filas en la misma transacción → las filas no lo reflejan y `version` cuadra.
- **S3-IT** (versión): lectura empezada antes de una cancelación lleva versión menor que la
  respuesta de la cancelación.
- **S5-IT** (progreso): fuente falsa con 20 puntos en 5 s ⇒ ≥ 8 avisos repartidos en el tiempo
  y ninguna escritura de progreso en la fila.
- **S9-IT** (punta a punta, `httpx` en streaming): foto; cancelar ⇒ `downloads.changed`;
  B no recibe nada de A; job compartido sólo a `active`; el que pausó no recibe progreso;
  token caducado ⇒ `reauthorize_required` a la hora capturada; sesión revocada ⇒ cierre en
  ≤ 30 s; permiso retirado ⇒ cierre; base caída ⇒ `stream_closing` reintentable; límites ⇒
  `503`; **≥ N eventos `download.progress` por fila** contra el servidor real.
- **S9c-IT** (apagado): con un `uvicorn.Server` real y un stream abierto, la salida termina
  dentro de `timeout_graceful_shutdown`.
- **S10-IT**: `pg_terminate_backend` sobre la conexión `LISTEN` ⇒ vuelve a escuchar y foto nueva.

**Cliente**: parser, backoff, 401 y `stream_closing`, reglas del almacén (suelo, igual,
progreso desordenado, `removed` antes que `upserts`, lista por debajo del suelo), respaldo e
indicador a los 3 min, ciclo de vida.

**Escenarios de punta a punta** (servidor falso en C-IT; real en el paquete del owner):
- **E1 — la barra avanza**: lote de 3 pistas; cada fila, mientras está `downloading`, muestra
  ≥ 3 porcentajes crecientes antes de `available`. El fichero de prueba tiene tamaño mínimo
  suficiente para eso; si la fuente no da `total`, vale la barra indeterminada (D-225).
- **E2 — nada en «Matching» tras cancelar**: «Download all» de un álbum de YouTube Music →
  Downloads → buscador → artista → álbum → Cancel download. El servidor falso devuelve una
  lectura con versión 10 (`matching`) después de la cancelación con versión 11: ninguna fila
  queda en «Matching» en Downloads, la página de artista ni la del álbum. Variante sin canal.
- **E3 — «Needs your pick» desde Downloads**: elegir ⇒ `matching`/`queued`, sin volver atrás.
- **E4 — «Try again»**: `failed` ⇒ `queued` ⇒ `downloading` con progreso.
- **E5 — reconexión**: cortar el stream con filas en vuelo ⇒ foto y estado correcto.
- **E6 — móvil**: segundo plano cierra el stream; al volver, foto.

## 6. Seguridad

- Token sólo en `Authorization`; nunca en URL ni registros. Revalidación por `session_id` y
  permiso cada 30 s; fin a la caducidad capturada del access.
- Filas de la proyección enmascarada (D-83); el contador es por usuario; sólo solicitantes
  `active` (y `paused` en terminales) reciben subidas.
- Funciones de trigger **`SECURITY DEFINER`** propiedad de `melora_owner`, `search_path`
  fijado a `pg_catalog, pg_temp`, nombres cualificados, `REVOKE ALL … FROM PUBLIC`; ayudante
  no definer con `EXECUTE` revocado; app y worker sin DML sobre la tabla (app `SELECT`).
- Escucha con parseo estricto, sin eco del payload; el payload de `NOTIFY` nunca sale del
  proceso.
- Límites de streams; cola acotada; errores en problem+json sin detalles internos.

## 7. Piezas (una por encargo)

Prioridad dentro de cada encargo: implementación → unitarias → informe. Integración después.
Cliente y servidor pueden solaparse; dos del mismo lado, no.

| # | Lado | Pieza | Depende de | Prioridad interna |
|---|---|---|---|---|
| S1a | servidor | Migración `0033_user_download_version`: tabla, relleno, alta de usuario, ayudante, triggers de `job_requester` y `acquisition_job`, definer/GRANT, `USER_SCOPED_TABLES`, `TRUNCATE`, clave 10 en `advisory-lock-keys.md`, bajada | — | permisos y triggers → relleno y alta → registro → bajada |
| S1b | servidor | Triggers de `bulk_download_request`, `bulk_download_item` y `match_resolution` | S1a | lotes → items → `match_resolution` |
| S1a-IT | servidor (test-verifier) | §5 S1a-IT | S1a | `melora_worker` → borrado concurrente → sólo `active` → interbloqueo |
| S1b-IT | servidor (test-verifier) | §5 S1b-IT | S1b | — |
| S2 | servidor | `read_download_version` + transacción acotada y `version` en `/me/downloads` (tres vistas) y lotes | S1a | `rows` → `summary` → legada → lotes |
| S2-IT | servidor (test-verifier) | Coherencia (§5) | S2 | — |
| S3a | servidor | `version` en las cuatro listas, `track-rows/lookup` y artista externo (tabla §1.2) | S2 | playlist (fuera `FOR SHARE`) → álbum externo → artista → resto |
| S3b | servidor | `version` en `POST` de descarga, cancelación y crear lote | S2 | cancelación → descarga → lote |
| S4 | servidor | `version` en cancelar lote, elegir pick y Try again | S2 | cancelar lote → pick → reintento |
| S3-IT | servidor (test-verifier) | Lectura vieja frente a acción (§5) | S3b, S4 | — |
| S5 | servidor | Worker: `pg_notify` AUTOCOMMIT, `seq` por intento, bytes finales, registro limitado | — | notify → bytes finales → registro |
| S5-IT | servidor (test-verifier) | §5 S5-IT | S5 | — |
| S6 | servidor | `listener.py` (parseo estricto, sin transacción, reconexión, salud) + `progress_cache.py` + *lifespan* | S5 | escucha y parseo → reconexión → caché → salud |
| S7 | servidor | Progreso de memoria en `view=rows` y listas (intento + `row_state`) | S6, S3a | `view=rows` → listas |
| S8 | servidor | `UserHub`: ciclo de vida, sucio-antes-de-releer, 250 ms, comparación en una transacción, `removed`, lotes acotados, enrutado de progreso | S6, S2 | comparación → `removed` → progreso → ciclo de vida |
| S9a | servidor | `GET /api/v1/events`: `hello`, foto, cambios, progreso; `fastapi>=0.135` + `uv lock` | S8 | foto → cambios → progreso |
| S9b | servidor | Auth, caducidad capturada, revalidación por `session_id` y permiso, base caída reintentable, límites | S9a | caducidad → revalidación → base caída → límites |
| S9c | servidor | Cola acotada y apagado por `uvicorn.Server.handle_exit` + `timeout_graceful_shutdown` | S9a | apagado → cola |
| S9-IT | servidor (test-verifier) | §5 S9-IT | S9b, S9c | aislamiento → cancelación → sesión → progreso |
| S9c-IT | servidor (test-verifier) | Apagado con `uvicorn.Server` real | S9c | — |
| S10-IT | servidor (test-verifier) | Reconexión de la escucha | S9a | — |
| C1 | cliente | `RealtimeChannel` | contrato §2 | parser → reconexión → 401/`stream_closing` → ciclo de vida |
| C2 | cliente | Modelos con `version` + `DownloadSyncStore` (suelo, mapear) | contrato §2 | suelo → progreso → foto |
| C3 | cliente | `SyncFallbackPolicy` + indicador a los 3 min (D-226) | C1, C2 | cadencias → indicador |
| C4 | cliente | Downloads y badge sobre el almacén + barra indeterminada (D-225) | C2, C3 | Downloads → badge → barra |
| C5 | cliente | Playlists y Liked; fuera épocas | C4 | Liked → playlists |
| C6 | cliente | Álbum de catálogo | C4 | — |
| C7 | cliente | Álbum externo y página de artista; fuera la reconciliación de §27.9 | C4 | filas → cabecera → borrar reconciliación |
| C8 | cliente | Limpieza de constantes y sondeo sin uso | C5, C6, C7 | — |
| C-IT1 | cliente (test-verifier) | E2 con y sin canal | C7, C8 | con canal → sin canal |
| C-IT2 | cliente (test-verifier) | E1, E3, E4, E5 | C8 | E1 → E3 → E4 → E5 |
| D1 | docs (orquestador) | `overview.md`, guía de proxy, `server.md` | S9c, C8 | — |

Después, `code-reviewer` y `security-auditor` sobre el diff completo, y sólo entonces el
paquete del owner con E1–E6 contra servidor real (imagen de Docker reconstruida).

## 8. Fuera de M19

Otros eventos del catálogo de ADR-0009; despertar al worker por `NOTIFY`; varias réplicas de
`api` (§27.1); progreso agregado del lote en la cabecera (M16); `speed_bps`/`eta_s` reales.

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
