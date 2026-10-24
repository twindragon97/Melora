# M15 · Cola de descargas: reparto justo, ritmo, freno y tres pausas

Fecha: 2026-10-21. Decisión de arquitectura: **ADR-0028** (cerrado tras D1, D2 y D3 de
`docs/quality/m15-review.md`), con sus enmiendas en ADR-0005 («Enmienda 2026-10-21 (M15,
ADR-0028)») y ADR-0003 (frontera 7). Decisiones del owner: **D-227 a D-237**. Investigación:
`docs/discovery/m15-queue-discovery.md`, `docs/discovery/m15-concurrency-research.md`.

Esta especificación **no re-decide** nada del ADR: lo reparte en piezas. Las filas de la revisión
marcadas «En la spec» aparecen con su id (D2-S.n, D3-B2, D3-B3, D3-A1…A4, D3-A-H.n) en la pieza que
las cumple; la tabla §9 las cruza. Lo que la especificación no puede fijar sin el owner está en
«Preguntas para el owner» y bloquea **sólo** la parte de la pieza que se dice.

**Dos desviaciones de forma respecto al ADR, para que el orquestador las confirme o las vete:**
1. Los permisos por columnas de `melora_worker` y el disparador `MLR03` no van en 0035 (ADR §2.1) sino
   en una **0037** posterior al cambio del worker (§1.4): en 0035 dejarían roja la batería completa
   hasta que el worker deje de insertar el intento y de escribir la lease. El contenido no cambia.
2. «El arnés va antes que el worker multi-slot» se cumple para I3, I6, I16 e I17. I12-I15 e I18
   necesitan los endpoints de rotación y pausa (S6b, S7), que llegan después; esas piezas del arnés se
   escriben ya con las dos topologías y el Gate se cierra en **G-f**, no antes de S4.

## 0. Hechos de partida (medidos el 2026-10-21)

- Última migración: **`0034_download_version_triggers`** (`MeloraServer/src/melora/migrations/versions/`).
  Las de M15 empiezan en **0035**.
- `TRUNCATE` de `tests/integration/test_owner_bootstrap.py:111`: no incluye ninguna tabla de M15.
- Prueba de arquitectura de enums: `tests/architecture/test_enums_match_check_constraints.py`, pares
  `(enum, "_TUPLA")` en `_PINNED` (`:83`).
- `job_attempt.started_at` (`0016:303`) y `job_attempt.source_ref` (`0016:311`) **ya existen**; hoy el
  worker inserta el intento con `source_ref` (`acquisition/worker.py:642-645`). La única columna nueva
  de `job_attempt` es `scheduler_outcome`.
- Motor del worker: `create_worker_engine` (`src/melora/data/engine.py:50-60`), `NullPool`, sin
  `connect_args`. Ahí van los `server_settings` de §1.7.
- **Las solicitudes no cambian de estado al terminar el job.** Sólo la cancelación escribe
  `job_requester.state` (`acquisition/store.py:668-671`); al terminar, lo que se resuelve son los items
  de lote (`acquisition/bulk_store.py:466-476`). Consecuencia: una solicitud `paused` sobre un job que
  termina `failed` **sigue `paused`** (pregunta P1).
- Cliente: `_servedTrackActions` (`MeloraClient/lib/state/server_catalog_controller.dart:387-390`) sólo
  tiene `download` y `cancelDownload`; el parser ya entiende `'reprioritize_own'`
  (`lib/domain/track_list.dart:43`).
- Prototipos: «Pause all / Resume all» **sólo en escritorio** (`Melora App Desktop.dc.html:353`,
  `:871`, `:1174-1175`; allí el estado es una bandera local `paused`). El móvil **no lo dibuja**. Las
  dos notas de prioridad dicen «Drag» (`Melora App.dc.html:931`, `Melora App Desktop.dc.html:886`); el
  ADR las sustituye (§6, [P]).
- Aviso actual al tocar una fila en cola: `detail_scaffold.dart:914-915`, `app_strings.dart:1445`
  (ADR-0028 §6).
- Discriminadores conocidos del cliente instalado: búsqueda (`search_responses.dart:202`, `:408`).
- **C0 hecha (2026-10-21):** la raíz de `/me/downloads`, sus filas, los lotes, los eventos SSE y
  `available_actions` eligen por **valor**, no por presencia de clave: `queue_position`,
  `queue_wait`, `paused_by_you` y `revision` se ignoran o se leen sin romper. Lo que **sí** rompería:
  un valor `paused` en `availability` de `TrackListItem` (cae en `notAvailable` y pinta un Download
  apagado o activo). Por eso la proyección de §1.8 manda `availability = queued` y el matiz en
  `queue_wait`: **ninguna pieza puede emitir `availability = "paused"`**. En SSE, añadir claves es
  seguro; quitar o poner a `null` una obligatoria (`version`, `rows`/`upserts`, `removed`,
  `summary`, `bulks`; en `hello`, `session_id`, `heartbeat_s`, `stream_ttl_s`) descarta el evento.
  Efecto aceptado: con el servidor de M15, el cliente viejo muestra «Reprioritise» en el menú con su
  aviso antiguo (`detail_scaffold.dart:914`); el cliente se actualiza con M15.

## 1. Servidor: qué construir

### 1.1 Migración `0035_download_scheduler_schema` (ADR-0028 §2.1)

- Tablas `acquisition_scheduler` (fila única `id = 1`, insertada) y `user_scheduler_state`; columnas
  `eff_*` y `loose_requested_at` en `job_requester` con el índice `ix_job_requester_head`;
  `bulk_download_request.revision`; `job_attempt.scheduler_outcome`. Esquema literal del ADR §2.1.
- **Fila uss obligatoria**: disparador `AFTER INSERT ON app_user` definer (patrón `0033:56-68`)
  **antes** del relleno; relleno de una fila por usuario.
- Relleno de `loose_requested_at = requested_at` para `origin IN ('play_confirm','explicit_download')`
  y de `eff_*` por la derivación de §1.6.
- Tuplas literales `_BRAKE_REASONS` y `_SCHEDULER_OUTCOMES` en la migración, con los mismos valores
  que los `CHECK`; los enums de dominio correspondientes (`BrakeReason`, `SchedulerOutcome`) se
  registran en `_PINNED`. S1 comprueba que la prueba encuentra las tuplas en 0035 aunque después
  existan 0036 y 0037.
- Disparador **que suelta la lease**: `BEFORE UPDATE OF state ON acquisition_job FOR EACH ROW WHEN
  (NEW.state NOT IN ('downloading','validating'))` → `NEW.locked_by := NULL; NEW.lease_expires_at :=
  NULL`. No definer. Inocuo con el worker de hoy (que además las pone a NULL él mismo).
- Disparador **diferido de `paused_at`** (`CONSTRAINT TRIGGER … DEFERRABLE INITIALLY DEFERRED … WHEN
  (OLD.paused_at IS DISTINCT FROM NEW.paused_at)` → `melora_bump_download_version(NEW.user_id)`),
  función definer, patrón 0034.
- Permisos de `melora_app`: `SELECT` sobre las dos tablas nuevas; `UPDATE (paused_at)` y `DELETE`
  sobre `user_scheduler_state`. **D3-A2**: `melora_app` deja de poder escribir
  `acquisition_job.admin_priority` hasta M24c: `REVOKE UPDATE ON acquisition_job FROM melora_app` y
  **después** `GRANT UPDATE (<lista>)` con exactamente las columnas que la API escribe hoy (la pieza las
  saca con `grep` de `UPDATE acquisition_job` en `src/melora` fuera del worker y las lista en el
  docstring); el orden `REVOKE` de tabla → `GRANT` de columnas es el de D3-B1.
