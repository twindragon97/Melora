"""Esquema del planificador de descargas (M15 S1, ADR-0028 §2.1).

Revision ID: 0035_download_scheduler_schema
Revises: 0034_download_version_triggers
Create Date: 2026-10-21

`docs/specifications/m15-queue.md` §1.1. Sólo el esquema: las funciones de
informe y latido son la migración 0036, la reclamación es la 0037 y el
endurecimiento de `melora_worker` (`UPDATE` por columnas, `MLR03`) es la 0038,
posterior al cambio del worker. Aquí el worker **no** cambia de permisos.

- `acquisition_scheduler`: fila única `id = 1` con la configuración y el estado de
  ejecución de la instancia. Sin datos de usuario.
- `user_scheduler_state`: una fila por usuario (cobro de equidad y pausa propia).
  La crea un disparador `AFTER INSERT ON app_user` definer, creado **antes** del
  relleno (patrón de `0033`).
- `job_requester.eff_*` y `loose_requested_at`, con `ix_job_requester_head`;
  `bulk_download_request.revision`; `job_attempt.scheduler_outcome`.
- Disparador que suelta la lease: fuera de `downloading`/`validating` un job no
  tiene `locked_by` ni `lease_expires_at`. No es definer.
- Disparador diferido de `user_scheduler_state.paused_at` sobre
  `melora_bump_download_version` (`0033`), definer, como los de `0034`.

Permisos de `melora_app` (D3-A2): `admin_priority` no tiene escritor hasta M24c, así
que `melora_app` pierde el `UPDATE` y el `INSERT` de tabla sobre `acquisition_job` y
recibe sólo las columnas que la API escribe hoy (`REVOKE` de tabla primero, `GRANT`
de columnas después: un `REVOKE` de tabla retira también los privilegios de
columna, al revés no).
- `INSERT (id, track_id, variant_key, state)`: `_CREATE_JOB_SQL` (`store.py`).
- `UPDATE` de las 14 columnas de `_UPDATABLE_JOB_COLUMNS`, que unen lo que escriben
  `_RETRY_FAILED_JOB_SQL` (state, attempts, next_attempt_at, failure_class,
  failure_reason, terminal_at, lease_recoveries, cancel_requested, bytes_done,
  bytes_total, progress_updated_at, locked_by, lease_expires_at, first_eligible_at),
  `_CANCEL_UNCLAIMED_JOB_SQL` (state, terminal_at) y las dos de `cancel_requested`.
  Quedan fuera, aunque el `grep` los encuentra y escriben `phase`,
  `_RETRY_AFTER_TRANSIENT_FAILURE_SQL` y `_REQUEUE_AFTER_LEASE_EXPIRY_SQL`: sus
  únicos llamadores son del worker (`worker.py`), que conserva el `UPDATE` de tabla
  hasta la 0038.
  No incluye `admin_priority` ni `phase`, `resulting_asset_id`, `track_id`,
  `variant_key`, `id`, `created_at`.
La migración comprueba el resultado con `has_column_privilege` y, si falla, lanza
`MLR04` (SQLSTATE propio de esta migración).

`melora_app` recibe además `SELECT` sobre las dos tablas nuevas y, sobre
`user_scheduler_state`, sólo `UPDATE (paused_at)`: sin `DELETE` hasta que algo lo use.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

revision: str = "0035_download_scheduler_schema"
down_revision: Union[str, None] = "0034_download_version_triggers"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Tuplas literales y con estos nombres: `tests/architecture` las lee con
# `ast.literal_eval` y las compara con los enums del dominio.
_BRAKE_REASONS = ("rate_limited", "bot_check", "unavailable_streak")
_SCHEDULER_OUTCOMES = ("clean", "rate_limited", "bot_check", "unavailable", "neutral")

_APP_INSERT_JOB_COLUMNS = ("id", "track_id", "variant_key", "state")
_UPDATABLE_JOB_COLUMNS = (
    "state",
    "attempts",
    "next_attempt_at",
    "failure_class",
    "failure_reason",
    "terminal_at",
    "lease_recoveries",
    "cancel_requested",
    "bytes_done",
    "bytes_total",
    "progress_updated_at",
    "locked_by",
    "lease_expires_at",
    "first_eligible_at",
)


def _in_check(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN (" + ", ".join(f"'{value}'" for value in values) + ")"


_CREATE_SCHEDULER_TABLE = f"""
CREATE TABLE public.acquisition_scheduler (
    id                          smallint PRIMARY KEY CHECK (id = 1),
    max_parallel_jobs           int  NOT NULL DEFAULT 2,
    per_user_slot_share         numeric NOT NULL DEFAULT 0.5,
    start_interval_ms           int  NOT NULL DEFAULT 20000,
    start_jitter                numeric NOT NULL DEFAULT 0.25,
    admin_priority_max_share    numeric NOT NULL DEFAULT 0.5,
    max_queue_wait_s            int  NOT NULL DEFAULT 21600,
    claim_scan_limit            int  NOT NULL DEFAULT 16,
    brake_clean_to_recover      int  NOT NULL DEFAULT 20,
    brake_base_s                int  NOT NULL DEFAULT 300,
    brake_bot_base_s            int  NOT NULL DEFAULT 1800,
    brake_max_s                 int  NOT NULL DEFAULT 3600,
    brake_recovery_interval_factor numeric NOT NULL DEFAULT 2,
    unavailable_streak_to_brake int  NOT NULL DEFAULT 3,
    unavailable_streak_min_users int NOT NULL DEFAULT 2,
    brake_decay_s               int  NOT NULL DEFAULT 3600,
    next_start_not_before       timestamptz NULL,
    brake_level                 int  NOT NULL DEFAULT 0,
    brake_until                 timestamptz NULL,
    brake_reason                text NULL
        CONSTRAINT ck_acquisition_scheduler_brake_reason
        CHECK ({_in_check("brake_reason", _BRAKE_REASONS)}),
    clean_since_brake           int  NOT NULL DEFAULT 0,
    last_signal_at              timestamptz NULL,
    brake_signal_jobs           uuid[] NOT NULL DEFAULT '{{}}',
    unavailable_streak_jobs     uuid[] NOT NULL DEFAULT '{{}}',
    admin_paused_at             timestamptz NULL,
    CONSTRAINT ck_acquisition_scheduler_max_parallel_jobs CHECK (max_parallel_jobs >= 1),
    CONSTRAINT ck_acquisition_scheduler_claim_scan_limit CHECK (claim_scan_limit >= 1),
    CONSTRAINT ck_acquisition_scheduler_per_user_slot_share
        CHECK (per_user_slot_share BETWEEN 0 AND 1),
    CONSTRAINT ck_acquisition_scheduler_admin_priority_max_share
        CHECK (admin_priority_max_share BETWEEN 0 AND 1),
    CONSTRAINT ck_acquisition_scheduler_start_jitter CHECK (start_jitter BETWEEN 0 AND 1),
    CONSTRAINT ck_acquisition_scheduler_brake_base_s CHECK (brake_base_s >= 0),
    CONSTRAINT ck_acquisition_scheduler_brake_bot_base_s CHECK (brake_bot_base_s >= 0),
    CONSTRAINT ck_acquisition_scheduler_brake_max_s CHECK (brake_max_s >= 0),
    CONSTRAINT ck_acquisition_scheduler_brake_decay_s CHECK (brake_decay_s >= 0),
    CONSTRAINT ck_acquisition_scheduler_brake_level CHECK (brake_level >= 0),
    -- Un freno activo sin fecha de fin no se olvida nunca (D-236 cuenta desde brake_until).
    CONSTRAINT ck_acquisition_scheduler_brake_has_end
        CHECK (brake_level = 0 OR brake_until IS NOT NULL)
)
"""

_CREATE_USER_STATE_TABLE = """
CREATE TABLE public.user_scheduler_state (
    user_id        uuid PRIMARY KEY REFERENCES public.app_user(id) ON DELETE CASCADE,
    virtual_time   double precision NOT NULL DEFAULT 0,
    was_active     boolean NOT NULL DEFAULT false,
    claims_charged bigint NOT NULL DEFAULT 0,
    paused_at      timestamptz NULL
)
"""

_CREATE_ROW_FUNCTION = """
CREATE FUNCTION public.melora_uss_create_row() RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $body$
BEGIN
    INSERT INTO public.user_scheduler_state (user_id) VALUES (NEW.id)
    ON CONFLICT DO NOTHING;
    RETURN NULL;
