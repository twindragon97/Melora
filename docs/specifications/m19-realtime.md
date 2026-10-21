# M19 · Actualizaciones en tiempo real de las descargas

Fecha: 2026-10-20. Decisión de arquitectura: **ADR-0027** (canal, versión, progreso). Decisiones
del owner: D-222, D-223, D-224, D-225, D-226 y el requisito «el servidor es la única verdad»
(roadmap, sección M19). Investigación: `docs/discovery/m14-realtime-sync-research.md`.
**Revisión 2026-10-20 (b):** aplica todas las filas de `docs/quality/m19-design-review.md`.
**Revisión 2026-10-20 (c):** aplica la ronda 2 de la re-revisión (R2-*) y RA-L1, RA-L2, RA-L5
de la re-auditoría. R2-H1 sustituye a RA-H: el borrado de usuario **no** toma la clave 10.

## 0. Hechos de partida (medidos el 2026-10-20)

- `fastapi` 0.141.1 en `uv.lock` (suelo `>=0.115` en `pyproject.toml`): `fastapi.sse` existe.
- Cliente: `dio ^5.11.1`, `flutter_riverpod ^3.3.2`. **Sin dependencia nueva**: el SSE se lee
  con `ResponseType.stream` de dio y un parser propio.
- Worker: `ProgressThrottle` (0,5 s / 1 %, ya D-224) + `LatestProgressWriter`, que hoy
  **escribe** en `acquisition_job` (`_write_progress_without_dying`, `worker.py` ~894).
- **El worker publica el asset y el estado `available` en la misma transacción**
  (`worker.py:1023-1058`, verificado por el orquestador).
- `bulk_store.py:467` pone los solicitantes en `fulfilled`/`failed` al terminar el job.
- El worker se conecta como `melora_worker` (permisos mínimos); las funciones definer de
  0007/0008 son el patrón para triggers que cruzan permisos.
- **Altas de usuario**: `bootstrap.py:246` (como `melora_app`) y `user_provisioning.py:111`
  (`create_user`, como propietario). **El borrado** recorre `USER_SCOPED_TABLES` como
  propietario.
- **`bulk_download_item` no tiene `user_id`**: el usuario sale de su `bulk_download_request`.
- **`match_resolution.requested_by_user_id` es nulable con `ON DELETE SET NULL`.**
- `ux_job_requester_live` (0016): índice parcial con predicado `state IN ('active','paused')`.
- Funciones reales de la proyección: `merge_download_rows` (`download_rows.py`, clave
  `("track", track_id, variant_key)` o `("external", external_video_id)`),
  `derive_row_availability` (`track_row.py`), `load_track_projections`
  (`local_track_search.py`), `load_list_bulk_info` (`list_bulk.py`).
- Páginas externas (`routes/external_pages.py`): `load_catalog_row_inputs`,
  `_external_download_state`, `compose_catalog_rows_by_video_id`; `get_external_album` abre
  hoy **tres conexiones** distintas.
- `GET /me/downloads` tiene tres vistas (`downloads.py` ~490): legada, `rows`
  (`_download_list_row_body`) y `summary`. `bulk_reader.py:81` emite `"revision": None`.
- `get_playlist` lee con `FOR SHARE` + `lock_timeout` (incompatible con `READ ONLY`); **Liked
  no lleva `FOR SHARE`**.
- Búsqueda (`routes/search.py`) e historial (`routes/history.py`) devuelven estado de descarga.
- Revalidación de sesión existente: `MediaSessionLiveness` (`melora/media/session_liveness.py`).
- Registro de tablas por usuario: `USER_SCOPED_TABLES` (`melora/data/user_scoped_tables.py`),
  vigilado por `test_user_scoped_tables_registry`.
- Claves advisory: `docs/specifications/advisory-lock-keys.md`; **en uso 1-9, la 10 libre**.
- Arranque: hoy `uvicorn` con `factory=True`.
- Siguiente migración: **`0033_user_download_version`**.
- Sondeo del cliente hoy: `kLivePollInterval` (2 s), `kAlbumPollInterval`, `pollRampUpDelay`,
  `pollBackoffDelay`, épocas por controlador y la reconciliación de fin de lote
  (`_isPostEndReadOwed`). Pausa por ciclo de vida: `polling_lifecycle.dart`.

## 1. Servidor: qué construir

### 1.1 Migración `0033_user_download_version` (ADR-0027 §2)

- Tabla `user_download_version(user_id uuid PK REFERENCES app_user ON DELETE CASCADE,
  version bigint NOT NULL DEFAULT 0)`.
- **Alta**: trigger `AFTER INSERT ON app_user`, **no diferido**, cuya función es definer
  endurecida (propietario `melora_owner`, `SET search_path = pg_catalog, pg_temp`,
  `REVOKE ALL … FROM PUBLIC`) y cuyo cuerpo es sólo `INSERT … ON CONFLICT DO NOTHING`. Se crea
  **antes** del relleno.
- **Relleno**: una fila por cada `app_user` existente, con `ON CONFLICT DO NOTHING`.
- Registro en `USER_SCOPED_TABLES` (el borrado de usuario recorre ese registro) y en el
  `TRUNCATE` de `test_owner_bootstrap.py`.