- `melora_worker`: **nada** sobre las tablas nuevas. Su endurecimiento va en 0037 (§1.4).
- `user_scheduler_state` → `USER_SCOPED_TABLES` y `TRUNCATE` de `test_owner_bootstrap.py`.
  `acquisition_scheduler` no lleva datos de usuario: **no** va al `TRUNCATE` (la fixture del arnés la
  reinicia, §4).
- Bajada: quita disparadores, funciones de disparador, columnas, índice y tablas, y restaura los
  privilegios de `melora_app`.

### 1.2 Migraciones `0036_download_scheduler_report` (S2a: informe y latido) y `0037_download_scheduler_claim` (S2b: `melora_claim_jobs`) (ADR-0028 §2.2-§2.5, §3.3, §3.4, §4.2)

Las tres funciones del ADR, con la plantilla de 0033/0034 (propiedad `melora_owner`, definer,
`search_path = pg_catalog, pg_temp`, `lock_timeout = '5s'`, `public.` cualificado, `REVOKE ALL … FROM
PUBLIC`, `GRANT EXECUTE … TO melora_worker` y a nadie más; comprobación de que el propietario no es
`rolsuper`; `RAISE` con mensaje constante y `ERRCODE` propio: `MLR01`, `MLR02`, `MLR09`, `22023`).

- `melora_claim_jobs`: el esquema de §2.3 tal cual (olvido perezoso, pausas de instancia, anclaje con
  `FOR UPDATE SKIP LOCKED`, bucle con sub-bloque, instantánea `FOR SHARE NOWAIT`, uss `NOWAIT`, job
  `NOWAIT`, cobro salvo reserva admin, intento, sorteo de ritmo persistido, `E_users`/`E_jobs`,
  centinela, `RETURN NEXT` fuera del sub-bloque).
- `melora_scheduler_report`: §2.4 pasos 1-5 y la tabla de efectos de §4.2 (absorbida, job repetido,
  escalada por `brake_signal_jobs` acotado a 5, racha de `unavailable` con usuarios `active`/`paused`,
  olvido sólo con `brake_until ≤ t`). Devuelve el nombre del evento o `NULL`: `brake_started`,
  `bot_check`, `unavailable_streak_brake` o `unavailable_streak_single_requester`.
- `melora_renew_lease`: §2.2. **D3-B3 / D3-A3**: valida `p_lease_ttl` en el mismo rango que la
  reclamación (`1 s`-`1 h`, si no `RAISE 22023`), además de `p_worker_id`, `p_job_id` y
  `p_attempt_no`.
- **D2-S.4 (inanición por `NOWAIT`)**, en el docstring de la migración: un job cuya fila de solicitud o
  uss esté ocupada en cada reclamación se salta cada vez; las transacciones que las ocupan (pausa,
  rotación, admisión, cancelación) duran milisegundos y la siguiente reclamación lo vuelve a intentar,
  así que no hay inanición sostenida salvo un `melora-api` que retuviera esas filas, que ya sería un
  defecto propio. No se añade mecanismo.
- **D2-S.5 (el informe retiene la fila global)**, en el docstring: `melora_scheduler_report` toma
  `acquisition_scheduler FOR UPDATE` y la retiene hasta el `COMMIT` de la transacción de cierre; por
  eso esa transacción sólo contiene SQL (§1.3, A-H3) y una reclamación concurrente espera como mucho
  esa duración (con `lock_timeout` 5 s ⇒ `55P03` ⇒ «vacío», ADR §2.5).
- Bajada: `DROP FUNCTION` de las tres.

### 1.3 Worker sobre las funciones (ADR-0028 §2.4-§2.7, §7)

Sin cambio de concurrencia todavía (un slot):

- Reclamación por `BEGIN; SELECT * FROM melora_claim_jobs(worker_id, 1, lease_ttl); COMMIT;`;
  centinela ⇒ dormir `min(retry_after_ms, sondeo)`; `55P03`/`40P01` ⇒ «vacío», sin registrar error;
  `MLR09` ⇒ error registrado.
- Deja de insertar `job_attempt` (`worker.py:641-646`); escribe `source_ref` con `UPDATE … WHERE
  job_id = :job_id AND attempt_no = :attempt_no AND ended_at IS NULL`.
- Latido por `melora_renew_lease` (sustituye a `_RENEW_LEASE_SQL`); `false` ⇒ como el *fencing* de 0
  filas de hoy.
- Cierres atados a `attempt_no` (ADR §2.4): `_FINISH_JOB_ATTEMPT_SQL` gana `AND worker_id =
  :worker_id AND ended_at IS NULL`; `_MARK_AVAILABLE_SQL`, `_MARK_FAILED_BY_WORKER_SQL`,
  `_MARK_CANCELLED_SQL`, la vuelta a cola de `store.py:461-469` y `_SET_PHASE_SQL` ganan el `EXISTS`
  del intento abierto; todas pierden `locked_by = NULL, lease_expires_at = NULL`.
- **D3-B2 (reaper).** El reaper hoy cierra el intento **antes** de tocar el job. Sus sentencias del job
  (vuelta a cola `store.py:507-516`, `_MARK_FAILED_BY_REAPER_SQL`) **no** llevan el `EXISTS …
  ended_at IS NULL`: llevan `state IN ('downloading','validating') AND lease_expires_at < now()` y se
  atan al intento por el `attempt_no` vencido que el reaper leyó; su cierre de intentos
  (`worker.py:663-668`) lleva `attempt_no = :attempt_no AND ended_at IS NULL`. Así el job no se queda
  en `downloading` para siempre. Selecciona por `state` y `lease_expires_at < now()`, nunca por
  `locked_by IS NOT NULL`.
- Reloj de la base (ADR §2.6): `lease_expires_at`, `next_attempt_at` (`now() + make_interval(secs =>
  :backoff_s)`), `terminal_at`, `ended_at`. El parámetro `clock` deja de llegar a esas sentencias.
- **Fixtures y MLR03 (D3-B2).** Las pruebas que hoy inyectan reloj o reescriben intentos pasan a fijar
  columnas con el rol del propietario **sobre intentos abiertos**; ninguna fixture modifica un intento
  cerrado (desde 0037 daría `MLR03`).
- Informe: `melora_scheduler_report(worker_id, job_id, attempt_no, outcome)` como **primera
  sentencia** de la transacción de cierre; entre el informe y el `COMMIT` sólo SQL (transición del
  job, cierre del intento); toda E/S de ficheros antes del `BEGIN` o después del `COMMIT`. `MLR02` ⇒
  intento perdido, no publica, no reintenta el informe. El reaper no informa.
- El proveedor de audio devuelve, además de la `FailureClass`, una **señal** de `_SCHEDULER_OUTCOMES`.
  Hasta S5 el adaptador real devuelve `clean` en éxito y `neutral` en fallo; el proveedor falso del
  arnés devuelve la que pida el caso.
- **D2-S.2 (evento de salud).** El worker valida el nombre devuelto contra su propia lista de los
  cuatro eventos de §1.2 (no hay `CHECK` que la respalde: es un valor de retorno); un nombre
  desconocido se registra como `scheduler_health_unknown` sin eco del valor. La línea
  `scheduler_health` (nivel `WARNING`) lleva evento, `brake_level` y `brake_reason`; **no** lleva
  `job_id`, ni la lista de la racha, ni `brake_signal_jobs`, ni ningún dato de usuario (el worker no
  los recibe y no los consulta).

