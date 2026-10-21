# ADR-0028: Planificador de descargas de M15 (reparto justo, ritmo, freno y tres pausas)

Fecha: 2026-10-21 · Estado: **propuesto** (M15) · Autor: system-architect.
Entradas: `docs/discovery/m15-queue-discovery.md` (§1-§7, T1-T9), `docs/discovery/m15-concurrency-research.md`,
D-227, D-228, D-229, D-230, D-231 (`docs/discovery/open-questions.md:3958-4016`), ADR-0005, ADR-0003, ADR-0027.
Enmienda: ADR-0005 (§5.1, §5.4, §5.7, §5.9, §6, §8, §9, §13, §15, §16.5, §16.6) y ADR-0003 (frontera 7).
Los textos de enmienda, listos para pegar, están en la última sección (ver la nota allí).

Leyenda: **[D]** decidido por el owner · **[A]** decisión de arquitectura de este ADR ·
**[P]** propuesta a confirmar en el paquete de prueba · **[O]** interpretación del orquestador, se confirma en el paquete.

---

## Context

Hoy la reclamación es FIFO global, de un job a la vez, en el proceso del worker
(`acquisition/worker.py:416-434`, `_claim_next_job` `:437-481`). No hay `V_u`, ni tope por usuario, ni
clave 4, ni `eff_*` (discovery §3). `melora_worker` no puede leer `job_requester`
(`migrations/versions/0016_acquisition.py:366-376`), y ADR-0003 frontera 7 lo prohíbe
(`0003-meloraserver-architecture.md:128`). El suelo de 5 min de `RATE_LIMITED` sólo retrasa el job que
falló (`worker.py:180-185`). `reprioritize_own` está en el contrato pero filtrado
(`interfaces/http/track_row.py:293-295`, `:310`). La investigación de Q4 mostró que el límite real es
el **ritmo por IP hacia YouTube**, no la CPU ni los slots (`m15-concurrency-research.md` §1.3, §2).

## Decision

### 1. Las tres pausas, antes que nada [A]

Tres mecanismos independientes. **Ninguno se guarda en el mismo sitio que otro y ninguno levanta a otro.**

| | Pausa propia (D-229) | Freno automático (D-230) | Pausa global de admin (M24c) |
|---|---|---|---|
| Dueño | el usuario, sobre lo suyo | el sistema (instancia) | un admin con `downloads.queue.manage` |
| Disparador | botón «Pause all» / «Resume all» de Downloads (móvil y escritorio) | señal de bloqueo de YouTube reportada por el worker (§4) | en M15 **sólo SQL**; endpoint y pantalla en M24c |
| Estado | `user_scheduler_state.paused_at` (bandera) **y** `job_requester.state = 'paused'` en **todas** sus solicitudes `active`, también las de jobs en curso | `acquisition_scheduler.brake_level`, `brake_until`, `brake_reason`, `clean_since_brake` | `acquisition_scheduler.admin_paused_at` |
| Fin | el usuario pulsa «Resume all» (todas sus `paused` vuelven a `active`) | `brake_until` vence → fase de recuperación (1 slot) → `clean_since_brake ≥ 20` → normal | un admin la quita |
| Qué para | sólo los jobs donde **todos** sus solicitantes están pausados (un job compartido sigue, D-57) | toda la instancia | toda la instancia |
| Lo que ya descarga | **termina** (ver abajo) | termina | termina (ADR-0005 §6) |
| Cobro `V_u` | no paga ni lleva turno; reanudar re-ancla (§3.3) | nadie paga | nadie paga |

**Regla de combinación** (la que impide un booleano único): un job es reclamable sólo si
`admin_paused_at IS NULL` **y** no hay freno activo **y** tiene ≥1 solicitante `active`. Las tres
condiciones se evalúan por separado dentro de `melora_claim_jobs` (§2.3):
- el fin del freno no toca `paused_at` ni ninguna fila `job_requester`: un usuario pausado sigue pausado;
- «Resume all» sólo escribe `paused_at = NULL` y sus filas; no toca `acquisition_scheduler`;
- ni la pausa propia ni el freno tocan `admin_paused_at`, y viceversa.

**Pausa propia: lo que ya descarga termina [A, P].** Se pausan **todas** las solicitudes `active`
del usuario, sin filtrar por estado del job. Nada se aborta, porque la elegibilidad sólo se mira al
**reclamar** y un job `downloading` no se vuelve a reclamar: termina su intento. Si ese intento falla y
el job vuelve a `queued` (backoff o reaper), ya no tiene solicitante `active` de ese usuario y no se
reclama hasta que reanude. Enmienda ADR-0005 §6, que trataba la pausa del único solicitante como
cancelación cooperativa: con tope 1 por usuario hay como mucho un job suyo en vuelo, dura segundos, y
abortarlo tira una petición a YouTube ya gastada bajo el ritmo de §4. Se confirma en el paquete.
`acquisition_job.state = 'paused'` **no se escribe** en M15: la elegibilidad la decide «≥1 solicitante
`active`» dentro de la función, y no se reescribe el estado de un job compartido por la acción de un
usuario. Un pedido nuevo mientras `paused_at` está puesto se admite con `job_requester.state = 'paused'`
(lo lee la admisión bajo la clave 5). El drenador de diferidas **salta** a los usuarios pausados.