- Ayudante `public.melora_bump_download_version(uid uuid)`: **no** definer, propiedad de
  `melora_owner`, con su propio `SET search_path = pg_catalog, pg_temp` y `SET lock_timeout =
  '5s'`, `EXECUTE` revocado a `PUBLIC`. En este orden:
  1. si el memo local `melora.dv_<uid sin guiones>` vale `'1'`, nada;
  2. **si no existe la fila de contador del usuario, vuelve sin hacer nada** (antes de pedir
     la clave 10; la transacción que borra ve su propio borrado y nunca pide la clave). Esto
     supone que los escritores confirman en **READ COMMITTED** (todos lo hacen hoy): en esa
     isolation, el `UPDATE` del escritor que esperaba el cerrojo de fila re-evalúa y toca 0
     filas; en REPEATABLE READ daría `serialization_failure`. S1b-IT lo cubre;
  3. `pg_advisory_xact_lock(10, 0)` **siempre**, sin memo (un ajuste local lo fija cualquier rol y saltaría la clave; re-adquirirla en la misma transacción es gratis);
  4. `UPDATE public.user_download_version SET version = version + 1 WHERE user_id = uid`
     (0 filas si un borrado concurrente ya confirmó);
  5. si el `UPDATE` tocó fila: `pg_notify('melora_downloads', '')` con **payload vacío** (`LISTEN` no tiene control de privilegios; el uuid delataría quién pidió qué); marca el memo del usuario.
- Funciones de trigger **`SECURITY DEFINER`, propiedad de `melora_owner`, `SET search_path =
  pg_catalog, pg_temp`**, nombres `public.…` cualificados, `REVOKE ALL … FROM PUBLIC`.
  *Constraint triggers* `AFTER … DEFERRABLE INITIALLY DEFERRED FOR EACH ROW`:
  - `job_requester`, `bulk_download_request` (`INSERT OR UPDATE OR DELETE`): usuario de la fila.
  - `bulk_download_item` (ídem): usuario de su `bulk_download_request`; **si la solicitud ya no existe (borrado en cascada), no hace nada y sin error**: el trigger de la propia solicitud ya subió al usuario.
  - `match_resolution` (ídem): `requested_by_user_id`; nulo ⇒ nada.
  - `acquisition_job`: dos triggers, `AFTER INSERT` y `AFTER UPDATE` con `WHEN ((OLD.state,
    OLD.phase, OLD.attempts, OLD.failure_class, OLD.failure_reason) IS DISTINCT FROM (NEW.…))`.
    Toca a los solicitantes **`active`** del job (por `ux_job_requester_live`) y, sólo si
    `NEW.state` es terminal, también a los `paused`; nunca a `cancelled`/`fulfilled`.
    Recorre en orden de `user_id`.
- **Permisos**: sobre `user_download_version` la app tiene **sólo `SELECT` y `DELETE`**
  (borrado por el rol de la app que pide M24a); `INSERT`/`UPDATE` son exclusivos de los
  triggers; el worker no tiene nada.
- **Docstring de la migración**: el invariante (ninguna transacción que tenga `app_user FOR
  UPDATE` escribe tablas de descargas de otro usuario) y una frase sobre los ajustes locales
  `melora.dv_<uid>`: memo por transacción, no configuración.
- **Clave 10** registrada en `advisory-lock-keys.md` en S1a: propósito, `lock_timeout` 5 s y
  consecuencia (aborta la transacción del escritor, que lo trata como fallo transitorio de
  base: API `503`, worker y drenador por su reintento); el borrado de usuario no la toma.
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
| `GET` playlist | versión + `load_track_projections`/`derive_row_availability` + `load_list_bulk_info`, en una transacción **nueva tras cerrar la de `get_playlist`** | cabecera y elementos (`FOR SHARE` + `lock_timeout`), metadatos, permisos, `user_state` |
| `GET` álbum de catálogo, Liked (sin `FOR SHARE`) | ídem | metadatos, permisos, `user_state` |
| `GET /external/albums/{id}` | versión + `load_catalog_row_inputs`/`_external_download_state`/`compose_catalog_rows_by_video_id` + `load_list_bulk_info`, en **una** conexión (hoy son tres) | proveedor (antes), metadatos |
| `GET /external/artists/{id}` | versión + las mismas lecturas de estado de `top_tracks`, una conexión | proveedor (antes), metadatos |
| `POST /catalog/track-rows/lookup` | versión + proyecciones | — |
| Búsqueda (`routes/search.py`) | versión + proyecciones de las filas | proveedor (antes), metadatos |
| Historial (`routes/history.py`) | versión + proyecciones de las filas | metadatos |
| Relectura del hub (§1.5) | versión + `view=rows` + lotes + `row_state` de filas salidas | metadatos |
| Respuestas de acción | tras el `COMMIT`, una transacción nueva: versión + estado de descarga de lo devuelto | — |

