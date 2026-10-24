"""Informe y latido del planificador de descargas (M15 S2a, ADR-0028 §2.2, §2.4, §4.2).

Revision ID: 0036_download_scheduler_report
Revises: 0035_download_scheduler_schema
Create Date: 2026-10-22

`docs/specifications/m15-queue.md` §1.2. Dos funciones; `melora_claim_jobs` es la
0037. El worker **todavía no las llama** (S3), así que crearlas no cambia ningún
comportamiento.

- `melora_renew_lease(p_worker_id, p_job_id, p_attempt_no, p_lease_ttl)`: el latido.
  Escribe `lease_expires_at` con el reloj de la base sólo si el job sigue siendo de
  ese worker **y** el intento `p_attempt_no` sigue abierto. Si no, `false`. Valida
  `p_lease_ttl` entre 1 s y 1 h (D3-B3 / D3-A3), igual que la reclamación.
- `melora_scheduler_report(p_worker_id, p_job_id, p_attempt_no, p_outcome)`: el
  informe del intento, atado a job, lease e intento (A-H1, D2-1), y la máquina del
  freno de §4.2 (absorción, escalada que exige señales de >= 2 jobs distintos, job
  repetido, olvido D-236 que cuenta desde `greatest(brake_until, last_signal_at)` y
  nunca con el freno activo, racha de `unavailable` que cuenta sólo solicitantes
  `active`/`paused`). Devuelve el nombre del evento de salud o `NULL`.

Plantilla de `0033`: propiedad de `melora_owner`, `SECURITY DEFINER`,
`search_path = pg_catalog, pg_temp`, `lock_timeout = '5s'`, tablas cualificadas con
`public.`, `REVOKE ALL ... FROM PUBLIC` justo tras el `CREATE`, `EXECUTE` sólo para
`melora_worker`, sin SQL dinámico, y `RAISE` con mensaje constante (nunca interpola
argumentos ni valores de filas). La migración aborta si el propietario efectivo es
superusuario o si los privilegios no son los esperados.

SQLSTATE: `22023` (argumento inválido), `MLR02` (informe repetido o intento/lease
que ya no es de quien informa, ADR §2.4), `MLR09` (falta la fila del planificador:
defecto de migración, no se crea al vuelo) y `MLR05` (comprobación de esta
migración; `MLR04` es la de la 0035).

D2-S.5 (el informe retiene la fila global): `melora_scheduler_report` toma
`acquisition_scheduler ... FOR UPDATE` y la retiene hasta el `COMMIT` de la
transacción de cierre. Por eso esa transacción sólo puede contener SQL (spec §1.3,
A-H3) y una reclamación concurrente espera como mucho esa duración; con
`lock_timeout` de 5 s, el `55P03` resultante lo trata el worker como «vacío».

Orden de bloqueo (ADR §2.5): informe = planificador -> job -> `job_attempt`;
latido = job -> `job_attempt` (lectura). La clave 10 la toma al confirmar el
disparador diferido que sube `user_download_version`; estas funciones no la piden.

Decisiones donde el ADR no es literal (a revisar):
- Una `unavailable` que no cuenta (intento anterior `not_found`, o absorbida) no
  toca `last_signal_at`: no es una señal de bloqueo.
- Al llegar `brake_clean_to_recover` limpias no se pone `clean_since_brake` a 0; lo
  pone a 0 la siguiente señal y el olvido.
- El freno por racha de `unavailable` sí pone `clean_since_brake = 0`: sin eso una
  recuperación a medias heredaría sus limpias.
- `brake_signal_jobs` se acota a `1 + ceil(log2(brake_max_s / brake_base_s))` ids
  (5 con D-232), calculado de la configuración.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

revision: str = "0036_download_scheduler_report"
down_revision: Union[str, None] = "0035_download_scheduler_schema"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_RENEW_LEASE_SIGNATURE = "public.melora_renew_lease(text, uuid, integer, interval)"
_SCHEDULER_REPORT_SIGNATURE = "public.melora_scheduler_report(text, uuid, integer, text)"
_FUNCTION_SIGNATURES = (_RENEW_LEASE_SIGNATURE, _SCHEDULER_REPORT_SIGNATURE)

_RENEW_LEASE_FUNCTION = """
CREATE FUNCTION public.melora_renew_lease(
    p_worker_id text, p_job_id uuid, p_attempt_no integer, p_lease_ttl interval
) RETURNS boolean
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
SET lock_timeout = '5s'
AS $body$
DECLARE
    job_state text;
    job_locked_by text;
