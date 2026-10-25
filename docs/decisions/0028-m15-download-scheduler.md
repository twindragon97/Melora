# ADR-0028: Planificador de descargas de M15 (reparto justo, ritmo, freno y tres pausas)

Fecha: 2026-10-21 · Estado: **propuesto, revisado dos veces** (M15; corrige el BLOCK de la revisión y la
auditoría de diseño, tabla D1 de `docs/quality/m15-review.md`, y el BLOCK acotado de la re-revisión y la
re-auditoría, tabla D2 del mismo fichero) · Autor: system-architect.
Entradas: `docs/discovery/m15-queue-discovery.md` (§1-§7, T1-T9), `docs/discovery/m15-concurrency-research.md`,
D-227 a D-237 (`docs/discovery/open-questions.md`), ADR-0005, ADR-0003, ADR-0027.
Enmienda: ADR-0005 (§5.1, §5.2, §5.4, §5.7, §5.9, §6, §8, §9, §13, §15, §16.5, §16.6) y ADR-0003
(frontera 7). La versión de las enmiendas posterior a D1 ya está aplicada en ambos ADR; los **cambios**
que exige D2, listos para pegar, están en la última sección.

Leyenda: **[D]** decidido por el owner · **[A]** decisión de arquitectura de este ADR ·
**[P]** propuesta a confirmar en el paquete de prueba · **[O]** interpretación del orquestador, se confirma en el paquete.
Las marcas `(R-xx)`/`(A-xx)`/`(X-n)` remiten al hallazgo de D1 que motiva el texto; las `(D2-n)`, a la fila de D2.

---

## Context

Hoy la reclamación es FIFO global, de un job a la vez, en el proceso del worker
(`acquisition/worker.py:416-434`, `_claim_next_job` `:437-481`), y el intento (`job_attempt`) lo
inserta el worker **en otra transacción** (`worker.py:641-646`). No hay `V_u`, ni tope por usuario, ni
clave 4, ni `eff_*` (discovery §3). `melora_worker` no puede leer `job_requester`
(`migrations/versions/0016_acquisition.py:366-376`), y ADR-0003 frontera 7 lo prohíbe
(`0003-meloraserver-architecture.md:128`). El suelo de 5 min de `RATE_LIMITED` sólo retrasa el job que
falló (`worker.py:180-185`). `reprioritize_own` está en el contrato pero filtrado
(`interfaces/http/track_row.py:293-295`, `:310`). La investigación de Q4 mostró que el límite real es
el **ritmo por IP hacia YouTube**, no la CPU ni los slots (`m15-concurrency-research.md` §1.3, §2).

Hechos medidos que condicionan esta revisión:
- Los disparadores de versión de 0033/0034 son `CONSTRAINT TRIGGER … DEFERRABLE INITIALLY DEFERRED`
  (`0033:160-165`, `0034:195-198`): la clave global `(10,0)` de `melora_bump_download_version`
  (`0033:93`) se toma **al confirmar**, no en la sentencia que dispara.
- `melora_owner` **no es superusuario ni tiene `CREATEROLE`**: se crea con
  `CREATE ROLE %I LOGIN PASSWORD %L` (`docker/postgres-init/01-init-roles.sh:42`) y es dueño de la base
  (`:60`, y `postgres-init-dev/02-init-test-db.sh:20` para `melora_ci`). El superusuario de la imagen sólo
  ejecuta esos scripts de arranque (X5).
- **Permisos y escrituras del worker hoy (D2-2).** `melora_worker` tiene `SELECT, UPDATE` de tabla entera
  sobre `acquisition_job` y `SELECT, INSERT, UPDATE` sobre `job_attempt` (`0016:368-369`). Lo que de
  verdad escribe (todas las `UPDATE` de `worker.py` y las de `store.py` que llama el worker):
  - `acquisition_job`: `state`, `phase`, `attempts`, `lease_recoveries` (reaper, `store.py:508-516`),
    `next_attempt_at`, `failure_class`, `failure_reason`, `resulting_asset_id`, `terminal_at`,
    `bytes_done`, `bytes_total`, `progress_updated_at` (estas tres **sólo** como puesta a cero al
    reencolar, `store.py:462-469` y `:508-516`), y `locked_by`/`lease_expires_at` (reclamación
    `worker.py:429-434`, latido `:485-487`, y `= NULL` en todos los `_MARK_*` `:590-622` y en las dos
    vueltas a cola). El progreso de M19 **no escribe columnas**: viaja sólo por `pg_notify` (D-224,
    `worker.py:892-896`).
  - `job_attempt`: `ended_at`, `error_class`, `error_detail`, `bytes_done` (`_FINISH_JOB_ATTEMPT_SQL`
    `:648-653`, que **ya** filtra por `(job_id, attempt_no)`) y `ended_at`, `error_class`, `error_detail`
    en el cierre del reaper (`:663-668`, por `job_id AND ended_at IS NULL`). M15 añade `source_ref` (§7).
  - `melora-api` escribe `cancel_requested`, `first_eligible_at` y el «Try again» (`store.py:421-429`,
    `:577-580`, `:773-791`) con su propio rol, que no cambia.

## Decision

### 1. Las tres pausas, antes que nada [A]

Tres mecanismos independientes. **Ninguno se guarda en el mismo sitio que otro y ninguno levanta a otro.**

| | Pausa propia (D-229) | Freno automático (D-230) | Pausa global de admin (M24c) |
|---|---|---|---|
| Dueño | el usuario, sobre lo suyo | el sistema (instancia) | un admin con `downloads.queue.manage` |
| Disparador | «Pause all» / «Resume all» de Downloads (móvil y escritorio) | señal de bloqueo de YouTube reportada por el worker (§4) | en M15 **sólo SQL**; endpoint y pantalla en M24c |
| Estado | `user_scheduler_state.paused_at` (bandera) **y** `job_requester.state = 'paused'` en todas sus solicitudes `active` **en el momento de pausar**, también las de jobs en curso | `acquisition_scheduler.brake_*`, `clean_since_brake`, `last_signal_at` | `acquisition_scheduler.admin_paused_at` |
| Fin | «Resume all» (todas sus `paused` vuelven a `active`) | `brake_until` vence → recuperación (1 slot) → `clean_since_brake ≥ 20` u olvido (§4.2) → normal | un admin la quita |
| Qué para | sólo los jobs donde **todos** sus solicitantes están pausados (un job compartido sigue, D-57) | toda la instancia | toda la instancia |
| Lo que ya descarga | **termina** [P] | **termina** [D-235] | termina (ADR-0005 §6) |
| Cobro `V_u` | no paga ni lleva turno; reanudar re-ancla (§3.3) | nadie paga | nadie paga |

**Regla de combinación:** un job es reclamable sólo si `admin_paused_at IS NULL` **y** no hay freno
activo **y** tiene ≥1 solicitante `active`. Se evalúan por separado dentro de `melora_claim_jobs` (§2.3):
- el fin del freno no toca `paused_at` ni ninguna fila `job_requester`: un usuario pausado sigue pausado;
- «Resume all» sólo escribe `paused_at = NULL` y sus filas `job_requester`; no toca `acquisition_scheduler`;
- ni la pausa propia ni el freno tocan `admin_paused_at`, y viceversa.

**Pausa propia: lo que ya descarga termina [A, P].** Nada se aborta, porque la elegibilidad sólo se
mira al **reclamar** y un job `downloading` no se vuelve a reclamar. Si ese intento falla y el job vuelve
a `queued`, ya no tiene solicitante `active` de ese usuario y no se reclama hasta que reanude (salvo que
otro lo pida). `acquisition_job.state = 'paused'` **no se escribe** en M15.

**Lo que ve el usuario pausado (D-233, D2-6).** Para un solicitante con `job_requester.state = 'paused'`
**decide la proyección, no el estado real del job**: mientras el job no termine, su fila es la misma
cualquiera que sea el estado real, así que nada de lo que ve —ni el texto, ni `#n`, ni las acciones, ni
la respuesta a rotar— distingue «mi job sigue en cola» de «lo está descargando otro».

| Estado real del job | `availability` | `queue_wait` | `queue_position` | `reprioritize_own` | progreso / SSE de progreso | rotar la fila (§6) |
|---|---|---|---|---|---|---|
| `queued` | `queued` | `paused_by_you` | `null` | no | — | `409 conflict.not_queued` |
| `downloading` | `queued` | `paused_by_you` | `null` | no | **no** (ni `phase`) | `409 conflict.not_queued` |
| `validating` | `queued` | `paused_by_you` | `null` | no | **no** (ni `phase`) | `409 conflict.not_queued` |
| `available` | `available`, como cualquier pista del catálogo | `null` | `null` | no | — | igual que hoy (fila no en cola) |
| `failed` | lo fija la especificación (D2-S) | | | | | |

**Dónde vive el filtro:** en la composición de filas por usuario de `melora-api` (la misma que hoy elige
`availability` a partir de job + solicitud), en el cálculo de `Q` y de `queue_position` (§5.1, §5.3),
en la emisión de `reprioritize_own` (§6) y en el reparto SSE de progreso de M19: el aviso de progreso de
un job no se reenvía a un usuario cuya solicitud sobre ese job esté `paused`. Si sólo se filtrara la
fila, el canal de progreso revelaría la descarga del otro usuario (D-34); si `#n` o rotar dependieran del
estado real, lo revelarían ellos (D2-6).

**Petición nueva durante la pausa propia (D-234).** Nace `active` y arranca; lo que estaba en pausa sigue
en pausa. La admisión **no lee** `paused_at`. La UI sigue mostrando «Resume all» mientras `paused_at` esté
puesto; volver a pulsar «Pause all» en ese estado no existe en la UI y en la API es un no-op (§6).

**Diferidas.** Un item `deferred` de un lote es trabajo pedido antes de pausar, así que sigue en pausa: el
drenador **salta** a los usuarios con `paused_at` puesto. «Resume all» **despierta al drenador** con la
misma señal por evento de la enmienda M14 de ADR-0005 §5.7, para que sus diferidas no esperen al sondeo
(R-L5).

**Textos de espera honestos (U10) [P]**, en el idioma de la app. Precedencia de arriba abajo:

| `queue_wait` | Cuándo | Texto propuesto |
|---|---|---|
| `paused_by_you` | su solicitud está `paused` (también con el job en curso, D-233) | «Paused by you» |
| `paused_by_admin` | `admin_paused_at` puesto | «Downloads are paused by the administrator» |
| `slowed_down` (activo) / `one_at_a_time` (recuperación) | freno activo o en recuperación; dos valores para que el cliente elija el texto (decisión del orquestador, 2026-10-21, tras la comprobación de la spec) | «Downloads are paused for a few minutes so YouTube doesn't block this server» (activo) / «Downloading one at a time for a while» (recuperación) |
| `your_limit` | el usuario ya tiene `max_concurrent_jobs_per_user` en curso | «You already have the maximum downloads running at once» |
| `waiting_turn` | resto | «Waiting for other downloads on this server» |
| `deferred` | item diferido | «Will be requested as yours finish» |

Ninguno cuantifica ni identifica a otros usuarios (ADR-0005 §5.8), y `slowed_down` no dice el motivo
del freno (el motivo es del administrador, §4.2).

### 2. Persistencia: todo el estado de planificación vive en PostgreSQL [A]

El ritmo, el freno, la pausa global y el tope de instancia son invariantes **globales**; el Gate exige
`1 × N` y `N × 1`. Se resuelve T1 con la opción (a) del descubrimiento: **función `SECURITY DEFINER`**.

