# M14 — «Download all» y `BulkDownloadRequest`

Estado: **borrador de especificación, 2026-10-19** · Depende de M13 (descarga de una
pista), M12 (Needs your pick), M10 (álbumes de YouTube Music) · Siguiente: M15 (cola,
equidad, repriorizar).

Normativo: ADR-0005 §16 y §5.7, ADR-0011 §10.8. **Este documento no los reinterpreta**:
dice qué trozo entra en M14, qué cambia y por qué. Donde los contradice lo dice, y el
§11 trae las enmiendas listas para insertar. Decisiones de producto: D-82, D-83, D-210,
**D-216 a D-221**. Investigación: `docs/discovery/m14-download-all-research.md`,
`docs/discovery/m14-download-all-ui.md`.

## 0. Hechos de partida (verificados por el orquestador, 2026-10-19)

- Última migración `0031`. Sin tablas de lote. `job_requester(job_id, user_id, origin,
  state active|paused|cancelled, requested_at, resolved_at)`; tras publicar, la fila
  sigue `active` (`fulfilled` retirado en M13, ADR-0005 nota §4). `RequesterOrigin.DOWNLOAD_ALL` existe.
- **`melora_worker` no tiene concesión sobre `job_requester`**, a propósito:
  ADR-0003 frontera 7, «el worker no conoce datos privados» (comentario de
  `migrations/versions/0016_acquisition.py` L36-39). **Esto decide dónde vive el
  drenador (§3.4).**
- `AcquisitionService.ensure_playable(track_id, variant_key, user_id, origin, on_failed)`
  (`acquisition/service.py` ~261-525): toma la clave 5 primero en su propia
  transacción; exige identidad confirmada (`TrackIdentityNotConfirmedError`);
  `on_failed=skip` ⇒ `PREVIOUS_FAILURE_SKIPPED`; la cuota **lanza**
  `ActiveRequestQuotaExceededError`; `max_active_requests_per_user` por defecto `None`.
  **No** recibe `bulk_id`, a diferencia de la firma canónica de ADR-0005 §3.
- La identificación la dispara hoy el cliente: `POST /tracks/{id}/resolution` (10/min).
  `ResolutionService.request(track_id, user_id, session_id)` exige `session_id` porque
  la afirmación automática se audita (`matching/service.py` L260-268).
- Materialización externa: `POST /me/downloads/search-result` (10/min), barrera de un
  clic en vuelo **en memoria y por proceso** (`search_result_download.py` L12-16), tope
  diario rodante de 24 h contado desde la auditoría (`audit/search_result_audit.py`),
  tope repetido dentro de la transacción de materialización; el manejador vive en la
  capa HTTP (`search_result_click.py`, pasos 4-8).
- Worker: un job a la vez por proceso. Claves de advisory lock ocupadas: 1-8.
- `supports_bulk_download: False` en álbum de catálogo (`routes/catalog.py:372`), Liked
  (`routes/library.py:191`, sin `download_summary`) y playlists (`routes/playlists.py:317`).
  La página de álbum externo no tiene bloque `track_list`; sus filas van por `video_id`.
- Cliente: `supportsBulkDownload:false` fijo en playlist, Liked, álbum/artista externo,
  género y artista; álbum lee el flag. `DownloadsController.downloadAll/cancelBulk/
  reorderBulk` son **simulación en memoria**; la pantalla Downloads la alimenta ese mock,
  no `GET /me/downloads`. Las páginas de lista ya sondean filas vivas y pintan `_StatusCard`.

## 1. Decisiones técnicas (del arquitecto) y por qué