### 1.4 Migración `0038_download_scheduler_worker_grants` (ADR-0028 §2.1, permisos y MLR03)

**Por qué es una migración aparte y no va en 0035 como dice el ADR §2.1:** el `REVOKE INSERT` sobre
`job_attempt` y el de `locked_by`/`lease_expires_at` rompen el worker de hoy, que inserta el intento y
escribe la lease. En 0035, la batería completa de esa pieza (`.claude/rules/server.md`) estaría roja
hasta S3. Lo mismo el disparador `MLR03`, que convierte en error una escritura sobre un intento
cerrado que hoy afecta 0 filas. El contenido es el del ADR; sólo cambian el número y el momento.

- `REVOKE INSERT, UPDATE ON job_attempt FROM melora_worker`; `REVOKE UPDATE ON acquisition_job FROM
  melora_worker`; **después** `GRANT UPDATE (cols)` con las listas del ADR §2.1 (D3-B1: el orden es
  obligatorio).
- **D3-A1**: la comprobación final usa la **lista permitida**: para cada columna de `acquisition_job` y
  `job_attempt` (leídas de `information_schema.columns`), `has_column_privilege('melora_worker', …,
  'UPDATE')` es verdadero **si y sólo si** la columna está en la lista concedida. Una columna futura
  queda cubierta. Además, `has_table_privilege(…, 'INSERT')` sobre `job_attempt` es falso. Si algo
  falla, la migración aborta con un mensaje constante.
- Disparador `BEFORE UPDATE ON job_attempt FOR EACH ROW WHEN (OLD.ended_at IS NOT NULL)` → `RAISE`
  constante con `ERRCODE 'MLR03'`.
- **D3-A4**, en el docstring: un worker comprometido puede escribir resultado falso en **cualquier
  intento abierto** (no sólo en el suyo) o mover `state` de jobs ajenos: denegación de servicio, fuera
  del modelo; lo que no puede es fabricar `locked_by`, la lease, `attempt_no`, `started_at` ni
  `scheduler_outcome`.
- Bajada: quita el disparador y devuelve los privilegios de tabla de `0016:368-369`.

### 1.5 Worker multi-slot (ADR-0028 §7)

`worker_slots` (entorno). Un bucle de reclamación por proceso con `p_max = slots libres`; tras una
reclamación con éxito y slots libres, vuelve a llamar sin esperar. Cada slot conserva su `attempt_no` y
lo pasa al latido, al informe y a todos los cierres. Terminación ordenada de los slots. El servicio
`worker` del compose queda con **2 slots**, derivado de D-230 (`max_parallel_jobs = 2` y un único
contenedor `worker`); sin eso E5 y E6 del paquete no se pueden ejercer. El tope real lo pone la base
(`in_flight` contra `max_parallel_jobs`), no el número de slots.

### 1.6 Orden propio y rotación (ADR-0028 §5, D-227, D-228, D-237)

- `loose_requested_at` se fija en todo camino suelto (`ensure_playable` desde búsqueda, confirmación
  de D-09, «Download» de una fila), **también si la solicitud ya existía por un lote**.
- Recálculo de `eff_*` (ADR §5.2) en cada escritura que lo cambie: alta y cancelación de items, alta
  suelta, rotación. Orden: `eff_local_rank ASC, eff_bulk_created_at DESC NULLS LAST, eff_bulk_id NULLS
  FIRST, COALESCE(loose_requested_at, requested_at) ASC, job_id ASC`.
- **D-237 + D2-S.3.** Cancelar desde la fila una solicitud suelta que también está en lotes: cancela
  la solicitud y marca cancelados sus items **sólo en lotes cuyo `bulk_download_request.user_id` es el
  que cancela** (filtro explícito por `user_id`, no sólo por `job_id`/`track_id`); el job sigue vivo si
  queda otro solicitante vivo.
- Rotación (ADR §5.1): `Q` = items del lote cuya fila se ve `queued` y no es «Paused by you»;
  reasignar el mismo multiconjunto de `position`; los de fuera de `Q` no se mueven; recálculo de
  `eff_*`; `revision += 1`; **rotar el primero de `Q` no escribe nada**. Bajo la clave 5, orden de §2.5
  del ADR.

### 1.7 Endpoints, limitador y ajustes del rol

- `POST /api/v1/me/bulk-downloads/{bulk_id}/rotate`, `POST /api/v1/me/downloads/{job_id}/rotate`,
  `POST /api/v1/me/downloads/pause`, `POST /api/v1/me/downloads/resume`: cuerpos, respuestas y errores
  **en el orden** de ADR-0028 §6. Propiedad primero ⇒ `404`. Permiso `downloads.manage.own`.
- **Un** limitador compartido por los cuatro, por `user_id`, con la clase genérica que usa
  `interfaces/http/app.py:509`, **30/min**, `429` con la forma de error de los demás limitadores.
- Pausa (ADR §1, tal cual): clave 5 → sus solicitudes `active` (`ORDER BY job_id FOR UPDATE`, luego
  `UPDATE … state = 'paused'`) → su fila uss (`paused_at = now()`). Reanudar: lo simétrico (`paused` →
  `active`, `paused_at = NULL`) y **despierta al drenador** con la señal por evento de M14. Pausar con
  `paused_at` puesto y reanudar con `paused_at` nulo: sin escritura, sin clave 5; devuelven la
  `version` actual. El drenador **salta** a los usuarios con `paused_at` puesto. La admisión **no lee**
  `paused_at` (D-234). P1 no cambia nada de esto.
- **`01-init-roles.sh`** (ADR §2.7): `ALTER ROLE <worker> SET idle_in_transaction_session_timeout =
  '10s'` y `SET statement_timeout = '30s'`, re-ejecutable; la orden equivalente para volúmenes ya
  creados en `MeloraServer/README.md`; y en `create_worker_engine` (`engine.py:58`)
  `connect_args={"server_settings": {"idle_in_transaction_session_timeout": "10000",
  "statement_timeout": "30000"}}`. La pieza comprueba que todo proceso del worker de adquisición usa
  ese motor; si alguno crea el suyo, lo dice en el informe en vez de cambiarlo a ciegas.

### 1.8 Proyección D-233 y campos de cola (ADR-0028 §1, §5.3, §6)

- **Proyección «Paused by you»** para un solicitante con su solicitud `paused` y el job no terminal
  (`queued`, `downloading`, `validating`): `availability = queued`, `queue_wait = paused_by_you`,
  `queue_position = null`, sin `reprioritize_own`, sin progreso ni `phase`. Vive en la composición de
  filas por usuario (`download_rows.py`, `track_row.py`), en el cálculo de `Q` y `queue_position`, en
  la emisión de `reprioritize_own` y en el enrutado de `download.progress` del `UserHub` de M19 (no se
  reenvía a quien tiene la solicitud `paused`). `available` ⇒ como cualquier pista del catálogo. La
  rama `failed`, y qué hace «Try again» sobre una solicitud `paused`, los fija **P1**.
- **D3-A-H.1**: cancelar una fila «Paused by you» responde **lo mismo** (código y cuerpo, salvo
  `version`) sea cual sea el estado real del job; la prueba compara las dos respuestas.