#### 2.1 Esquema (migración **0035**, la primera libre; 0033/0034 están congeladas)

```sql
-- Fila única de instancia. Sin datos de usuario (sólo ids de job, §4.2).
CREATE TABLE public.acquisition_scheduler (
  id                     smallint PRIMARY KEY CHECK (id = 1),
  -- configuración (la escribe la migración; M24c le pone endpoint)
  max_parallel_jobs      int  NOT NULL DEFAULT 2,      -- [D-230]
  per_user_slot_share    numeric NOT NULL DEFAULT 0.5, -- [D-83] => tope 1 con 2 slots
  start_interval_ms      int  NOT NULL DEFAULT 20000,  -- [D-230] ~20 s
  start_jitter           numeric NOT NULL DEFAULT 0.25,-- [D-230] ±25 %
  admin_priority_max_share numeric NOT NULL DEFAULT 0.5, -- [D-231]
  max_queue_wait_s       int  NOT NULL DEFAULT 21600,  -- [D-231] 6 h
  claim_scan_limit       int  NOT NULL DEFAULT 16,     -- [D-83]
  brake_clean_to_recover int  NOT NULL DEFAULT 20,     -- [D-230]
  brake_base_s           int  NOT NULL DEFAULT 300,    -- [D-232]
  brake_bot_base_s       int  NOT NULL DEFAULT 1800,   -- [D-232]
  brake_max_s            int  NOT NULL DEFAULT 3600,   -- [D-232]
  brake_recovery_interval_factor numeric NOT NULL DEFAULT 2, -- [D-232]
  unavailable_streak_to_brake int NOT NULL DEFAULT 3,  -- [D-232]
  unavailable_streak_min_users int NOT NULL DEFAULT 2, -- [A] A-H2
  brake_decay_s          int  NOT NULL DEFAULT 3600,   -- D-236: 1 h tras el fin del freno sin señales => escalada a 0 (D2-4)
  -- estado de ejecución (sólo lo escriben las funciones de §2.3 y §2.4)
  next_start_not_before  timestamptz NULL,             -- ritmo: sorteo único, persistido
  brake_level            int NOT NULL DEFAULT 0,       -- 0 = normal
  brake_until            timestamptz NULL,             -- fin del último freno; NO se borra al recuperar (§4.2)
  brake_reason           text NULL CHECK (brake_reason IN ('rate_limited','bot_check','unavailable_streak')),
  clean_since_brake      int NOT NULL DEFAULT 0,
  last_signal_at         timestamptz NULL,             -- última señal de bloqueo, para el olvido
  brake_signal_jobs      uuid[] NOT NULL DEFAULT '{}', -- D2-5: jobs distintos que han escalado desde nivel 0; acotado (§4.2)
  unavailable_streak_jobs uuid[] NOT NULL DEFAULT '{}',-- ids de job de la racha, acotado al umbral
  -- pausa global (M24c pone el endpoint)
  admin_paused_at        timestamptz NULL
);
INSERT INTO public.acquisition_scheduler (id) VALUES (1);

-- Por usuario. Privado; cae con la cuenta. Sin `weight`: no tiene escritor (R-L7, code-style).
CREATE TABLE public.user_scheduler_state (
  user_id        uuid PRIMARY KEY REFERENCES public.app_user(id) ON DELETE CASCADE,
  virtual_time   double precision NOT NULL DEFAULT 0,
  was_active     boolean NOT NULL DEFAULT false,   -- anclaje perezoso, §3.3
  claims_charged bigint NOT NULL DEFAULT 0,        -- contador agregado para I6
  paused_at      timestamptz NULL                  -- pausa propia (D-229)
);

ALTER TABLE public.job_requester
  ADD COLUMN eff_local_rank      int NOT NULL DEFAULT -1,
  ADD COLUMN eff_bulk_created_at timestamptz NULL,
  ADD COLUMN eff_bulk_id         uuid NULL,
  ADD COLUMN loose_requested_at  timestamptz NULL;     -- D-228, §5.2
CREATE INDEX ix_job_requester_head ON public.job_requester
  (user_id, state, eff_local_rank, eff_bulk_created_at DESC NULLS LAST, eff_bulk_id NULLS FIRST, requested_at);

ALTER TABLE public.bulk_download_request ADD COLUMN revision bigint NOT NULL DEFAULT 0;

-- Un informe al planificador por intento (A-H1). Técnico: el worker ya lee job_attempt.
ALTER TABLE public.job_attempt ADD COLUMN scheduler_outcome text NULL
  CHECK (scheduler_outcome IN ('clean','rate_limited','bot_check','unavailable','neutral'));
```

- **Fila `user_scheduler_state` obligatoria (R-L7, X4).** Mismo patrón que 0033 (`:56-68`, `:149-158`):
  disparador `AFTER INSERT ON app_user` `SECURITY DEFINER` creado **antes** del relleno, y relleno en la
  migración. Las funciones no crean filas que falten: si falta una, es un defecto de migración y la
  reclamación aborta con un error fijo (§2.3). El arnés lo afirma como invariante (§8).
- Relleno de `eff_*` y `loose_requested_at`: `loose_requested_at = requested_at` si
  `origin IN ('play_confirm','explicit_download')`; `eff_*` = derivación de §5.2.
- **Permisos de las tablas nuevas.** `melora_app`: `SELECT` sobre ambas tablas; `UPDATE (paused_at)`
  columna a columna sobre `user_scheduler_state`; `DELETE` sobre `user_scheduler_state` (como 0033 `:169`,
  para M24a). `melora_worker`: **nada** sobre las tablas nuevas; sólo `EXECUTE` sobre las tres funciones
  de §2.2.
- **Permisos de `melora_worker` sobre las tablas de jobs: `UPDATE` por columnas (D2-2).** La de tabla
  entera de `0016:368-369` dejaba al worker reescribir las ataduras de A-H1. La migración hace
  `REVOKE INSERT, UPDATE ON job_attempt` y `REVOKE UPDATE ON acquisition_job` (de tabla) y concede sólo:

  | Tabla | `UPDATE` concedido | Lo que **no** puede escribir |
  |---|---|---|
  | `acquisition_job` | `state, phase, attempts, lease_recoveries, next_attempt_at, failure_class, failure_reason, resulting_asset_id, terminal_at, bytes_done, bytes_total, progress_updated_at` | `locked_by`, `lease_expires_at` (sólo las funciones de §2.2 y el disparador de abajo), `first_eligible_at`, `admin_priority`, `cancel_requested`, `track_id`, `variant_key`, `id` |
  | `job_attempt` | `ended_at, error_class, error_detail, bytes_done, source_ref` | `scheduler_outcome`, `started_at`, `attempt_no`, `job_id`, `worker_id`, `id` |

  Conserva `SELECT` en ambas (pierde `INSERT` en `job_attempt`: el intento lo crea la reclamación, §2.3).
  Un `REVOKE` de tabla **sí** retira también los privilegios de columna (al revés no), así que el orden es
  obligatorio: **primero** los `REVOKE … ON TABLE` y **después** los `GRANT UPDATE (cols…)`; al revés el
  worker se quedaría sin poder escribir nada (revisión D2, B1). La migración comprueba al final con
  `has_column_privilege` las dos cosas: que ninguna columna de la segunda columna de la tabla queda
  escribible y que todas las concedidas sí lo son.
- **Disparador que suelta la lease (D2-2).** Todos los `_MARK_*` y las dos vueltas a cola escriben hoy
  `locked_by = NULL, lease_expires_at = NULL`; sin privilegio sobre esas columnas fallarían enteras. Se
  quitan esas dos asignaciones de las sentencias del worker y las pone un disparador
  `BEFORE UPDATE OF state ON acquisition_job FOR EACH ROW WHEN (NEW.state NOT IN
  ('downloading','validating'))` que hace `NEW.locked_by := NULL; NEW.lease_expires_at := NULL`. No es
  `SECURITY DEFINER` ni lo necesita: PostgreSQL comprueba el privilegio de columna sobre las columnas de la
  lista `SET`, no sobre lo que un disparador `BEFORE` cambia en `NEW`. Así el significado de hoy no cambia
  (fuera de `downloading`/`validating` no hay lease) y las pruebas que afirman `locked_by IS NULL` tras el
  cierre siguen valiendo; la pieza que lo implemente las lista igualmente. `melora-api` sigue escribiendo
  `locked_by = NULL` en «Try again» con su rol, sin efecto distinto. Alternativa descartada: dejar
  `locked_by` viejo en jobs terminados; funcionaría (el informe exige lease viva y la reclamación los
  sobrescribe) pero cambia lo que leen el reaper, M24c y las pruebas.
- **Intento cerrado = definitivo (D2-2) [A].** El `UPDATE` por columnas no impide que el worker reabra un
  intento (`ended_at = NULL`) o reescriba el `error_class` de uno viejo, y la exclusión de la racha de
  §4.2 lee ese historial. Disparador `BEFORE UPDATE ON job_attempt FOR EACH ROW WHEN (OLD.ended_at IS NOT
  NULL)` → `RAISE` con mensaje constante (`MLR03`). Ninguna escritura legítima toca un intento cerrado:
  el informe va antes del cierre (§2.4), `source_ref` se escribe con el intento abierto (§7), y los dos
  cierres filtran `ended_at IS NULL` (§2.4, §7). Lo que sigue pudiendo hacer un worker comprometido es
  escribir resultado falso en **cualquier** intento abierto (el privilegio por columnas no distingue
  filas, D3-A4; ver el docstring de 0038) o mover `state` de jobs ajenos: denegación de
  servicio, fuera del modelo como en §2.7; lo que ya no puede es fabricar las ataduras del informe
  (`locked_by`, lease, `attempt_no`, `started_at`, `scheduler_outcome`).
- `user_scheduler_state` referencia `app_user` ⇒ **va al `TRUNCATE` de
  `tests/integration/test_owner_bootstrap.py`** (`.claude/rules/server.md`).
- Enums de dominio con tupla **literal** con nombre para la prueba de arquitectura: `_BRAKE_REASONS` y
  `_SCHEDULER_OUTCOMES`. `FailureClass` no cambia (§4.1).
- **Disparador de `paused_at`** (definer, patrón 0034): `CONSTRAINT TRIGGER … AFTER UPDATE ON
  user_scheduler_state DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN (OLD.paused_at IS DISTINCT FROM
  NEW.paused_at)` → `melora_bump_download_version(NEW.user_id)`. **Tiene que ser diferido**, como los de
  0033/0034: uno inmediato tomaría la clave 10 en mitad de la transacción, que es justo la inversión de
  orden de R-H1 (§2.5). El cobro de `V_u` no dispara (por eso el `WHEN`).

#### 2.2 Funciones (migración **0036**), plantilla de 0033/0034

Las tres: propiedad de `melora_owner`, `SECURITY DEFINER`, `SET search_path = pg_catalog, pg_temp`,
`SET lock_timeout = '5s'` (como `0033:76`), tablas cualificadas `public.`, `REVOKE ALL ON FUNCTION … FROM
PUBLIC` y después `GRANT EXECUTE … TO melora_worker` (y a nadie más). La migración **comprueba** que el
propietario efectivo no es `rolsuper` y aborta si lo es (X5): hoy no lo es, pero una función definer de
un superusuario sería una escalada si un despliegue ajeno aprovisiona los roles de otra forma.