- `version` en la raíz de todas esas respuestas. Acciones: `POST /me/downloads`,
  `POST /me/downloads/{id}/cancel`, `POST /me/bulk-downloads` (S3b);
  `POST /me/bulk-downloads/{id}/cancel`, elegir pick, «Try again» (S4).
- Filas de `view=rows` y de lista en `downloading` ganan `attempt` y `progress_seq` (§1.4).

### 1.3 Worker — progreso por aviso

- S5 **añade** `SELECT pg_notify('melora_progress', :payload)` en una conexión **AUTOCOMMIT**
  propia **junto a** la escritura actual de `LatestProgressWriter` (uno en vuelo, gana el
  último). La escritura por tick en la fila **se retira en S7b**, cuando el REST ya sirve el
  progreso desde memoria.
- Payload `{"j":"<job_id>","a":<attempt_no>,"s":<seq>,"b":<bytes_done>,"t":<bytes_total|null>,
  "p":"<phase>"}` ≤ 300 B; `seq` se reinicia a 1 en cada intento.
- Bytes finales en la transacción del cambio de estado que cierra la descarga;
  `last_dropped` se sigue enviando.
- Fallo de `pg_notify`: registro limitado (una línea por job y minuto), no mata la descarga.

### 1.4 API — escucha y memoria de progreso

Módulo nuevo `melora/realtime/`:
- `listener.py`: conexión asyncpg **dedicada, fuera del pool, que nunca abre transacción**.
  `LISTEN melora_downloads` y `melora_progress`. **Parseo estricto por mensaje**:
  `melora_downloads` sólo payload vacío (cualquier otro se descarta; ADR-0027, enmienda
  del 2026-10-21); `melora_progress` JSON ≤ 300 B con `j` UUID, `a` y `s`
  enteros ≥ 1 acotados, `b`/`t` enteros ≥ 0 o nulo, `p` de la enumeración de fases. Mensaje
  inválido ⇒ se descarta, registro limitado **sin eco del payload**, el bucle sigue.
  `add_termination_listener` ⇒ backoff 1 → 30 s, `LISTEN` otra vez, `hub.mark_all_dirty()`.
  `pg_notification_queue_usage()` sólo en registros o métricas internas, nunca en `/healthz` ni en rutas sin autenticar.
- **`NOTIFY` no está autenticado**: sus datos nunca deciden autorización ni visibilidad; sólo
  dan valores de progreso y disparan relecturas.
- `progress_cache.py`: `job_id → último punto`, gana el mayor `(attempt, seq)`; un nulo es
  menor que cualquier valor. Se borra cuando una lectura ve el job fuera de `downloading`.
- **Identidad del intento**: el `job_attempt` abierto del job, o `MAX(attempt_no)`. La
  proyección toma bytes, `percent`, `phase`, `attempt`, `progress_seq` de memoria **sólo si**
  el punto es de ese intento **y** el `row_state` propio es `downloading`; si no, de la fila.

### 1.5 API — hub por usuario

- `UserHub` mientras el usuario tenga algún stream; **al cerrarse el último, se descartan el
  hub y su último estado enviado**.
- Aviso `melora_downloads` (vacío) ⇒ como mucho cada 250 ms, una transacción lee
  `SELECT user_id, version FROM user_download_version WHERE user_id = ANY(:conectados)` y
  marca sucio cada hub cuya versión supere la última enviada. Tarea del hub: espera a estar sucio, **limpia la marca**,
  relee (transacción de §1.2), compara y emite `downloads.changed`; no relee antes de 250 ms.
- Lotes en la relectura: los activos más los que estaban en la última foto.
- Filas salidas ⇒ `removed` con su `row_state` calculado con `derive_row_availability` dentro
  de la misma transacción.
- Aviso `melora_progress` ⇒ memoria y `download.progress` a cada hub con una fila propia
  `downloading` de ese job. **Cada foto reconstruye desde cero** ese conjunto de jobs.
- Del payload sólo salen campos validados y reserializados, nunca el payload tal cual.
- Stream nuevo ⇒ relee, `downloads.snapshot` al nuevo, `downloads.changed` a los demás.
- **Clave de fila**: la de `merge_download_rows`.

### 1.6 Endpoint `GET /api/v1/events`

- `EventSourceResponse`; dependencia de auth y permiso de `GET /me/downloads`.
- Orden: `hello`, `downloads.snapshot`, eventos. Cola acotada (100): se fusiona el progreso por
  job; si no cabe un `downloads.changed`, se vacía y se encola una foto.
- Al conectar se capturan `session_id` y la caducidad del access; a esa hora (tope 60 min)
  ⇒ `reauthorize_required {"reason":"token_expired"}` y cierre. `stream_ttl_s` = vida restante
  del token, con tope de 60 min.
- Cada 30 s: revalidación **por `session_id`** (patrón `MediaSessionLiveness`: `revoked_at`,
  `expires_at`, `app_user.status`) **y permiso de descargas**. Inválida ⇒
  `reauthorize_required {"reason":"session_invalid"}` y cierre. **Base caída** ⇒
  `stream_closing {"reason":"server_unavailable","retryable":true}` y cierre.