- `queue_position` (ADR §5.3): índice 1-based entre las filas del usuario que se ven `queued` y no son
  «Paused by you», en el orden de §1.6. Sólo en `GET /me/downloads` y sus eventos SSE de estado.
- **D3-A-H.2**: Downloads ordena sus filas por la **proyección** (lo que el usuario ve), no por el
  estado real: una fila «Paused by you» de un job que descarga otro usuario ocupa el mismo sitio que una
  de un job en cola.
- `queue_wait` (ADR §1, precedencia de la tabla U10): `paused_by_you` → `paused_by_admin` →
  `slowed_down` (freno activo) / `one_at_a_time` (recuperación) → `your_limit` → `waiting_turn`;
  `deferred` para items diferidos. Los dos valores del freno existen para que C4 elija su texto (la
  comprobación de la spec encontró que con uno solo no podía). `melora-api` lee
  `acquisition_scheduler` con `SELECT` (permiso de 0035).
- Raíz de `GET /me/downloads`: `paused_by_you` (bool). `bulk.revision` pasa de `null` a entero.
- `SERVED_ACTIONS` (`track_row.py:293-295`) gana `reprioritize_own`, emitido **sólo** en filas
  `queued` con lote, sin `loose_requested_at` y con solicitud propia `active`.

### 1.9 Clasificador de yt-dlp (ADR-0028 §4.1, §4.3)

- En `providers/youtube_music_audio.py`: la búsqueda sólo en líneas de stderr que empiezan por
  `ERROR:`, también para `HTTP Error NNN:` (D2-7). **D3-A-H.3**: la línea se ancla además a
  `^ERROR: \[youtube\] <video_id>:` cuando el adaptador conoce el id; una línea `ERROR:` de otro
  extractor o de otro id no cuenta.
- Tabla de ADR §4.1: `402` y «This content isn't available» pasan a `RATE_LIMITED`; señal aparte
  (`rate_limited`, `bot_check`, `unavailable`, `neutral`, `clean`). «content isn't available» se
  comprueba antes de la caída por defecto a `UPSTREAM_CHANGED`.
- Se retira el suelo de 5 min (`worker.py:180-185`) y `rate_limited_floor_seconds`
  (`acquisition/settings.py:74`).

## 2. Contrato y formas exactas (ADR-0028 §6)

Fila de `GET /me/downloads?view=rows` y de `downloads.snapshot`/`downloads.changed` = la de M19 más:

```json
{"…": "…", "row_state": "queued", "queue_position": 3, "queue_wait": "waiting_turn"}
```

«Paused by you», con el job en cola **o** descargándose por otro usuario (idénticas):

```json
{"…": "…", "state": "queued", "row_state": "queued", "phase": null, "bytes_done": null,
 "bytes_total": null, "percent": null, "attempt": null, "progress_seq": null,
 "queue_position": null, "queue_wait": "paused_by_you"}
```

Ningún campo de esa fila puede diferir entre los dos casos (prueba en S7-IT).

Raíz: `{"version": 415, "paused_by_you": true, "items": […]}`. Lote: `"revision": 7`.

Respuestas: `rotate` ⇒ `{"revision": int, "version": int}`; `pause` ⇒ `{"paused_by_you": true,
"version": int}`; `resume` ⇒ `{"paused_by_you": false, "version": int}`. Errores en problem+json:
`404`, `409 conflict.not_queued`, `409 conflict.not_in_bulk`, `429`.

**Compatibilidad**: todos los campos nuevos son aditivos y nulables. Antes de que el servidor los
emita, C0 comprueba que ningún parser del cliente instalado elige tipo por presencia de clave en la
raíz de `/me/downloads`, en sus filas, en los lotes ni en los eventos SSE (lección de M14). Si
encuentra uno, S8 no se fusiona hasta resolverlo.

## 3. Cliente: qué construir

Fuente visual: los dos prototipos. Lo que no dibujan es **propuesta** y se dice como tal.

- **Contrato** (C1): modelos con `queue_position`, `queue_wait` (valor desconocido ⇒ tratado como
  `waiting_turn`), `paused_by_you` en la raíz, `revision` entero. `_servedTrackActions` gana la acción
  de reprioritizar cuando el servidor anuncia `reprioritize_own`. Repositorio con las dos rotaciones,
  pausar y reanudar; cada respuesta sube el suelo de filas y lotes del `DownloadSyncStore` (regla 1 de
  M19); `429` ⇒ el aviso genérico existente.
- **Tocar rota** (C2, D-227): sustituye el aviso de `detail_scaffold.dart:914-915` por la rotación,
  con la tabla del ADR §5.1:

  | Fila tocada | Cliente |
  |---|---|
  | `not_available` | confirmación de D-09 (igual que hoy) |
  | `matching` | nada |
  | «Paused by you» | nada (no hay `reprioritize_own`) |
  | `queued` con `reprioritize_own` | rota: en lista, `rotate` del lote activo; en Downloads, `rotate` por `job_id`, o por `bulk_id` + `track_id` si la fila es diferida |
  | `queued` sin `reprioritize_own` (suelta) | nada |
  | `downloading`, `available`, `failed`, `needs_pick` | igual que hoy |

  Sin optimismo de orden: el orden nuevo llega por la respuesta o el canal. `409 conflict.not_queued`
  ⇒ sin aviso (la fila cambió entretanto; el canal la corrige). Nota U1 **[P]**: «Tracks download in
  the order you see them. Tap a queued track to download it next.» en móvil y escritorio, en
  `app_strings.dart`, en los dos idiomas (enmienda visual de las dos `priorityNote` del prototipo).
- **«Pause all / Resume all»** (C3, D-229): escritorio, el botón del prototipo
  (`Melora App Desktop.dc.html:353`) con la etiqueta según `paused_by_you` del servidor (no una
  bandera local). Móvil: **el prototipo no lo dibuja**, pero el control está **decidido** (D-229: «el
  móvil gana el mismo control en Downloads»); lo propio [P] es sólo su aspecto: botón de texto en la
  cabecera de Downloads, con el estilo de botón secundario del prototipo móvil. Sin
  optimismo: la etiqueta cambia con la respuesta.
- **Filas** (C4): «Paused by you» (sin barra ni porcentaje aunque el almacén tenga progreso de esa
  fila: manda `queue_wait`), `#n` delante del texto de espera **sólo en Downloads**, y los textos de
  espera U10 **[P]** del ADR §1, en `app_strings.dart`, en los dos idiomas.

## 4. Arnés del Scheduler Concurrency Gate (ADR-0028 §8)

En `MeloraServer/tests/concurrency/`, marcador propio, contra `melora_ci`, **nunca** en paralelo con
otra batería del servidor. Selectores = procesos (`multiprocessing`, `spawn`) que ejecutan el bucle real
del worker con un proveedor falso (5-200 ms, señal pedida por el caso). Cada invariante ≥ 20
repeticiones por topología disponible.

**Topologías.** **B** (4 procesos × 1 slot) desde G-a. **A** (1 proceso × 4 slots) sólo es posible
tras **S4**: G-e la añade a la matriz de G-a, G-b y G-c1 e implementa I19 en el arnés; G-c2, G-d1 y
G-d2, que llegan después de S4, se escriben directamente con las dos. Hasta G-e el criterio de cierre
no puede cumplirse.

- Fixture común (G-a): reinicio entre repeticiones de las columnas de ejecución de
  `acquisition_scheduler` (lista del ADR §8); configuración del caso (`max_parallel_jobs = 4`,
  `start_interval_ms = 0` salvo ritmo); al final de cada repetición **X4**.