| # | Pregunta | Decisión | Por qué |
|---|---|---|---|
| a | ¿La pista suelta como lote de 1? | **No en M14.** `POST /me/downloads` sigue igual y no crea lote | El invariante «no hay dos caminos» (§16.0, D-84) es del **pipeline**: los dos caminos llaman a `ensure_playable`, que es el único que crea solicitudes y jobs. Un lote de 1 por cada descarga suelta no compra nada hasta que exista `effective_rank` (M15), ensucia `GET /me/bulk-downloads` y toca un flujo aprobado. Consecuencia que hay que escribir: la «relación propia» del §16.1 se ancla en **`job_requester`** (la escriben los dos caminos) + item vivo sin solicitud + pick propio, y el item de lote es una capa de agrupación encima. Enmienda en §11 |
| b | ¿Quién identifica las pistas sin identidad confirmada dentro de un lote? | **El servidor**, en el drenador (§3.4): item `deferred` con motivo `identity`, proyectado como `MATCHING`. Sólo si la escalera no decide pasa a `needs_pick` | `needs_pick` significa «lo intentamos y no sabemos cuál es» (D-82 §1); «aún no lo hemos intentado» no es eso. Mandar a Needs your pick de golpe una playlist entera de pistas sin identificar (el caso normal de M20) sería trasladar trabajo de la máquina al usuario. Ritmo: global y conservador (≤ 1 identificación cada 6 s, el mismo techo que la ruta de 10/min), llamadas al proveedor fuera de transacción de escritura |
| c | Diferidas por cuota y por tope diario, ¿y quién las drena? | **Un solo estado `deferred` con `deferred_reason` ∈ `quota` · `identity` · `materialization` · `daily_cap`**, y **un solo drenador** que vive en **`melora-api`** como tarea de *lifespan* | El drenador lee y escribe datos privados (lotes, solicitudes, cuota por usuario). En `melora-worker` violaría la frontera 7 y obligaría a conceder `job_requester` al worker, justo lo que 0016 prohibió. `melora-api` ya tiene el rol `melora_app`, el `ResolutionService`, la fábrica del proveedor y la auditoría. ADR-0005 §5.7(c) decía «desde el scheduler de `melora-worker`»: enmienda en §11 |
| d | ¿Estado terminal fiable para los agregados, dados los permisos? | **Se deriva al leer**: item `active` + job `available` ⇒ completado; item `active` + job `failed` ⇒ fallido. El drenador **asienta** esos estados en `item.state` (`fulfilled`/`failed`) y el lote en `finished`, como caché para retención y para el índice de convergencia. **No** se resucita `fulfilled` en `job_requester` | El worker no puede tocar items (frontera 7), así que la verdad no puede depender de que él escriba. El disparador (a) del §5.7, «al cerrarse cada job», pasa a ser «en el siguiente turno del drenador» |
| e | Álbum externo: items sin `track_id` | Item con **`track_id` nulo y `external_video_id`**; nace `deferred(materialization)`; el drenador materializa (mismo dominio que el clic), escribe la fila de auditoría del tope, pone `track_id` y llama a la admisión. La foto del álbum la toma **el servidor** por `browseId` al crear el lote | Es la única clave estable que tienen esas filas. La barrera de un clic en vuelo es en memoria por proceso y protege la ruta HTTP, no aplica al drenador (serie); lo que sí protege el tope es contarlo dentro de la transacción **bajo la clave 5** (§3.4 paso 3). La lista de `video_id` no la manda el cliente: sería un lote arbitrario disfrazado de álbum |
| f | Claves de origen | `playlist` → id de playlist · `album` → id de álbum de catálogo · `liked` → literal `liked` · `external_album` → `ytmusic:<browseId>` (guardado o no, converge) | `source_ref` nunca lleva datos de otro usuario (§16.2); Liked no tiene id y el índice ya incluye `user_id` |
| g | Endpoints | Entran `POST /me/bulk-downloads`, `POST /me/bulk-downloads/preview`, `GET /me/bulk-downloads`, `GET /me/bulk-downloads/{id}`, `POST /me/bulk-downloads/{id}/cancel`. **`reorder` → M15**. Sin `Idempotency-Key`: los cuatro tipos tienen clave natural | Convergencia de dominio del §10.8 (`joined`), que es lo que D-217 confirma |
| h | `supports_bulk_download` y `download_summary` | `true` en playlist, álbum de catálogo, Liked y álbum externo; `false` en artista y género (D-221). Las cuatro respuestas llevan `download_summary` y `active_bulk` | El cliente no decide por pantalla (ADR-0011 L393-394) |
| i | Privacidad | Todo agregado sale de la proyección enmascarada **del propio usuario**; `user_id` obligatorio en la firma de cada lectura del store; lote ajeno = 404 idéntico al inexistente; sin atribución ni número de solicitantes | D-83, D-45, D-34; patrón M13 §6.2 |
| j | Admisión dentro de una transacción | **`ensure_playable` se factoriza** en un núcleo que corre sobre una conexión y un lock **que aporta quien llama**; la ruta suelta sigue llamando a la envoltura que abre su transacción y toma la clave 5. Lote + items + admisiones = **una** transacción | Si `create_bulk` tiene la clave 5 y llama al `ensure_playable` actual, éste abre otra conexión y se bloquea contra la primera ⇒ `lock_timeout` ⇒ 503. «Iterar fuera» dejaría lotes a medio admitir tras una caída, sin estado que los describa, y debilita I12 |

## 2. Modelo de datos — migración `0032` (pieza propia)

`bulk_download_request` (privada del usuario):
`id`, `user_id` → `app_user` **ON DELETE CASCADE**, `source_kind`, `source_ref`,
`created_session_id` (**sin FK** a sesiones: revocar una sesión no debe borrar un lote;
sirve para auditar la identificación del drenador, §3.4; misma retención que el
lote), `state` ∈ `active` · `finished` · `cancelled`, `created_at`, `finished_at`,
`cancelled_at`, `item_count` (tamaño de la foto, incluidas las ya disponibles).

- Único parcial `(user_id, source_kind, source_ref) WHERE state = 'active'` ⇒ D-217 y I12.

`bulk_download_item`:
`id`, `bulk_id` → cascada, `position` (orden de la lista en la foto), `track_id` nulo,
`variant_key` nulo, `external_video_id` nulo, `display_snapshot` jsonb (título,
artistas, duración, carátula — para pintar filas externas sin `track_id`), `job_id`
nulo → `acquisition_job`, `resolution_id` nulo (expediente de M12), `state` ∈
`deferred` · `active` · `needs_pick` · `failed` · `fulfilled` · `cancelled`,
`deferred_reason` nulo ∈ `quota` · `identity` · `materialization` · `daily_cap`,
`failure_class` nulo ∈ `previous_failure` · `no_match` · `pick_dismissed` ·
`materialization_rejected` · `provider_exhausted`, `attempts`, `next_attempt_at`,
`created_at`, `resolved_at`.

- `CHECK (track_id IS NOT NULL OR external_video_id IS NOT NULL)`.
- `CHECK ((state = 'deferred') = (deferred_reason IS NOT NULL))`.
- Únicos parciales `(bulk_id, track_id, variant_key) WHERE track_id IS NOT NULL` y
  `(bulk_id, external_video_id) WHERE track_id IS NULL`.
- Índices: `(state, next_attempt_at)` para el drenador; `(job_id)` para el asentado.
- **No se guardan items para pistas ya `AVAILABLE` en la foto** (cuentan en
  `item_count`). Desviación de §16.4, ver §9.
- **No** se crean `eff_local_rank`/`eff_bulk_created_at`/`eff_bulk_id`: sin scheduler
  que los consuma (M15), mismo criterio que M13 §3.
- Enums como **tuplas literales** con el nombre que busca AT-11 (`server.md`).
- Sin concesiones a `melora_worker`. `melora_app`: SELECT/INSERT/UPDATE/DELETE.
- Añadir `bulk_download_request` al `TRUNCATE` de
  `tests/integration/test_owner_bootstrap.py`. La pieza ejecuta la batería de
  integración **completa**.
- Clave de advisory lock nueva **`classid 9`, «Drenador de lotes», `objid 0`** (§3.4).
  Bloque para `advisory-lock-keys.md` en §11.

## 3. Flujo de servidor

### 3.1 Crear o unirse (`create_bulk`, dominio Acquisition)

Proveedor primero, fuera de toda transacción: si es `external_album`, **una** consulta
por `browseId` para la foto. Después, **una** transacción con la clave 5 del usuario:

1. Permiso `downloads.request` (403 si falta). Lista visible para el usuario; si no, 404.
2. Si hay lote `active` para `(user, kind, ref)`: calcular **en línea** si sigue en
   curso (algún item `deferred`, o `active` con job no terminal). Si sigue ⇒
   `joined`, sin tocar nada (D-217: no se añaden las pistas nuevas). Si no ⇒ asentar
   ese lote a `finished` en esta misma transacción y seguir (cierra la carrera con el
   siguiente turno del drenador sin segunda fuente de verdad).
3. Foto de la lista en su orden visible (posición de playlist, número de pista, Liked
   por `liked_at` desc como lo pinta el cliente, orden del álbum externo).
4. Por pista, la tabla del §16.4 con la proyección del propio usuario, admitiendo con
   el **núcleo** de `ensure_playable` sobre esta misma conexión (decisión 1j):
   - `AVAILABLE` ⇒ sin item.
   - identidad confirmada ⇒ núcleo con `origin=DOWNLOAD_ALL, on_failed=skip`:
     aceptada/unida ⇒ item `active` con `job_id`; `PREVIOUS_FAILURE_SKIPPED` ⇒ item
     `failed(previous_failure)`; cuota excedida ⇒ item `deferred(quota)` (se captura la
     excepción; la semántica de la ruta suelta no cambia).
   - sin identidad confirmada y con pick propio abierto ⇒ `needs_pick` con su
     `resolution_id`; si no ⇒ `deferred(identity)`.
   - álbum externo: `video_id` ya mapeado a pista confirmada ⇒ como arriba (no gasta
     tope); si no ⇒ `deferred(materialization)`.
5. Si no queda ningún item `deferred`/`active`/`needs_pick` ⇒ **no se crea lote**
   (rollback), `200 nothing_missing` con el `download_summary` de la lista.
6. D-219: si es `external_album` y las externas sin mapear superan lo que queda del
   tope y el cuerpo no trae `acknowledge_deferral: true` ⇒ `409
   bulk.deferral_not_acknowledged` con `{fits_today, later}`, **sin escribir nada**
   (se comprueba antes del paso 4).

### 3.2 Previsualizar (`preview_bulk`)

Mismo cálculo que 3.1 pasos 1-4 **sin escribir** (transacción de sólo lectura):
`{would_join, total, missing, external_missing, fits_today, later}`. Sólo lo usa el
cliente para el aviso de D-219.

### 3.3 Cancelar (`cancel_bulk`) y cancelar una pista

Bajo la clave 5: items `deferred`/`needs_pick` ⇒ `cancelled`; items `active` ⇒
`cancelled`, y por cada job el `job_requester` pasa a `cancelled` **sólo si** no queda
otro item vivo del usuario sobre ese job **y** `origin = download_all`; el lote ⇒
`cancelled`. Idempotente. El expediente de identidad abierto por el lote no se toca
(sigue en Needs your pick de M12 hasta que caduque). Un job sin solicitantes sigue la
regla existente de M13 (`cancelled`).

Simplificación conocida (consecuencia de 1a): si el usuario pidió la pista suelta
**después** de que el lote la pidiera, `origin` sigue siendo `download_all` y cancelar
el lote retira también esa solicitud.

`POST /me/downloads/{job_id}/cancel` (existente) cancela además los items vivos del
usuario sobre ese job, para que proyección e items no se contradigan.

### 3.4 Drenador (`melora-api`, tarea de *lifespan*)

**Exclusión entre procesos `api`.** Cada `bulk_drain_interval_seconds` (5) se abre una
**conexión dedicada** (`AUTOCOMMIT`) y se toma `pg_try_advisory_lock(9, 0)`, **de
sesión**, sostenido **todo el turno** (llamadas al proveedor incluidas); si otro proceso
lo tiene, se salta el turno. *Desviación del patrón de la clave 8 (transacción que dura el
turno), decidida en la revisión R1b-M2:* un turno dura hasta ~420 s, y una transacción así
retiene `AccessShareLock` sobre muchas tablas (un `ALTER` de migración se encola detrás y
todo lo demás detrás del `ALTER`) con la conexión *idle in transaction*. Se suelta con
`pg_advisory_unlock` en un `finally`; si falla, `connection.invalidate()` (como la clave 6),
para que la 9 no vuelva al pool puesta. Esa conexión no escribe nada; cada llamada al proveedor lleva
**plazo duro** (`bulk_provider_call_timeout_seconds`, 15) para que el turno esté
acotado. Las escrituras de cada item van en **transacciones cortas aparte**, cada una
con la clave 5 del dueño (orden ascendente 5 → 9 no aplica: son conexiones distintas y
la 9 nunca se pide desde una transacción que tenga la 5).

**Trabajo por turno**: acotado (`bulk_drain_batch`, 10 items), **un item por usuario y
vuelta** (reparto round-robin barato; la equidad de verdad es M15), en orden
`position`, sólo items con `next_attempt_at` vencido. Pasos:

1. **Asentar**: items `active` cuyo job es terminal ⇒ `fulfilled`/`failed`; lotes sin
   nada en curso ⇒ `finished`. Items `needs_pick` cuya identidad ya está confirmada ⇒
   pasan a admisión; cuyo expediente se cerró sin confirmar ⇒ `failed(pick_dismissed)`.
2. **`identity`**: `ResolutionService.request(track_id, user_id, created_session_id)`
   fuera de las transacciones de escritura; confirmada ⇒ admisión; `needs_choice` ⇒
   `needs_pick` con `resolution_id`; sin candidatos ⇒ `failed(no_match)`.
3. **`materialization`**: tope diario contado **dentro de la transacción del item y con
   la clave 5 tomada** (si `ensure_under_search_result_cap` no serializa por usuario,
   la pieza lo hace aquí, Q6); sin cupo ⇒ `deferred(daily_cap)` con `next_attempt_at` =
   cuando caduque la fila más antigua de la ventana; con cupo ⇒ detalles del proveedor,
   `plan_materialization`, materializar con el tope repetido dentro de su transacción,
   **auditar con el mismo evento que el clic** (para que el tope lo cuente) y admisión.
   Rechazo de D-153 ⇒ `failed(materialization_rejected)`.
4. **`quota`/`daily_cap`**: reintentar la admisión; si sigue sin hueco, se queda.
5. **Admisión** = núcleo de `ensure_playable(on_failed=skip)` en la transacción del item
   ⇒ `active` / `failed(previous_failure)` / `deferred(quota)`.