**`RAISE` sin datos (X6).** Todos los `RAISE` de las funciones llevan un mensaje **constante** y un
`ERRCODE` propio; nunca interpolan argumentos (`p_worker_id`, `p_outcome`) ni valores de filas.

| Función | Devuelve | Lo que **no** devuelve |
|---|---|---|
| `melora_claim_jobs(p_worker_id text, p_max int, p_lease_ttl interval)` | `TABLE(job_id uuid, track_id uuid, variant_key text, attempts int, attempt_no int, retry_after_ms int)` | ningún `user_id`, `bulk_id`, `V_u` ni recuento de solicitantes |
| `melora_scheduler_report(p_worker_id text, p_job_id uuid, p_attempt_no int, p_outcome text)` | `text`: evento de salud para el admin, o `NULL` (§4.2) | ningún dato de usuario |
| `melora_renew_lease(p_worker_id text, p_job_id uuid, p_attempt_no int, p_lease_ttl interval)` | `boolean`: `true` si renovó, `false` si el intento ya no es suyo (D2-2) | nada más |

`attempts` y `attempt_no` son técnicos (el worker ya lee `acquisition_job` y `job_attempt`, `0016:368-369`).
`retry_after_ms` es de instancia.

**Validación de argumentos (A-H6)** — al principio, antes de tomar ninguna clave ni fila:
- `p_worker_id`: no nulo, longitud 1-128; si no, `RAISE` (`22023`).
- `p_max`: `RAISE` si es nulo o `< 1` o `> 64` (cota dura); dentro, se **recorta** a `cap` (abajo). El
  worker no puede leer `max_parallel_jobs` (no tiene `SELECT`), así que rechazar un valor por encima del
  tope de instancia sería un error que no puede evitar; recortar cumple el rango [1, `max_parallel_jobs`]
  sin eso.
- `p_lease_ttl`: entre `1 s` y `1 h` (el arnés usa 2 s, §8); si no, `RAISE`.
- `p_job_id` no nulo y `p_attempt_no ≥ 1` (informe y latido).

**`melora_renew_lease` (D2-2).** El latido necesita escribir `lease_expires_at`, que el worker ya no puede
escribir (§2.1). La función bloquea la fila del job y escribe `lease_expires_at = clock_timestamp() +
p_lease_ttl` **sólo si** `state IN ('downloading','validating')`, `locked_by = p_worker_id` **y** existe
el intento `job_attempt(job_id = p_job_id, attempt_no = p_attempt_no, worker_id = p_worker_id, ended_at IS
NULL)`. Si no, devuelve `false` sin escribir y el worker lo trata como hoy el *fencing* con 0 filas: ha
perdido el job. Atarla a `attempt_no` impide que el slot viejo de un proceso alargue la lease del intento
nuevo de otro slot con el mismo `worker_id` (D2-1). No renueva leases ya vencidas de forma distinta a hoy:
mientras el reaper no haya recuperado el job, una lease vencida se puede renovar, como con
`_RENEW_LEASE_SQL`. Orden de bloqueo: job → `job_attempt` (§2.5).

**Centinela (R-L9).** Una regla: `melora_claim_jobs` devuelve **o bien** de 1 a `p_max` filas de
reclamación (`job_id` no nulo, `retry_after_ms` nulo), **o bien** exactamente una fila centinela
(`job_id` y demás nulos, `retry_after_ms` = cuánto esperar, o `NULL` = «sin hueco o sin trabajo, vuelve
al sondeo»). Nunca mezcla las dos. Con `RETURNS TABLE` las columnas son parámetros `OUT`: se asignan y se
emite `RETURN NEXT;` sin argumentos.

#### 2.3 `melora_claim_jobs`: una transacción corta, ritmo y freno dentro [A]

```sql
BEGIN  -- cuerpo esquemático; corre en la transacción de quien llama
  -- validación de argumentos (§2.2)
  PERFORM pg_catalog.pg_advisory_xact_lock(4, 0);                 -- ADR-0005 §5.9
  SELECT * INTO s FROM public.acquisition_scheduler WHERE id = 1 FOR UPDATE;
  t := pg_catalog.clock_timestamp();                              -- reloj de la base (§2.6)
  -- 0. olvido perezoso de la escalada (§4.2), persistido
  -- 1. pausas de instancia → centinela
  IF s.admin_paused_at IS NOT NULL THEN <centinela NULL>; RETURN; END IF;
  IF s.brake_until > t THEN <centinela ms(s.brake_until - t)>; RETURN; END IF;
  cap := CASE WHEN s.brake_level > 0 THEN 1 ELSE s.max_parallel_jobs END;
  lim := least(p_max, cap);
  -- 2. anclaje perezoso y renormalización (§3.3): filas uss con FOR UPDATE SKIP LOCKED (D2-3)
  LOOP
    EXIT WHEN claimed >= lim OR skipped >= s.claim_scan_limit;
    IF s.next_start_not_before > t THEN retry := ms(s.next_start_not_before - t); EXIT; END IF;
    in_flight := count(*) FROM public.acquisition_job WHERE state IN ('downloading','validating');
    EXIT WHEN in_flight >= cap;
    (elegido, portador) := selección §3.4 (excluye E_jobs y E_users, §3.4);
    EXIT WHEN elegido IS NULL;
    BEGIN  -- sub-bloque = subtransacción: si falla, se deshace SÓLO esta iteración
      -- (a) instantánea única de solicitantes (R-M1), en orden y sin esperar
      payers := ARRAY(SELECT user_id FROM public.job_requester
                       WHERE job_id = elegido AND state = 'active'
                       ORDER BY user_id FOR SHARE NOWAIT);
      IF cardinality(payers) = 0 THEN RAISE SQLSTATE 'MLR01'; END IF;
      -- (b) filas uss de ESA instantánea, bloqueadas antes que el job (R-H1)
      PERFORM 1 FROM public.user_scheduler_state WHERE user_id = ANY(payers)
        ORDER BY user_id FOR UPDATE NOWAIT;
      GET DIAGNOSTICS n = ROW_COUNT;
      IF n <> cardinality(payers) THEN RAISE 'scheduler state missing' USING ERRCODE = 'MLR09'; END IF;
      -- (c) el job, sin esperar; condición completa
      PERFORM 1 FROM public.acquisition_job WHERE id = elegido FOR UPDATE NOWAIT;
      UPDATE public.acquisition_job SET state='downloading', phase='probing', locked_by=p_worker_id,
             lease_expires_at = t + p_lease_ttl
       WHERE id = elegido AND state = 'queued' AND (next_attempt_at IS NULL OR next_attempt_at <= t)
         AND EXISTS (SELECT 1 FROM public.job_requester WHERE job_id = elegido AND state = 'active')
       RETURNING … INTO r;
      IF NOT FOUND THEN RAISE SQLSTATE 'MLR01'; END IF;               -- carrera perdida: sin cobro
      -- (d) cobro a la instantánea, sobre filas ya bloqueadas en (b). Un job elegido por la reserva
      --     admin no cobra a nadie (ADR-0005 §5.2 paso 1; decisión del orquestador, 2026-10-21): se
      --     salta este UPDATE. En M15 no ocurre, porque `admin_priority` no tiene escritor hasta M24c.
      IF NOT elegido_por_reserva THEN
        UPDATE public.user_scheduler_state SET virtual_time = virtual_time + 1,
               claims_charged = claims_charged + 1
         WHERE user_id = ANY(payers);
      END IF;
      -- (e) el intento, en la MISMA transacción (R-H2)
      INSERT INTO public.job_attempt (id, job_id, attempt_no, worker_id, started_at)
      SELECT gen_random_uuid(), elegido, COALESCE(MAX(attempt_no), 0) + 1, p_worker_id, t
        FROM public.job_attempt WHERE job_id = elegido
      RETURNING attempt_no INTO a_no;
      -- (f) ritmo: un único sorteo, persistido
      f := CASE WHEN s.brake_level > 0 THEN s.brake_recovery_interval_factor ELSE 1 END;
      s.next_start_not_before := t + s.start_interval_ms * f * (1 + s.start_jitter*(2*random()-1)) ms;
      UPDATE public.acquisition_scheduler SET next_start_not_before = s.next_start_not_before WHERE id = 1;
    EXCEPTION WHEN lock_not_available OR SQLSTATE 'MLR01' THEN
      IF portador IS NULL THEN E_jobs := E_jobs || elegido;          -- paso 1 (reserva admin)
      ELSE E_users := E_users || portador; END IF;                    -- pasos 2-3 (D2-9)
      skipped := skipped + 1; CONTINUE;
    END;
    <asignar columnas OUT con r y a_no>; RETURN NEXT;     -- FUERA del sub-bloque
    claimed := claimed + 1;
  END LOOP;
  IF claimed = 0 THEN <centinela retry>; END IF;
  RETURN;
END
```

Puntos que el esquema fija y la implementación no puede cambiar:
- **Cobrar sólo lo reclamado.** Las filas uss se **bloquean** antes del job (orden de §2.5) pero se
  **escriben** después de que el `UPDATE` del job devuelva fila. Lo que evita el interbloqueo es el orden en
  que se *adquieren* los bloqueos; el cobro escribe filas que ya se tienen. Una carrera perdida (un
  `cancel` de `melora-api` no toma la clave 4) sale por `MLR01` y no cobra.
- **`RETURN NEXT` fuera del sub-bloque**: en PL/pgSQL una fila emitida no se retira al revertir la
  subtransacción.
- **`AND EXISTS(active)`** (R-M1) es redundante con el `FOR SHARE` de (a) —esas filas no pueden dejar de
  ser `active` mientras están compartidas— y se mantiene como defensa.
- **I6 respecto a la instantánea (R-M1):** cobra exactamente a `payers`, el conjunto materializado en (a)
  bajo `FOR SHARE`. Un usuario que pase a `active` después de (a) no paga esta reclamación; uno que
  intente pausar espera a que confirme y sí paga. Ninguno de los dos casos es un doble cobro. Un job de la
  reserva admin no cobra a nadie, así que I6 los excluye del recuento (no hay ninguno en M15).
- **Una pista por llamada en producción.** Con `start_interval_ms > 0`, tras el primer arranque
  `next_start_not_before > t` y el bucle sale: el lote de slots de ADR-0005 §5.9(c) sólo se ejerce con
  intervalo 0 (el Gate).
- **`max_parallel_jobs` es de instancia**, contado en la base (`in_flight`), no `slots × procesos`.
  Enmienda ADR-0005 §13 primer punto.
- El sondeo de 5 s (`acquisition/settings.py:97`) sigue; `LISTEN` es opcional (T3).

#### 2.4 `melora_scheduler_report(p_worker_id, p_job_id, p_attempt_no, p_outcome)`: atado al job, a la lease y al intento [A] (A-H1, D2-1)

El worker la llama como **primera sentencia** de la transacción en que cierra el intento. `p_outcome` ∈
`_SCHEDULER_OUTCOMES`. Pasos, en este orden de bloqueo:

1. Validación: `p_worker_id` como en §2.2, `p_job_id` no nulo, `p_attempt_no ≥ 1`, `p_outcome` en la
   lista; si no, `RAISE`.
2. `SELECT … FROM acquisition_scheduler WHERE id = 1 FOR UPDATE` (no toma la clave 4).
3. `SELECT … FROM acquisition_job WHERE id = p_job_id FOR UPDATE`; **`RAISE` (`MLR02`) salvo que**
   `state IN ('downloading','validating')` **y** `locked_by = p_worker_id` **y**
   `lease_expires_at > clock_timestamp()`.