**Textos de espera honestos (U10) [P]**, propuesta para el owner, en el idioma de la app. Precedencia
de arriba abajo; la fila muestra el primero que aplique:

| `queue_wait` | Cuándo | Texto propuesto |
|---|---|---|
| `paused_by_you` | su solicitud está `paused` | «Paused by you» |
| `paused_by_admin` | `admin_paused_at` puesto | «Downloads are paused by the administrator» |
| `slowed_down` | freno activo o en recuperación | «Downloads are paused for a few minutes so YouTube doesn't block this server» (activo) / «Downloading one at a time for a while» (recuperación) |
| `your_limit` | el usuario ya tiene `max_concurrent_jobs_per_user` en curso | «You already have the maximum downloads running at once» |
| `waiting_turn` | resto | «Waiting for other downloads on this server» |
| `deferred` | item diferido | «Will be requested as yours finish» |

Ninguno cuantifica ni identifica a otros usuarios (ADR-0005 §5.8).

### 2. Persistencia: todo el estado de planificación vive en PostgreSQL [A]

El ritmo, el freno, la pausa global y el tope de instancia son invariantes **globales**; el Gate exige
`1 × N` y `N × 1`. Un temporizador por proceso no los cumple. Se resuelve T1 con la opción (a) del
descubrimiento: **función `SECURITY DEFINER`**.

#### 2.1 Esquema (migración **0035**, la primera libre; 0033/0034 están congeladas)

```sql
-- Fila única de instancia. Sin datos de usuario.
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
  brake_base_s           int  NOT NULL DEFAULT 300,    -- [P] reutiliza el suelo de 5 min
  brake_bot_base_s       int  NOT NULL DEFAULT 1800,   -- [P] «not a bot»: más largo
  brake_max_s            int  NOT NULL DEFAULT 3600,   -- [P] techo de la escalada
  brake_recovery_interval_factor numeric NOT NULL DEFAULT 2, -- [P] separación ×2 en recuperación
  unavailable_streak_to_brake int NOT NULL DEFAULT 3,  -- [P] §4.2
  -- estado de ejecución (sólo lo escriben las funciones de §2.3 y §2.4)
  next_start_not_before  timestamptz NULL,             -- ritmo: sorteo único, persistido
  brake_level            int NOT NULL DEFAULT 0,       -- 0 = normal
  brake_until            timestamptz NULL,
  brake_reason           text NULL CHECK (brake_reason IN ('rate_limited','bot_check','unavailable_streak')),
  clean_since_brake      int NOT NULL DEFAULT 0,
  unavailable_streak     int NOT NULL DEFAULT 0,
  -- pausa global (M24c pone el endpoint)
  admin_paused_at        timestamptz NULL
);
INSERT INTO public.acquisition_scheduler (id) VALUES (1);

-- Por usuario. Privado; cae con la cuenta.
CREATE TABLE public.user_scheduler_state (
  user_id      uuid PRIMARY KEY REFERENCES public.app_user(id) ON DELETE CASCADE,
  virtual_time double precision NOT NULL DEFAULT 0,
  weight       double precision NOT NULL DEFAULT 1 CHECK (weight > 0),
  was_active   boolean NOT NULL DEFAULT false,   -- anclaje perezoso, §3.3
  claims_charged bigint NOT NULL DEFAULT 0,      -- contador agregado para I6/I7/I11
  paused_at    timestamptz NULL                  -- pausa propia (D-229)
);

ALTER TABLE public.job_requester
  ADD COLUMN eff_local_rank      int NOT NULL DEFAULT -1,
  ADD COLUMN eff_bulk_created_at timestamptz NULL,
  ADD COLUMN eff_bulk_id         uuid NULL,
  ADD COLUMN loose_requested_at  timestamptz NULL;     -- D-228, §5.2
CREATE INDEX ix_job_requester_head ON public.job_requester
  (user_id, state, eff_local_rank, eff_bulk_created_at DESC NULLS LAST, eff_bulk_id NULLS FIRST, requested_at);

ALTER TABLE public.bulk_download_request ADD COLUMN revision bigint NOT NULL DEFAULT 0;
```

- Filas de `user_scheduler_state`: **mismo patrón que 0033** (`0033_user_download_version.py:56-68`,
  `:149-158`): disparador `AFTER INSERT ON app_user` `SECURITY DEFINER` + relleno en la migración.
- Relleno de `eff_*` y `loose_requested_at` en la migración: `loose_requested_at = requested_at` si
  `origin IN ('play_confirm','explicit_download')`; `eff_*` = derivación de §5.2.
- **Permisos.** `melora_app`: `SELECT` sobre ambas tablas; `UPDATE (paused_at)` columna a columna sobre
  `user_scheduler_state`; `DELETE` sobre `user_scheduler_state` (como 0033 `:169`, para M24a).
  `melora_worker`: **nada** sobre las tablas; sólo `EXECUTE` sobre las dos funciones de §2.2.
- `user_scheduler_state` referencia `app_user` ⇒ **va al `TRUNCATE` de
  `tests/integration/test_owner_bootstrap.py`** (`.claude/rules/server.md`).
