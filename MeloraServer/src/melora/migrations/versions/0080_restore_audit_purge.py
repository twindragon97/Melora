"""`restore_purge_expired_audit`: el paso 6 de la reconciliacion aplica la retencion con `melora_app` (M25 P4-8b).

Revision ID: 0080_restore_audit_purge
Revises: 0079_delete_user_reconciling

ADR-0004 §8.4 paso 6: la auditoria que trae el volcado se purga segun la retencion antes de servir. La rutina de
purga existente (`audit_purge_expired_batch`, 0008) solo la ejecuta `melora_worker`, y cuando se escribio esto la
reconciliacion corria como `melora_app`: `api` descartaba las credenciales del propietario tras migrar y no recibe
la del worker, y el worker no reclama nada hasta que la compuerta abre. Ver docs/specifications/m25-backup.md,
«Pasos 6 y 7: dos decisiones mas».

**La enmienda de ADR-0004 §8.4 (ronda dos) cambio esa premisa:** la reconciliacion corre con `melora_owner`, y la
0082 revoca el `EXECUTE` que esta migracion concede. La funcion sigue valiendo por su **guarda de estado**, no por
el privilegio.

Tercera funcion `SECURITY DEFINER` de la reconciliacion, con la misma razon y el mismo guarda que la 0078 y la 0079:
la capacidad existe solo mientras `restore_reconciliation.state = 'running'` (`ME020`), o sea, con la compuerta
cerrada y la instancia sin servir.

No reimplementa el borrado: llama a `audit_purge_expired_batch` (propiedad del mismo rol, que la ejecuta sin que
`melora_app` la ejecute directamente). Misma firma de retorno, asi que el codigo de la purga la reutiliza tal cual.

`EXECUTE` solo para el rol **configurado** de la aplicacion, como en las otras 56 migraciones. La version anterior
usaba el literal `melora_app` invocando una «norma del proyecto» que no existia (ver la nota de la 0078). No se
concede ningun privilegio de tabla ni de la funcion de la 0008.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

revision: str = "0080_restore_audit_purge"
down_revision: Union[str, None] = "0079_delete_user_reconciling"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SQLSTATE_RECONCILIATION_NOT_RUNNING = "ME020"
MESSAGE_RECONCILIATION_NOT_RUNNING = (
    "restore_purge_expired_audit: no hay una reconciliacion reclamada (restore_reconciliation.state <> running) "
    "(M25 P4-8b)"
)

_FUNCTION_SIGNATURE = "public.restore_purge_expired_audit(integer)"

_FUNCTION_SQL = f"""
CREATE OR REPLACE FUNCTION public.restore_purge_expired_audit(p_batch_size integer)
RETURNS TABLE (
    deleted_count bigint,
    oldest_occurred_at timestamptz,
    newest_occurred_at timestamptz
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $body$
DECLARE
    v_state text;
BEGIN
    SELECT r.state INTO v_state FROM public.restore_reconciliation AS r WHERE r.id = 1;
    IF v_state IS DISTINCT FROM 'running' THEN
        RAISE EXCEPTION '{MESSAGE_RECONCILIATION_NOT_RUNNING}' USING ERRCODE = '{SQLSTATE_RECONCILIATION_NOT_RUNNING}';
    END IF;

    RETURN QUERY SELECT b.deleted_count, b.oldest_occurred_at, b.newest_occurred_at
      FROM public.audit_purge_expired_batch(p_batch_size) AS b;
END
$body$
"""


def upgrade() -> None:
    op.execute(_FUNCTION_SQL)
    op.execute(f"REVOKE ALL ON FUNCTION {_FUNCTION_SIGNATURE} FROM PUBLIC")
    app_role = validate_role_name(load_settings().db_app.user)
    op.execute(f'GRANT EXECUTE ON FUNCTION {_FUNCTION_SIGNATURE} TO "{app_role}"')


def downgrade() -> None:
    op.execute(f"DROP FUNCTION {_FUNCTION_SIGNATURE}")