4. El intento: `job_attempt` con `job_id = p_job_id` **y `attempt_no = p_attempt_no` y
   `worker_id = p_worker_id` y `ended_at IS NULL`**, `FOR UPDATE`. Si no existe o su `scheduler_outcome`
   ya no es nulo, `RAISE` (`MLR02`): **un informe por intento**, y un informe repetido no escala dos veces.
   **Por qué `p_attempt_no` (D2-1):** con varios slots por proceso todos comparten `worker_id`. Si la lease
   del slot viejo vence, el reaper reencola y otro slot del mismo proceso reclama el job (intento `n+1`), el
   paso 3 aceptaría al slot viejo y «el intento abierto de mayor `attempt_no`» sería el del slot nuevo:
   gastaría su informe y lo cerraría con su resultado, y el intento nuevo quedaría abierto para siempre.
   Con `attempt_no = p_attempt_no` el slot viejo (que trae `n`) no encuentra su intento abierto (el reaper
   lo cerró) y recibe `MLR02`.
5. `scheduler_outcome := p_outcome` y efectos de §4.2. Devuelve el evento de salud o `NULL`.

El worker trata `MLR02` igual que hoy el *fencing* con 0 filas (H-4 de M13): ha perdido el intento, no
publica nada y no reintenta el informe. Un `ROLLBACK` posterior deshace también la marca, así que un
informe que no llegó a confirmarse se puede repetir en otra transacción sin escalar dos veces.

**Sentencias de cierre, con la misma condición (D2-1).** `_FINISH_JOB_ATTEMPT_SQL` ya filtra por
`(job_id, attempt_no)`; gana `AND worker_id = :worker_id AND ended_at IS NULL`. Las transiciones del job
(`_MARK_AVAILABLE_SQL`, `_MARK_FAILED_BY_WORKER_SQL`, `_MARK_CANCELLED_SQL`, la vuelta a cola de
`store.py:461-469`, `_SET_PHASE_SQL`), que hoy sólo exigen `locked_by = :worker_id AND state =
'downloading'`, ganan `AND EXISTS (SELECT 1 FROM job_attempt WHERE job_id = :job_id AND attempt_no =
:attempt_no AND ended_at IS NULL)`: `locked_by` ya no distingue slots del mismo proceso. Todas pierden
`locked_by = NULL, lease_expires_at = NULL` (§2.1, disparador). El reaper, que no tiene slot, lleva el
`attempt_no` que encontró vencido: su vuelta a cola (`store.py:507-516`), `_MARK_FAILED_BY_REAPER_SQL` y
su cierre de intentos (`worker.py:663-668`) exigen `state IN ('downloading','validating') AND
lease_expires_at < now()` en el job y `attempt_no = :attempt_no AND ended_at IS NULL` en el intento, para
no cerrar un intento recién reclamado. El reaper selecciona por `state` y `lease_expires_at < now()`,
nunca por `locked_by IS NOT NULL`.

**Transacción del cierre (A-H3).** Entre el informe y el `COMMIT` sólo hay sentencias SQL (transición
del job, cierre del intento). Toda E/S de ficheros —publicar el recurso, borrar el temporal— va **antes**
del `BEGIN` o **después** del `COMMIT`. El reaper no informa (un intento recuperado es neutro).

#### 2.5 Orden total de bloqueos (R-H1) [A]

```
clave 4 → fila acquisition_scheduler → filas job_requester → filas user_scheduler_state
        → fila acquisition_job → fila job_attempt → clave 10 (al confirmar)
```

`job_requester` tiene sitio propio porque la instantánea de R-M1 la bloquea (`FOR SHARE`) antes de cobrar,
y la pausa la escribe: sin él, reclamación (`job_requester` → uss) y pausa (uss → `job_requester`) forman
un ciclo. Dentro de un mismo tipo de fila el orden es por clave (`user_id` para uss y para las solicitudes de
un job; `job_id` para las solicitudes de un usuario).

**El orden obliga a quien espera.** Un bloqueo que se toma con `NOWAIT` o `SKIP LOCKED` no espera nunca y
por tanto no puede cerrar un ciclo, aunque se tome fuera de orden. Es el caso del anclaje (D2-3).

| Transacción | Lo que **debe** tomar, en orden (contrato para la implementación; no medido en el código actual) |
|---|---|
| reclamación | clave 4 → planificador → **anclaje: uss (`FOR UPDATE SKIP LOCKED`, fuera de orden, sin esperar, D2-3)** → solicitudes del job (`FOR SHARE NOWAIT`) → uss (`FOR UPDATE NOWAIT`) → job (`NOWAIT`) → `job_attempt` (nueva) → clave 10 al confirmar |
| informe + cierre | planificador → job → `job_attempt` → clave 10 al confirmar |
| latido (`melora_renew_lease`) | job → `job_attempt` (lectura) |
| pausa / reanudar | clave 5 → **sus** solicitudes (`SELECT … ORDER BY job_id FOR UPDATE`, luego `UPDATE`) → **su** fila uss (`paused_at`) → clave 10 al confirmar (disparadores diferidos, §2.1) |
| rotación | clave 5 → items del lote → solicitudes (`eff_*`) → lote (`revision`) → clave 10 al confirmar |
| admisión, cancelación (`melora-api`) | clave 5 → solicitudes → job → clave 10 al confirmar |

**Por qué la reclamación no puede interbloquearse.** Todos sus bloqueos de fila son `NOWAIT` o `SKIP
LOCKED`: una fila ocupada no se espera; en el bucle el candidato se salta y la iteración se revierte, y en
el anclaje ese usuario no se re-ancla en esta llamada. Así que la reclamación sólo **espera** en tres
sitios: la clave 4 (que sólo toman reclamaciones), la fila del planificador (que sólo toman reclamaciones e
informes, y el informe no tiene nada antes) y la clave 10 al confirmar (cuyos poseedores, en su fase de
confirmación, sólo actualizan `user_download_version`, que la reclamación no toca). Ningún poseedor de lo
que la reclamación espera puede estar esperando algo que ella tenga. Que el anclaje tenga una fila uss
cuando una pausa la pide sólo hace que la pausa espere a que la reclamación confirme, que es lo mismo que ya
pasa con el `FOR SHARE` de las solicitudes. Además, no esperar filas mientras se tiene la clave 4 es lo que
pide A-H3: la clave 4 se retiene milisegundos.

**Pausa contra reclamación**, el caso de R-H1: si la reclamación tiene `FOR SHARE` sobre la solicitud
`(J,u)`, la pausa de `u` espera a que confirme; la reclamación no espera a la pausa (su `uss(u)` aún está
libre, porque la pausa la toma después de **todas** sus solicitudes). Si la pausa ya tiene `(J,u)`, la
reclamación salta `J`.

**Respaldo (R-M4).** El worker trata `55P03` (`lock_not_available`, de `lock_timeout` sobre la clave 4, la
fila del planificador o la clave 10) y `40P01` (`deadlock_detected`) como **«vacío, reintentar tras el
sondeo»**: no es un fallo del worker, no cuenta como intento y no se registra como error. `MLR09` (falta
una fila uss) sí es un error y se registra.

#### 2.6 Reloj: manda el de la base (R-M5) [A]

Toda marca de tiempo que la base compara la escribe la base:
- `lease_expires_at`: en la reclamación (`t + p_lease_ttl`), en la renovación (`melora_renew_lease`:
  `clock_timestamp() + p_lease_ttl`, §2.2; sustituye a `_RENEW_LEASE_SQL`) y en la comparación del reaper
  (`< now()`);
- `next_attempt_at` al volver a cola: `now() + make_interval(secs => :backoff_s)`; `compute_backoff`
  sigue calculando **segundos** en Python;
- `terminal_at` de `_MARK_*` y `ended_at` de `_FINISH_JOB_ATTEMPT_SQL`: `now()`;
- `job_attempt.started_at`: el `t` de la reclamación.

El parámetro `clock` deja de llegar a esas sentencias. **Pruebas:** las que hoy inyectan un reloj para
forzar el vencimiento de una lease o el fin de un backoff pasan a fijar la columna en la fixture
(`UPDATE … SET lease_expires_at = now() - interval '1 s'`, con el rol del propietario, que el worker ya no
puede) o a usar intervalos reales cortos; las de funciones puras (`compute_backoff`) no cambian. La pieza
que lo implemente lista esas pruebas antes de tocarlas.

#### 2.7 Tiempos máximos de `melora_worker` (A-H3) [A]

- `idle_in_transaction_session_timeout = '10s'` y `statement_timeout = '30s'` para `melora_worker`.
- **Dónde:** `ALTER ROLE <worker> SET …` necesita superusuario o `CREATEROLE`, y `melora_owner` no
  tiene ninguno (Context), así que **no puede ir en una migración**. Va en
  `docker/postgres-init/01-init-roles.sh` (superusuario, re-ejecutable), con la orden equivalente
  documentada en `MeloraServer/README.md` para volúmenes ya creados, **y** en las opciones de conexión del
  motor del worker (`server_settings`), que cubren los despliegues existentes sin acción del operador.
- **Qué protege:** un defecto del worker que deje una transacción abierta con la clave 4. **Qué no:** un
  worker comprometido puede anular los dos ajustes en su sesión; pero ese worker ya puede dejar de
  descargar, así que la denegación de servicio por worker comprometido queda fuera del modelo.
- La reclamación va en su propia transacción: `BEGIN; SELECT * FROM melora_claim_jobs(…); COMMIT;` y
  sólo después se reparten los jobs a los slots.

### 3. Lo que ya decidió ADR-0005 y cómo queda dentro de la función

#### 3.1 Valores [D]

| Ajuste | Valor | Fuente |
|---|---|---|
| `max_parallel_jobs` | 2 | D-230 |
| `max_concurrent_jobs_per_user` | derivado: `max(1, floor(cap × 0,5))` = 1 | D-230, D-83 |
| ritmo | ~20 s ±25 % entre arranques cualesquiera | D-230 |
| freno | pausa total y luego 1 a la vez hasta ~20 limpias; lo que ya descarga termina | D-230, D-235 |
| `admin_priority_max_share` | 50 % | D-231 |
| `max_queue_wait` | 6 h | D-231 |
| `fairness_cost_model` | `job_count` (coste 1). **El modelo `bytes` sale del alcance**; sin `weight` | D-231 |
| `max_active_requests_per_user` | sin cuota (`None`, `acquisition/settings.py:43`) | D-231 |
| `per_user_slot_share` 50 %, `claim_scan_limit` 16, `lock_timeout` 5 s | | D-83 |
| `brake_base_s` 300, `brake_bot_base_s` 1800, `brake_max_s` 3600, factor 2, racha 3 | se miden en el paquete | D-232 |
| `unavailable_streak_min_users` 2 | | A-H2 (D1) |
| `brake_decay_s` 3600 | aprobado (D-236); cuenta desde el fin del freno (D2-4) | owner |
| Techo de CPU del `worker` en compose | red de seguridad, valor a medir | D-230 |

#### 3.2 Paso 1 (reserva admin) y pausa global: en el algoritmo, sin UI [A]

T8: se implementan en M15 dentro de la función (`admin_priority` existe, `0016:140`), probados con
SQL de fixture. Endpoint y pantalla en M24c.

#### 3.3 Anclaje perezoso: resuelve T7 (orden de claves) [A]