- `brake_reason` es un enum de dominio: la tupla del `CHECK` va **literal** con nombre
  (`_BRAKE_REASONS`) para la prueba de arquitectura. No cambia `FailureClass` (§4.1), así que
  `_FAILURE_CLASSES` (`0016_acquisition.py:99-108`) no se toca.
- Disparador nuevo (definer, patrón 0034): `user_scheduler_state` `AFTER UPDATE WHEN (OLD.paused_at IS
  DISTINCT FROM NEW.paused_at)` → `melora_bump_download_version(NEW.user_id)`. Así otro dispositivo
  del usuario ve el botón cambiar. El cobro de `V_u` **no** dispara (por eso el `WHEN`).

#### 2.2 Funciones (migración **0036**), plantilla de 0033/0034

Ambas: propiedad de `melora_owner`, `SECURITY DEFINER`, `SET search_path = pg_catalog, pg_temp`,
`SET lock_timeout = '5s'` (como `0033:76`), tablas cualificadas `public.`, `REVOKE ALL ON FUNCTION … FROM
PUBLIC` y después `GRANT EXECUTE … TO melora_worker` (y a nadie más).

| Función | Devuelve | Lo que **no** devuelve |
|---|---|---|
| `melora_claim_jobs(p_worker_id text, p_max int, p_lease_ttl interval)` | `TABLE(job_id uuid, track_id uuid, variant_key text, attempts int, retry_after_ms int)` | ningún `user_id`, `bulk_id`, `V_u` ni recuento por usuario |
| `melora_scheduler_report(p_job_id uuid, p_outcome text)` | `void` | — |

`attempts` es técnico (columna de `acquisition_job`, que el worker ya lee, `0016:368`) y el worker
lo necesita hoy (`worker.py:476-481`). `retry_after_ms` es de instancia: cuánto esperar si la fila
viene vacía (ritmo o freno); `NULL` = «sin hueco o sin trabajo, vuelve al sondeo».

#### 2.3 `melora_claim_jobs`: una transacción, ritmo y freno dentro [A]

```sql
BEGIN  -- cuerpo esquemático; corre en la transacción de quien llama
  PERFORM pg_catalog.pg_advisory_xact_lock(4, 0);                 -- ADR-0005 §5.9
  SELECT * INTO s FROM public.acquisition_scheduler WHERE id = 1 FOR UPDATE;
  t := pg_catalog.clock_timestamp();                              -- no now(): pudo esperar al lock
  -- 0. pausas de instancia
  IF s.admin_paused_at IS NOT NULL THEN RETURN NEXT (NULL,…, NULL); RETURN; END IF;
  IF s.brake_until > t THEN RETURN NEXT (NULL,…, ms(s.brake_until - t)); RETURN; END IF;
  cap := CASE WHEN s.brake_level > 0 THEN 1 ELSE s.max_parallel_jobs END;
  -- 1. anclaje perezoso y renormalización (§3.3)
  -- 2. bucle: mientras claimed < p_max
  LOOP
    EXIT WHEN claimed >= p_max;
    IF s.next_start_not_before > t THEN retry := ms(s.next_start_not_before - t); EXIT; END IF;
    in_flight := count(*) FROM public.acquisition_job WHERE state IN ('downloading','validating');
    EXIT WHEN in_flight >= cap;
    elegido := selección ADR-0005 §5.2 pasos 1-3: reserva admin (≤ admin_priority_max_share·cap),
               envejecimiento (first_eligible_at < t - max_queue_wait_s), cabezas por usuario
               (job_requester.state='active', orden §5.2), excluidos usuarios en su tope
               (max(1, floor(cap·per_user_slot_share))) salvo relajación §5.10, menor V_u, conjunto E
    EXIT WHEN elegido IS NULL;
    UPDATE public.acquisition_job SET state='downloading', phase='probing', locked_by=p_worker_id,
           lease_expires_at = t + p_lease_ttl
     WHERE id = elegido AND state='queued' AND (next_attempt_at IS NULL OR next_attempt_at <= t)
     RETURNING … ;                                                 -- 0 filas ⇒ E ∪ {elegido}, §5.2.2
    -- cobro §5.3 a TODOS los solicitantes active del job (no a la reserva admin)
    UPDATE public.user_scheduler_state SET virtual_time = virtual_time + 1/weight,
           claims_charged = claims_charged + 1
     WHERE user_id IN (SELECT user_id FROM public.job_requester WHERE job_id = elegido AND state='active');
    -- ritmo: un único sorteo, persistido, que leen todos los selectores
    f := CASE WHEN s.brake_level > 0 THEN s.brake_recovery_interval_factor ELSE 1 END;
    s.next_start_not_before := t + s.start_interval_ms * f * (1 + s.start_jitter*(2*random()-1)) ms;
    UPDATE public.acquisition_scheduler SET next_start_not_before = s.next_start_not_before WHERE id=1;
    RETURN NEXT (job_id, track_id, variant_key, attempts, NULL); claimed := claimed + 1;
  END LOOP;
END
```

Consecuencias:
- **I6 en una transacción:** reclamación, cobro, ritmo y lectura del freno se confirman o revierten
  juntos. La función corre en la transacción **de quien llama**, así que un `ROLLBACK` después de
  `SELECT melora_claim_jobs(…)` deshace todo; es lo que hace trivial inyectar «rollback tras el cobro» (§8).