Ritmo: llamadas al proveedor (pasos 2 y 3) con separación global mínima
`bulk_provider_min_interval_seconds` = 6. `RateLimited` del proveedor frena **el
drenador entero** (ADR-0005 §13). Error transitorio ⇒ `attempts++`, backoff, y tras 5
⇒ `failed(provider_exhausted)`. `failed` nunca se reintenta solo (D-220).

**Estado en memoria y una sola réplica `api`.** El ritmo entre llamadas, el freno por 429
y el cursor de reparto viven en la **memoria del proceso** del drenador. La clave 9 solo
garantiza que no corran dos drenadores a la vez, no que compartan ese estado. Melora
despliega **una** réplica de `api` (es lo que define `MeloraServer/docker-compose.yml`);
con varias, habría que llevarlos a la base de datos (mejora 27.1 de `docs/improvements.md`).

- **Freno por 429**: 60 s y se duplica en cada 429 seguido hasta 30 min; una respuesta
  buena lo reinicia. Un 429 al identificar **no cuenta intento** del item (no es culpa
  suya). Los items que necesitan proveedor se saltan sin gastar presupuesto mientras dura.
- **Reembolso de presupuesto**: una admisión rechazada por cupo (transacción barata, sin
  proveedor) devuelve su unidad al presupuesto del turno, para que no deje sin turno a los
  usuarios de detrás; si gastó proveedor, no se devuelve.
- **El captador general** (`_drain_one`) cuenta como intento el fallo de base de datos y
  cualquier excepción inesperada al tratar un item: programa reintento con backoff y tras
  5 pasa a `failed(provider_exhausted)`. Sin eso, un item que falla siempre se repetiría
  cada turno.
- **`needs_pick` accionables**: el drenador solo revisa los `needs_pick` cuyo expediente ya
  no espera elección o cuya pista ya tiene identidad confirmada; los que siguen esperando
  no entran en la ventana de revisión (si no, muchos picks viejos sin resolver taparían
  los resueltos de los demás).
- **Estado guardado y derivado**: `mark_bulk_finished` no cierra un lote vivo (lo
  comprueba en su propio `WHERE`); las listas anuncian `active_bulk` solo para un lote
  guardado `active` y derivado vivo; al admitir un `needs_pick` de un lote `finished` el
  drenador lo **reabre** en la misma transacción, salvo que el usuario ya tenga otro lote
  activo para esa lista (índice único): entonces ese pick se cierra como
  `failed(pick_dismissed)`, porque el lote nuevo cubre la lista.

Disparadores en línea: crear y cancelar ya actúan en la petición; lo demás lo recoge
el siguiente turno (ADR-0005 §5.7(c) como único camino, que ya era el de respaldo).

Ajustes nuevos (en `AcquisitionSettings` o en uno propio): los cuatro de arriba más
`bulk_drain_enabled` (para pruebas). Al apagar el proceso, la tarea se cancela y se
espera (nada de procesos ni tareas huérfanas).

### 3.5 Proyección por pista de una lista (común a las cuatro)

Una sola función `track_download_state(user_id, refs)` y `list_download_summary(...)`
(ADR-0003 frontera 12: nada por pantalla). Precedencia (§16.1 con la enmienda de 1a):

1. pista `available` ⇒ `AVAILABLE`;
2. `job_requester` propio vivo sobre job no terminal ⇒ `MATCHING`/`QUEUED`/`DOWNLOADING` según job;
3. item propio vivo: `deferred(quota|daily_cap)` ⇒ `QUEUED`; `deferred(identity|materialization)` ⇒ `MATCHING`; `needs_pick` ⇒ `NEEDS_PICK`;
4. pick de identidad propio abierto ⇒ `NEEDS_PICK`;
5. `job_requester` propio sobre job `failed`, o item `failed` ⇒ `FAILED`;
6. si no ⇒ `NOT_AVAILABLE`.

Filas externas sin `track_id`: casan por `external_video_id`.

### 3.6 Worker

**Sin cambios en M14.** No lee ni escribe tablas de lote (frontera 7). Sigue
procesando un job a la vez; el orden de admisión (por `position`) es lo único que
acerca la descarga al orden visible hasta M15.

## 4. Contrato HTTP (ADR-0011 §10.8 con las enmiendas de §11)

**`POST /api/v1/me/bulk-downloads`** — `{source: {kind, id}, scope: "missing",
item_order: null, acknowledge_deferral: false}`. `kind` ∈ `playlist` · `album` ·
`liked` · `external_album`; para `liked`, `id = "liked"`; para `external_album`, el
`browseId`. `item_order` distinto de `null` ⇒ 422 (el orden lo da el servidor; arrastrar
es M15). Respuestas: `201 {result: "created", bulk}` · `200 {result: "joined", bulk}`
(mismo `bulk_id`) · `200 {result: "nothing_missing", download_summary}` · `409
bulk.deferral_not_acknowledged {fits_today, later}` · `404` lista no visible ·
`403` sin permiso · `429`. Limitador propio **10/min** por usuario.

**`POST /api/v1/me/bulk-downloads/preview`** — mismo cuerpo, sin efectos, mismo
limitador. `200 {would_join, total, missing, external_missing, fits_today, later}`.

**`GET /api/v1/me/bulk-downloads`** (lotes `active` y terminales dentro de retención)
y **`GET /api/v1/me/bulk-downloads/{bulk_id}`** — `bulk = {id, source, state,
created_at, item_count, download_summary, revision}`; `state` ∈ `in_progress` ·
`completed` · `completed_with_errors` · `waiting_for_choices` ·
`partially_completed` · `cancelled` (derivado, §16.10). Sin limitador propio
(sondeo). Ajeno o inexistente ⇒ el mismo 404.

**`POST /api/v1/me/bulk-downloads/{bulk_id}/cancel`** — idempotente, `200 {bulk}`.
Limitador 30/min.