- Límites: **1 por sesión: el nuevo desplaza al viejo**, que recibe
  `stream_closing {"reason":"superseded","retryable":false}`, **sin `503`**. Primero se desplaza el
  de la misma sesión, que ya no cuenta para los otros límites; después, 4/usuario y 200/proceso
  superados ⇒ `503` + `Retry-After: 10`. S9b y S9-IT prueban exactamente ese orden. Las
  conexiones **ya desplazadas que aún no han terminado sí cuentan** (R13-M2), así que el tope
  real es 4+1 por usuario y 200+1 por proceso, y si las desplazadas pendientes llenan el límite
  la reconexión recibe `503` sin desplazar (R15-B2).
- Cliente desplazado (`superseded`): no reconecta; pasa al sondeo de respaldo sin canal (2-4 s) y
  **no** muestra el aviso de canal caído (D-226), porque no es una avería; vuelve a intentar el
  canal al volver a primer plano o al iniciar sesión de nuevo. Prueba en C1/C3.
- **Apagado**: el arranque construye la app (`create_app(shutdown_event=…)`) y la pasa a
  `uvicorn.Config` **sin `factory`**; una subclase de `uvicorn.Server` con `handle_exit` activa
  ese evento; cada generador SSE lo vigila y termina; `timeout_graceful_shutdown` = 10 s. Se
  conservan `proxy_headers=False`, `server_header=False` y el `log_config` sin tickets.
  Después el *lifespan* cancela y espera la escucha.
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
"stream_ttl_s":840}` (`stream_ttl_s`: vida restante del token, tope 3600).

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

`download.progress` (**sin `version`**):
```json
{"job_id":"9b1c…","track_id":"5e7a…","external_video_id":"dQw4w9WgXcQ",
 "variant_key":"default","attempt":1,"progress_seq":8,"phase":"fetching",
 "bytes_done":1572864,"bytes_total":5242880,"percent":30.0}
