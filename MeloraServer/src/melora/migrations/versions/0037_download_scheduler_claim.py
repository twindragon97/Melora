"""Reclamación del planificador de descargas (M15 S2b, ADR-0028 §2.3, §3.3, §3.4).

Revision ID: 0037_download_scheduler_claim
Revises: 0036_download_scheduler_report
Create Date: 2026-10-22

`docs/specifications/m15-queue.md` §1.2. Una función, `melora_claim_jobs(p_worker_id,
p_max, p_lease_ttl)`, la que elige la siguiente descarga. El worker **todavía no la
llama** (S3a), así que crearla no cambia ningún comportamiento.

Qué hace, en una transacción corta (la del que llama) y con la clave 4:
olvido perezoso de la escalada, pausa del admin y freno (centinela), recorte de
`p_max`, anclaje perezoso y renormalización (§3.3), y un bucle que, por cada hueco,
elige (reserva admin, cabezas envejecidas, cabezas por `V_u` más bajo, §3.4), toma las
solicitudes del job `FOR SHARE NOWAIT`, las filas `user_scheduler_state` de esa
instantánea `FOR UPDATE NOWAIT`, el job `FOR UPDATE NOWAIT`, lo pasa a `downloading`,
cobra a la instantánea (salvo la reserva admin), inserta el `job_attempt` y sortea el
siguiente arranque (ritmo). Un candidato que falla (`lock_not_available` o `MLR01`)
revierte sólo su iteración y excluye a su portador (`E_users`) o al job (`E_jobs`).
Devuelve de 1 a `p_max` filas de reclamación **o** una fila centinela (`job_id` nulo,
`retry_after_ms` = cuánto esperar o `NULL`); nunca las dos cosas.

Plantilla de `0033`/`0036`: propiedad de `melora_owner`, `SECURITY DEFINER`,
`search_path = pg_catalog, pg_temp`, `lock_timeout = '5s'`, tablas cualificadas con
`public.`, `REVOKE ALL ... FROM PUBLIC` justo tras el `CREATE`, `EXECUTE` sólo para
`melora_worker`, sin SQL dinámico y `RAISE` con mensaje constante.

Orden de bloqueo (ADR §2.5, `docs/specifications/advisory-lock-keys.md`): clave 4 ->
`acquisition_scheduler` -> anclaje: uss `FOR UPDATE SKIP LOCKED` -> solicitudes del job
`FOR SHARE NOWAIT` -> uss de la instantánea `FOR UPDATE NOWAIT` -> job `NOWAIT` ->
`job_attempt` nuevo -> clave 10 al confirmar (disparadores diferidos).

SQLSTATE: `MLR01` (carrera perdida: sin cobro, se salta el candidato), `MLR09` (falta
la fila del planificador o una fila uss: defecto de migración, no se crea al vuelo),
`22023` (argumento inválido) y `MLR06` (comprobación de esta migración; `MLR04` es la
de la 0035 y `MLR05` la de la 0036).

D2-S.4 (inanición por `NOWAIT`): un job cuya fila de solicitud o uss esté ocupada en
cada reclamación se salta cada vez. Las transacciones que las ocupan (pausa, rotación,
admisión, cancelación) duran milisegundos y la siguiente reclamación lo vuelve a
intentar, así que no hay inanición sostenida salvo un `melora-api` que retuviera esas
filas, que ya sería un defecto propio. No se añade mecanismo.

Decisiones donde el ADR no es literal (a revisar):
- Los nombres de las columnas de `RETURNS TABLE` (`job_id`, `attempts`, ...) son
  variables de PL/pgSQL y chocan con columnas reales: todas las tablas llevan alias y
  se califica cada columna; `#variable_conflict use_column` queda de respaldo.
- Envejecidas (§3.4): entre cabezas envejecidas manda la más antigua
  (`first_eligible_at`), luego `V_u`; las no envejecidas, por `V_u`, `first_eligible_at`,
  `job_id`.
- Relajación del tope por usuario (ADR-0005 §5.10): si ninguna cabeza de un usuario
  bajo tope existe **y** en esta llamada no se ha excluido a ningún portador, se repite
  la selección sin el tope. Con `E_users` no vacío no se relaja: sus cabezas existían y
  sólo fallaron por contención, así que ceder el hueco a un usuario en tope sería
  quitárselo a otro.
- Tope por usuario: los jobs con `admin_priority` no cuentan (ADR-0005 §5.10).
- Reserva admin: `floor(admin_priority_max_share * cap)` recortada a `cap - 1` (al
  menos un hueco para el pool justo, ADR-0005 §5.6). Sólo elige jobs con alguna
  solicitud `active`; sin ella la reclamación abortaría siempre por `MLR01`.
- La reserva, el ritmo y el tope usan `cap` (1 en recuperación del freno), no
  `max_parallel_jobs`.
- El anclaje bloquea sólo las filas uss cuyo `was_active` va a cambiar; la
  renormalización exige conseguir **todas** las filas y que el mínimo sea mayor que 0.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

revision: str = "0037_download_scheduler_claim"
down_revision: Union[str, None] = "0036_download_scheduler_report"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_CLAIM_JOBS_SIGNATURE = "public.melora_claim_jobs(text, integer, interval)"

_CLAIM_JOBS_FUNCTION = """
CREATE FUNCTION public.melora_claim_jobs(
    p_worker_id text, p_max integer, p_lease_ttl interval
) RETURNS TABLE (
    job_id uuid, track_id uuid, variant_key text,
    attempts integer, attempt_no integer, retry_after_ms integer
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
SET lock_timeout = '5s'
AS $body$
#variable_conflict use_column
DECLARE
    s public.acquisition_scheduler%ROWTYPE;
    t timestamptz;
    cap integer;
    lim integer;
    per_user_cap integer;
    admin_limit integer;
    admin_in_flight integer;
    in_flight integer;
    claimed integer := 0;
    skipped integer := 0;
    retry_ms integer := NULL;
    next_start timestamptz;
    interval_factor numeric;
    e_users uuid[] := '{}';
    e_jobs uuid[] := '{}';
    chosen uuid;
    carrier uuid;
    by_reserve boolean;
    payers uuid[];
    locked_count integer;
    claimed_track uuid;
    claimed_variant text;
    claimed_attempts integer;
    new_attempt_no integer;
    active_ids uuid[];
    anchored uuid[];
    anchor_min double precision;
    locked_all uuid[];
    total_users integer;
    min_virtual_time double precision;
BEGIN
    -- 1. Validación, antes de tomar ninguna clave ni fila.
    IF p_worker_id IS NULL OR pg_catalog.length(p_worker_id) NOT BETWEEN 1 AND 128 THEN
        RAISE EXCEPTION 'invalid worker id' USING ERRCODE = '22023';
    END IF;
    IF p_max IS NULL OR p_max < 1 OR p_max > 64 THEN
        RAISE EXCEPTION 'invalid max' USING ERRCODE = '22023';
    END IF;
    IF p_lease_ttl IS NULL
       OR p_lease_ttl < interval '1 second' OR p_lease_ttl > interval '1 hour' THEN
        RAISE EXCEPTION 'lease ttl out of range' USING ERRCODE = '22023';
    END IF;

    PERFORM pg_catalog.pg_advisory_xact_lock(4, 0);
    SELECT * INTO s FROM public.acquisition_scheduler AS scheduler
    WHERE scheduler.id = 1 FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'scheduler state missing' USING ERRCODE = 'MLR09';
    END IF;
    t := pg_catalog.clock_timestamp();

    -- 2. Olvido perezoso de la escalada (D-236, D2-4): sólo con el freno terminado.
    IF s.brake_level > 0
       AND s.brake_until <= t
       AND t - greatest(s.brake_until, s.last_signal_at)
           >= pg_catalog.make_interval(secs => s.brake_decay_s) THEN
        UPDATE public.acquisition_scheduler AS scheduler
        SET brake_level = 0, clean_since_brake = 0, brake_reason = NULL,
            brake_signal_jobs = '{}'
        WHERE scheduler.id = 1
        RETURNING * INTO s;
    END IF;

    -- 3. Pausas de instancia: una fila centinela. Los demás campos de salida siguen
    -- nulos porque todavía no se ha emitido ninguna fila.
    IF s.admin_paused_at IS NOT NULL THEN
        retry_after_ms := NULL;
        RETURN NEXT;
        RETURN;
    END IF;
    IF s.brake_until > t THEN
        retry_after_ms := greatest(
            1, pg_catalog.ceil(extract(epoch FROM (s.brake_until - t)) * 1000)
        )::integer;
        RETURN NEXT;
        RETURN;
    END IF;

    cap := CASE WHEN s.brake_level > 0 THEN 1 ELSE s.max_parallel_jobs END;
    lim := least(p_max, cap);
    per_user_cap := greatest(1, pg_catalog.floor(cap * s.per_user_slot_share))::integer;
    admin_limit := least(
        pg_catalog.floor(cap * s.admin_priority_max_share)::integer, cap - 1
    );
    next_start := s.next_start_not_before;

    -- 4. Anclaje perezoso y renormalización (ADR §3.3). Las filas uss que cambian de
    -- `was_active` se bloquean con SKIP LOCKED (fuera de orden, sin esperar, D2-3): una
    -- ocupada se salta y ese usuario se ancla en la siguiente llamada.
    active_ids := ARRAY(
        SELECT DISTINCT requester.user_id
        FROM public.job_requester AS requester
        JOIN public.acquisition_job AS job ON job.id = requester.job_id
        WHERE requester.state = 'active'
          AND job.state IN ('queued', 'downloading', 'validating')
    );
    anchored := ARRAY(
        SELECT state_row.user_id
        FROM public.user_scheduler_state AS state_row
        WHERE (NOT state_row.was_active AND state_row.user_id = ANY (active_ids))
           OR (state_row.was_active AND NOT (state_row.user_id = ANY (active_ids)))
        ORDER BY state_row.user_id
        FOR UPDATE OF state_row SKIP LOCKED
    );
    IF pg_catalog.cardinality(anchored) > 0 THEN
        SELECT pg_catalog.min(state_row.virtual_time) INTO anchor_min
        FROM public.user_scheduler_state AS state_row
        WHERE state_row.was_active AND state_row.user_id = ANY (active_ids);
        UPDATE public.user_scheduler_state AS state_row
        SET virtual_time = CASE
                WHEN NOT state_row.was_active
                    THEN greatest(state_row.virtual_time,
                                  COALESCE(anchor_min, state_row.virtual_time))
                ELSE state_row.virtual_time
            END,
            was_active = NOT state_row.was_active
        WHERE state_row.user_id = ANY (anchored);
    END IF;
    IF pg_catalog.cardinality(active_ids) = 0 THEN
        locked_all := ARRAY(
            SELECT state_row.user_id
            FROM public.user_scheduler_state AS state_row
            ORDER BY state_row.user_id
            FOR UPDATE OF state_row SKIP LOCKED
        );
        SELECT pg_catalog.count(*)::integer, pg_catalog.min(state_row.virtual_time)
        INTO total_users, min_virtual_time
        FROM public.user_scheduler_state AS state_row;
        IF pg_catalog.cardinality(locked_all) = total_users AND min_virtual_time > 0 THEN
            UPDATE public.user_scheduler_state AS state_row
            SET virtual_time = state_row.virtual_time - min_virtual_time;
        END IF;
    END IF;

    -- 5. Bucle de reclamación.
    LOOP
        EXIT WHEN claimed >= lim OR skipped >= s.claim_scan_limit;
        IF next_start IS NOT NULL AND next_start > t THEN
            retry_ms := greatest(
                1, pg_catalog.ceil(extract(epoch FROM (next_start - t)) * 1000)
            )::integer;
            EXIT;
        END IF;
        SELECT pg_catalog.count(*)::integer INTO in_flight
        FROM public.acquisition_job AS job
        WHERE job.state IN ('downloading', 'validating');
        EXIT WHEN in_flight >= cap;

        chosen := NULL;
        carrier := NULL;
        by_reserve := false;

        -- Paso 1: reserva admin (por job, sin portador).
        IF admin_limit > 0 THEN
            SELECT pg_catalog.count(*)::integer INTO admin_in_flight
            FROM public.acquisition_job AS job
            WHERE job.state IN ('downloading', 'validating')
              AND job.admin_priority IS NOT NULL;
            IF admin_in_flight < admin_limit THEN
                SELECT job.id INTO chosen
                FROM public.acquisition_job AS job
                WHERE job.state = 'queued'
                  AND job.admin_priority IS NOT NULL
                  AND (job.next_attempt_at IS NULL OR job.next_attempt_at <= t)
                  AND job.id <> ALL (e_jobs)
                  AND EXISTS (
                      SELECT 1 FROM public.job_requester AS requester
                      WHERE requester.job_id = job.id AND requester.state = 'active'
                  )
                ORDER BY job.admin_priority DESC, job.created_at ASC, job.id ASC
                LIMIT 1;
                by_reserve := chosen IS NOT NULL;
            END IF;
        END IF;

        -- Pasos 2 y 3: la cabeza de cada usuario (orden propio, ADR §5.2); primero
        -- las envejecidas, luego el menor V_u. Pasada 1 con el tope por usuario;
        -- pasada 2 lo relaja si no queda ninguna cabeza (ADR-0005 §5.10).
        IF NOT by_reserve THEN
            FOR pass IN 1..2 LOOP
                IF pass = 2 AND pg_catalog.cardinality(e_users) > 0 THEN
                    EXIT;
                END IF;
                SELECT head.head_job, head.head_user INTO chosen, carrier
                FROM (
                    SELECT DISTINCT ON (requester.user_id)
                        requester.user_id AS head_user,
                        job.id AS head_job,
                        job.first_eligible_at AS head_first_eligible_at,
                        (job.first_eligible_at
                            < t - pg_catalog.make_interval(secs => s.max_queue_wait_s)
                        ) AS head_is_aged
                    FROM public.job_requester AS requester
                    JOIN public.acquisition_job AS job ON job.id = requester.job_id
                    WHERE requester.state = 'active'
                      AND job.state = 'queued'
                      AND (job.next_attempt_at IS NULL OR job.next_attempt_at <= t)
                      AND requester.user_id <> ALL (e_users)
                      AND (
                          pass = 2
                          OR (
                              SELECT pg_catalog.count(*)
                              FROM public.job_requester AS own_requester
                              JOIN public.acquisition_job AS own_job
                                  ON own_job.id = own_requester.job_id
                              WHERE own_requester.user_id = requester.user_id
                                AND own_requester.state = 'active'
                                AND own_job.state IN ('downloading', 'validating')
                                AND own_job.admin_priority IS NULL
                          ) < per_user_cap
                      )
                    ORDER BY requester.user_id,
                             requester.eff_local_rank ASC,
                             requester.eff_bulk_created_at DESC NULLS LAST,
                             requester.eff_bulk_id ASC NULLS FIRST,
                             COALESCE(requester.loose_requested_at, requester.requested_at) ASC,
                             job.id ASC
                ) AS head
                LEFT JOIN public.user_scheduler_state AS state_row
                    ON state_row.user_id = head.head_user
                ORDER BY head.head_is_aged DESC,
                         CASE WHEN head.head_is_aged THEN head.head_first_eligible_at END ASC,
                         COALESCE(state_row.virtual_time, 0) ASC,
                         head.head_first_eligible_at ASC,
                         head.head_job ASC
                LIMIT 1;
                EXIT WHEN chosen IS NOT NULL;
            END LOOP;
        END IF;
        EXIT WHEN chosen IS NULL;

        BEGIN
            -- (a) Instantánea única de solicitantes, en orden y sin esperar (R-M1).
            payers := ARRAY(
                SELECT requester.user_id
                FROM public.job_requester AS requester
                WHERE requester.job_id = chosen AND requester.state = 'active'
                ORDER BY requester.user_id
                FOR SHARE NOWAIT
            );
            IF pg_catalog.cardinality(payers) = 0 THEN
                RAISE EXCEPTION 'race lost' USING ERRCODE = 'MLR01';
            END IF;

            -- (b) Filas uss de ESA instantánea, antes que el job (R-H1).
            PERFORM 1 FROM public.user_scheduler_state AS state_row
            WHERE state_row.user_id = ANY (payers)
            ORDER BY state_row.user_id
            FOR UPDATE NOWAIT;
            GET DIAGNOSTICS locked_count = ROW_COUNT;
            IF locked_count <> pg_catalog.cardinality(payers) THEN
                RAISE EXCEPTION 'scheduler state missing' USING ERRCODE = 'MLR09';
            END IF;

            -- (c) El job, sin esperar; condición completa.
            PERFORM 1 FROM public.acquisition_job AS job
            WHERE job.id = chosen FOR UPDATE NOWAIT;
            UPDATE public.acquisition_job AS job
            SET state = 'downloading', phase = 'probing',
                locked_by = p_worker_id, lease_expires_at = t + p_lease_ttl
            WHERE job.id = chosen
              AND job.state = 'queued'
              AND (job.next_attempt_at IS NULL OR job.next_attempt_at <= t)
              AND EXISTS (
                  SELECT 1 FROM public.job_requester AS requester
                  WHERE requester.job_id = chosen AND requester.state = 'active'
              )
            RETURNING job.track_id, job.variant_key, job.attempts
            INTO claimed_track, claimed_variant, claimed_attempts;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'race lost' USING ERRCODE = 'MLR01';
            END IF;

            -- (d) Cobro a la instantánea, sobre filas ya bloqueadas en (b). La reserva
            -- admin no cobra a nadie (ADR-0005 §5.2 paso 1).
            IF NOT by_reserve THEN
                UPDATE public.user_scheduler_state AS state_row
                SET virtual_time = state_row.virtual_time + 1,
                    claims_charged = state_row.claims_charged + 1
                WHERE state_row.user_id = ANY (payers);
            END IF;

            -- (e) El intento, en la MISMA transacción (R-H2).
            INSERT INTO public.job_attempt AS new_attempt
                (id, job_id, attempt_no, worker_id, started_at)
            SELECT pg_catalog.gen_random_uuid(), chosen,
                   COALESCE(pg_catalog.max(earlier.attempt_no), 0) + 1,
                   p_worker_id, pg_catalog.clock_timestamp()
            FROM public.job_attempt AS earlier
            WHERE earlier.job_id = chosen
            RETURNING new_attempt.attempt_no INTO new_attempt_no;

            -- (f) Ritmo: un único sorteo, persistido. Lo último que puede fallar.
            interval_factor := CASE WHEN s.brake_level > 0
                THEN s.brake_recovery_interval_factor ELSE 1 END;
            next_start := t + pg_catalog.make_interval(
                secs => (
                    s.start_interval_ms::double precision
                    * interval_factor::double precision
                    * (1 + s.start_jitter::double precision * (2 * pg_catalog.random() - 1))
                ) / 1000.0
            );
            UPDATE public.acquisition_scheduler AS scheduler
            SET next_start_not_before = next_start
            WHERE scheduler.id = 1;
        EXCEPTION WHEN lock_not_available OR SQLSTATE 'MLR01' THEN
            IF carrier IS NULL THEN
                e_jobs := e_jobs || chosen;
            ELSE
                e_users := e_users || carrier;
            END IF;
            skipped := skipped + 1;
            CONTINUE;
        END;

        -- Fuera del sub-bloque: una fila emitida no se retira al revertir la subtransacción.
        job_id := chosen;
        track_id := claimed_track;
        variant_key := claimed_variant;
        attempts := claimed_attempts;
        attempt_no := new_attempt_no;
        retry_after_ms := NULL;
        RETURN NEXT;
        claimed := claimed + 1;
    END LOOP;

    IF claimed = 0 THEN
        job_id := NULL;
        track_id := NULL;
        variant_key := NULL;
        attempts := NULL;
        attempt_no := NULL;
        retry_after_ms := retry_ms;
        RETURN NEXT;
    END IF;
    RETURN;
END;
$body$
"""


def _verify_functions(app_role: str, worker_role: str) -> None:
    """Aborta si la función es de un superusuario o tiene `EXECUTE` de más."""
    op.execute(
        f"""
DO $check$
BEGIN
    IF EXISTS (
        SELECT 1 FROM pg_catalog.pg_proc AS proc
        JOIN pg_catalog.pg_roles AS owner_role ON owner_role.oid = proc.proowner
        WHERE proc.oid = '{_CLAIM_JOBS_SIGNATURE}'::regprocedure AND owner_role.rolsuper
    ) THEN
        RAISE EXCEPTION 'scheduler function owned by a superuser' USING ERRCODE = 'MLR06';
    END IF;
    IF NOT pg_catalog.has_function_privilege('{worker_role}', '{_CLAIM_JOBS_SIGNATURE}'::regprocedure, 'EXECUTE')
       OR pg_catalog.has_function_privilege('{app_role}', '{_CLAIM_JOBS_SIGNATURE}'::regprocedure, 'EXECUTE')
       OR EXISTS (
           SELECT 1 FROM pg_catalog.pg_proc AS proc,
                pg_catalog.aclexplode(proc.proacl) AS acl
           WHERE proc.oid = '{_CLAIM_JOBS_SIGNATURE}'::regprocedure AND acl.grantee = 0
       ) THEN
        RAISE EXCEPTION 'unexpected EXECUTE privilege on scheduler function'
            USING ERRCODE = 'MLR06';
    END IF;
END
$check$
"""
    )


def upgrade() -> None:
    settings = load_settings()
    app_role = validate_role_name(settings.db_app.user)
    worker_role = validate_role_name(settings.db_worker.user)

    op.execute(_CLAIM_JOBS_FUNCTION)
    op.execute(f"REVOKE ALL ON FUNCTION {_CLAIM_JOBS_SIGNATURE} FROM PUBLIC")
    op.execute(f'GRANT EXECUTE ON FUNCTION {_CLAIM_JOBS_SIGNATURE} TO "{worker_role}"')

    _verify_functions(app_role, worker_role)


def downgrade() -> None:
    op.execute(f"DROP FUNCTION {_CLAIM_JOBS_SIGNATURE}")