- **Una pista por llamada en producción.** Con `start_interval_ms > 0`, tras el primer arranque
  `next_start_not_before > t` y el bucle sale: el lote de slots de ADR-0005 §5.9(c) sólo se ejerce con
  intervalo 0 (el Gate). El worker con N slots llama de nuevo tras `retry_after_ms`. Ritmo y «una
  transacción» son compatibles porque el ritmo se evalúa dentro del bucle.
- **`max_parallel_jobs` es de instancia**, contado en la base (`in_flight`), no `slots × procesos`.
  Los slots de cada proceso (`worker_slots`, entorno) son capacidad local; con 2 procesos de 2 slots la
  instancia sigue en 2. Esto enmienda ADR-0005 §13 primer punto.
- El sondeo de 5 s (`acquisition/settings.py:97`) sigue; `LISTEN` es opcional (T3).

#### 2.4 `melora_scheduler_report`: quién escribe el freno [A]

El worker la llama **como primera sentencia** de la transacción en que cierra el intento (así el orden
de bloqueos es fila del planificador → fila del job, el mismo que en el claim; nunca al revés).
No toma la clave 4: le basta el bloqueo de la fila única. `p_outcome` ∈
`clean` · `rate_limited` · `bot_check` · `unavailable` · `neutral` (validado dentro, `RAISE` si no).

| Resultado | Efecto en `acquisition_scheduler` |
|---|---|
| `clean` (job → `available`) | `unavailable_streak = 0`; si `brake_level > 0`: `clean_since_brake += 1`, y al llegar a `brake_clean_to_recover` → `brake_level = 0`, `brake_reason = NULL` |
| `rate_limited`, `bot_check` | `brake_level += 1`; `brake_until = now + min(base·2^(level-1), brake_max_s)` (base = `brake_bot_base_s` para `bot_check`); `clean_since_brake = 0`; `unavailable_streak = 0`; evento de salud para el admin si `bot_check` (D-29) |
| `unavailable` | `unavailable_streak += 1`; al llegar a `unavailable_streak_to_brake` → como `rate_limited` con `brake_reason = 'unavailable_streak'` |
| `neutral` (validación, red, cancelación…) | nada |

Un aviso de bloqueo que llega **durante la recuperación** vuelve a frenar con el nivel siguiente.

### 3. Lo que ya decidió ADR-0005 y cómo queda dentro de la función

#### 3.1 Valores [D]

| Ajuste | Valor | Fuente |
|---|---|---|
| `max_parallel_jobs` | 2 | D-230 |
| `max_concurrent_jobs_per_user` | derivado: `max(1, floor(cap × 0,5))` = 1 | D-230, D-83 |
| ritmo | ~20 s ±25 % entre arranques cualesquiera | D-230 |
| freno | pausa total y luego 1 a la vez hasta ~20 limpias | D-230 |
| `admin_priority_max_share` | 50 % | **D-231** (`open-questions.md:4010-4016`) |
| `max_queue_wait` | 6 h | **D-231** |
| `fairness_cost_model` | `job_count` (coste 1). **El modelo `bytes` sale del alcance** | **D-231** |
| `max_active_requests_per_user` | sin cuota (`None`, como hoy, `acquisition/settings.py:43`) | **D-231** |
| `per_user_slot_share` 50 %, `claim_scan_limit` 16, `lock_timeout` 5 s | | D-83 |
| Techo de CPU del `worker` en compose | red de seguridad, valor a medir | D-230 |

Valores **[P]** (no están en D-230; aprobados por el owner en D-232, 2026-10-21; se miden en el paquete): `brake_base_s` 300,
`brake_bot_base_s` 1800, `brake_max_s` 3600, `brake_recovery_interval_factor` 2,
`unavailable_streak_to_brake` 3.

#### 3.2 Paso 1 (reserva admin) y pausa global: en el algoritmo, sin UI [A]

T8: se implementan en M15 dentro de la función (`admin_priority` existe, `0016:140`), probados con
SQL de fixture. Endpoint y pantalla en M24c. Así no se reabre el algoritmo serializado después.

#### 3.3 Anclaje perezoso: resuelve T7 (orden de claves) [A]

`advisory-lock-keys.md:17` (regla 5, ascendente: 4 antes que 5) contradice ADR-0005 §5.9(b)
(«primero usuario, después scheduler»). **Se resuelve haciendo que ninguna transacción tome 4 y 5.**

El anclaje de ADR-0005 §5.4 deja de hacerse en la admisión o al reanudar y se hace **en la propia
reclamación**, bajo la clave 4: al empezar, `melora_claim_jobs` calcula el conjunto `A` de usuarios
activos (≥1 `job_requester` `active` sobre un job elegible) y
- para `u ∈ A` con `was_active = false`: `V_u := max(V_u, min{V_v : v ∈ A, was_active(v)})` (si no hay
  ninguno previo, se deja), y `was_active := true`;
- para `u ∉ A` con `was_active = true`: `was_active := false`;
- si `A = ∅`: renormalización (`V -= min V`), sólo si `min V > 0`.