END;
$body$
"""

# No es definer ni lo necesita: PostgreSQL comprueba el privilegio de columna
# sobre las columnas de la lista SET, no sobre lo que un BEFORE cambia en NEW.
_RELEASE_LEASE_FUNCTION = """
CREATE FUNCTION public.melora_release_lease() RETURNS trigger
LANGUAGE plpgsql
SET search_path = pg_catalog, pg_temp
AS $body$
BEGIN
    NEW.locked_by := NULL;
    NEW.lease_expires_at := NULL;
    RETURN NEW;
END;
$body$
"""

_PAUSED_AT_FUNCTION = """
CREATE FUNCTION public.melora_dv_user_paused_changed() RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $body$
BEGIN
    PERFORM public.melora_bump_download_version(NEW.user_id);
    RETURN NULL;
END;
$body$
"""

_FUNCTION_SIGNATURES = (
    "public.melora_uss_create_row()",
    "public.melora_release_lease()",
    "public.melora_dv_user_paused_changed()",
)

# R(u,j) = items de lotes activos del usuario en deferred/active/needs_pick que
# apuntan al job; rank_key = (position, -bulk.created_at, bulk.id), mínimo
# lexicográfico (ADR-0005 §16.6). Las sueltas y las sin lote conservan el
# valor por defecto (-1, NULL, NULL).
_BACKFILL_EFF = """
UPDATE public.job_requester AS requester
SET eff_local_rank = head.position,
    eff_bulk_created_at = head.created_at,
    eff_bulk_id = head.bulk_id
