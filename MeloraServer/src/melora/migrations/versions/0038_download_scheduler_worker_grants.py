"""Permisos por columnas del worker y disparador MLR03 (M15 S3d, ADR-0028 §2.1).

Revision ID: 0038_scheduler_worker_grants
Revises: 0037_download_scheduler_claim
Create Date: 2026-10-22

`docs/specifications/m15-queue.md` §1.4. Va después del cambio del worker (S3a-S3c)
y no en la 0035 porque el `REVOKE INSERT` sobre `job_attempt` y el de las columnas de
lease romperían al worker de antes de S3: el intento lo crea ahora `melora_claim_jobs`
y la lease la escriben `melora_claim_jobs`, `melora_renew_lease` y el disparador de la
0035.

Qué hace, en este orden (D3-B1: un `REVOKE` de tabla retira también los privilegios
de columna, así que los `REVOKE` van **antes** de los `GRANT`):

1. `REVOKE INSERT, UPDATE ON job_attempt` y `REVOKE UPDATE ON acquisition_job` a
   `melora_worker`; conserva `SELECT`.
2. `GRANT UPDATE (columnas)` con las listas de abajo.
3. Comprobación por lista permitida (D3-A1): para cada columna de las dos tablas,
   leída de `information_schema.columns`, `UPDATE` es verdadero si y sólo si está en
   la lista concedida, así que una columna futura queda cubierta. `INSERT` es falso
   sobre `job_attempt` (tabla y columnas). Si algo falla, `RAISE` con mensaje
   constante y `MLR07`.
4. Disparador `BEFORE UPDATE ON job_attempt ... WHEN (OLD.ended_at IS NOT NULL)`:
   un intento cerrado es definitivo (`MLR03`). Ninguna escritura legítima lo toca:
   el informe va antes del cierre y los dos cierres (worker y reaper) filtran
   `ended_at IS NULL`.

D3-A4, lo que puede y no puede hacer un worker comprometido: puede escribir un
resultado falso en **cualquier intento abierto** (no sólo en el suyo) y mover `state`
de jobs ajenos. Es denegación de servicio y queda fuera del modelo de amenazas. No
puede fabricar `locked_by`, la lease (`lease_expires_at`), `attempt_no`, `started_at`
ni `scheduler_outcome`, ni reabrir o reescribir un intento cerrado, ni tocar
`first_eligible_at`, `admin_priority`, `cancel_requested`, `track_id` o `variant_key`.

SQLSTATE: `MLR03` (escritura sobre un intento cerrado) y `MLR07` (comprobación de
esta migración; `MLR04`, `MLR05` y `MLR06` son las de 0035, 0036 y 0037).
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

# Id más corto que el nombre del fichero a propósito: `alembic_version.version_num`
# admite 32 caracteres y "0038_download_scheduler_worker_grants" no cabe.
revision: str = "0038_scheduler_worker_grants"
down_revision: Union[str, None] = "0037_download_scheduler_claim"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_WORKER_JOB_UPDATE_COLUMNS = (
    "state",
    "phase",
    "attempts",
    "lease_recoveries",
    "next_attempt_at",
    "failure_class",
    "failure_reason",
    "resulting_asset_id",
    "terminal_at",
    "bytes_done",
    "bytes_total",
    "progress_updated_at",
)
_WORKER_ATTEMPT_UPDATE_COLUMNS = (
    "ended_at",
    "error_class",
    "error_detail",
    "bytes_done",
    "source_ref",
)

_CLOSED_ATTEMPT_FUNCTION = """
CREATE FUNCTION public.melora_closed_attempt_is_final() RETURNS trigger
LANGUAGE plpgsql
SET search_path = pg_catalog, pg_temp
AS $body$
BEGIN
    RAISE EXCEPTION 'closed job attempt is final' USING ERRCODE = 'MLR03';
END;
$body$
"""


def _column_check(worker_role: str, table: str, allowed: tuple[str, ...]) -> str:
    """Bloque `DO` que compara, columna a columna, el `UPDATE` real con la lista."""
    allowed_sql = ", ".join(f"'{column}'" for column in allowed)
    return f"""
DO $check$
DECLARE
    col text;
BEGIN
    FOR col IN SELECT column_name::text FROM information_schema.columns
               WHERE table_schema = 'public' AND table_name = '{table}'
    LOOP
        IF pg_catalog.has_column_privilege('{worker_role}', 'public.{table}', col, 'UPDATE')
           <> (col IN ({allowed_sql})) THEN
            RAISE EXCEPTION 'unexpected worker UPDATE privilege on a job column'
                USING ERRCODE = 'MLR07';
        END IF;
        IF pg_catalog.has_column_privilege('{worker_role}', 'public.{table}', col, 'INSERT') THEN
            RAISE EXCEPTION 'unexpected worker INSERT privilege on a job column'
                USING ERRCODE = 'MLR07';
        END IF;
    END LOOP;
END
$check$
"""


def _verify_privileges(worker_role: str) -> None:
    op.execute(_column_check(worker_role, "acquisition_job", _WORKER_JOB_UPDATE_COLUMNS))
    op.execute(_column_check(worker_role, "job_attempt", _WORKER_ATTEMPT_UPDATE_COLUMNS))
    op.execute(
        f"""
DO $check$
BEGIN
    IF pg_catalog.has_table_privilege('{worker_role}', 'public.job_attempt', 'INSERT') THEN
        RAISE EXCEPTION 'unexpected worker INSERT privilege on job_attempt'
            USING ERRCODE = 'MLR07';
    END IF;
END
$check$
"""
    )


def upgrade() -> None:
    worker_role = validate_role_name(load_settings().db_worker.user)

    # D3-B1: primero los REVOKE de tabla, después los GRANT de columnas.
    op.execute(f'REVOKE INSERT, UPDATE ON public.job_attempt FROM "{worker_role}"')
    op.execute(f'REVOKE UPDATE ON public.acquisition_job FROM "{worker_role}"')
    op.execute(
        f'GRANT UPDATE ({", ".join(_WORKER_JOB_UPDATE_COLUMNS)}) '
        f'ON public.acquisition_job TO "{worker_role}"'
    )
    op.execute(
        f'GRANT UPDATE ({", ".join(_WORKER_ATTEMPT_UPDATE_COLUMNS)}) '
        f'ON public.job_attempt TO "{worker_role}"'
    )
    _verify_privileges(worker_role)

    op.execute(_CLOSED_ATTEMPT_FUNCTION)
    op.execute("REVOKE ALL ON FUNCTION public.melora_closed_attempt_is_final() FROM PUBLIC")
    op.execute(
        "CREATE TRIGGER trg_job_attempt_closed_is_final "
        "BEFORE UPDATE ON public.job_attempt FOR EACH ROW "
        "WHEN (OLD.ended_at IS NOT NULL) "
        "EXECUTE FUNCTION public.melora_closed_attempt_is_final()"
    )


def downgrade() -> None:
    worker_role = validate_role_name(load_settings().db_worker.user)

    op.execute("DROP TRIGGER trg_job_attempt_closed_is_final ON public.job_attempt")
    op.execute("DROP FUNCTION public.melora_closed_attempt_is_final()")

    # Un REVOKE de tabla retira también los privilegios de columna.
    op.execute(f'REVOKE UPDATE ON public.acquisition_job FROM "{worker_role}"')
    op.execute(f'REVOKE UPDATE ON public.job_attempt FROM "{worker_role}"')
    op.execute(f'GRANT UPDATE ON public.acquisition_job TO "{worker_role}"')
    op.execute(f'GRANT INSERT, UPDATE ON public.job_attempt TO "{worker_role}"')