```

`reauthorize_required`: `{"reason":"token_expired"|"session_invalid"}`.
`stream_closing`: `{"reason":"server_unavailable","retryable":true}` o
`{"reason":"superseded","retryable":false}`.

**REST**: `"version": <int>` en la raíz de las respuestas de §1.2, p. ej.
`GET /me/downloads?view=rows` ⇒ `{"version":415,"items":[<fila>…]}`. `bulk.revision` sigue
`null` (reservado para M15).

**Compatibilidad**: antes de añadir `version`, la pieza comprueba que ningún parser del
cliente instalado elige tipo por presencia de clave en estas respuestas.

**Tamaño (enmienda del 2026-10-21, revisión del cliente R9-B1):** un lote admite 10 000 items
y cada item pendiente es una fila (~350–550 B), así que una foto puede pesar varios MB y va en
**una** línea `data:`. Contrato del bloque SSE que emite el servidor (S9; **norma**, no ejemplo,
y S9 la prueba comparando los bytes exactos de un bloque):
1. la línea `event:` va **antes** que `data:` (el cliente decide el tope por el tipo);
2. **una sola** línea `data:` por evento;
3. las líneas que no son `data:` caben en **256** unidades;
4. `data:` cabe en **32 MiB** para `downloads.snapshot` y `downloads.changed`, y en **64 KiB**
   para el resto (unidades UTF-16 en el cliente).
Tras **3** excesos seguidos el cliente deja el canal en «no disponible» y sigue con el sondeo en
vez de reconectar en bucle; al volver a primer plano le queda un único intento. **El servidor no
acota la foto** (truncarla la falsearía): estos topes son lo que el cliente admite, y quien los
supere degrada al sondeo. El JSON va con `ensure_ascii=False` para no inflar los caracteres no
ASCII. S9-IT mide una foto de 10 000 filas.

**Modelo de amenaza del canal (2026-10-21):** el servidor autoalojado es el ancla de confianza
del cliente. El cliente acota memoria y reintentos frente a un servidor o proxy averiado, pero
no pretende resistir a un servidor hostil: quien controla el servidor ya controla los datos y la
sesión. No se endurece más allá de esto.

**Identidad que cambia (enmienda del 2026-10-21, R9-M3):** una fila externa (`external|<vid>`)
pasa a `track|…` cuando se identifica. Por eso **toda fila y todo `removed` llevan
`external_video_id` cuando el servidor lo conoce**, también con `track_id`; un cambio de
identidad emite `removed` con la clave antigua y `upsert` con la nueva; y el almacén del
cliente mantiene un índice secundario `video_id → clave` para que las filas externas de las
listas sigan casando. Requisito de S8 (servidor) y de C7 (cliente).

## 3. Cliente: qué construir

- **`RealtimeChannel`** (`lib/data/realtime/`): `GET /api/v1/events` con el dio autenticado y
  `ResponseType.stream`; parser SSE; vigilante de 45 s; backoff 1, 2, 4, 8, 10 s con jitter;
  `401` ⇒ renovar y un reintento; `reauthorize_required` ⇒ renovar y reconectar;
  `stream_closing` reintentable ⇒ backoff sin renovar; **`superseded` ⇒ no reconecta**; ciclo
  de vida por `shouldPausePolling`.
- **`DownloadSyncStore`** (provider único): filas por clave de `merge_download_rows`, filas
  salidas con su `row_state`, lotes, `summary`, estado del canal y **un suelo por usuario y
  por faceta** —filas, lotes y resumen— (versión máxima vista **de esa faceta**). Reglas:
  1. cada respuesta o evento aplica **sólo las facetas que trae**, y cada una por separado: con
     `version <` el suelo de esa faceta se descarta, con `>=` se aplica y sube **ese** suelo.
     `view=summary` sólo trae resumen; `view=rows`, filas y resumen; los lotes, lotes;
     `downloads.snapshot` y `downloads.changed`, las tres. Una respuesta de acción sube el suelo
     de lo que afecta (descarga/cancelación/pick: filas; crear lote: lotes; **cancelar lote:
     lotes y filas**, porque el servidor retira las solicitudes del usuario en sus jobs).
     Subir el suelo de filas **no** cuenta como «hay filas cargadas»: eso sólo lo da una foto
     o un delta que traiga filas (re-revisión de C4h–C4i2, B1). *Enmienda del 2026-10-21
     (revisión del cliente, B1): con un solo suelo, una lectura parcial —el resumen del badge—
     subía el suelo y descartaba deltas de filas y lotes que nada reponía;*
  2. los suelos **se reinician al cambiar de cuenta o cerrar sesión**;
  3. **mapea, nunca recalcula**: estado de fila = `row_state` tal cual;
  4. foto ⇒ sustituye las facetas que trae; las listas visibles releen. Una foto REST
     conserva el progreso de memoria de una fila `downloading` del mismo `job_id` si el suyo es
     menor por la regla 5;
  5. progreso ⇒ **fuera del suelo** (no lleva `version`): sólo sobre fila del almacén en
     `downloading` con el mismo `job_id`, con `(attempt, progress_seq)` mayor (nulo es menor);
  6. una respuesta de lista por debajo del suelo conserva su parte no descargas y programa una
     relectura; lo mismo una lectura de `view=rows` descartada (el controlador no la da por
     cargada).

  **Modelo de `departed` (2026-10-21, tras cuatro rondas de revisión; sustituye a lo dicho en
  las reglas 1 y 4 sobre conservarlo):** una foto no trae información de las filas que
  salieron, así que `departed` **no** es memoria entre fotos sino un puente corto entre que una
  fila sale y la lista vuelve a leer.
  - **a.** `departed` se vacía con el `downloads.snapshot` **del canal** (una vez por conexión);
    la foto REST de respaldo lo conserva salvo las claves que reaparecen en sus filas. Un
    `upsert` de esa clave, o la respuesta de **descargar o reintentar** sobre ella, la quitan;
    la respuesta de **cancelar no** (su consecuencia es justo la salida, y el `removed` del
    canal puede llegar antes que ella: revisión final del cliente, A1).
  - **b.** Un **cambio de identidad no es una salida**: en un `downloads.changed`, un `removed`
    cuyo `external_video_id` coincide con el de un `upsert` del **mismo evento** se descarta
    sin pasar por `departed` (su `row_state` es un artefacto de la fila sin pista).
  - **c.** **Foto del canal ⇒ las listas visibles releen** (lo que la regla 4 ya decía y no se
    había hecho): un contador `resyncRevision` sube con cada foto del canal y
    `ListHeaderRefresh` relee con su retardo de 1 s. Playlist y álbum: su lectura normal. Liked:
    `reload` completo (una vez por conexión). Álbum y artista externos:
    `POST /catalog/track-rows/lookup` con sus `video_id` (barato, sin proveedor).
  - **d.** **Autoridad del almacén** (enmendada el 2026-10-21 con C8a): las listas ya no tienen
    fuente propia, así que **el almacén es la única fuente, con canal o sin él**; lo alimentan el
    canal o la lectura de respaldo. **Autoridad = el almacén tiene una foto
    (`hasRowsSnapshot`)**, sin más condiciones: retirada la premisa de R10-M4, el almacén es
    siempre la fuente más fresca que hay. *(Revisión final del cliente, A2: la espera de la foto
    del canal tras un `hello` podía no bajar nunca —foto ilegible, `superseded`, 413— y dejar
    todas las listas sin superposición; se elimina.)* Sin canal, manda lo que el respaldo acaba
    de leer. *Sustituye
    a R10-M4, cuya premisa —el almacén sólo se alimentaba desde Downloads— desapareció.*
    **Degradación aceptada:** sin canal no llegan `removed`, así que una fila que sale de las
    descargas entre dos lecturas no deja rastro en `departed`; playlist y álbum lo absorben al
    releerse ante un cambio estructural, Liked no (sólo relee la cabecera) hasta reabrir o volver
    a primer plano. El aviso de D-226 cubre la ausencia de canal.
  - **e.** El «Matching» que persiste en una página viene de su superposición **propia**
    (estado optimista y filas vivas de M14), no de `departed`: lo resuelve **C8**, que retira
    esas filas vivas y la reconciliación de §27.9 y deja la página como proveedor ⊕ relectura
    (c) ⊕ almacén con autoridad.
  - **f.** **`departed` sólo corrige un estado en curso** (2026-10-21, R16-B1): una entrada de
    `departed` se superpone a la fila de la página sólo si la página la trae en curso
    (`queued`, `matching`, `downloading`, `needs_pick`), que es lo que el puente existe para tapar; si la
    página ya la trae en un estado terminal (`available`, `not_available`, `failed`), manda la
    página, porque es una lectura posterior a la salida (p. ej. otro usuario descargó la pista
    que cancelé y ahora está en el pool). Igual en la superposición por lotes y por fila.
    **Degradación aceptada:** con la página aún en `failed` y `departed` en `not_available` se
    ve `failed` hasta la siguiente relectura; los dos ofrecen Download.
  - *La regla c sigue intacta tras R14-M3:* una foto **del canal** sube siempre
    `resyncRevision` aunque sea igual al almacén, porque el canal sólo manda foto tras perder
    continuidad y lo que pasó en el hueco no está en ella (R16-A1). Lo que R14-M3 ahorra es la
    foto REST igual (cada 30 s): mapas con la misma identidad y sin `structuralRevision`.
- **`SyncFallbackPolicy`**: canal abierto ⇒ 30 s y al volver a primer plano; sin canal ⇒ 2 s con
  algo en vuelo, 4 s si no, sólo con pantalla de descargas **o una lista que superpone** visible
  (la lectura de `view=rows` vive mientras haya un consumidor de la superposición montado); **más de 3 min sin canal ⇒
  indicador discreto «Live updates paused»** en Downloads (D-226; texto propio revisable).
- **Fase sin progreso** (validando o sin `total`): barra indeterminada animada (D-225).
- **Consumidores**: Downloads y badge leen del almacén; las cuatro listas, **la búsqueda y el
  historial** superponen el `row_state` del almacén sobre sus filas por la clave de
  `merge_download_rows`; la cabecera de las listas (`download_summary`, `active_bulk`) se
  relee cuando llega un lote de su `source` o una fila suya (retardo de 1 s, sólo la última).

## 4. Qué sustituye a cada pieza de sondeo de M14

| Pieza de M14 | Fichero | Sustituto en M19 |
|---|---|---|
| Sondeo de `GET /me/downloads` con Downloads o badge visibles | `server_downloads_controller.dart` | foto + `downloads.changed` + respaldo |
| Sondeo 2 s / álbum + épocas | `server_catalog_controller.dart` | superposición del almacén + relectura de cabecera |
| Ídem playlists | `playlists_controller.dart` | ídem |
| Ídem Liked, `_downloadEpoch`, `_appliedDownloads` | `liked_songs_controller.dart` | ídem; el suelo sustituye a la época |
| Filas vivas del álbum externo, `kLivePollInterval` | `external_album_live_rows.dart` | superposición por clave |
| Reconciliación de fin de lote (§27.9) | `external_album_bulk.dart`, `external_album_overlay.dart` | desaparece |
| Escritura de progreso por tick | `worker.py` | `pg_notify` en AUTOCOMMIT (S5); la escritura se retira en S7b |
| Registro sin límite del fallo de progreso (§27.8) | `worker.py` | registro limitado |
| El que pausa ve el progreso compartido (§27.8) | proyección | progreso sólo a fila propia `downloading` |

`kLivePollInterval`, `kAlbumPollInterval`, `pollRampUpDelay` se borran en C8.

## 5. Pruebas

Unitarias y de arquitectura en cada pieza (servidor: `tests/unit tests/architecture`
juntas), salvo S1a, que no tiene unitarias y en su lugar ejecuta subida y bajada de la
migración, `test_user_scoped_tables_registry` y la prueba del bootstrap. Integración en piezas
aparte. Toda prueba nueva se entrega **vista en rojo** con la mutación revertida.

**Integración de servidor**
- **S1a-IT**: `job_requester` sube el contador una vez por transacción; aviso al confirmar, no
  antes; *rollback* sin efecto; usuario creado **como `melora_app` (bootstrap) y como
  propietario (`create_user`)** tiene su fila; **`melora_app` y `melora_worker` reciben
  `permission denied` al llamar al ayudante**; la app no puede `INSERT`/`UPDATE` en la tabla y
  sí `DELETE`; escritor de `job_requester` bloqueado antes del `COMMIT` → borrado del usuario
  confirmado → el escritor confirma sin error.
- **S1b-IT**: `acquisition_job`: *heartbeat* del lease no sube; job compartido sube a sus dos
  solicitantes `active`; **el contador de un solicitante cancelado no se mueve**; **un cambio
  de estado confirmado como `melora_worker`** funciona; **orden inverso de R2-H1: el worker
  con la clave 10 en su `COMMIT` mientras el borrado del usuario está a mitad ⇒ ambos
  confirman sin error**; dos transacciones que tocan a X e Y en orden inverso confirman sin
  interbloqueo. Lotes e items (500 items cancelados = un aviso); `match_resolution` con y sin
  `requested_by_user_id`.
- **S2-IT** (coherencia): leer contador → otra conexión confirma un cambio del usuario → leer
  filas en la misma transacción → las filas no lo reflejan y `version` cuadra.
- **S3-IT** (versión): lectura empezada antes de una cancelación lleva versión menor que la
  respuesta de la cancelación.
- **S5-IT** (progreso): fuente falsa con 20 puntos en 5 s ⇒ ≥ 8 avisos repartidos en el tiempo
  (no todos al final).
- **S9-IT** (punta a punta, `httpx` en streaming): foto; cancelar ⇒ `downloads.changed`;
  B no recibe nada de A; job compartido sólo a `active`; el que pausó no recibe progreso;
  token caducado ⇒ `reauthorize_required` a la hora capturada; sesión revocada ⇒ cierre en
  ≤ 30 s; permiso retirado ⇒ cierre; base caída ⇒ `stream_closing` reintentable; segundo
  stream de la misma sesión ⇒ `superseded` al primero; límites ⇒ `503`; **≥ 3 eventos
  `download.progress` por fila** contra el servidor real.
- **S9c-IT** (apagado): con la subclase real de `uvicorn.Server` y un stream abierto,
  `server.handle_exit(signal.SIGINT, None)` termina dentro de `timeout_graceful_shutdown`.
- **S10-IT**: `pg_terminate_backend` sobre la conexión `LISTEN` ⇒ vuelve a escuchar y foto nueva.

**Cliente**: parser, backoff, 401, `stream_closing` reintentable y `superseded` sin
reconexión, reglas del almacén (suelo, igual, reinicio del suelo al cambiar de cuenta,
progreso desordenado y sin `version`, `removed` antes que `upserts`, lista por debajo del
suelo), respaldo e indicador a los 3 min, ciclo de vida.

**Escenarios de punta a punta** (servidor falso en C-IT; real en el paquete del owner):
- **E1 — la barra avanza**: lote de 3 pistas; cada fila, mientras está `downloading`, muestra
  ≥ 3 porcentajes crecientes antes de `available`. El fichero de prueba tiene tamaño mínimo
  suficiente para eso; si la fuente no da `total`, vale la barra indeterminada (D-225).
- **E2 — nada en «Matching» tras cancelar**: «Download all» de un álbum de YouTube Music →
  Downloads → buscador → artista → álbum → Cancel download. El servidor falso devuelve una
  lectura con versión 10 (`matching`) después de la cancelación con versión 11: ninguna fila
  queda en «Matching» en Downloads, la búsqueda, la página de artista ni la del álbum.
  Variante sin canal.
- **E3 — «Needs your pick» desde Downloads**: elegir ⇒ `matching`/`queued`, sin volver atrás.
- **E4 — «Try again»**: `failed` ⇒ `queued` ⇒ `downloading` con progreso.
- **E5 — reconexión**: cortar el stream con filas en vuelo ⇒ foto y estado correcto.
- **E6 — móvil**: segundo plano cierra el stream; al volver, foto.

## 6. Seguridad

- Token sólo en `Authorization`; nunca en URL ni registros. Revalidación por `session_id` y
  permiso cada 30 s; fin a la caducidad capturada del access.
- Filas de la proyección enmascarada (D-83); el contador es por usuario; sólo solicitantes
  `active` (y `paused` en terminales) reciben subidas.
- Funciones de trigger (incluida la del alta de usuario) **`SECURITY DEFINER`** propiedad de
  `melora_owner`, `search_path` fijado a `pg_catalog, pg_temp`, nombres cualificados,
  `REVOKE ALL … FROM PUBLIC`; ayudante no definer, de `melora_owner`, con `search_path` propio
  y `EXECUTE` revocado; app con sólo `SELECT` y `DELETE` sobre la tabla, worker sin nada.
- **`NOTIFY` no está autenticado**: sus datos nunca deciden autorización ni visibilidad, sólo
  valores de progreso y relecturas. Parseo estricto, sin eco del payload; del payload **sólo
  salen campos validados y reserializados**.
- Límites de streams; cola acotada; errores en problem+json sin detalles internos.

## 7. Piezas (una por encargo)

Prioridad dentro de cada encargo: implementación → unitarias → informe. Integración después.
Cliente y servidor pueden solaparse; dos del mismo lado, no.

| # | Lado | Pieza | Depende de | Prioridad interna |
|---|---|---|---|---|
| S1a | servidor | Migración `0033_user_download_version`: tabla, trigger de alta (definer endurecida) antes del relleno, relleno, ayudante (fila existe → clave 10 → `UPDATE` → aviso), trigger de `job_requester`, definer/GRANT (`SELECT`+`DELETE` a la app), `USER_SCOPED_TABLES`, `TRUNCATE`, clave 10 en `advisory-lock-keys.md`, docstring, bajada. Sin unitarias: subida/bajada, registro y bootstrap | — | permisos y ayudante → alta y relleno → trigger de `job_requester` → registro → bajada |
| S1b | servidor | Triggers de `acquisition_job`, `bulk_download_request`, `bulk_download_item` y `match_resolution` en una **migración nueva `0034_download_version_triggers`** con su bajada (0033 no se edita) | S1a | `acquisition_job` → lotes → items → `match_resolution` |
| S1a-IT | servidor (test-verifier) | §5 S1a-IT | S1a | permisos del ayudante → altas por los dos caminos → borrado concurrente |
| S1b-IT | servidor (test-verifier) | §5 S1b-IT | S1b | `melora_worker` → orden inverso de R2-H1 → sólo `active` → interbloqueo → lotes |
| S2 | servidor | `read_download_version` + transacción acotada y `version` en `/me/downloads` (tres vistas) y lotes | S1a | `rows` → `summary` → legada → lotes |
| S2-IT | servidor (test-verifier) | Coherencia (§5) | S2 | — |
| S3a | servidor | `version` en las cuatro listas, `track-rows/lookup` y artista externo; reestructura de las páginas externas a una conexión `REPEATABLE READ` tras el proveedor; transacción nueva tras `get_playlist` (tabla §1.2) | S2 | playlist → álbum externo → artista → resto |
| S3b | servidor | `version` en `POST` de descarga, cancelación y crear lote | S2 | cancelación → descarga → lote |
| S3c | servidor | `version` en búsqueda (`routes/search.py`) e historial (`routes/history.py`) según la tabla §1.2: proveedor antes, después una conexión `REPEATABLE READ` | S2 | búsqueda → historial |
| S4 | servidor | `version` en cancelar lote, elegir pick y Try again | S2 | cancelar lote → pick → reintento |
| S3-IT | servidor (test-verifier) | Lectura vieja frente a acción (§5) | S3b, S4 | — |
| S5 | servidor | Worker: **añade** `pg_notify` AUTOCOMMIT junto a la escritura actual, `seq` por intento, bytes finales, registro limitado | — | notify → bytes finales → registro |
| S5-IT | servidor (test-verifier) | §5 S5-IT | S5 | — |
| S6 | servidor | `listener.py` (parseo estricto, sin transacción, reconexión, métrica interna de la cola `pg_notification_queue_usage`) + `progress_cache.py` + *lifespan* | S5 | escucha y parseo → reconexión → caché → métrica interna |
| S7a | servidor | Progreso de memoria (intento + `row_state`) en **todo lector de §1.2 que exponga progreso**: `view=rows`, vista por defecto y `summary` de `/me/downloads`, las cuatro listas, `track-rows/lookup`, páginas externas, búsqueda e historial | S6, S3a, S3c | `view=rows` → listas → externas y lookup → búsqueda e historial → `/me/downloads` |
| S7b | servidor | **Retira la escritura de progreso por tick** del worker; el encargo exige un `grep` que muestre que ningún lector sigue en las columnas de progreso | S7a | grep → retirar → pruebas |
| S8 | servidor | `UserHub`: ciclo de vida, sucio-antes-de-releer, 250 ms, comparación en una transacción, `removed`, lotes acotados, enrutado de progreso | S6, S2 | comparación → `removed` → progreso → ciclo de vida |
| S9a | servidor | `GET /api/v1/events`: `hello`, foto, cambios, progreso; `fastapi>=0.135` + `uv lock` | S8 | foto → cambios → progreso |
| S9b | servidor | Auth, caducidad capturada, revalidación por `session_id` y permiso, base caída reintentable, límites y `superseded` | S9a | caducidad → revalidación → base caída → límites |
| S9c | servidor | Cola acotada y apagado: `create_app(shutdown_event=…)`, `uvicorn.Config` sin `factory`, subclase de `Server` con `handle_exit`, `timeout_graceful_shutdown` | S9a | apagado → cola |
| S9-IT | servidor (test-verifier) | §5 S9-IT | S9b, S9c | aislamiento → cancelación → sesión → progreso |
| S9c-IT | servidor (test-verifier) | Apagado con la subclase real de `uvicorn.Server` | S9c | — |
| S10-IT | servidor (test-verifier) | Reconexión de la escucha | S9a | — |
| C1 | cliente | `RealtimeChannel` | contrato §2 | parser → reconexión → 401/`stream_closing`/`superseded` → ciclo de vida |
| C2 | cliente | Modelos con `version` + `DownloadSyncStore` (suelo, reinicio, mapear, progreso sin versión) | contrato §2 | suelo → progreso → foto |
| C3 | cliente | `SyncFallbackPolicy` + indicador a los 3 min (D-226) | C1, C2 | cadencias → indicador |
| C4 | cliente | Downloads y badge sobre el almacén + barra indeterminada (D-225) | C2, C3 | Downloads → badge → barra |
| C5 | cliente | Playlists y Liked; fuera épocas | C4 | Liked → playlists |
| C6 | cliente | Álbum de catálogo | C4 | — |
| C6b | cliente | Búsqueda e historial superponen el almacén | C4 | búsqueda → historial |
| C7 | cliente | Álbum externo y página de artista; fuera la reconciliación de §27.9 | C4 | filas → cabecera → borrar reconciliación |
| C8 | cliente | Limpieza de constantes y sondeo sin uso | C5, C6, C6b, C7 | — |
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