FROM (
    SELECT DISTINCT ON (candidate.id)
           candidate.id, item.position, bulk.created_at, bulk.id AS bulk_id
    FROM public.job_requester AS candidate
    JOIN public.bulk_download_request AS bulk
      ON bulk.user_id = candidate.user_id AND bulk.state = 'active'
    JOIN public.bulk_download_item AS item
      ON item.bulk_id = bulk.id AND item.job_id = candidate.job_id
     AND item.state IN ('deferred', 'active', 'needs_pick')
    WHERE candidate.loose_requested_at IS NULL
    ORDER BY candidate.id, item.position ASC, bulk.created_at DESC, bulk.id ASC
) AS head
WHERE head.id = requester.id
"""


def _verify_privileges(app_role: str) -> None:
    """Aborta si `melora_app` puede escribir lo que no debe o no puede lo que sí."""
    insert_cols = ", ".join(f"'{c}'" for c in _APP_INSERT_JOB_COLUMNS)
    update_cols = ", ".join(f"'{c}'" for c in _UPDATABLE_JOB_COLUMNS)
    op.execute(
        f"""
DO $check$
DECLARE
    col text;
BEGIN
    FOR col IN SELECT attname FROM pg_catalog.pg_attribute
               WHERE attrelid = 'public.acquisition_job'::regclass
                 AND attnum > 0 AND NOT attisdropped
    LOOP
        IF pg_catalog.has_column_privilege('{app_role}', 'public.acquisition_job', col, 'UPDATE')
           <> (col IN ({update_cols})) THEN
            RAISE EXCEPTION 'unexpected UPDATE privilege on acquisition_job column'
                USING ERRCODE = 'MLR04';
        END IF;
        IF pg_catalog.has_column_privilege('{app_role}', 'public.acquisition_job', col, 'INSERT')
           <> (col IN ({insert_cols})) THEN
            RAISE EXCEPTION 'unexpected INSERT privilege on acquisition_job column'
                USING ERRCODE = 'MLR04';
        END IF;
    END LOOP;