`advisory-lock-keys.md:17` (regla 5, ascendente) contradice ADR-0005 §5.9(b). **Se resuelve haciendo que
ninguna transacción tome 4 y 5.** El anclaje de ADR-0005 §5.4 se hace **en la propia reclamación**, bajo la
clave 4. Al empezar, `melora_claim_jobs` calcula

**`A` = usuarios con al menos una solicitud `active` sobre un job en `queued`, `downloading` o
`validating`**, sin mirar `next_attempt_at` ni el tope por usuario (R-M2): un usuario cuyo único job está
en backoff, o que está en su tope, sigue «presente» y no debe re-anclarse al volver. Y:
- para `u ∈ A` con `was_active = false`: `V_u := max(V_u, min{V_v : v ∈ A, was_active(v)})` (si no hay
  ninguno previo, se deja), y `was_active := true`;
- para `u ∉ A` con `was_active = true`: `was_active := false`;
- si `A = ∅`: renormalización (`V -= min V`), sólo si `min V > 0`.

**Las filas uss que el anclaje escribe se toman con `FOR UPDATE SKIP LOCKED` (D2-3).** El anclaje corre con
la clave 4 y antes de las solicitudes, así que esperar una fila uss aquí invertiría el orden de §2.5 y
retendría la clave 4. Una fila ocupada (normalmente por una pausa o reanudación de ese usuario en curso) se
salta: **ese usuario no se re-ancla en esta llamada** y lo hará la siguiente. No hay efecto en el cobro:
si su fila está ocupada, el paso (b) de §2.3 tampoco la consigue (`NOWAIT`) y el usuario no paga ni es
servido en esta llamada. La renormalización, que toca todas las filas, sólo se hace si las consigue
**todas**; si se salta alguna, no se renormaliza esa vez (es higiene, abajo).

**La renormalización casi nunca se dispara (R-L6)**, y conviene decirlo: sólo con `A = ∅`, es decir, con
la instancia sin ninguna solicitud activa pendiente o en curso en el momento de un sondeo. En una instancia
con cola permanente no ocurre nunca y `V_u` crece sin límite; con coste 1 por reclamación, `double
precision` es exacto hasta 2^53 cobros, así que es higiene, no corrección.

Por qué equivale (I8): un usuario que sale de `A` sólo gana si alguien es servido mientras está fuera; y
cualquier servicio pasa por una reclamación, que lo marca `was_active = false`, así que al volver se le
re-ancla. La pausa propia lo saca de `A` (sus solicitudes pasan a `paused`), y reanudar lo devuelve. Un
re-anclaje aplazado por `SKIP LOCKED` sólo se retrasa hasta la siguiente reclamación, y mientras tanto ese
usuario no puede ser servido (su fila sigue ocupada o la toma la siguiente llamada, que ya lo ancla).

#### 3.4 Selección dentro de la función [A]

ADR-0005 §5.2 pasos 1-3, con estas precisiones:
1. **Reserva admin** (≤ `admin_priority_max_share · cap`). Es por job, no por cabeza: no tiene portador.
2. **Envejecimiento**: se evalúa sobre la **cabeza** de cada usuario (su primer job reclamable en el orden
   propio de §5.2), no sobre cualquier job suyo. Una cabeza con `first_eligible_at < t - max_queue_wait_s`
   pasa delante. Así un item de lote viejo **no adelanta** a la cabeza `-1` (suelta) del mismo usuario
   (R-L4): el envejecimiento protege a un usuario frente a los demás, no reordena lo suyo.
3. **Cabezas por usuario** (`job_requester.state = 'active'`, orden §5.2), menor `V_u`.

**Exclusión en una llamada (D2-9).** Cuando un candidato falla (`lock_not_available` o `MLR01`):
- si salió de los pasos 2-3, su **portador** (el usuario cuya cabeza era) entra en `E_users` y **se salta
  entero** el resto de la llamada: no presenta su siguiente job;
- si salió del paso 1, el job entra en `E_jobs` y el paso 1 no lo vuelve a elegir.

Esto **sustituye** a la regla de ADR-0005 §5.2.2 («excluir la cabeza debe hacer que ese usuario presente su
siguiente job»). Motivo: con el orden propio de D-227/D-228, presentar el siguiente job adelantaría trabajo
del usuario por delante de su propia cabeza; y si lo que falló fue su fila uss (pausa en curso), cualquier
otro job suyo fallaría igual. El sesgo que ADR-0005 temía se limita a esta llamada: `E_*` no se persiste y
la llamada siguiente (sondeo o reclamación inmediata) vuelve a empezar vacía. Un job que es cabeza de otro
usuario `v` puede volver a elegirse por `v` y, si vuelve a fallar, `v` se salta también; `claim_scan_limit`
lo acota.

**El tope por usuario (`max(1, floor(cap · per_user_slot_share))`) excluye en los tres pasos**, también en
el de envejecidos (X3), salvo la relajación de §5.10. Un job compartido cuenta para el tope de cada uno de
sus solicitantes `active`.

### 4. Freno: señales y clasificación [A]

#### 4.1 Qué dispara el freno

`_classify_failure` (`providers/youtube_music_audio.py:339-354`) sigue devolviendo una `FailureClass`
para el **job**. Además, el adaptador devuelve una **señal de bloqueo** aparte.

**Dónde se busca el texto (X2, D2-7).** Sólo en las líneas de stderr que empiezan por `ERROR:`; todos los
textos de la tabla, **también `HTTP Error NNN:`**, se buscan únicamente dentro de esas líneas. Nunca en el
stderr completo: el título o la descripción del vídeo pueden contener cualquiera de estos textos, incluido
`HTTP Error 429:`.

| Texto | Clase del job (hoy → M15) | Señal al freno |
|---|---|---|
| `HTTP Error 429:`, `HTTP Error 403:` | `RATE_LIMITED` (igual, `:350-351`) | `rate_limited` |
| `HTTP Error 402:` | `UPSTREAM_CHANGED` → **`RATE_LIMITED`** | `rate_limited` (FAQ de yt-dlp) |
| `This content isn't available` (… try again later) | `UPSTREAM_CHANGED` (`:354`) → **`RATE_LIMITED`** | `rate_limited` (wiki de yt-dlp) |
| `Sign in to confirm you're not a bot` | `FORBIDDEN` (igual, `:347`) | `bot_check` |
| `video is unavailable` | `NOT_FOUND` (igual, `:341`) | `unavailable` (candidata a la racha, §4.2) |
| `not available in your country` | `FORBIDDEN` | `neutral` |
| éxito | — | `clean` |
| cualquier otro | igual | `neutral` |

Orden: «content isn't available» se comprueba **antes** que la caída por defecto a `UPSTREAM_CHANGED`.

#### 4.2 Efectos del informe (A-H2, R-M3, D2-4, D2-5, D2-8)

Definiciones, todas bajo la fila del planificador:
- **Freno activo**: `brake_until > t`. **Recuperación**: `brake_level > 0` y `brake_until ≤ t`.
  `brake_until` **no se borra** al recuperar: es la frontera de R-M3.
- **Intento posterior al freno**: `job_attempt.started_at ≥ brake_until` (o `brake_until IS NULL`). Es la
  marca de R-H2 (`started_at` lo escribe la reclamación, §2.3, y el worker no puede reescribirlo, §2.1).
- **Absorbida**: una señal de bloqueo de un intento que **no** es posterior al freno (incluye todo lo que
  llega con el freno activo: lo que ya descargaba y termina, D-235). Una absorbida sólo actualiza
  `last_signal_at`; no escala ni alarga el freno.
- **Job repetido (D2-5)**: `p_job_id ∈ brake_signal_jobs`, es decir, ese job ya dio una señal
  `rate_limited`/`bot_check` no absorbida desde la última vez que la escalada volvió a 0. Cubre el vídeo que
  da 403 siempre y el «Try again» que reinicia sus intentos (`retry_failed_job` no toca la lista).
- **Olvido de la escalada (D-236, D2-4)**: al empezar la reclamación y el informe, si `brake_level > 0`
  **y `brake_until ≤ t`** y `t - greatest(brake_until, last_signal_at) ≥ brake_decay_s`, entonces
  `brake_level := 0`, `clean_since_brake = 0`, `brake_reason = NULL` y `brake_signal_jobs = '{}'`: una
  hora después del fin del freno sin señales, el siguiente freno vuelve a la pausa base. Así una
  recuperación sin tráfico no deja la escalada en alto para siempre, y **nunca se olvida con el freno
  activo**. (La versión de D1 contaba desde `last_signal_at` sin mirar `brake_until`; con la fixture de
  I17 —freno máximo 8 s, olvido 5 s— olvidaba con el freno puesto y se saltaba la recuperación.)

  **Qué cambia con los valores de producción** (`brake_max_s = brake_decay_s = 3600`): el olvido con el
  freno aún activo **no podía ocurrir** —el freno dura como mucho `brake_max_s` desde una señal, y el
  olvido exigía `brake_decay_s` desde la última—, así que la parte que corrige el defecto no cambia nada
  visible. Lo que sí cambia es desde dónde se cuenta la hora: antes desde la última señal, ahora desde el
  fin del freno. En un freno base (5 min) eso es olvidar 5 min más tarde, sin efecto que el usuario note.
  En un freno de duración máxima (1 h, nivel ≥ 5 con `rate_limited`, o ≥ 2 con `bot_check`) la regla vieja
  olvidaba **en el mismo instante** en que el freno acababa, así que la instancia pasaba directamente a
  normal sin la recuperación de 1 slot y el texto «Downloading one at a time for a while» no llegaba a
  verse; con la nueva, tras un freno máximo hay recuperación como tras cualquier otro. Ese caso sí es
  visible, y es el comportamiento que D-230 pide.

| Resultado | Efecto |
|---|---|
| `clean` | `unavailable_streak_jobs = '{}'`; si recuperación **y** intento posterior al freno: `clean_since_brake += 1`, y al llegar a `brake_clean_to_recover` → `brake_level = 0`, `brake_reason = NULL`, `brake_signal_jobs = '{}'` |
| `rate_limited`, `bot_check` | **Absorbida:** sólo `last_signal_at = t`. **Job repetido (D2-5):** freno a nivel base, sin escalar: `brake_level = max(brake_level, 1)`, `brake_until = t + base`, `brake_reason`, `clean_since_brake = 0`, `unavailable_streak_jobs = '{}'`, `last_signal_at = t`, mismo evento. **Si no:** `p_job_id` se añade a `brake_signal_jobs`; `brake_level = max(brake_level, cardinality(brake_signal_jobs))` —**escalar exige señales de ≥ 2 jobs distintos**—; `brake_until = t + min(base·2^(brake_level-1), brake_max_s)`; `clean_since_brake = 0`; `unavailable_streak_jobs = '{}'`; `last_signal_at = t`; evento `brake_started` (o `bot_check`). En todos los casos, base = `brake_bot_base_s` para `bot_check` y `brake_base_s` para `rate_limited` |
| `unavailable` | **no cuenta** si el job tiene un intento anterior con `error_class` = `NOT_FOUND` (es un «Try again» de algo ya terminado así; `retry_failed_job` pone `attempts` a 0 pero no borra el historial, y un intento cerrado ya no se puede reescribir, §2.1) ni si es absorbida. Si cuenta: se añade `p_job_id` a `unavailable_streak_jobs`. Al llegar a `unavailable_streak_to_brake` jobs: se cuentan los usuarios **distintos con solicitud `active` o `paused`** sobre esos jobs **en el momento del informe** (D2-8; las solicitudes canceladas o terminadas no cuentan); si son ≥ `unavailable_streak_min_users` → **freno a nivel base, sin escalar**: `brake_level = max(brake_level, 1)`, `brake_until = t + brake_base_s`, `brake_reason = 'unavailable_streak'`, racha a `'{}'`, `last_signal_at = t`, evento `unavailable_streak_brake`. Si no → no frena, se descarta el job más antiguo de la racha y evento `unavailable_streak_single_requester` |
| `neutral` | nada |