- **Procesos en Windows (las pruebas corren en Windows; comprobación de la spec):** no hay `kill -9`.
  El «proceso muere a mitad» es `Popen.kill()` / `multiprocessing.Process.kill()`, que en Windows es
  `TerminateProcess`. El selector trampa se queda **bloqueado con la transacción abierta y ociosa** tras
  `SELECT melora_claim_jobs`, y entonces se mata. **Antes de afirmar**, la fixture espera a que
  PostgreSQL deshaga esa transacción: sondea `pg_stat_activity` hasta que desaparezca el backend de esa
  conexión (con plazo) o lo termina con `pg_terminate_backend`; si no, I6 sale intermitente.
- **Ningún huérfano, como mecanismo y no como comprobación** (`.claude/rules/background-tasks.md`):
  selectores `daemon=True`; un **Job Object** de Windows con `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` al que
  se asignan todos los hijos (si no es viable, decir por qué y usar la alternativa más fuerte que lo
  sea); límite de tiempo global por repetición; registro de PID y **barrido final** que mata lo que
  quede. El `Get-Process` sin huérfanos pegado en el informe es además de eso, no en su lugar.
- Inyecciones: muerte del proceso (arriba), rollback tras el cobro, vencimiento con `p_lease_ttl` 2 s,
  slot viejo vivo (I19).
- Afirmaciones: la tabla I3-I19 del ADR §8, literal. «Reclamación confirmada» = fila de
  `job_attempt` confirmada.

**Criterio de cierre del Gate:** I3-I6 e I16-I19 en las dos topologías; I12-I15 en las mismas
condiciones; y lo que el ADR §8 añade con el mismo arnés: I1, I2, I7-I11, `per_user_slot_share`
(también en envejecidos, X3), `claim_scan_limit`, `lock_timeout` y las claves 4, 5 y 10 (pieza G-g).
Lo ejecuta G-f y el orquestador lo comprueba antes del paquete.

## 5. Pruebas

Unitarias y de arquitectura juntas (`tests/unit tests/architecture`) en cada pieza de servidor. Las
piezas con migración (S1, S2, S3d) **no** tienen unitarias: ejecutan subida, bajada y subida, la
prueba de arquitectura, `test_owner_bootstrap.py` y la **batería de integración completa**. Toda
prueba nueva se entrega **vista en rojo**, con la salida roja pegada en el informe y la mutación
revertida y comprobada con `git diff` (sin `git stash`).

Integración (test-verifier, piezas aparte):
- **S1-IT**: alta de usuario por los dos caminos ⇒ fila uss; relleno de `eff_*`/`loose_requested_at`;
  el disparador suelta la lease al salir de `downloading`; `paused_at` sube la versión **al confirmar**
  y una vez; cobrar `V_u` no la sube; `melora_app` no puede escribir `admin_priority` y sí sus columnas
  (D3-A2).
- **S2-IT1** (reclamación, SQL con dos conexiones): validación de argumentos; centinela única y nunca
  mezclada; cobro sólo a la instantánea (un usuario que se activa tras (a) no paga; uno que pausa
  espera y paga); reserva admin sin cobro; `MLR01` sin cobro; `MLR09` con una fila uss borrada; tope
  por usuario también en envejecidos (X3); `E_users` salta al usuario entero; anclaje con fila ocupada
  no re-ancla y no renormaliza; admin y freno ⇒ centinela.
- **S2-IT2** (informe y latido): un informe por intento (`MLR02` el segundo); lease vencida o
  `locked_by` ajeno ⇒ `MLR02`; **I19 SQL** (dos conexiones con el mismo `p_worker_id`: el slot viejo
  recibe `MLR02`, su latido `false`, el intento `n+1` sigue abierto); absorbida; job repetido a nivel
  base; escalada con dos jobs; olvido sólo con `brake_until ≤ t` (D2-4); racha (un usuario no frena,
  dos sí, uno cancelado no); `renew_lease` rechaza `p_lease_ttl` fuera de rango (D3-B3).
- **S3-IT**: un job descargado de punta a punta con el worker real sobre las funciones; reaper con
  lease vencida ⇒ job a cola y el intento cerrado, **sin** quedarse en `downloading` (D3-B2); `55P03`
  provocado ⇒ sin error registrado.
- **S3d-IT**: con el rol `melora_worker`, `UPDATE` de cada columna prohibida ⇒ `permission denied`;
  `INSERT` en `job_attempt` ⇒ denegado; escribir un intento cerrado ⇒ `MLR03`.
- **S6-IT**: orden de errores de los dos `rotate` (ajeno ⇒ `404` en cualquier estado; suelta ⇒
  `not_in_bulk`; `matching` ⇒ `not_queued`); limitador `429` a la 31.ª en un minuto; rotar el primero
  no sube `version`.
- **S7-IT**: pausa y reanudación idempotentes sin escritura; job compartido con un pausado: su fila
  idéntica en cola y en curso (salvo `version`); sin `download.progress` para el pausado; rotar y
  cancelar «Paused by you» responden igual en cola y en curso (D3-A-H.1); petición nueva durante la
  pausa nace `active` (D-234); «Resume all» despierta al drenador; la rama `failed` según P1.
- **S8-IT**: `#n` 1-based en el orden de §1.6, ausente en «Paused by you»; `queue_wait` según la
  precedencia (fijando `admin_paused_at` y `brake_until` con el propietario); orden de Downloads por
  proyección (D3-A-H.2).

Cliente (unitarias y de widget en cada pieza C): parser con y sin los campos nuevos, acción servida,
tabla de toque, etiqueta del botón según el servidor, «Paused by you» sin barra con progreso en el
almacén, `#n` sólo en Downloads, textos.

**C-IT** (servidor falso): tocar la 3.ª de 5 ⇒ orden `[3,4,5,1,2]` tras la respuesta; «Pause all» ⇒
filas «Paused by you» y botón «Resume all»; «Resume all» ⇒ vuelven los `#n`; móvil y escritorio.

## 6. Seguridad

- Funciones definer endurecidas, propietario no superusuario, `RAISE` sin datos, `EXECUTE` sólo al
  worker; el worker no recibe ningún dato de usuario ni lo registra (D2-S.2).
- `UPDATE` del worker por columnas con comprobación por lista permitida (D3-A1); intento cerrado
  inmutable (`MLR03`); `melora_app` sin `admin_priority` (D3-A2).
- D-233 en todas las superficies: fila, `Q`, `#n`, acciones, rotar, cancelar y canal de progreso.
- Propiedad primero ⇒ `404`; limitador 30/min por usuario; `queue_wait` no cuantifica ni identifica a
  otros, y `slowed_down` no dice el motivo.
- Tiempos máximos de `melora_worker` (ajuste del rol y del motor).

## 7. Documentación (pieza D1)

- **ADR-0011**: los cuatro endpoints de ADR-0028 §6, los campos `queue_position`, `queue_wait`,
  `paused_by_you`, `revision` entero y `reprioritize_own` servido; **retirar `reorder`** con
  `item_order` de §10.8.
- **`docs/architecture/advisory-lock-keys.md`**: orden total de ADR-0028 §2.5 (con `NOWAIT`/`SKIP
  LOCKED`) y la regla de §3.3 (ninguna transacción toma 4 y 5); resuelve la contradicción de la regla 5
  (T7).