**Listas** (`GET` de playlist, álbum de catálogo, Liked, álbum externo): `track_list`
con `supports_bulk_download: true`, `download_summary` y **`active_bulk: {id, state} |
null`** (el cliente decide «Download all» frente a «Cancel download»). El álbum externo
gana el bloque `track_list` (`kind: "external_album"`, `id: browseId`). Cada fila lleva
su estado proyectado (§3.5).

**`GET /api/v1/me/downloads`** — pasa a alimentar la pantalla Downloads: una fila por
`(track, variant)` del usuario (deduplicada entre lotes y solicitudes sueltas) con
`state` ∈ `matching` · `queued` · `downloading` · `needs_pick` · `failed`, progreso
cuando `downloading`, `resolution_id` cuando `needs_pick`, `failure_reason` cuando
`failed`, y `display_snapshot` en lugar de `track` para externas aún sin materializar.
Sin lote de origen (D-218: agrupado por estado, sin tarjetas). Aditivo; ver §10 Q2 y Q3.

`download_summary`: las claves de ADR-0011 §10.5 (`total`, `completed`, `available`,
`downloading`, `queued`, `needs_pick`, `failed`, `cancelled`), calculadas sobre la
proyección enmascarada propia.

## 5. Cliente

- **Repositorio** `bulk_downloads_repository` (ruta, método y cuerpo afirmados en
  prueba, M13 §9) y modelos con parser tolerante (enumeración abierta, §1 ADR-0011).
- **`DownloadsController` real**: se retira la simulación (`downloadAll/cancelBulk/
  reorderBulk`, el «joined» por lista de origen). Lee `GET /me/downloads` sondeando
  mientras Downloads o el badge estén visibles.
- **Pantalla Downloads** (móvil y escritorio): grupos `Downloading`, `Queued`
  (incluye `matching`), **`Needs your pick`** (nuevo en los dos shells, D-220; abre la
  hoja de elección de M12 con `resolution_id`) y `Failed` (Try again). Estado vacío y
  nota de servidor como el prototipo. «Drag to reprioritise» oculto; «Pause all» y
  «Clear finished» fuera; badge de escritorio = `downloading + queued` reales.
- **Listas** (playlist, álbum, Liked, álbum externo): botón según
  `supports_bulk_download` y permiso `downloads.request`; con `active_bulk` en curso
  pasa a **«Cancel download»** (D-218). El recuadro de estado muestra **contadores**
  reales (sin barra de progreso de lote: eso es M16) más chips `needs_pick`/`failed`;
  filas con su estado (D-220). Liked: mismas acciones de cabecera que playlist (UI Q5).
  Artista y género: sin botón (D-221).
- **Aviso D-219** (sólo álbum externo): `preview`; si `later > 0`, diálogo «N se
  descargan hoy, M quedan para cuando se libere cupo» (texto exacto en inglés a
  proponer al owner); confirmar ⇒ `POST` con `acknowledge_deferral: true`; ante `409`
  se vuelve a mostrar con los números nuevos.
- Toast tras crear: el actual «Missing tracks added to your downloads» queda como
  texto propio revisable (UI E17); `nothing_missing` ⇒ toast propio.

## 6. Seguridad

- Toda lectura del store recibe `user_id` en la firma, sin valor por defecto; lote
  ajeno ≡ inexistente (404). Ninguna respuesta lleva atribución, solicitantes ni
  estado global (D-83, D-45).
- El drenador vive en el proceso con rol `melora_app`; **ninguna concesión nueva a
  `melora_worker`** (frontera 7).
- La foto del álbum externo la toma el servidor; el cliente no inyecta `video_id`.
- El tope diario lo cuentan igual el clic y el drenador (misma auditoría), dentro de
  transacción y bajo la clave 5.
- `created_session_id` y `display_snapshot` son datos privados: se borran con el lote
  y con el usuario (cascada).
- Logs del drenador con `bulk_id`/`item_id`, sin títulos junto a `user_id`.
- Limitadores: 10/min crear y previsualizar, 30/min cancelar.

## 7. Pruebas (además de unitarias + arquitectura en cada pieza)

Integración contra PostgreSQL real, **piezas aparte** (`agent-boundaries.md`):

- **I12**: N `POST` en paralelo sobre la misma lista ⇒ un lote, un item por pista, un
  `job_requester` por job, ningún job duplicado.
- **I13 reducido**: pista en dos lotes activos ⇒ un job, una solicitud, dos items;
  cancelar uno deja la solicitud viva; cancelar los dos la cancela (con `origin =
  download_all`).
- **I15**: lote ≫ cuota (cuota configurada a 2) se admite entero, nada falla por
  cuota, y el drenador vacía las diferidas en orden de `position`.
- D-217: unirse mientras está en curso; foto nueva cuando terminó, también en la
  ventana antes de que el drenador asiente.
- D-219: álbum externo con tope casi lleno ⇒ `409` sin escritura; con confirmación,
  las de hoy se materializan y las demás quedan `daily_cap` y salen al vencer la ventana
  (reloj inyectado).
- `failed` no resucita al repetir (D-220); `needs_pick` no bloquea el resto.
- Enmascaramiento: otro usuario no ve el lote (404), y su proyección de la lista no
  cambia por el lote ajeno.
- Drenador con dos procesos: con la clave 9 sostenida todo el turno, ningún item se
  procesa dos veces.
- **Mutación obligatoria** sobre: el índice de convergencia del lote, la regla de
  cancelación por `origin`, y el asentado en línea del paso 3.1.2. «Tu prueba no vale si
  no la has visto ponerse roja; pega la salida y revierte antes de informar.»

Cliente: rutas afirmadas del repositorio (mutación del prefijo), controlador real con
doble que **use** `options`, grupos de Downloads en ambos shells, botón ⇄ «Cancel
download», diálogo de D-219.

## 8. Fuera de M14

Repriorizar arrastrando, `effective_rank` y equidad (M15); barra de progreso de lote y
métricas de velocidad/espacio (M16); SSE (M19); interruptor persistente (D-216, futuro);
Pause all / Clear finished (M24c); importación de Spotify (M20, usará este mecanismo).
Límite conocido: un job a la vez por worker hasta M15.

## 9. Desviaciones respecto a los ADR (todas con enmienda en §11)