`brake_signal_jobs` está acotado: como cada job nuevo sube un nivel y el freno se satura en `brake_max_s`,
basta con guardar `1 + ceil(log2(brake_max_s / brake_base_s))` ids (5 con los valores de D-232); al
superarlo se descarta el más antiguo, y el nivel ya no baja por ello (es `max`).

**Por qué así (A-H2, D2-5).** Un usuario solo ya no puede frenar la instancia con una lista de vídeos
borrados: la racha exige dos usuarios, frena lo mínimo y se olvida. Y un vídeo que da 403 siempre, aunque
se pulse «Try again» una y otra vez, sólo produce frenos a nivel base: no escala. Lo que **no** se evita,
y se acepta: un usuario solo con un vídeo así sí puede provocar frenos base repetidos (5 min con
`rate_limited`, 30 min con `bot_check`) mientras ese job siga reintentándose, y uno con `k` vídeos
distintos que den señal puede escalar hasta el nivel `k` (acotado por `brake_max_s`). Ambos casos los ve
el administrador por el evento de salud.

**Evento de salud para el administrador.** La función devuelve el nombre del evento (o `NULL`) y el worker
lo escribe como línea de log estructurada `scheduler_health` a nivel `WARNING`, con el evento, el nivel y
el motivo del freno, **sin ningún dato de usuario**. No va a los usuarios: su texto es `slowed_down`, que
no dice el motivo (§1). Dónde lo verá el admin (pantalla) es de M24c; en M15 sólo se registra en el log
(§«Qué queda abierto»).

#### 4.3 Sustituye al suelo de 5 min

`compute_backoff` pierde el suelo de `RATE_LIMITED` (`worker.py:180-185`); `rate_limited_floor_seconds`
(`acquisition/settings.py:74`) se retira. El job que falló vuelve a `queued` con su backoff normal; lo
que impide golpear a YouTube es el freno de instancia. El resto de ADR-0005 §8 no cambia.

#### 4.4 Extensible a búsqueda y catálogo (fuera de M15)

Dato **inferido, no medido**: búsqueda y catálogo (`providers/youtube_music.py`) salen por la misma IP.
`melora-api` podrá en el futuro informar señales y leer `brake_until` con una función gemela, sin cambiar
el esquema. No se hace en M15.

### 5. Orden propio: D-227 (tocar rota) y D-228 (la suelta va la siguiente)

#### 5.1 Rotación [D-227, A]

Enmienda D-82 §8 / ADR-0005 §16.5: **el arrastre se sustituye por tocar.** Sea `L` el lote y `Q` sus
items cuya fila se ve `queued` **y no es «Paused by you»**: job `queued` con solicitud propia **`active`**,
**o** item `deferred` que se proyecta como `queued`, en orden de `position`. Las filas con solicitud propia
`paused` **no están en `Q`** (D2-6): decide la proyección de §1, no el estado real del job. Tocar `x ∈ Q`,
con `Q = [a, b, x, c, d]`, deja `[x, c, d, a, b]`. Se reasigna **el mismo multiconjunto de `position`** que
tenía `Q`, ordenado, a la secuencia nueva; los items fuera de `Q` (también los pausados) no se mueven.
Después, bajo la misma clave 5: recálculo de `eff_*` de las solicitudes afectadas (ADR-0005 §16.6) y
`revision += 1`.

**Tocar el primero de `Q` no escribe nada (R-L2):** ni posiciones, ni `eff_*`, ni `revision`; la respuesta
devuelve la `revision` y la `version` actuales. Así no sube la versión de descargas ni dispara la clave 10.

**Un item `matching` en la rotación (R-L3).** No está en `Q` y no se mueve: conserva su `position`
absoluta. Cuando se resuelve y entra en `Q`, ocupa el lugar que esa `position` le da entre los ya
rotados, que puede no ser «al final de la rotación». Se acepta: rotar es relativo al estado de ese momento
y repetirlo lo corrige. Lo mismo vale para una fila pausada que vuelve a `Q` al reanudar.

| Estado de la fila tocada (lista con lote activo) | Qué hace tocarla |
|---|---|
| `not_available` | igual que hoy: confirmación de D-09 |
| `matching` | **nada**; su `position` no cambia |
| «Paused by you» (solicitud propia `paused`, cualquier estado real del job) | **nada**; sin `reprioritize_own`; la API responde `409 conflict.not_queued` (D2-6) |
| `queued` con lote y sin `loose_requested_at` | **rota** (`reprioritize_own`) |
| `queued` suelta (sin lote, **o** con `loose_requested_at` aunque también esté en un lote, R-M7) | **sin acción**: ya tiene rango `-1` (§5.2), rotar su lote no cambiaría su orden. No se emite `reprioritize_own`. Sigue contando en `Q` para las posiciones cuando se rota otra fila |
| `downloading`, `available`, `failed`, `needs_pick` | igual que hoy |

**Qué lote rota.** En una lista: el lote activo de esa lista. En **Downloads**: el lote al que pertenece la
fila; si está en varios lotes activos del usuario, **el que gobierna su rango** (`eff_bulk_id`) **[O]**.
Rotar pone la pista la primera de **su** lote, no necesariamente de todo lo del usuario (§16.6).

**Diferidas en Downloads.** Una fila diferida no tiene `job_id`: lleva `bulk_id` y `track_id` y el cliente
usa el endpoint de lote (§6).

**Cancelar una suelta que también está en un lote (R-M7, D-237).** Cancelar desde la fila **cancela la
solicitud** y marca cancelados sus items en los lotes del usuario, porque lo que el usuario ve al pulsar es
«que deje de descargarse». La alternativa —borrar sólo `loose_requested_at` y devolverla al rango de su
lote— dejaba la fila en cola tras pulsar «cancelar»; el owner la descartó en D-237. Un segundo usuario que
pidió el mismo job no se ve afectado: su solicitud sigue `active` y el job sigue vivo (prueba en I13, §8).

#### 5.2 Rango de las sueltas [D-228, A]

`loose_requested_at` se fija al pedir por el camino suelto (`ensure_playable` desde búsqueda, confirmación
de D-09, «Download» de una fila), **también si la solicitud ya existía por un lote**. Rango:

```
si loose_requested_at no es nulo, o R(u,j) = ∅:
      (eff_local_rank = -1, eff_bulk_created_at = NULL, eff_bulk_id = NULL)
si no: min_lex(position, -bulk.created_at, bulk.id) sobre R(u,j)   (ADR-0005 §16.6)
orden: eff_local_rank ASC, eff_bulk_created_at DESC NULLS LAST, eff_bulk_id NULLS FIRST,
       COALESCE(loose_requested_at, requested_at) ASC, job_id ASC
```

#### 5.3 Posición propia `#n` (U4, T5) [A]

`queue_position` = índice 1-based de la fila entre las filas `queued` del usuario **que no son «Paused by
you»** (solicitudes **`active`** sobre jobs `queued` **y** items `deferred` que se ven `queued`), en el
orden de §5.2. Se calcula al leer en `melora-api`, **sólo en Downloads**. Nunca posición global (ADR-0005
§5.8). **Ninguna fila «Paused by you» lleva `#n`** (D2-6), sea cual sea el estado real de su job: si sólo
la perdieran las de jobs en curso, el `#n` revelaría cuáles está descargando otro usuario.

### 6. Contrato de API [A]

| Endpoint | Cuerpo | Respuesta | Errores, **en este orden** |
|---|---|---|---|
| `POST /api/v1/me/bulk-downloads/{bulk_id}/rotate` | `{"track_id": uuid}` | `200 {"revision": int, "version": int}` | `404` si el lote no es del usuario o no está activo · `404` si `track_id` no es un item del lote · `409 conflict.not_queued` si el item no está en `Q` (incluye `matching`, sueltas y «Paused by you») |
| `POST /api/v1/me/downloads/{job_id}/rotate` | — | igual | `404` si el usuario no tiene solicitud sobre el job, **sea cual sea el estado del job** · `409 conflict.not_in_bulk` si la solicitud es suelta · `409 conflict.not_queued` si la solicitud propia está `paused` (**sin mirar el estado del job**, D2-6) o la fila no está en `Q` |
| `POST /api/v1/me/downloads/pause` | — | `200 {"paused_by_you": true, "version": int}` | idempotente |
| `POST /api/v1/me/downloads/resume` | — | `200 {"paused_by_you": false, "version": int}` | idempotente |

**Propiedad primero (A-H7).** La comprobación de propiedad va antes que cualquier otra lectura del job o
del lote, y su fallo es siempre `404`: ningún código distinto revela que existe un job ajeno, ni en qué
estado está. Ningún otro error que `404` o `409 conflict.not_queued` sale de un `track_id` que no está en
`Q`. **Rotar una fila «Paused by you» da siempre `409 conflict.not_queued`** (D2-6): la comprobación de
`paused` va antes que la del estado del job, así que la respuesta no distingue un job en cola de uno que
descarga otro usuario.

**Sin escritura cuando no hay nada que hacer (A-H4, R-L2).** Pausar con `paused_at` ya puesto, reanudar con
`paused_at` nulo y rotar el primero de `Q` **no escriben nada** ni toman la clave 5: leen y devuelven la
`version` actual.

**Limitador por usuario (A-H4).** Los cuatro endpoints comparten **un** limitador por clave `user_id`,
el genérico que ya existe (`RefreshSessionRateLimiter`, `interfaces/http/app.py:509` lo usa para pedir
descargas), con **30 peticiones por minuto** [A]; al superarlo, `429` con la forma de error de los demás
limitadores. Todos con `downloads.manage.own` (ADR-0005 §12). Sin `If-Match`. El `reorder` con
`item_order` de ADR-0011 §10.8 **no se implementa en M15**.

**Campos nuevos**, todos aditivos y nulables:
- Filas de `GET /me/downloads` y eventos SSE de estado: `queue_position` (int|null) y `queue_wait`
  (string|null, §1). Sólo no nulos con `availability = queued`; `queue_position` es nulo además en toda
  fila «Paused by you» (§5.3). `TrackListItem` **no** los gana.
- Raíz de `GET /me/downloads`: `paused_by_you` (bool).
- `bulk.revision`: deja de ser `null` (ADR-0027:258) y pasa a entero.
- `SERVED_ACTIONS` (`track_row.py:293-295`) gana `reprioritize_own`, que se emite **sólo** en filas
  `queued` con lote, sin `loose_requested_at` y con solicitud propia `active` (§5.1); **nunca** en una
  fila «Paused by you».

**Discriminadores del cliente instalado.** Los parsers que eligen tipo por presencia de clave son los de
búsqueda (`search_responses.dart:202`, `:408`); los campos nuevos no usan esas claves. `revision` ya se lee
como `int?` (`bulk_downloads_repository.dart:51-65`, `catalog_responses.dart:604`). Pendiente para la pieza
del contrato: buscar discriminadores sobre la raíz de `/me/downloads`.