Por qué equivale (I8): un usuario que pausa sólo gana si alguien es servido mientras está fuera; y
cualquier servicio pasa por una reclamación, que lo marca `was_active = false`, así que al volver se le
re-ancla. Si nadie fue servido en medio, nadie avanzó y no hay nada que ganar. Admisión, pausa, reanudar
y rotación toman **sólo la 5**; reclamación **sólo la 4** (más la 10 al confirmar, por los disparadores
de 0034, en orden ascendente). `advisory-lock-keys.md` se actualiza en la pieza que lo implemente.

### 4. Freno: señales y clasificación [A]

#### 4.1 Qué dispara el freno

`_classify_failure` (`providers/youtube_music_audio.py:339-354`) sigue devolviendo una `FailureClass`
para el **job**. Además, el adaptador devuelve una **señal de bloqueo** aparte, porque la misma clase
mezcla casos distintos (`FORBIDDEN` incluye la restricción geográfica, `:346`, que no es bloqueo):

| Texto en stderr | Clase del job (hoy → M15) | Señal al freno |
|---|---|---|
| `HTTP Error 429`, `HTTP Error 403` | `RATE_LIMITED` (igual, `:350-351`) | `rate_limited` |
| `HTTP Error 402` | `UPSTREAM_CHANGED` → **`RATE_LIMITED`** | `rate_limited` (FAQ de yt-dlp) |
| `This content isn't available` (… try again later) | `UPSTREAM_CHANGED` (`:354`) → **`RATE_LIMITED`** | `rate_limited` (wiki de yt-dlp: es el límite de ritmo) |
| `Sign in to confirm you're not a bot` | `FORBIDDEN` (igual, `:347`) | `bot_check` |
| `video is unavailable` | `NOT_FOUND` (igual, `:341`) | `unavailable` (cuenta para la racha) |
| `not available in your country` | `FORBIDDEN` | ninguna |
| éxito | — | `clean` |
| cualquier otro | igual | `neutral` |

Orden: el texto de «content isn't available» se comprueba **antes** que la caída por defecto a
`UPSTREAM_CHANGED`. No hay valor nuevo de `FailureClass`.

#### 4.2 «video is unavailable»: racha, no señal suelta [A]