BEGIN
    IF p_worker_id IS NULL OR pg_catalog.length(p_worker_id) NOT BETWEEN 1 AND 128 THEN
        RAISE EXCEPTION 'invalid worker id' USING ERRCODE = '22023';
    END IF;
    IF p_job_id IS NULL OR p_attempt_no IS NULL OR p_attempt_no < 1 THEN
        RAISE EXCEPTION 'invalid job or attempt' USING ERRCODE = '22023';
    END IF;
    IF p_lease_ttl IS NULL
       OR p_lease_ttl < interval '1 second' OR p_lease_ttl > interval '1 hour' THEN
        RAISE EXCEPTION 'lease ttl out of range' USING ERRCODE = '22023';
    END IF;

    SELECT job.state, job.locked_by INTO job_state, job_locked_by
    FROM public.acquisition_job AS job
    WHERE job.id = p_job_id
    FOR UPDATE;
    IF NOT FOUND
       OR job_state NOT IN ('downloading', 'validating')
       OR job_locked_by IS DISTINCT FROM p_worker_id THEN
        RETURN false;
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM public.job_attempt AS attempt
        WHERE attempt.job_id = p_job_id
          AND attempt.attempt_no = p_attempt_no
          AND attempt.worker_id = p_worker_id
          AND attempt.ended_at IS NULL
    ) THEN
        RETURN false;
    END IF;

    UPDATE public.acquisition_job
    SET lease_expires_at = pg_catalog.clock_timestamp() + p_lease_ttl
    WHERE id = p_job_id;
    RETURN true;
END;
$body$
"""

_SCHEDULER_REPORT_FUNCTION = """
CREATE FUNCTION public.melora_scheduler_report(
    p_worker_id text, p_job_id uuid, p_attempt_no integer, p_outcome text
) RETURNS text
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
SET lock_timeout = '5s'
AS $body$
DECLARE
    s public.acquisition_scheduler%ROWTYPE;
    t timestamptz;
    job_state text;
    job_locked_by text;
    job_lease_expires_at timestamptz;
    attempt_started_at timestamptz;
    attempt_outcome text;
    is_posterior_to_brake boolean;
    is_absorbed boolean;
    base_s integer;
    signal_cap integer;
    new_signal_jobs uuid[];
    new_streak uuid[];
    new_level integer;
    distinct_requesters integer;
    event_name text := NULL;