- ADR-0028 §2.1: la frase de D3-A4 corregida, y la nota de que permisos y `MLR03` van en 0037 (§1.4).
- `MeloraServer/README.md` lo escribe S-ops; D1 sólo comprueba que existe.

## 8. Piezas (una por encargo)

Prioridad dentro de cada encargo: **informe primero** (si se queda sin turnos, lo dice en la primera
línea) → implementación → unitarias. Integración siempre aparte. Servidor: en secuencia, una a una.
Cliente: en secuencia entre sí, **en paralelo con cualquier pieza de servidor**. `test-verifier` no se
solapa con piezas de servidor (comparte `melora_ci` y ficheros). D1 (docs) se solapa con todo.

| # | Lado | Pieza | Depende de | Ficheros | Prioridad interna | Hecho cuando |
|---|---|---|---|---|---|---|
| S1 | servidor | 0035 §1.1, D3-A2 | — | `migrations/versions/0035_*.py`, `data/user_scoped_tables.py`, `tests/integration/test_owner_bootstrap.py`, `tests/architecture/test_enums_match_check_constraints.py`, enums de dominio | tablas y fila uss → disparador de lease → disparador `paused_at` → permisos de la app (D3-A2) → rellenos → registro, `TRUNCATE` y `_PINNED` → bajada | subida/bajada/subida, arquitectura y batería completa verdes |
| S1-IT | test-verifier | §5 S1-IT | S1 | `tests/integration/test_scheduler_schema.py` | lease → `paused_at` diferido → altas → D3-A2 | rojo visto por mutación de cada disparador |
| S2a | servidor | 0036 §1.2, sólo `melora_renew_lease` (con **D3-B3/D3-A3**) y `melora_scheduler_report` (**D2-S.5**) | S1 | `migrations/versions/0036_*.py` | `renew_lease` → `scheduler_report` → docstring → bajada | subida/bajada y batería completa verdes; una llamada a cada función como `melora_worker` pegada |
| S2b | servidor | 0037 §1.2, `melora_claim_jobs` sola (selección, cobro, intento, ritmo, freno, anclaje), con el orden de bloqueos de `advisory-lock-keys.md` (D1a) y la nota de inanición `NOWAIT` (**D2-S.4**) | S2a, D1a | `migrations/versions/0037_*.py` | validación → freno y ritmo → selección → cobro e intento → anclaje → bajada | ídem |
| S2-IT1 | test-verifier | §5 S2-IT1 | S2b | `tests/integration/test_scheduler_claim.py` | centinela → cobro e instantánea → `MLR01`/`MLR09` → tope y `E_users` → anclaje | rojo visto |
| S2-IT2 | test-verifier | §5 S2-IT2 | S2b | `tests/integration/test_scheduler_report.py` | informe único → I19 SQL → freno y olvido → racha → `renew_lease` | rojo visto |
| S3a | servidor | §1.3: reclamación por función, `55P03`/`40P01`/`MLR09`, sin `INSERT` de intento, `source_ref` por `UPDATE`, latido por `melora_renew_lease`. Unitarias: centinela y cada SQLSTATE | S2b | `acquisition/worker.py`, `acquisition/store.py`, sus unitarias | reclamación → latido → `source_ref` → códigos | unitarias + arquitectura verdes; integración del worker verde |
| S3b1 | servidor | §1.3: cierres con `attempt_no`, reaper (**D3-B2**), fixtures sin intentos cerrados (MLR03) | S3a | `acquisition/worker.py`, `acquisition/store.py`, sus unitarias | cierres → reaper → fixtures | ídem |
| S3b2 | servidor | §1.3: reloj de la base. **Primero lista en el informe las pruebas que inyectan reloj**; después las adapta | S3b1 | `acquisition/worker.py`, `acquisition/store.py`, pruebas que inyectan reloj | lista → reloj → pruebas | ídem |
| S3c | servidor | §1.3: informe como primera sentencia del cierre, sin E/S dentro, señal del proveedor (`clean`/`neutral` en el real), evento de salud validado y sin datos (**D2-S.2**, **D2-S.5**). Unitarias: validación del evento, línea de log sin datos | S3b2 | `acquisition/worker.py`, interfaz del proveedor, proveedor falso de pruebas | informe → señal → evento | ídem |
| S3-IT | test-verifier | §5 S3-IT | S3c | `tests/integration/test_worker_scheduler.py` | punta a punta → reaper → `55P03` | rojo visto |
| S3d | servidor | 0038 §1.4: permisos por columnas (D3-B1), comprobación por lista permitida (**D3-A1**), `MLR03`, docstring (**D3-A4**) | S3c | `migrations/versions/0038_*.py` | `REVOKE` → `GRANT` → comprobación → `MLR03` → bajada | subida/bajada y **batería completa** verdes (prueba que el worker ya no necesita lo revocado) |
| S3d-IT | test-verifier | §5 S3d-IT | S3d | `tests/integration/test_worker_grants.py` | columnas prohibidas → `INSERT` → `MLR03` | rojo visto |
| S-ops | servidor | §1.7 ajustes del rol: `01-init-roles.sh`, README, `server_settings` | S3d | `docker/postgres-init/01-init-roles.sh`, `MeloraServer/README.md`, `data/engine.py` | motor → script → README | unitaria del motor (opciones presentes); `SHOW statement_timeout` como `melora_worker` pegado |
| G-a | test-verifier | Fixture de procesos + I3 + I16, topología B | S3d | `tests/concurrency/conftest.py`, `test_pace.py` | fixture y limpieza → I3 → I16 | 20 repeticiones verdes; `Get-Process` sin huérfanos pegado |
| G-b | test-verifier | I6 con kill, rollback y vencimiento, B | G-a | `tests/concurrency/test_charge.py` | rollback → vencimiento → kill | ídem |
| G-c1a | test-verifier | I17 parte 1, B: freno base, recuperación, escalada, job repetido | G-b | `tests/concurrency/test_brake.py` | freno base → recuperación → escalada y job repetido | ídem |
| G-c1b | test-verifier | I17 parte 2, B: olvido (D-236), `MLR02`, racha de dos usuarios | G-c1a | `tests/concurrency/test_brake.py` | olvido → `MLR02` → racha | ídem |
| G-i | test-verifier | I4 (tope por usuario reconstruido por intervalos de `job_attempt`) e I5 (B se reclama con A en marcha y 2 000 jobs), B | G-c1b | `tests/concurrency/test_caps.py` | I4 → I5 | ídem |
| S4 | servidor | §1.5 multi-slot + compose a 2 slots. Unitarias: reparto de lo reclamado, `attempt_no` por slot, reclamación inmediata con slots libres | G-i | `acquisition/worker.py`, `acquisition/settings.py`, compose | bucle → slots → terminación → compose | unitarias + arquitectura + integración del worker verdes |
| G-e1 | test-verifier | **I19 en el arnés** (slot viejo vivo con el mismo `worker_id`), A | S4 | `tests/concurrency/test_old_slot.py` | I19 | 20 repeticiones verdes en A |
| G-e2 | test-verifier | Topología A en la matriz de G-a, G-b, G-c1a/b y G-i | G-e1 | `tests/concurrency/` (sólo la matriz) | matriz A | I3-I6, I16, I17 verdes en A y B |
| S5 | servidor | §1.9 clasificador, anclaje (**D3-A-H.3**), fuera el suelo de 5 min. Unitarias: cada texto de la tabla; el mismo texto en el título, en la descripción o fuera de una línea `ERROR:` no cuenta; `HTTP Error 429:` en la descripción no cuenta | S4 | `providers/youtube_music_audio.py`, `acquisition/worker.py`, `acquisition/settings.py` | clasificación → anclaje → suelo | unitarias + arquitectura verdes |
| S6a | servidor | §1.6: `loose_requested_at`, recálculo de `eff_*`, D-237 con **D2-S.3**. Unitarias: derivación de rango y orden | S5 | `acquisition/store.py`, `acquisition/bulk_store.py`, servicio de descargas | rango → caminos sueltos → D-237 | unitarias + arquitectura verdes |
| G-d1 | test-verifier | I12 + I13 (D-237 con segundo usuario), A y B | S6a | `tests/concurrency/test_bulk_identity.py` | I13 D-237 → I12 | 20 repeticiones verdes en A y B |
| S6b | servidor | §1.7: los dos `rotate` + limitador compartido. Unitarias: rotación pura (multiconjunto, primero sin escritura), orden de errores | G-d1 | rutas de descargas y de lotes, `app.py`, servicio de rotación | rotación → endpoints → limitador | unitarias + arquitectura verdes |
| S6-IT | test-verifier | §5 S6-IT | S6b | `tests/integration/test_rotate.py` | errores → limitador → sin escritura | rojo visto |
| S7a | servidor | §1.7: `pause`/`resume` **con el limitador compartido de S6b** (los cuatro endpoints), drenador que salta pausados y despertar | S6-IT | rutas, `acquisition/store.py`, drenador | pausa → reanudar → limitador → drenador | unitarias + arquitectura verdes |
| G-d2 | test-verifier | I14 (rotaciones concurrentes) + I15 (diferidas con cuota de prueba), A y B | S7a | `tests/concurrency/test_rotation_deferred.py` | I14 → I15 | 20 repeticiones verdes en A y B |
| S7b1 | servidor | §1.8 proyección D-233 en filas, `Q` y `reprioritize_own` sobre la proyección; **rotar una fila «Paused by you» da `409 conflict.not_queued` sin mirar el estado real** (toca las rutas de rotación de S6b) | G-d2 | `download_rows.py`, `track_row.py`, rutas de rotación | filas → acciones y `Q` → rotación | unitarias + arquitectura verdes |
| S7b2 | servidor | §1.8 el hub de progreso no manda progreso a un solicitante `paused` (D-233) | S7b1 | `realtime/` (hub) | hub | ídem |
| S7b3 | servidor | §1.8 cancelar «Paused by you» responde igual (**D3-A-H.1**); rama `failed` y «Try again» en pausa (**D2-S.1**, **D-238**) | S7b2 | rutas de cancelación y reintento, `acquisition/store.py` | cancelar → `failed` → «Try again» | ídem |
| S7-IT | test-verifier | §5 S7-IT, más el `429` del limitador en `pause`/`resume` | S7b3 | `tests/integration/test_own_pause.py` | fila idéntica → progreso → rotar/cancelar → D-234 → drenador → `failed` → `429` | rojo visto |
| G-c2 | test-verifier | I18 (tres pausas, pausa concurrente, cero `40P01`), A y B | S7-IT | `tests/concurrency/test_pauses.py` | matriz 2×2×2 → concurrente | 20 repeticiones verdes en A y B |
| S8 | servidor | §1.8 `queue_position`, `queue_wait`, **`paused_by_you` también en los eventos `downloads.snapshot` y `downloads.changed` del canal** (hallazgo de C3: sin él, pausar desde otro dispositivo no cambia la etiqueta hasta la lectura de respaldo; aditivo, seguro según C0), **`reprioritizable` (bool) en cada fila de `/me/downloads`** (verdadero sólo si la fila está en `Q` de un lote: en cola, con lote, no suelta y no «Paused by you»; hallazgo de C2: las filas de Downloads no traen acciones ni lote), `paused_by_you`, `revision` entero, orden por proyección (**D3-A-H.2**). **Requiere C0 cerrado** | G-c2, C0 | `download_rows.py`, rutas de descargas, `bulk_reader.py`, hub | `#n` → `queue_wait` → raíz y `revision` → orden | unitarias + arquitectura verdes |
| S8-IT | test-verifier | §5 S8-IT | S8 | `tests/integration/test_queue_fields.py` | `#n` → precedencia → orden | rojo visto |
| G-g | test-verifier | Lo que ADR §8 añade con el arnés: I1, I2, I7-I11, `per_user_slot_share` (también en envejecidos, X3), `claim_scan_limit`, `lock_timeout`, claves 4/5/10; A y B. Si no cabe, informe primero y se parte | S8-IT | `tests/concurrency/test_rest.py` | I7-I11 → reparto y envejecidos → claves y `lock_timeout` → I1/I2 | 20 repeticiones verdes en A y B |
| G-f | test-verifier | Pasada de cierre del Gate: todo `tests/concurrency/` en A y B, salida pegada | G-g | — | — | criterio de §4 cumplido |
| C0 | cliente (investigación, sólo lectura) | Discriminadores por presencia de clave en raíz y filas de `/me/downloads`, lotes y eventos SSE; informe con rutas y líneas | — | ninguno | raíz → filas → SSE | informe entregado |
| C1 | cliente | §3 contrato + `_servedTrackActions` + repositorio | C0 | modelos y repositorios de descargas, `lib/state/server_catalog_controller.dart` | modelos → acción servida → repositorio | `flutter analyze` limpio y pruebas verdes |
| C2 | cliente | §3 tocar rota + nota U1 | C1 | `detail_scaffold.dart`, Downloads, `app_strings.dart` | listas → Downloads → nota | ídem |
| C3 | cliente | §3 Pause/Resume escritorio y móvil | C1 | Downloads (shells de escritorio y móvil), `app_strings.dart` | escritorio → móvil | ídem |
| C4 | cliente | §3 «Paused by you», `#n`, textos U10 (con `one_at_a_time`, que C1 no tiene en el enum); recoger `paused_by_you` de los eventos del canal en `DownloadSyncStore._onEvent`; en Downloads, rotar sólo si `reprioritizable` (sustituye la heurística de C2; sin el campo, la de C2) | C1 | filas de Downloads, `app_strings.dart` | «Paused by you» → `#n` → textos | ídem |
| C-IT | test-verifier | §5 C-IT | C2, C3, C4 | pruebas de integración del cliente | rotar → pausar → reanudar | rojo visto |
| D1a | docs (orquestador) | §7: `advisory-lock-keys.md` (orden total §2.5 y §3.3), **antes de S2b**, porque es el contrato de bloqueos que S2b implementa | S1 | `advisory-lock-keys.md` | — | — |
| D1b | docs (orquestador) | §7: ADR-0011 (contrato de §2; retirar `reorder`) y la frase de **D3-A4** | S3d, S8 | ADR-0011, ADR-0028 | — | — |