Un vídeo borrado es frecuente; un bloqueo de IP se presenta igual (yt-dlp #16747). Una sola aparición
no frena; **`unavailable_streak_to_brake` seguidas sin una limpia en medio** sí. El job sigue `failed`
como `NOT_FOUND` con «Try again» (D-82 §7, sin reintento automático). Riesgo aceptado: los jobs de la
racha que fueran un bloqueo quedan `failed` y el usuario los reintenta a mano.

#### 4.3 Sustituye al suelo de 5 min

`compute_backoff` pierde el suelo de `RATE_LIMITED` (`worker.py:180-185`); `rate_limited_floor_seconds`
(`acquisition/settings.py:74`) se retira. El job que falló vuelve a `queued` con su backoff normal; lo
que impide golpear a YouTube es el freno de instancia, que bloquea **todas** las reclamaciones. El resto
de ADR-0005 §8 (intentos de `RateLimited` contados aparte) no cambia.

#### 4.4 Extensible a búsqueda y catálogo (fuera de M15)

Dato **inferido, no medido**: búsqueda y catálogo (`providers/youtube_music.py`) salen por la misma
IP. El freno es una fila de instancia con una función de informe y otra de lectura, sin nada propio del
worker: `melora-api` podrá en el futuro informar señales y leer `brake_until` antes de llamar al
proveedor con una función gemela, sin cambiar el esquema. No se hace en M15.

### 5. Orden propio: D-227 (tocar rota) y D-228 (la suelta va la siguiente)

#### 5.1 Rotación [D-227, A]

Enmienda D-82 §8 / ADR-0005 §16.5: **el arrastre se sustituye por tocar.** Sea `L` el lote y `Q` sus
items cuya fila se ve `queued` (job `queued` con solicitud propia `active`/`paused`, **o** item
`deferred` que se proyecta como `queued`), en orden de `position`. Tocar `x ∈ Q`, con
`Q = [a, b, x, c, d]`, deja el orden relativo `[x, c, d, a, b]`. Se reasigna **el mismo multiconjunto
de `position` que tenía `Q`**, ordenado, a la secuencia nueva: los items fuera de `Q` (descargando,
terminados, `needs_pick`, `matching`) **no se mueven**. No hay único sobre `(bulk_id, position)`
(`0032_bulk_download.py:191-206`), así que la reescritura es un `UPDATE … FROM (VALUES …)` sin pasos
intermedios. Después, bajo la misma clave 5: recálculo de `eff_*` de las solicitudes afectadas
(ADR-0005 §16.6) y `revision += 1` del lote. Tocar el primero de `Q` es la identidad (idempotente).

| Estado de la fila tocada (lista con lote activo) | Qué hace tocarla |
|---|---|
| `not_available` | igual que hoy: confirmación de D-09 |
| `matching` | **nada** (sin acción): la identidad no está resuelta y no tiene job que ordenar; su `position` no cambia. Si luego entra en `Q`, la rotación ya la incluye |
| `queued` con lote | **rota** (`reprioritize_own`) |
| `queued` sin lote (suelta, D-228) | **sin acción**: ya va delante de todo lo de lotes (§5.2); muestra `#n` en Downloads y nada más. Desaparece el aviso de hoy |
| `downloading`, `available`, `failed`, `needs_pick` | igual que hoy |

**Qué lote rota.** En una pantalla de lista: el lote activo de esa lista. En **Downloads**: el lote al
que pertenece la fila; si la pista está en varios lotes activos del usuario, **el que gobierna su
rango** (`job_requester.eff_bulk_id`) **[O]**. Matiz que conviene saber antes del paquete: rotar pone la
pista la primera de **su** lote, no necesariamente la primera de todo lo del usuario, porque
`effective_rank` compara `position` absolutas entre lotes (§16.6). Es el alcance de D-227 («sólo el
Download all de esa lista»).

**Diferidas en Downloads.** Una fila diferida no tiene `job_id`. Si Downloads la muestra, lleva su
`bulk_id` y su `track_id` y el cliente usa el endpoint de lote (§6); el de `/me/downloads/{job_id}`
sólo sirve filas con job.

#### 5.2 Rango de las sueltas [D-228, A]

Resuelve T2. `loose_requested_at` se fija al pedir por el camino suelto (`ensure_playable` desde
búsqueda, confirmación de D-09, «Download» de una fila), **también si la solicitud ya existía por un
lote**. Rango:

```
si loose_requested_at no es nulo, o R(u,j) = ∅:
      (eff_local_rank = -1, eff_bulk_created_at = NULL, eff_bulk_id = NULL)
      -- con R = ∅ y loose_requested_at nulo se ordena por requested_at (caso residual)
si no: min_lex(position, -bulk.created_at, bulk.id) sobre R(u,j)   (ADR-0005 §16.6)
orden: eff_local_rank ASC, eff_bulk_created_at DESC NULLS LAST, eff_bulk_id NULLS FIRST,
       COALESCE(loose_requested_at, requested_at) ASC, job_id ASC
```

Las sueltas van antes que cualquier item de lote (`-1 < 0`) y, entre ellas, en el orden en que se
pidieron. No se persisten como lote de 1 (la enmienda M14 de ADR-0005 §16.0 sigue en pie).

#### 5.3 Posición propia `#n` (U4, T5) [A]

`queue_position` = índice 1-based de la fila entre **todas** las filas `queued` del usuario (solicitudes
`active`/`paused` sobre jobs `queued` **y** items `deferred` que se ven `queued`), en el orden de §5.2
(los diferidos con la clave de su propio item). Se calcula al leer en `melora-api`, no se materializa,
y **sólo en Downloads** (U4 sólo existe allí): no se calcula en cada lectura de lista. Nunca posición
global (ADR-0005 §5.8).

### 6. Contrato de API [A]

| Endpoint | Cuerpo | Respuesta | Errores |
|---|---|---|---|
| `POST /api/v1/me/bulk-downloads/{bulk_id}/rotate` | `{"track_id": uuid}` | `200 {"revision": int, "version": int}` | `404` lote ajeno o no activo · `409 conflict.not_queued` si la fila ya no está en `Q` (el cliente relee) |
| `POST /api/v1/me/downloads/{job_id}/rotate` | — | igual | `404` sin solicitud propia · `409 conflict.not_queued` · `409 conflict.not_in_bulk` si es suelta |
| `POST /api/v1/me/downloads/pause` | — | `200 {"paused_by_you": true, "version": int}` | idempotente |
| `POST /api/v1/me/downloads/resume` | — | `200 {"paused_by_you": false, "version": int}` | idempotente |

Todos con `downloads.manage.own` (ADR-0005 §12), revalidado en el servidor. Sin `If-Match`: la
rotación es relativa al estado actual y repetirla es idempotente; `revision` se emite para que el
cliente detecte cambios. El `reorder` con `item_order` completo de ADR-0011 §10.8 (`0011:530`) **no se
implementa en M15**: tras D-227 no tiene consumidor (la rotación es la forma compacta que pedía T9).

**Campos nuevos**, todos aditivos y nulables:
- Filas de `GET /me/downloads` y eventos SSE de estado: `queue_position` (int|null) y `queue_wait`
  (string|null, §1). Sólo no nulos con `availability = queued`. `TrackListItem` **no** los gana.
- Raíz de `GET /me/downloads`: `paused_by_you` (bool).
- `bulk.revision`: deja de ser `null` (ADR-0027:258) y pasa a entero.
- `SERVED_ACTIONS` (`track_row.py:293-295`) gana `reprioritize_own`, que se emite **sólo** en filas
  `queued` con lote (§5.1); en sueltas se omite.

**Discriminadores del cliente instalado** (memoria del proyecto: un campo «aditivo» ya rompió el
cliente una vez). Comprobado: los parsers que eligen tipo por presencia de clave son los de búsqueda
(`MeloraClient/lib/data/api/search_responses.dart:202`, `video_id`/`browse_id`; `:408`, `track`); los
campos nuevos no usan esas claves. `revision` ya se lee como `int?` (`bulk_downloads_repository.dart:51-65`,
`catalog_responses.dart:604`). Pendiente para la pieza del contrato: buscar discriminadores sobre la raíz
de `/me/downloads`. Efecto conocido: `download_sync_store.dart:375` compara filas por JSON, así que un
cambio de `queue_position` cuenta como cambio de fila (deseado).

**Versión de descargas de M19.** No hace falta disparador nuevo para las filas: la rotación escribe
`bulk_download_item` (disparador sin `WHEN`, `0034:162-166`) y `job_requester.eff_*` (sin `WHEN`,
`0033:160-165`); la reclamación cambia `acquisition_job.state` (`0034:148-155`); pausar y reanudar
escriben `job_requester`. Todo sube `user_download_version` una vez por usuario y transacción (memo,
`0033:79-82`). Lo único nuevo es el disparador de `paused_at` (§2.1), para que la bandera viaje aunque
el usuario no tenga filas en cola. **Límite aceptado:** el freno y la pausa de admin son de instancia y
no suben la versión de nadie; el `queue_wait` correspondiente llega con la siguiente lectura (sondeo de
respaldo de 30 s con el canal abierto, D-223). Que `#n` de las demás filas cambie tras cada reclamación
llega por el evento del job reclamado (que es del mismo usuario) y el cliente renumera el grupo.

Cliente (para la especificación, no decidido aquí): el aviso de hoy al tocar una fila en cola
(`detail_scaffold.dart:914-915`, `app_strings.dart:1445`) se sustituye por la rotación; la nota U1 pierde
«Drag» **[P]**: «Tracks download in the order you see them. Tap a queued track to download it next.»

### 7. Worker multi-slot (T3) [A]

N tareas por proceso (`worker_slots`, entorno), cada una con su latido y su plazo
(`acquire_timeout_seconds`). Un único bucle de reclamación por proceso llama a
`melora_claim_jobs(worker_id, slots_libres, lease_ttl)` y reparte lo que vuelva; si vuelve vacío,
duerme `min(retry_after_ms, sondeo)`. El reaper y la renovación del lease no cambian (ADR-0005 §9).

### 8. Arnés del Scheduler Concurrency Gate [A]

**Va antes que el worker multi-slot**, porque es lo que lo prueba. Va en `tests/concurrency/` con su
propio marcador, contra `melora_ci` del compose (PostgreSQL real; recurso compartido, nunca en paralelo
con otra batería del servidor).

**Selectores = procesos del sistema operativo**, lanzados en el host Windows con `multiprocessing`
(`spawn`), cada uno con su conexión. Ejecutan el **camino de producción**: el bucle real del worker con
un proveedor de audio falso (devuelve un fichero de prueba tras 5-200 ms aleatorios e informa el
resultado que el caso pida). Así se prueba función + envoltorio Python, no un sustituto.
**Limpieza obligatoria** (`.claude/rules/background-tasks.md`): la fixture termina cada proceso lanzado
—trampas de `kill -9` incluidas— en un `finally`, con `join(timeout)` acotado y `kill()` si no sale.

**Topologías = matriz de ajustes, no dos caminos de código**: (A) 1 proceso × 4 slots; (B) 4 procesos
× 1 slot. Fixture: `max_parallel_jobs = 4`, `start_interval_ms = 0` salvo en los casos de ritmo.
Cada invariante de la tabla corre en **las dos** y **≥ 20 repeticiones** (criterio «de forma repetida»).

**Inyección de fallos:**
- *`kill -9`*: un selector «trampa» abre transacción, hace `SELECT melora_claim_jobs(…)`, avisa por
  una tubería y se bloquea; el padre lo mata con `Process.kill()` (en Windows, `TerminateProcess`; el
  socket se cierra y PostgreSQL revierte y suelta la clave 4).
- *Rollback tras el cobro*: en una conexión, `BEGIN; SELECT melora_claim_jobs(…); ROLLBACK;`. Trivial
  porque la función corre en la transacción de quien llama.
- *Vencimiento del lease*: `lease_ttl` de 2 s, un worker que reclama y se mata sin latir; se ejecuta el
  reaper y se reclama otra vez.
- Las cuotas no existen en producción (D-231); **I9 e I15 fijan una cuota de prueba por ajuste**, si no
  pasarían por vacío.

**Qué afirma cada invariante** (ADR-0005 §15, reformulados donde M15 lo exige):

| # | Afirmación medible |
|---|---|
| I3 | Con intervalo 0, K = 4 y M ≥ K elegibles, `count(state IN ('downloading','validating'))` alcanza K en ≤ 2 s. **Reformulado:** con intervalo `X > 0`, el k-ésimo arranque ocurre en ≤ `k·X·1,25 + 2 s` (ADR-0005 §15 no preveía el ritmo) |
| I4 | Muestreo continuo y reconstrucción por intervalos de `job_attempt`: con ≥ 2 usuarios con cabeza, ningún usuario tiene más de `max_concurrent_jobs_per_user` en vuelo |
| I5 | A con 2 000 jobs, B inserta 1 con A ya en marcha: B se reclama en ≤ (usuarios activos + K) reclamaciones tras su inserción |
| I6 | Tras rollbacks, kills y vencimientos: para cada usuario, `claims_charged` = nº de **reclamaciones confirmadas** (filas de `job_attempt`, no jobs distintos) en las que era solicitante `active`; `virtual_time` = `claims_charged / weight` (job_count) |
| I12 | N procesos crean el mismo «Download all» a la vez: un item por pista, una solicitud por job, ningún job duplicado |
| I13 | Pista en dos lotes del usuario: un job, una solicitud, dos items; cancelar uno deja la solicitud `active` y recalcula `eff_*`; cancelar los dos la cancela |
| I14 | Rotaciones concurrentes (N procesos) sobre dos lotes solapados: `eff_*` = derivación de §5.2 para todas las filas, y el orden es total. **Se escribe contra D-227 (rotar), no contra el arrastre** |
| I15 | Con cuota de prueba ≪ lote: el lote entra entero, ninguna pista falla por cuota, las diferidas se admiten en orden de `effective_rank` hasta agotarse **con el disparador por evento desactivado** (sólo el drenador de `melora-api`, `classid 9`, enmienda M14 de §5.7) |
| I16 (nuevo) | **Ritmo**: con intervalo 300 ms ±25 %, en ambas topologías, dos arranques consecutivos (ordenados por `job_attempt`) distan ≥ 225 ms |
| I17 (nuevo) | **Freno**: tras un `rate_limited`, cero reclamaciones hasta `brake_until`; luego nunca > 1 en vuelo hasta `brake_clean_to_recover` limpias; otra señal en recuperación re-frena con nivel mayor |
| I18 (nuevo) | **Tres pausas**: matriz 2×2×2 de (pausa propia, freno, admin); el fin del freno no reactiva al pausado; «Resume all» no levanta freno ni admin; un job de un usuario pausado que falla y vuelve a `queued` no se reclama |

I1, I2, I7, I8, I9, I10 e I11 se prueban con el mismo arnés. Además valida `per_user_slot_share`,
`claim_scan_limit`, `lock_timeout` y las claves 4, 5 y 10 (D-83 §2).

**Criterio de cierre** (ADR-0005 §15, más lo nuevo): I3-I6 **y I16-I17** repetidos en las dos
topologías; I12-I15 en las mismas condiciones.

### 9. Orden de piezas sugerido (la especificación lo reparte)

1. 0035 esquema + rellenos (+ `TRUNCATE`). 2. 0036 funciones con pruebas unitarias SQL. 3. Arnés
del Gate contra el worker de un slot (topología B ya ejercita la función). 4. Worker multi-slot +
topología A. 5. Freno en el adaptador y el worker (clasificación §4.1). 6. Rango de sueltas + rotación +
endpoints. 7. Pausa propia + endpoints. 8. Campos `queue_position`/`queue_wait`. 9. Cliente.

## Rationale

- La función `SECURITY DEFINER` es el cambio mínimo: el worker no gana ningún permiso sobre datos
  privados, la decisión sigue serializada (clave 4) y en una transacción, y las dos topologías ejecutan
  literalmente el mismo código. El despachador en `melora-api` (T1-b) añadía un proceso al camino
  crítico; dar `SELECT` al worker (T1-c) rompe la frontera 7.
- Ritmo y freno en la misma fila y la misma transacción que la reclamación: es la única forma de que
  «20 s entre dos arranques cualesquiera» sea cierto con N procesos.
- Anclaje perezoso: elimina la única transacción que necesitaba dos claves.

## Consequences

**Positivas:** equidad, ritmo y freno idénticos en cualquier despliegue; el Gate puede inyectar rollback
sin trucos; la pausa propia, el freno y la pausa admin no se pisan.
**Negativas:** la lógica de selección vive en PL/pgSQL (más difícil de depurar que Python; mitigado por
el arnés); el sondeo de 5 s añade hasta 5 s de latencia al primer arranque; el freno y la pausa admin
llegan a la UI con el sondeo de respaldo; una racha de «video is unavailable» real (vídeos borrados)
frena la instancia unos minutos sin necesidad.

## Qué queda abierto

1. Textos de U10 y nota U1 (**[P]**), y que la pausa propia no corte lo que ya descarga: paquete de M15.
2. Valores **[P]** del freno (§3.1): se miden en el paquete (`m15-concurrency-research.md` §5.5).
3. Regla de Downloads «el lote que gobierna» (**[O]**).
4. Endpoint y pantalla de `max_parallel_jobs`, ritmo y pausa global: M24c.
5. Extender el freno a búsqueda y catálogo (§4.4).
6. ADR-0011 debe recoger §6 (rotate, pause/resume, campos) y retirar `reorder` de §10.8 para M15;
   `advisory-lock-keys.md` debe recoger el uso de las claves 4 y 5 de §3.3. **No editados aquí.**

## Validation / revisit trigger

Bloqueos de YouTube en el paquete con estos valores; `claim_abandoned` > 1/min; más de 20 reclamaciones/s;
ritmo real medido por encima de ~200/h.

---

## Enmiendas que este ADR declara

Aplicadas el 2026-10-21 como sección «Enmienda 2026-10-21 (M15, ADR-0028)» al final de
`docs/decisions/0005-jobs-and-downloads.md` y de `docs/decisions/0003-meloraserver-architecture.md`
(frontera 7). ADR-0011 y `advisory-lock-keys.md` quedan pendientes (ver «Qué queda abierto», 6).