BEGIN
    -- 1. Validación, antes de tomar ninguna fila.
    IF p_worker_id IS NULL OR pg_catalog.length(p_worker_id) NOT BETWEEN 1 AND 128 THEN
        RAISE EXCEPTION 'invalid worker id' USING ERRCODE = '22023';
    END IF;
    IF p_job_id IS NULL OR p_attempt_no IS NULL OR p_attempt_no < 1 THEN
        RAISE EXCEPTION 'invalid job or attempt' USING ERRCODE = '22023';
    END IF;
    IF p_outcome IS NULL
       OR p_outcome NOT IN ('clean', 'rate_limited', 'bot_check', 'unavailable', 'neutral') THEN
        RAISE EXCEPTION 'invalid outcome' USING ERRCODE = '22023';
    END IF;

    -- 2. Fila global del planificador. No toma la clave 4. La retiene hasta el
    -- COMMIT (D2-S.5).
    SELECT * INTO s FROM public.acquisition_scheduler WHERE id = 1 FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'scheduler state missing' USING ERRCODE = 'MLR09';
    END IF;

    -- Olvido de la escalada (D-236, D2-4): sólo con el freno terminado, contando
    -- desde el fin del freno o la última señal, lo que sea posterior.
    t := pg_catalog.clock_timestamp();
    IF s.brake_level > 0
       AND s.brake_until <= t
       AND t - greatest(s.brake_until, s.last_signal_at)
           >= pg_catalog.make_interval(secs => s.brake_decay_s) THEN
        UPDATE public.acquisition_scheduler
        SET brake_level = 0, clean_since_brake = 0, brake_reason = NULL,
            brake_signal_jobs = '{}'
        WHERE id = 1
        RETURNING * INTO s;
    END IF;

    -- 3. El job: vivo, de este worker y con la lease sin vencer.
    SELECT job.state, job.locked_by, job.lease_expires_at
    INTO job_state, job_locked_by, job_lease_expires_at
    FROM public.acquisition_job AS job
    WHERE job.id = p_job_id
    FOR UPDATE;
    IF NOT FOUND
       OR job_state NOT IN ('downloading', 'validating')
       OR job_locked_by IS DISTINCT FROM p_worker_id
       OR job_lease_expires_at IS NULL
       OR job_lease_expires_at <= pg_catalog.clock_timestamp() THEN
        RAISE EXCEPTION 'attempt is no longer this worker''s' USING ERRCODE = 'MLR02';
    END IF;

    -- 4. El intento: abierto, de este worker y sin informe previo.
    SELECT attempt.started_at, attempt.scheduler_outcome
    INTO attempt_started_at, attempt_outcome
    FROM public.job_attempt AS attempt
    WHERE attempt.job_id = p_job_id
      AND attempt.attempt_no = p_attempt_no
      AND attempt.worker_id = p_worker_id
      AND attempt.ended_at IS NULL
    FOR UPDATE;
    IF NOT FOUND OR attempt_outcome IS NOT NULL THEN
        RAISE EXCEPTION 'attempt is no longer this worker''s' USING ERRCODE = 'MLR02';
    END IF;

    -- 5. Marca y efectos (§4.2).
    UPDATE public.job_attempt
    SET scheduler_outcome = p_outcome
    WHERE job_id = p_job_id AND attempt_no = p_attempt_no;

    t := pg_catalog.clock_timestamp();
    is_posterior_to_brake := s.brake_until IS NULL OR attempt_started_at >= s.brake_until;
    -- Absorbida: no es posterior al freno, o llega con el freno puesto.
    is_absorbed := NOT is_posterior_to_brake OR COALESCE(s.brake_until > t, false);

    IF p_outcome = 'neutral' THEN
        RETURN NULL;

    ELSIF p_outcome = 'clean' THEN
        UPDATE public.acquisition_scheduler
        SET unavailable_streak_jobs = '{}'
        WHERE id = 1;
        IF s.brake_level > 0 AND s.brake_until <= t AND is_posterior_to_brake THEN
            IF s.clean_since_brake + 1 >= s.brake_clean_to_recover THEN
                UPDATE public.acquisition_scheduler
                SET clean_since_brake = clean_since_brake + 1, brake_level = 0,
                    brake_reason = NULL, brake_signal_jobs = '{}'
                WHERE id = 1;
            ELSE
                UPDATE public.acquisition_scheduler
                SET clean_since_brake = clean_since_brake + 1
                WHERE id = 1;
            END IF;
        END IF;
        RETURN NULL;

    ELSIF p_outcome IN ('rate_limited', 'bot_check') THEN
        IF is_absorbed THEN
            UPDATE public.acquisition_scheduler SET last_signal_at = t WHERE id = 1;
            RETURN NULL;
        END IF;
        event_name := CASE p_outcome WHEN 'bot_check' THEN 'bot_check' ELSE 'brake_started' END;
        base_s := CASE p_outcome WHEN 'bot_check' THEN s.brake_bot_base_s ELSE s.brake_base_s END;

        IF p_job_id = ANY (s.brake_signal_jobs) THEN
            -- Job repetido (D2-5): freno base, sin escalar.
            UPDATE public.acquisition_scheduler
            SET brake_level = greatest(brake_level, 1),
                brake_until = t + pg_catalog.make_interval(secs => base_s),
                brake_reason = p_outcome, clean_since_brake = 0,
                unavailable_streak_jobs = '{}', last_signal_at = t
            WHERE id = 1;
            RETURN event_name;
        END IF;

        -- Cota de la lista: 1 + ceil(log2(brake_max_s / brake_base_s)). Al
        -- superarla se descarta el más antiguo; el nivel no baja por ello (max).
        signal_cap := CASE
            WHEN s.brake_base_s > 0 AND s.brake_max_s > s.brake_base_s
                THEN 1 + pg_catalog.ceil(
                    pg_catalog.log(2::numeric, s.brake_max_s::numeric / s.brake_base_s::numeric)
                )::integer
            ELSE 1
        END;
        new_signal_jobs := s.brake_signal_jobs || p_job_id;
        IF pg_catalog.cardinality(new_signal_jobs) > signal_cap THEN
            new_signal_jobs := new_signal_jobs[
                pg_catalog.cardinality(new_signal_jobs) - signal_cap + 1 :
                pg_catalog.cardinality(new_signal_jobs)
            ];
        END IF;
        new_level := greatest(s.brake_level, pg_catalog.cardinality(new_signal_jobs));
        UPDATE public.acquisition_scheduler
        SET brake_signal_jobs = new_signal_jobs,
            brake_level = new_level,
            brake_until = t + pg_catalog.make_interval(
                secs => least(
                    base_s::double precision * pg_catalog.power(2, least(new_level - 1, 30)),
                    brake_max_s::double precision
                )
            ),
            brake_reason = p_outcome, clean_since_brake = 0,
            unavailable_streak_jobs = '{}', last_signal_at = t
        WHERE id = 1;
        RETURN event_name;

    ELSE
        -- 'unavailable': candidata a la racha.
        IF is_absorbed THEN
            RETURN NULL;
        END IF;
        -- Un «Try again» de algo que ya terminó como no encontrado no cuenta: el
        -- historial de intentos cerrados es inmutable (ADR §2.1).
        IF EXISTS (
            SELECT 1 FROM public.job_attempt AS earlier
            WHERE earlier.job_id = p_job_id
              AND earlier.attempt_no < p_attempt_no
              AND earlier.error_class = 'not_found'
        ) THEN
            RETURN NULL;
        END IF;

        new_streak := s.unavailable_streak_jobs;
        IF NOT (p_job_id = ANY (new_streak)) THEN
            new_streak := new_streak || p_job_id;
        END IF;
        IF pg_catalog.cardinality(new_streak) < s.unavailable_streak_to_brake THEN
            UPDATE public.acquisition_scheduler
            SET unavailable_streak_jobs = new_streak
            WHERE id = 1;
            RETURN NULL;
        END IF;

        -- D2-8: usuarios distintos con solicitud viva (active o paused) ahora.
        SELECT pg_catalog.count(DISTINCT requester.user_id)::integer
        INTO distinct_requesters
        FROM public.job_requester AS requester
        WHERE requester.job_id = ANY (new_streak)
          AND requester.state IN ('active', 'paused');

        IF distinct_requesters >= s.unavailable_streak_min_users THEN
            UPDATE public.acquisition_scheduler
            SET brake_level = greatest(brake_level, 1),
                brake_until = t + pg_catalog.make_interval(secs => brake_base_s),
                brake_reason = 'unavailable_streak', clean_since_brake = 0,
                unavailable_streak_jobs = '{}', last_signal_at = t
            WHERE id = 1;
            RETURN 'unavailable_streak_brake';
        END IF;

        -- Sin freno: se descarta el job más antiguo de la racha.
        UPDATE public.acquisition_scheduler
        SET unavailable_streak_jobs = new_streak[2 : pg_catalog.cardinality(new_streak)]
        WHERE id = 1;
        RETURN 'unavailable_streak_single_requester';
    END IF;