END
$check$
"""
    )


def upgrade() -> None:
    app_role = validate_role_name(load_settings().db_app.user)

    op.execute(_CREATE_SCHEDULER_TABLE)
    op.execute("INSERT INTO public.acquisition_scheduler (id) VALUES (1)")
    op.execute(_CREATE_USER_STATE_TABLE)

    op.execute(
        "ALTER TABLE public.job_requester "
        "ADD COLUMN eff_local_rank int NOT NULL DEFAULT -1, "
        "ADD COLUMN eff_bulk_created_at timestamptz NULL, "
        "ADD COLUMN eff_bulk_id uuid NULL, "
        "ADD COLUMN loose_requested_at timestamptz NULL"
    )
    op.execute(
        "CREATE INDEX ix_job_requester_head ON public.job_requester "
        "(user_id, state, eff_local_rank, eff_bulk_created_at DESC NULLS LAST, "
        "eff_bulk_id NULLS FIRST, requested_at)"
    )
    op.execute(
        "ALTER TABLE public.bulk_download_request "
        "ADD COLUMN revision bigint NOT NULL DEFAULT 0"
    )
    op.execute(
        "ALTER TABLE public.job_attempt ADD COLUMN scheduler_outcome text NULL "
        "CONSTRAINT ck_job_attempt_scheduler_outcome "
        f"CHECK ({_in_check('scheduler_outcome', _SCHEDULER_OUTCOMES)})"
    )

    for function in (_CREATE_ROW_FUNCTION, _RELEASE_LEASE_FUNCTION, _PAUSED_AT_FUNCTION):
        op.execute(function)
    for signature in _FUNCTION_SIGNATURES:
        op.execute(f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC")

    # El disparador de alta existe antes del relleno: un usuario creado mientras
    # corre la migración tiene su fila por una de las dos vías.
    op.execute(
        "CREATE TRIGGER trg_app_user_scheduler_state AFTER INSERT ON public.app_user "
        "FOR EACH ROW EXECUTE FUNCTION public.melora_uss_create_row()"
    )
    op.execute(
        "INSERT INTO public.user_scheduler_state (user_id) "
        "SELECT id FROM public.app_user ON CONFLICT DO NOTHING"
    )

    op.execute(
        "CREATE TRIGGER trg_acquisition_job_release_lease "
        "BEFORE UPDATE OF state ON public.acquisition_job FOR EACH ROW "
        "WHEN (NEW.state NOT IN ('downloading', 'validating')) "
        "EXECUTE FUNCTION public.melora_release_lease()"
    )
    op.execute(
        "CREATE CONSTRAINT TRIGGER trg_user_scheduler_state_paused_download_version "
        "AFTER UPDATE ON public.user_scheduler_state "
        "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW "
        "WHEN (OLD.paused_at IS DISTINCT FROM NEW.paused_at) "
        "EXECUTE FUNCTION public.melora_dv_user_paused_changed()"
    )

    # D3-A2: primero los REVOKE de tabla, después los GRANT de columnas.
    op.execute(f'REVOKE INSERT, UPDATE ON public.acquisition_job FROM "{app_role}"')
    op.execute(
        f'GRANT INSERT ({", ".join(_APP_INSERT_JOB_COLUMNS)}) '
        f'ON public.acquisition_job TO "{app_role}"'
    )
    op.execute(
        f'GRANT UPDATE ({", ".join(_UPDATABLE_JOB_COLUMNS)}) '
        f'ON public.acquisition_job TO "{app_role}"'
    )
    _verify_privileges(app_role)
    op.execute(
        f'GRANT SELECT ON public.acquisition_scheduler, public.user_scheduler_state TO "{app_role}"'
    )
    op.execute(f'GRANT UPDATE (paused_at) ON public.user_scheduler_state TO "{app_role}"')

    op.execute(
        "UPDATE public.job_requester SET loose_requested_at = requested_at "
        "WHERE origin IN ('play_confirm', 'explicit_download')"
    )
    op.execute(_BACKFILL_EFF)


def downgrade() -> None:
    app_role = validate_role_name(load_settings().db_app.user)

    op.execute(
        "DROP TRIGGER trg_user_scheduler_state_paused_download_version "
        "ON public.user_scheduler_state"
    )
    op.execute("DROP TRIGGER trg_acquisition_job_release_lease ON public.acquisition_job")
    op.execute("DROP TRIGGER trg_app_user_scheduler_state ON public.app_user")
    for signature in reversed(_FUNCTION_SIGNATURES):
        op.execute(f"DROP FUNCTION {signature}")

    # Un REVOKE de tabla retira también los privilegios de columna.
    op.execute(f'REVOKE INSERT, UPDATE ON public.acquisition_job FROM "{app_role}"')
    op.execute(f'GRANT INSERT, UPDATE ON public.acquisition_job TO "{app_role}"')

    op.execute("ALTER TABLE public.job_attempt DROP COLUMN scheduler_outcome")
    op.execute("ALTER TABLE public.bulk_download_request DROP COLUMN revision")
    op.execute("DROP INDEX public.ix_job_requester_head")
    op.execute(
        "ALTER TABLE public.job_requester "
        "DROP COLUMN loose_requested_at, DROP COLUMN eff_bulk_id, "
        "DROP COLUMN eff_bulk_created_at, DROP COLUMN eff_local_rank"
    )
    op.execute("DROP TABLE public.user_scheduler_state")
    op.execute("DROP TABLE public.acquisition_scheduler")