1. Pista suelta **no** es lote de 1 (1a).
2. Drenador en `melora-api`, no en `melora-worker` (1c).
3. Estados terminales del item **asentados** por el drenador y derivados al leer (1d).
4. Pistas ya disponibles en la foto **no** generan item (cuentan en `item_count`).
5. Repetir con un lote activo **se une** sin añadir pistas nuevas (D-217, cambia §16.2).
6. `source_kind` gana `external_album`; item gana `external_video_id` y `deferred_reason`.
7. `item_order` debe ser `null` en M14; `reorder` en M15.
8. «Try again» sobre una pista fallida usa el camino suelto existente: la fila se
   recupera, pero el lote **no** vuelve a `in_progress` (§16.10 decía que sí).
9. Retención de lotes (30 días tras terminal, §14): **no** hay purga en M14; ver Q4.
10. **Firma**: `ensure_playable` sigue **sin `bulk_id`** (ADR-0005 §3 la da como única
    válida con él). El vínculo item → job lo escribe quien llama con el `job_id`
    devuelto. **Nadie lo «arregla» a mitad de pieza**: añadir `bulk_id` a la firma es
    una decisión aparte, para M15 si el rango lo necesita.

## 10. Preguntas abiertas / verificar antes de la pieza indicada

- **Q1 (antes de S7)**: claves exactas de `download_summary` en ADR-0011 §10.5 — si
  incluye `matching`, se expone; si no, cuenta en `queued`.
- **Q2 (antes de S7 y S8)**: cómo discrimina el cliente **instalado** los cuerpos de
  Liked, álbum externo y `GET /me/downloads` (memoria «aditivo no basta si el parser
  discrimina»): un campo nuevo no puede cambiar el tipo que elige.
- **Q3 (antes de S8)**: si existe `GET /me/needs-your-pick` (ADR-0011 L363) — decisión
  por defecto: el grupo de Downloads sale de `GET /me/downloads` extendido —; y si el
  `GET /me/downloads` actual excluye los solicitantes sobre jobs `failed` (M13 filtró
  terminales): si es así, S8 tiene que volver a incluirlos o el grupo Failed sale vacío.
- **Q4 (owner/orquestador)**: purga de lotes terminales a los 30 días — ¿pieza de M14 o
  junto a la retención de atribución?
- **Q5 (owner)**: texto exacto del diálogo D-219 y del toast `nothing_missing`;
  tarjetas «Speed» y «Server free space» de escritorio hasta M16 (propuesta: «—»).
- **Q6 (antes de S5)**: si `ensure_under_search_result_cap` cuenta bajo un lock por
  usuario; si no, S5 toma la clave 5 antes de contar.
- **Q7 (antes de S5)**: si `ResolutionService.request` sólo **anota** `session_id` en
  la auditoría o lo **desreferencia** (FK, consulta a la sesión). Si lo desreferencia,
  S5 necesita una regla para una sesión revocada o borrada (propuesta: actor de sistema
  con el `user_id` del lote).

## 11. Enmiendas para insertar

**ADR-0005 §16.0 punto 2** — añadir:
> **Enmienda M14 (2026-10-19).** La pista suelta **no** se persiste como lote de 1. «No
> hay dos caminos» se cumple en `ensure_playable`, que es el único que crea solicitudes
> y jobs. Por eso la «relación propia» del §16.1 es: `job_requester` vivo **o** item de
> lote vivo sin solicitud (`deferred`, `needs_pick`) **o** pick de identidad propio.
> Cancelar un lote retira la solicitud sólo si no queda otro item vivo del usuario y
> `origin = download_all` (`m14-download-all.md` §3.3).

**ADR-0005 §3 (firma)** — añadir:
> **Enmienda M14.** La implementación de M14 no pasa `bulk_id` a `ensure_playable`: el
> lote enlaza item → job con el `job_id` devuelto, y comparte transacción y clave 5
> mediante un núcleo que recibe la conexión de quien llama (`m14-download-all.md` 1j).

**ADR-0005 §16.2** — añadir:
> **Enmienda M14.** `source_kind` gana `external_album` (`source_ref = ytmusic:<browseId>`);
> `liked` usa `source_ref = 'liked'`. `bulk_download_request.state` ∈ `active` ·
> `finished` · `cancelled`, con único parcial `(user_id, source_kind, source_ref)` sobre
> `active`, y `created_session_id`. **Repetir con un lote activo se une a él** (D-217);
> sólo cuando terminó se crea uno nuevo. Item: `track_id` nulo con `external_video_id`,
> `deferred_reason` ∈ `quota`·`identity`·`materialization`·`daily_cap`,
> `display_snapshot`, `resolution_id`, `attempts`, `next_attempt_at`. Las pistas ya
> disponibles en la foto no generan item. `eff_*` se crean en M15.

**ADR-0005 §5.7 «Drenaje de diferidas»** — sustituir (c):
> **Enmienda M14.** El drenaje (identidad, materialización, cuota, tope diario) lo hace
> una tarea de `melora-api` con exclusión por `classid 9` sostenida todo el turno, no
> `melora-worker`: lee y escribe datos privados y la frontera 7 de ADR-0003 lo prohíbe
> al worker (0016). El disparador (a) pasa a ser «en el siguiente turno del drenador».

**ADR-0005 §16.10** — añadir:
> **Enmienda M14.** `fulfilled`/`failed` del item se derivan al leer del estado del job y
> el drenador los asienta como caché; la convergencia de D-217 recalcula «en curso» en
> línea. «Try again» por el camino suelto no reabre el lote (deuda).

**ADR-0011 §10.8** — añadir:
> **Enmienda M14.** `POST /me/bulk-downloads` acepta `acknowledge_deferral` (D-219) y
> responde además `200 nothing_missing` y `409 bulk.deferral_not_acknowledged
> {fits_today, later}`; `item_order` debe ser `null` hasta M15. Nuevo `POST
> /me/bulk-downloads/preview`, sin efectos. `reorder` llega en M15. `Idempotency-Key`
> no se usa en M14 (ningún tipo sin clave natural). Las listas exponen `active_bulk`;
> `track_list.kind` gana `external_album`.