**Pares que pueden solaparse:** cualquier C0-C4 con cualquier S o G; D1 con todo; C-IT con una pieza
S (no toca `melora_ci`), pero no con otra pieza C ni con otra de `test-verifier` si comparten árbol.
**No** se solapan: dos S; una S con una S-IT o G (comparten `melora_ci` y ficheros del worker); dos G
o S-IT entre sí.

**Orden** (corregido el 2026-10-21 tras la comprobación de cobertura de la spec: S2, S3b, G-c1, G-e
y S7b partidas; G-i y G-g nuevas; D1 partida y D1a adelantada; migraciones 0036 informe y latido,
0037 `melora_claim_jobs`, 0038 permisos): S1 → S1-IT → S2a → D1a → S2b → S2-IT1 → S2-IT2 → S3a →
S3b1 → S3b2 → S3c → S3-IT → S3d → S3d-IT → S-ops → G-a → G-b → G-c1a → G-c1b → G-i → S4 → G-e1 →
G-e2 → S5 → S6a → G-d1 → S6b → S6-IT → S7a → G-d2 → S7b1 → S7b2 → S7b3 → S7-IT → G-c2 → S8 → S8-IT
→ G-g → G-f → D1b. En paralelo: C0 (hecha) → C1 → C2 → C3 → C4 → C-IT.