**Versión de descargas de M19.** La rotación escribe `bulk_download_item` y `job_requester.eff_*`; la
reclamación cambia `acquisition_job.state`; pausar y reanudar escriben `job_requester`. Todo sube
`user_download_version` una vez por usuario y transacción, al confirmar. Lo único nuevo es el disparador
diferido de `paused_at` (§2.1). **Límite aceptado:** el freno y la pausa de admin no suben la versión de
nadie; el `queue_wait` llega con la siguiente lectura (sondeo de respaldo de 30 s, D-223).

Cliente (para la especificación): el aviso de hoy al tocar una fila en cola (`detail_scaffold.dart:914-915`,
`app_strings.dart:1445`) se sustituye por la rotación; la nota U1 pierde «Drag» **[P]**: «Tracks download
in the order you see them. Tap a queued track to download it next.»

### 7. Worker multi-slot (T3) [A]

N tareas por proceso (`worker_slots`, entorno), cada una con su latido y su plazo. Un único bucle de
reclamación por proceso llama a `melora_claim_jobs(worker_id, slots_libres, lease_ttl)` en su propia
transacción corta (§2.7) y reparte lo que vuelva. Con la centinela duerme `min(retry_after_ms, sondeo)`;
con `55P03`/`40P01`, el sondeo (§2.5). Tras una reclamación con éxito y slots libres, vuelve a llamar sin
esperar. El intento ya existe al recibir el job: el worker deja de insertar `job_attempt` y escribe
`source_ref` después con un `UPDATE` por `(job_id, attempt_no)` y `ended_at IS NULL`. Cada slot conserva
el `attempt_no` que le devolvió la reclamación y lo pasa al latido (`melora_renew_lease`), al informe y a
todas las sentencias de cierre (§2.4): **es lo único que distingue dos slots del mismo proceso** (D2-1). El
reaper cambia en el reloj (§2.6), en que ya no escribe `locked_by`/`lease_expires_at` (§2.1) y en que
condiciona sus escrituras al `attempt_no` vencido (§2.4).

### 8. Arnés del Scheduler Concurrency Gate [A]

**Va antes que el worker multi-slot.** En `tests/concurrency/` con su propio marcador, contra `melora_ci`
del compose (recurso compartido, nunca en paralelo con otra batería del servidor).

**Selectores = procesos del sistema operativo** (`multiprocessing`, `spawn`), cada uno con su conexión,
ejecutando el **camino de producción**: el bucle real del worker con un proveedor de audio falso (fichero
de prueba tras 5-200 ms aleatorios e informe del resultado que pida el caso).

**Topologías**: (A) 1 proceso × 4 slots; (B) 4 procesos × 1 slot. **La topología A llega con la pieza del
worker multi-slot (§9, pieza 4)**, que es la que la hace posible: las piezas (a)-(d) del arnés corren
primero en B, y la pieza 4 añade A a la matriz. El criterio de cierre exige las dos.
Cada invariante corre en las topologías disponibles y **≥ 20 repeticiones**.

**Fixture común** (pieza a). Termina cada proceso lanzado en un `finally`, con `join(timeout)` acotado y
`kill()` si no sale (`.claude/rules/background-tasks.md`). **Entre repeticiones reinicia el estado de
ejecución de `acquisition_scheduler`**: `next_start_not_before`, `brake_level`, `brake_until`,
`brake_reason`, `clean_since_brake`, `last_signal_at`, `brake_signal_jobs`, `unavailable_streak_jobs`,
`admin_paused_at`; y fija la configuración del caso (`max_parallel_jobs = 4`, `start_interval_ms = 0`
salvo en los de ritmo). Al final de cada repetición afirma **X4: todo usuario con solicitudes `active`
tiene fila `user_scheduler_state`**.

**Inyección de fallos:**
- *`kill -9`*: un selector trampa abre transacción, hace `SELECT melora_claim_jobs(…)`, avisa por una
  tubería y se bloquea; el padre lo mata con `Process.kill()`.
- *Rollback tras el cobro*: `BEGIN; SELECT melora_claim_jobs(…); ROLLBACK;`.
- *Vencimiento del lease*: `p_lease_ttl` de 2 s, un worker que reclama y se mata sin latir; reaper y nueva
  reclamación.
- *Slot viejo vivo* (I19): un slot que deja vencer su lease **sin morir**.
- I9 e I15 fijan una cuota de prueba por ajuste (no hay cuota en producción, D-231).

**Qué afirma cada invariante.** «Reclamación confirmada» = **fila de `job_attempt` confirmada**: la crea
la propia reclamación (§2.3), así que un rollback o un `kill -9` no dejan ninguna y un vencimiento deja
exactamente una.

| # | Afirmación medible |
|---|---|
| I3 | Con intervalo 0, K = 4 y M ≥ K elegibles, `count(state IN ('downloading','validating'))` alcanza K en ≤ 2 s. Con intervalo `X > 0`, el k-ésimo `job_attempt.started_at` es ≤ el primero + `k·X·1,25 + 2 s` |
| I4 | Reconstrucción por intervalos `[started_at, ended_at)` de `job_attempt` (ambos del reloj de la base, §2.6), atribuidos a los solicitantes del job según la fixture: con ≥ 2 usuarios con cabeza, ningún usuario tiene más de `max_concurrent_jobs_per_user` en vuelo |
| I5 | A con 2 000 jobs, B inserta 1 con A ya en marcha: B se reclama en ≤ (usuarios activos + K) reclamaciones tras su inserción |
| I6 | Tras rollbacks, kills y vencimientos: para cada usuario, el incremento de `claims_charged` = nº de filas de `job_attempt` confirmadas en la ejecución cuyo job lo tenía en la **instantánea** de solicitantes `active`. En los casos de I6 los conjuntos de solicitantes no cambian durante la ejecución (no se inyectan pausas ni cancelaciones), así que la instantánea es el conjunto de la fixture; la semántica de la instantánea con cambios concurrentes la prueba una unitaria SQL de 0036. **`virtual_time` no se afirma aquí** (el anclaje lo mueve); es de I7/I8 |
| I12 | N procesos crean el mismo «Download all» a la vez: un item por pista, una solicitud por job, ningún job duplicado |
| I13 | Pista en dos lotes del usuario: un job, una solicitud, dos items; cancelar uno deja la solicitud `active` y recalcula `eff_*`; cancelar los dos la cancela. **D-237 (D2-9):** pista pedida suelta por el usuario 1 y también en un lote suyo, y pedida por el usuario 2; el usuario 1 cancela desde la fila ⇒ su solicitud queda cancelada y sus items en lotes marcados cancelados, la solicitud del usuario 2 sigue `active` y el job sigue vivo y reclamable |
| I14 | Rotaciones concurrentes (N procesos) sobre dos lotes solapados: `eff_*` = derivación de §5.2 para todas las filas y el orden es total. Además (R-L1): el multiconjunto de `position` de `Q` se conserva, los items fuera de `Q` no cambian, `revision` sube 1 por rotación efectiva, y rotar el primero de `Q` deja `revision` y `user_download_version` iguales |
| I15 | Con cuota de prueba ≪ lote: el lote entra entero, ninguna pista falla por cuota, las diferidas se admiten en orden de `effective_rank` con el disparador por evento desactivado |
| I16 (nuevo) | **Ritmo**: con intervalo 300 ms ±25 %, dos `job_attempt.started_at` consecutivos distan ≥ 225 ms |
| I17 (nuevo) | **Freno**, con valores a segundos fijados por la fixture (p. ej. `brake_base_s` 2, `brake_bot_base_s` 3, `brake_max_s` 8, `brake_clean_to_recover` 3, `brake_decay_s` 5): tras un `rate_limited`, cero `job_attempt` nuevos hasta `brake_until`; lo que estaba en vuelo termina (D-235) y su señal se absorbe; después nunca > 1 en vuelo hasta 3 limpias; una señal de **otro** job durante la recuperación re-frena con nivel mayor; una señal del **mismo** job re-frena a nivel base sin escalar (D2-5); con el freno máximo puesto, el nivel **no** vuelve a 0 antes de `brake_until` y tras él hay recuperación (D2-4); sin señales durante `brake_decay_s` tras el fin del freno, el nivel vuelve a 0; un informe repetido da `MLR02` y no escala; la racha de `unavailable` de un solo usuario no frena, la de dos con solicitudes `active`/`paused` frena a nivel base, y la de dos donde uno ya canceló no frena (D2-8) |
| I18 (nuevo) | **Tres pausas y orden de bloqueos**: matriz 2×2×2 (pausa propia, freno, admin) donde se afirma que el fin del freno no reactiva al pausado, «Resume all» no levanta freno ni admin y un job de un usuario pausado que falla y vuelve a `queued` no se reclama. Además (R-L1): un job cuyo único solicitante `active` pausa no se reclama; uno compartido con uno pausado y otro activo se reclama y **sólo** cobra al activo; una petición nueva durante la pausa nace `active` y se reclama (D-234). **Pausa concurrente (R-H1):** N procesos reclaman en bucle mientras M procesos pausan y reanudan usuarios al azar durante un tiempo fijo; se afirma **cero `40P01`** en ambos lados, que toda pausa y reanudación devuelve 200, y que al final I6 e X4 se cumplen |
| I19 (nuevo, D2-1) | **Slot viejo vivo**: dos slots con el mismo `worker_id`; el slot 1 reclama el job J (intento `n`) y deja vencer su lease sin morir; el reaper reencola; el slot 2 reclama J (intento `n+1`). Entonces el informe del slot 1 da `MLR02`, su cierre del intento y su transición del job afectan 0 filas y su latido devuelve `false`; el intento `n+1` sigue abierto con `scheduler_outcome` nulo y el slot 2 lo informa y cierra con normalidad. Primero como unitaria SQL de 0036 (dos conexiones con el mismo `p_worker_id`, pieza 2) y después en el arnés en topología A (pieza 4) |

I1, I2, I7, I8, I9, I10 e I11 se prueban con el mismo arnés. Además valida `per_user_slot_share` (también en
la pasada de envejecidos, X3), `claim_scan_limit`, `lock_timeout` y las claves 4, 5 y 10.

**Reparto en piezas (R-M8)**, una por encargo (`.claude/rules/agent-boundaries.md`):
- **(a)** fixture de procesos con limpieza y reinicio del planificador, más I3 e I16;
- **(b)** I6 con sus tres inyecciones (kill, rollback, vencimiento);
- **(c)** I17 e I18;
- **(d)** I12 a I15.
- I19 en topología A va con la pieza 4.

**Criterio de cierre:** I3-I6 **e I16-I19** repetidos en las dos topologías; I12-I15 en las mismas
condiciones.

### 9. Orden de piezas sugerido (la especificación lo reparte)

1. 0035 esquema + rellenos + permisos por columnas y los dos disparadores de §2.1 (+ `TRUNCATE`). 2. 0036
funciones con pruebas unitarias SQL (I19 incluida), y el cambio del worker a las funciones, al reloj de la
base, a `attempt_no` en el cierre y a `55P03`/`40P01` (§2.4-§2.7). 3. Arnés del Gate, piezas (a)-(d), en
topología B. 4. Worker multi-slot + topología A (+ I19). 5. Freno en el adaptador y el worker (§4). 6. Rango
de sueltas + rotación + endpoints. 7. Pausa propia + endpoints + filtro de D-233 (proyección de §1, `Q`,
`#n`, `reprioritize_own`, SSE). 8. Campos `queue_position`/`queue_wait`. 9. Cliente.

## Rationale