**`docs/specifications/advisory-lock-keys.md`** — fila nueva:
> `| 9 | Drenador de lotes | 0 (global) | m14-download-all §3.4 | Que sólo un proceso `api` drene lotes por turno. **Lock de transacción** `pg_try_advisory_xact_lock`, no bloqueante, en una conexión dedicada y **sostenido todo el turno**, llamadas al proveedor incluidas (con plazo duro por llamada), como la 8. Las escrituras por item van en transacciones aparte con la 5; la 9 nunca se pide desde una transacción que tenga la 5 |`

## 12. Piezas (una por encargo; integración y migración aparte)

Los agentes de servidor van **en secuencia** (`model-policy.md` regla 7). Cliente y
servidor pueden solaparse; `test-verifier` no se solapa con nadie de servidor.

| # | Agente | Pieza | Prioridad interna (si falta presupuesto, cae lo último) | Depende |
|---|---|---|---|---|
| S1 | server-engineer | Migración `0032` (§2) + `TRUNCATE` + AT-11 | tablas e índices → enums literales → batería completa | — |
| S2 | server-engineer | Store de lotes (`acquisition/bulk_store.py`) con `user_id` obligatorio + unitarias | crear/unir/leer → cancelar → asentar | S1 |
| S3a | server-engineer | Factorizar `ensure_playable` en núcleo sobre conexión aportada + envoltura (ruta suelta sin cambio de comportamiento) + unitarias | núcleo → envoltura → pruebas existentes en verde | — |
| S3 | server-engineer | Servicio `create/preview/cancel` (§3.1-3.3) + ajuste de la cancelación suelta + unitarias | crear/unir → cancelar → preview | S2, S3a |
| S3-IT | test-verifier | I12, I13, D-217, cancelación por `origin`, con mutación | I12 → I13 → D-217 | S3 |
| S4 | server-engineer | Extraer la materialización de un vídeo de `search_result_click.py` a dominio (ruta sin cambio de comportamiento) + unitarias | extracción → pruebas de la ruta intactas en verde | — |
| S5 | server-engineer | Drenador (§3.4) + ajustes + arranque/parada en *lifespan* + unitarias con reloj y proveedor dobles | asentar → cuota → identidad → materialización/tope | S3, S4 (Q6, Q7) |
| S5-IT | test-verifier | I15, D-219 con reloj, dos procesos con clave 9 | I15 → D-219 → clave 9 | S5 |
| S7 | server-engineer | Proyección común §3.5 + `download_summary`/`active_bulk`/`supports_bulk_download` en las 4 listas (+ `track_list` del álbum externo) | función común → playlist/álbum → Liked → externo | S3 (Q1, Q2) |
| S7-IT | test-verifier | Proyección y enmascaramiento en las 4 listas | enmascaramiento → estados → resumen | S7 |
| S6 | server-engineer | Rutas `/me/bulk-downloads` (§4) + limitadores + pruebas de ruta (los `GET` usan el resumen de S7) | POST → cancel → GETs → preview | S3, S7 |
| S8 | server-engineer | `GET /me/downloads` extendido (§4) | estados → failed → externas → dedupe | S7 (Q2, Q3) |
| S8-IT | test-verifier | Downloads de dos usuarios, sin fuga; rutas de lote extremo a extremo | sin fuga → grupos → rutas | S6, S8 |
| C1 | flutter-client-engineer | Repositorio + modelos de lote, rutas afirmadas con mutación | POST/cancel → preview → GETs | S6 (contrato) |
| C2 | flutter-client-engineer | `DownloadsController` real sobre `GET /me/downloads` (retira la simulación) | controlador → sondeo → badge | S8 (contrato) |
| C3 | flutter-client-engineer | Pantalla Downloads: grupos con Needs your pick en móvil y escritorio, nota oculta | grupos → Needs your pick → vacío | C2 |
| C4 | flutter-client-engineer | Listas: botón ⇄ «Cancel download», flag del servidor en las 4, artista/género sin botón | botón y cancelar → flags → chips del recuadro | C1, S7 |
| C5 | flutter-client-engineer | Aviso D-219 en álbum externo | preview → diálogo → reintento ante 409 | C4 |
| R1 | code-reviewer | Revisión del diff entregado | — | todo |
| R2 | security-auditor | Auditoría del mismo diff | — | todo |

Las piezas de cliente pueden empezar contra el contrato del §4 en cuanto esté
aprobado; se prueban contra el servidor real tras S6/S8. Reconstruir la imagen
`api`+`worker` antes del paquete del owner (el drenador vive en `api`).

## 13. Enmiendas del orquestador (2026-10-19), prevalecen

1. **Permisos al drenar.** El drenador actúa en nombre del usuario horas después:
   antes de materializar, identificar o admitir cada item comprueba que el usuario
   sigue activo y conserva `downloads.request`; si no, el item pasa a
   `cancelled(permission_revoked)` y no se ejecuta. Una comprobación por item.
2. **Punto de entrada síncrono.** El drenador expone `run_turn(...)` (un turno,
   sin bucle ni espera) para que S5-IT lo accione como T7 accionó el worker de
   MusicBrainz; el bucle de *lifespan* sólo llama a `run_turn` y duerme. Al apagar
   `api` la tarea se cancela y se espera.
3. **Ubicación y ajustes.** El drenador vive en un módulo de dominio (p. ej.
   `acquisition/bulk_drainer.py`), **no** en `interfaces/http` (AT-3). Sus ajustes
   nuevos llegan al contenedor `api` en `docker-compose.yml` (si no,
   `test_settings_reach_the_container` falla).
4. **Q4 decidida: purga dentro de M14.** El paso «asentar» borra los lotes
   `finished`/`cancelled` (y sus items) de más de 30 días: nadie más puede hacerlo
   con el drenador en `api`, y ADR-0005 los ata a la retención de atribución.
5. **Q5 decidida: textos propios, revisables** (desviaciones del paquete):
   - aviso D-219: título «Daily download limit»; texto «{fits_today} songs will
     download now. The other {later} will start automatically as your daily limit
     frees up.»; botones «Download» y «Cancel»;
   - toast `nothing_missing`: «Everything here is already on your server».
   - Tarjetas «Speed» y «Server free space» del escritorio: **ocultas** hasta M16.