END;
$body$
"""


def _verify_functions(app_role: str, worker_role: str) -> None:
    """Aborta si una función es de un superusuario o tiene `EXECUTE` de más."""
    for signature in _FUNCTION_SIGNATURES:
        op.execute(
            f"""
DO $check$
BEGIN
    IF EXISTS (
        SELECT 1 FROM pg_catalog.pg_proc AS proc
        JOIN pg_catalog.pg_roles AS owner_role ON owner_role.oid = proc.proowner
        WHERE proc.oid = '{signature}'::regprocedure AND owner_role.rolsuper
    ) THEN
        RAISE EXCEPTION 'scheduler function owned by a superuser' USING ERRCODE = 'MLR05';
    END IF;
    IF NOT pg_catalog.has_function_privilege('{worker_role}', '{signature}'::regprocedure, 'EXECUTE')
       OR pg_catalog.has_function_privilege('{app_role}', '{signature}'::regprocedure, 'EXECUTE')
       OR EXISTS (
           SELECT 1 FROM pg_catalog.pg_proc AS proc,
                pg_catalog.aclexplode(proc.proacl) AS acl
           WHERE proc.oid = '{signature}'::regprocedure AND acl.grantee = 0
       ) THEN
        RAISE EXCEPTION 'unexpected EXECUTE privilege on scheduler function'
            USING ERRCODE = 'MLR05';
    END IF;
END
$check$
"""
        )


def upgrade() -> None:
    settings = load_settings()
    app_role = validate_role_name(settings.db_app.user)
    worker_role = validate_role_name(settings.db_worker.user)

    for create_statement, signature in (
        (_RENEW_LEASE_FUNCTION, _RENEW_LEASE_SIGNATURE),
        (_SCHEDULER_REPORT_FUNCTION, _SCHEDULER_REPORT_SIGNATURE),
    ):
        op.execute(create_statement)
        op.execute(f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC")
        op.execute(f'GRANT EXECUTE ON FUNCTION {signature} TO "{worker_role}"')

    _verify_functions(app_role, worker_role)


def downgrade() -> None:
    for signature in reversed(_FUNCTION_SIGNATURES):
        op.execute(f"DROP FUNCTION {signature}")