Después, `code-reviewer` y `security-auditor` sobre el diff completo, y sólo entonces el paquete del
owner (imagen de Docker de api y worker reconstruida).

## 9. Trazabilidad de la revisión («En la spec»)

| id | Pieza | Dónde |
|---|---|---|
| D2-S.1 · qué ve el pausado si el job compartido termina `failed` | S7b | **D-238**: Failed con «Try again» |
| D2-S.2 · el worker valida el nombre del evento y no registra la lista de la racha | S3c | §1.3 |
| D2-S.3 · D-237 filtra por `user_id` del lote | S6a | §1.6 |
| D2-S.4 · nota de inanición `NOWAIT` | S2b | §1.2 |
| D2-S.5 · el informe retiene la fila global | S2, S3c | §1.2, §1.3 |
| D3-B2 · reaper y `EXISTS … ended_at IS NULL`; fixtures y `MLR03` | S3b | §1.3 |
| D3-B3 / D3-A3 · rango de `p_lease_ttl` en `melora_renew_lease` | S2a | §1.2 |
| D3-A1 · comprobación de permisos por lista permitida | S3d | §1.4 |
| D3-A2 · `admin_priority` fuera del alcance de `melora_app` | S1 | §1.1 |
| D3-A4 · frase del worker comprometido | S3d, D1 | §1.4, §7 |
| D3-A-H.1 · cancelar «Paused by you» responde igual | S7b | §1.8 |
| D3-A-H.2 · Downloads ordena por la proyección | S8 | §1.8 |
| D3-A-H.3 · anclar a `^ERROR: \[youtube\] <id>:` | S5 | §1.9 |
| D3-A-R · vídeo que siempre da 403 | paquete | §10 E7 |

## 10. Borrador del paquete de prueba del owner (sólo escenarios)

Contra servidor real con la imagen reconstruida (api + worker), en móvil y escritorio.

- **E1 — una suelta pasa delante.** Lanza «Download all» de un álbum de ~10 pistas; mientras
  descarga, busca otra canción y pulsa Download. **Ves:** esa canción es la siguiente en empezar y en
  Downloads aparece con `#1`.
- **E2 — tocar rota.** En la lista del álbum, toca la 4.ª pista en cola. **Ves:** pasa a ser la
  siguiente; las que estaban delante quedan al final, en su orden; los `#n` de Downloads se renumeran.
  Tocar la primera no cambia nada. Tocar una «Matching» no hace nada.
- **E3 — «Pause all» / «Resume all», en escritorio y en móvil.** Con descargas en cola, pulsa «Pause
  all». **Ves:** lo que ya descargaba termina; el resto pasa a «Paused by you» sin `#n`; el botón dice
  «Resume all». Pide una canción nueva: **arranca** (D-234). Pulsa «Resume all»: vuelven los `#n` y la
  cola sigue.
- **E4 — dos usuarios.** Con otra cuenta, pide una pista que tú tienes en pausa. **Ves (tú):** sigue
  «Paused by you», sin barra, aunque se esté descargando; cuando termina, la ves disponible. Lo que ves
  si falla depende de P1.
- **E5 — reparto justo.** Dos cuentas con un «Download all» cada una. **Ves:** se alternan; nunca hay
  dos descargas de la misma cuenta a la vez.
- **E6 — medición de D-230.** ~30 canciones con dos cuentas. Se mide y se pega: `docker stats` del
  contenedor `worker` durante la tanda (CPU y memoria, para fijar el techo de red de seguridad); ritmo
  real (arranques por hora, de `job_attempt.started_at`; esperado ~180/h y nunca por encima de ~200/h);
  **cero bloqueos** de YouTube (ninguna línea `scheduler_health` en el log del worker). Anota qué
  textos de espera viste.
- **E7 — residual D3-A-R (vídeo que siempre da 403).** No se puede forzar: se anota si ocurre durante
  E6 o en uso normal. **Se ve:** en el log, `scheduler_health` con `brake_started`; en la app, «Downloads
  are paused for a few minutes…» unos 5 min y después «Downloading one at a time for a while»; «Try
  again» sobre ese vídeo repite un freno de 5 min **sin** escalar. Se anota cuántos frenos produce y si
  molesta; si se confirma, el owner elige entre las dos salidas del ADR (el job repetido pasa a
  `failed` sin backoff, o limitar «Try again»).
- **E8 — textos [P].** Revisa y aprueba o cambia: la nota U1, los seis textos de U10 y la ubicación de
  «Pause all» en móvil.

## 11. Fuera de M15

Endpoint y pantalla de la pausa global, de `max_parallel_jobs` y del ritmo (M24c); pantalla y
persistencia del evento de salud (M24c); freno para búsqueda y catálogo (ADR-0028 §4.4); modelo de
coste `bytes`; `reorder` con `item_order`; escribir `acquisition_job.state = 'paused'`.

## Preguntas para el owner

**P1 — Qué ve quien tiene sus descargas en pausa si una pista suya compartida termina fallando.**
**Decidido por el owner el 2026-10-21 (D-238): opción (a).** S7b ya no está bloqueada.
Hecho medido: al terminar un job las solicitudes no cambian de estado (`store.py:668-671` sólo lo hace
al cancelar), así que la suya sigue en pausa sobre un job fallido. D-233 resolvió el caso «disponible»
(se ve disponible), no este. El caso: tienes una pista en pausa, otro usuario la pide, se intenta y
falla. Lo que hace «Pause all» no cambia en ninguna opción; sólo lo que ves y qué hace «Try again».
- **Recomendado: (a)** se ve **Failed con «Try again»**, como cualquier fallo, y «Try again» la
  reactiva aunque sigas en pausa (como pedir una nueva, D-234). Coste: revela que alguien la intentó
  mientras estabas en pausa, igual que «disponible» revela que alguien la descargó.
- (b) sigue «Paused by you» hasta que pulses «Resume all», y entonces se ve Failed. Oculta el momento,
  pero al reanudar aparece fallida al instante, que revela lo mismo algo más tarde.
- (c) se ve como si nunca la hubieras pedido (Download). No revela nada, pero la pista desaparece de
  tu cola sin aviso.

Bloquea sólo la rama `failed` de S7b (y su prueba en S7-IT). El resto de M15 no.

## Enmienda tras la revisión final (2026-10-24)

El contrato de §2 queda como lo recoge la enmienda de M15 de ADR-0011: además de `queue_position`,
`queue_wait` y `paused_by_you`, cada fila lleva `reprioritizable` (bool) y las diferidas `bulk_id`; en una
fila «Paused by you» `bytes_done` es **0**, no `null`. Lo demás que decidió la revisión final está en la
sección «Enmiendas de la implementación y de la revisión final» de ADR-0028 y en
`docs/quality/m15-review.md`.