- La función `SECURITY DEFINER` es el cambio mínimo: el worker no gana ningún permiso sobre datos
  privados, la decisión sigue serializada (clave 4) y en una transacción, y las dos topologías ejecutan el
  mismo código.
- Ritmo y freno en la misma fila y la misma transacción que la reclamación: es la única forma de que
  «20 s entre dos arranques cualesquiera» sea cierto con N procesos.
- Intento dentro de la reclamación: una sola marca (`job_attempt`) sirve a I4, I6, I16, al «un informe
  por intento» y a la frontera del freno, sin columnas nuevas en `acquisition_job`.
- `UPDATE` por columnas, latido en una función y cierre atado a `attempt_no`: las marcas en que se apoyan
  el informe y el freno (`locked_by`, la lease, `attempt_no`, `started_at`, `scheduler_outcome`) sólo las
  escribe la base, y dos slots del mismo proceso no pueden pisarse.
- `NOWAIT`/`SKIP LOCKED` en todas las filas de la reclamación: no puede interbloquearse y no retiene la
  clave 4.
- Anclaje perezoso: elimina la única transacción que necesitaba dos claves.

## Consequences

**Positivas:** equidad, ritmo y freno idénticos en cualquier despliegue; el Gate puede inyectar rollback
sin trucos; las tres pausas no se pisan; la pausa propia no revela si un job compartido está en curso; un
usuario solo no puede frenar la instancia con la racha de «unavailable», y con señales de bloqueo de un
único vídeo sólo consigue frenos a nivel base, sin escalar (D2-5).
**Negativas:** la lógica de selección vive en PL/pgSQL (mitigado por el arnés); el sondeo de 5 s añade
hasta 5 s de latencia al primer arranque; el freno y la pausa admin llegan a la UI con el sondeo de
respaldo; un job con una fila ocupada se salta en esa reclamación, y su portador entero con él (D2-9); un
usuario cuya fila uss está ocupada no se re-ancla en esa llamada (D2-3); los tiempos máximos del worker se
configuran fuera de las migraciones; dos disparadores más sobre tablas de jobs. **Cota del freno, dicha
sin adornos (D2-5):** un usuario solo **sí** puede provocar frenos base repetidos (5 min, o 30 min con
`bot_check`) con un vídeo que dé 403 de forma determinista mientras se reintente, y escalar hasta el nivel
`k` con `k` vídeos distintos que den señal; lo acotan `brake_max_s` y el olvido, y lo ve el administrador.

**Riesgo abierto (X1):** un vídeo concreto que provoque `bot_check` o `429` de forma determinista
(no por ritmo) vuelve a cola, se reclama en recuperación y re-frena **a nivel base** (D2-5) hasta que se
agoten sus reintentos. Ya no escala, pero sigue frenando. **Se mide en el paquete.**

## Qué queda abierto

1. Textos de U10 y nota U1 (**[P]**), y que la pausa propia no corte lo que ya descarga: paquete de M15.
2. `brake_decay_s` = 3600 (aprobado por el owner, D-236) y el resto de valores del freno: se miden en el
   paquete (`m15-concurrency-research.md` §5.5).
3. Regla de Downloads «el lote que gobierna» (**[O]**).
4. Evento de salud (§4.2): **en M15 sólo se registra en el log** (decisión del orquestador, 2026-10-21); persistirlo y su pantalla van con M24c.
5. Endpoint y pantalla de `max_parallel_jobs`, ritmo y pausa global: M24c. Freno para búsqueda y
   catálogo (§4.4).
6. ADR-0011 debe recoger §6 y retirar `reorder` de §10.8 para M15; `advisory-lock-keys.md` debe recoger
   §2.5 y §3.3. **No editados aquí.**
7. Lo que la tabla D2 manda a la especificación (D2-S): qué ve el pausado si el job compartido termina
   `failed`, validación del nombre del evento en el worker, filtro de D-237 por `user_id`, nota de
   inanición `NOWAIT`, el informe y la fila global.

## Validation / revisit trigger

Bloqueos de YouTube en el paquete con estos valores; `claim_abandoned` > 1/min; más de 20 reclamaciones/s;
ritmo real medido por encima de ~200/h; cualquier `40P01` en producción; eventos
`unavailable_streak_brake` frecuentes; frenos base repetidos por el mismo job (D2-5).

---

## Cambios para las enmiendas de ADR-0005 y ADR-0003

Los de D1 y los de D2 están aplicados (2026-10-21): las secciones «Enmienda 2026-10-21 (M15,
ADR-0028)» de `0005-jobs-and-downloads.md` y `0003-meloraserver-architecture.md` los recogen ya.

## Enmiendas de la implementación y de la revisión final (2026-10-24)

Lo que la implementación fijó donde el ADR no era literal, y lo que decidió la revisión final
(`docs/quality/m15-review.md`, «Revisión final de la implementación»). Prevalece sobre el texto de arriba.

- **§3.4 / ADR-0005 I4: el tope por usuario lo fija el portador (M-1).** `melora_claim_jobs` sólo mira el
  tope del usuario cuya cabeza elige; un job compartido elegido para `u` pone en curso, y cobra, también a
  un co-solicitante `v` que ya estaba en su tope. Filtrar las cabezas por el tope de todos sus solicitantes
  dejaría a `u` sin cabeza por culpa de `v`. I4 se lee así: ningún usuario supera su tope **por cabezas
  propias** mientras otro tenga cabeza bajo tope.
- **§3.4: relajación.** El tope cede sólo si no queda ninguna cabeza bajo tope **y** el conjunto de
  usuarios excluidos por contención (`E_users`) está vacío; con `cap = 1` (recuperación del freno) la
  reserva admin es 0 y los jobs con `admin_priority` entran como cabezas normales y cobran.
- **§2.3(e): `job_attempt.started_at = clock_timestamp()`** de cada inserción, no `t` (S2c): una llamada con
  varios slots necesita ordenar sus intentos. Sigue cumpliéndose «posterior al freno».
- **§2.3 / §2.5: la fila de `acquisition_scheduler` serializa también la reclamación.** Su `FOR UPDATE` basta
  para que dos reclamaciones no se pisen; la clave 4 se conserva por el registro de claves y por el contrato
  «nunca 4 y 5». La guarda `job.state = 'queued'` del `UPDATE` no es redundante: protege frente a escritores
  que no toman ni la clave ni la fila (el `cancel` de la API y «Try again»).
- **§4.2: «absorbida»** nombra sólo `rate_limited` y `bot_check`; una `unavailable` que no cuenta no toca
  `last_signal_at`. Al recuperarse no se pone `clean_since_brake` a 0 (lo hace la siguiente señal o el
  olvido).
- **§1 / ADR-0005 §5.7: despertar al drenador.** La «señal por evento de la enmienda M14» no existía. «Resume
  all» que escribe llama a `BulkDrainer.wake()` (`asyncio.Event` en el proceso de la API, donde corre el
  drenador); el sondeo de 5 s sigue de respaldo. Es por proceso: hoy `api` es uno solo.
- **§1, D-239.** Con «Pause all» puesto, volver a pedir **esa pista** (Download, play y confirmar) la reanuda;
  un «Download all» que la incluya la deja en pausa. El drenador relee `paused_at` bajo la clave 5 al admitir
  (antes sólo al listar).
- **§5.1 / §5.3: orden de las diferidas.** El drenador admite las diferidas de cada usuario en el orden de
  §5.2, igual que su `#n`: `(position, lote más reciente, bulk.id, item.created_at, item.id)`. El orden entre
  usuarios del drenador no cambia. Cancelar desde la fila (D-237) también cancela las diferidas de esa pista
  en los lotes del usuario (por `(track_id, variant_key)`, porque no tienen `job_id`).
- **§6: rotar.** El `not_in_bulk` de la ruta por fila cubre también «ningún lote activo la gobierna». Rotar
  el primero de `Q` se resuelve con una lectura sin clave ni bloqueos.
- **§6: campos.** Además de los de la tabla, cada fila lleva `reprioritizable` (bool) y las diferidas
  `bulk_id`; `bytes_done` es 0 en «Paused by you». Ver la enmienda de M15 de ADR-0011.
- **§2.4 / §7: el worker.** El cierre del intento (informe + cierre) se repite hasta 3 veces en una
  transacción nueva ante `55P03`, `40P01` y `57014`; `MLR02` no se repite. Si el latido pierde la lease
  mientras se descarga, el intento se cancela sin informe ni cierre; una vez empezada la publicación o el
  cierre ya no se cancela. El temporal es por intento (`<job_id>/<attempt_no>`). `source_ref` se anota al
  cargar la entrada.
- **§2.7: el `idle_in_transaction_session_timeout` del rol alcanza a todos los bucles del worker.** El turno
  de MusicBrainz lo sube sólo para su transacción (21 s), y el cerrojo del actualizador de yt-dlp confirma
  tras tomarlo.
- **§8, I19.** Con la cancelación por latido, el slot viejo puede acabar de dos maneras: cancelado por su
  latido sin informe ni cierre, o informando con `MLR02` sin efecto. En las dos el intento nuevo termina
  limpio; la prueba acepta las dos.
- **§2.1: `CHECK` en `acquisition_scheduler`** (`ck_acquisition_scheduler_*`): `max_parallel_jobs` y
  `claim_scan_limit` ≥ 1, cuotas y `start_jitter` en [0, 1], tiempos del freno ≥ 0, `brake_level` ≥ 0 y
  `brake_level = 0 OR brake_until IS NOT NULL`. La app ya no tiene `DELETE` sobre `user_scheduler_state`
  (se concederá cuando M24a lo use).

### Enmienda D-243 (2026-10-25): una fila en «Matching…» también se sube

Prevalece sobre §5.1 R-L3, su tabla y §6.

- **`Q` incluye los items diferidos en «Matching…»** (`deferred_reason` `identity` o `materialization`) que
  no están pausados por su dueño. Tocarlos los rota como a los demás: reciben la `position` más baja de su
  lote. Como el drenador identifica en orden de `position`, la pista tocada es la siguiente en
  identificarse y, al admitirse, ya va la primera en la cola de descarga. En la tabla de §5.1, `matching`
  pasa de «nada» a «rota».
- **Proyección:** una fila «Matching…» en `Q` lleva `queue_order` (la misma tupla que las diferidas en cola)
  y por tanto se mueve en Downloads, pero **sin `#n`**: `queue_position` sigue contando sólo las filas que
  se ven en cola. Lleva `reprioritizable: true` y su `bulk_id`.
- **§6, `POST /me/bulk-downloads/{bulk_id}/rotate`:** el cuerpo lleva **exactamente uno** de `track_id` o
  `external_video_id` (una externa en «Matching…» puede no tener aún `track_id`); ninguno o los dos ⇒ `422`.
  El orden de errores no cambia: `404` (lote ajeno o no activo, o referencia que no es item del lote) y
  después `409 conflict.not_queued`. `matching` deja de dar `409`.
- **Drenador:** una rotación que escribe lo despierta (`wake()`), y relee los candidatos de proveedor tras
  cada item, así que una pista tocada a mitad de turno es la siguiente.
- **Límite aceptado:** un item en «Matching…» que espera reintento tras un fallo del proveedor
  (`not_before` futuro) también rota y recibe «Downloads next», pero el drenador no lo toma hasta que vence
  esa espera.
- **Ritmo hacia YouTube:** sin cambios. La espera de 6 s se paga sólo en peticiones reales al proveedor
  (antes también la pagaba materializar sin llamada de red).