6. **Desviación visible:** una canción que espera al tope diario se ve como
   «Queued» aunque la espera sea de horas (no hay estado «esperando cupo» en los
   prototipos).

## 14. Respuestas a las preguntas de §10 (orquestador, 2026-10-19, medido en el código)

- **Q1**: `download_summary` tiene 7 claves (`total, available, downloading, queued,
  needs_pick, failed, cancelled`; ADR-0011 L446-452, `track_row.py:403-430`), sin
  `matching`: lo que está identificándose cuenta en `queued`. `cancelled` deja de ser
  0 fijo en M14. El cliente exige las 7 (`catalog_responses.dart:602-632`): nunca
  quitar ninguna.
- **Q2**: el cliente instalado no ramifica por presencia de `download_summary`,
  `active_bulk`, `track_list` ni `supports_bulk_download`; ignora claves nuevas
  (Liked, playlist, álbum, página externa, `GET /me/downloads`). El álbum de catálogo
  **exige** `track_list` y `download_summary` con `supports_bulk_download` booleano:
  no quitarlos. Las filas externas se distinguen por la clave `track`: no añadirla a
  filas del proveedor. Los campos de M14 son compatibles con las apps v4.
- **Q3**: no existe `GET /me/needs-your-pick`. `GET /me/downloads` excluye hoy los
  trabajos terminales y los solicitantes cancelados (`store.py:905-912`): **S8 debe
  incluir los fallidos propios** (y los items del lote fallidos/`needs_pick`) o el
  grupo «Failed» saldría vacío.
- **Q6**: el tope diario se cuenta **sin lock** (`search_result_audit.py:50-55`,
  `search_result_materialization.py:247`): S5 toma la clave 5 del usuario antes de
  contar y materializar.
- **Q7**: `session_id` sólo se copia a la auditoría (`actor_snapshot.py:18-31`;
  `actor_session_id` sin FK, 0007 L29-33): el drenador pasa `created_session_id` del
  lote; una sesión revocada no rompe nada. S5 revisa la condición del disparador de
  0007 (L238) sobre `actor_session_id` por si exige no nulo en algún caso.

## 15. Precisiones de forma del contrato (fijadas al hacer C1, 2026-10-19)

El servidor (S6/S7) las respeta; el cliente ya las lee así (`bulk_downloads_repository.dart`):
- `GET /me/bulk-downloads` → `{"items": [bulk, ...]}`.
- `GET /me/bulk-downloads/{id}` y `POST .../{id}/cancel` → `{"bulk": {...}}`.
- `active_bulk` va en la **raíz** de la respuesta de cada lista (nulo si no hay lote en
  curso), junto a `download_summary`.
- `409 bulk.deferral_not_acknowledged`: `fits_today` y `later` en la **raíz** del
  cuerpo problem+json.
- `preview`: `fits_today`/`later` sólo para `external_album` (nulos en el resto).

## 16. Reparto de S3 (orquestador, 2026-10-19)

S3 se parte en dos encargos por presupuesto de turnos:
- **S3**: `create_bulk`/`cancel_bulk` para `playlist`, `album`, `liked` + ajuste de la
  cancelación suelta (§3.1 pasos 1-5, §3.3).
- **S3b**: fuente `external_album` (foto del proveedor fuera de transacción, §3.1 paso
  4 rama externa), D-219 (§3.1 paso 6) y `preview_bulk` (§3.2). Depende de S3 y S4.

## 17. Reparto de S5 (orquestador, 2026-10-20)

El drenador se parte en tres encargos:
- **S5a**: `acquisition/bulk_drainer.py` con `run_turn()` (clave 9 en conexión dedicada,
  lote de 10, round-robin, `next_attempt_at`), paso **asentar** (incluida la purga de
  30 días y `needs_pick` → admisión o `failed(pick_dismissed)`), reintento de admisión
  `quota`/`daily_cap`, y re-comprobación de permiso por item (§13.1). Sin proveedor.
- **S5b**: pasos **identity** y **materialization** (proveedor con plazo duro, ritmo
  global de 6 s, `RateLimited` frena el turno, backoff y `provider_exhausted` a los 5,
  tope diario bajo la clave 5 ⇒ `daily_cap` con `next_attempt_at`).
- **S5c**: ajustes, arranque/parada en el *lifespan* de `api` y variables en
  `docker-compose.yml`.

## 18. Reparto de S7 (orquestador, 2026-10-20)

- **S7a**: proyección por fila (§3.5) con el item propio del lote y el pick de
  identidad propio abierto (`has_own_pending_pick` deja de ser fijo), cargados en lote
  en `load_catalog_row_inputs`; `download_summary(..., cancelled=)` con 7 claves.
- **S7b**: cuerpos de las cuatro listas — `supports_bulk_download: true`,
  `active_bulk` en raíz, `cancelled` real en el resumen, bloque `track_list` del álbum
  externo y estado de las filas externas por `external_video_id`.

## 19. Decisiones del orquestador tras S7a (2026-10-20)

1. **Cancelar una fila que sólo está en un lote (sin job propio).** Spotify no tiene
   cancelación por canción dentro de una lista que se descarga: se activa o desactiva
   la descarga de la lista entera. Así que una fila cuyo estado viene **sólo** de un
   item del lote (diferido o `needs_pick`, sin `job_requester` propio vivo) **no**
   anuncia `cancel_own_request`; se cancela con «Cancel download» de la lista. Las filas
   con job propio siguen anunciándolo como hoy. Desviación visible para el paquete.
2. **Precedencia por fila**: se mantiene la existente (pick propio antes que job
   propio) con los pasos del item insertados (S7a, `e9f99b3`). Sólo difiere de §3.5
   literal si una pista tiene a la vez job vivo y pick abierto, que no debería ocurrir.
3. **Un item `failed` de un lote terminado** proyecta `FAILED` hasta que el lote se
   purga (30 días) o la pista vuelve a pedirse; igual que un `job_requester` fallido.
4. **`active_bulk`** sólo se emite si el estado derivado (§4, ADR-0005 §16.10) es
   `in_progress` o `waiting_for_choices`; una función de dominio única deriva el estado
   y la usan las listas (S7b) y las rutas de lote (S6).
