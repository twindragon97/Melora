"""Quita a `melora_app` lo que la reconciliacion ya no necesita, que es lo que hace cumplir la guarda (M25 P4 ronda dos, F1-b).

Revision ID: 0082_revoke_app_reconcile
Revises: 0081_delete_user_not_null

Las funciones `SECURITY DEFINER` de la reconciliacion (0078, 0079, 0080) solo actuan mientras
`restore_reconciliation.state = 'running'` (`ME020`). Pero mientras `melora_app` conservase `UPDATE` sobre esa tabla,
podia ponerse ella misma en `running` y llamar a las funciones en la misma transaccion, que leen la fila sin
confirmar: la guarda «solo con la reconciliacion reclamada» no imponia nada. Este `REVOKE` es la guarda.

Desde F1-a la reconciliacion corre como `melora_owner` (ADR-0004 §8.4, ADR-0010 §3.3.1), asi que `melora_app` conserva
`SELECT` (la compuerta de ADR-0010 §3.3 se evalua en servicio) y pierde `UPDATE`, y pierde `EXECUTE` sobre las tres
funciones de la reconciliacion. `delete_user_account(uuid, text)` se queda: es el borrado normal, y su envoltura es
`SECURITY DEFINER` de `melora_owner`, asi que llama a la de tres argumentos con el `EXECUTE` del propietario.

TRAMPA: `CREATE OR REPLACE FUNCTION` conserva los permisos, asi que reemplazar una de estas funciones no devuelve el
`EXECUTE`. Pero una migracion futura que haga `DROP` + `CREATE`, o que repita un `GRANT ... TO melora_app` copiado de la
0078, 0079 o 0080, lo devolveria en silencio y reabriria el agujero.

`REVOKE` de algo ya revocado no falla en PostgreSQL, asi que la migracion es idempotente al reaplicarse.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

revision: str = "0082_revoke_app_reconcile"
down_revision: Union[str, None] = "0081_delete_user_not_null"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_REVOKED_FUNCTIONS = (
    "public.delete_user_account(uuid, text, boolean)",
    "public.restore_journal_tombstone(uuid, bytea, integer, text, timestamp with time zone)",
    "public.restore_purge_expired_audit(integer)",
)


def upgrade() -> None:
    # Rol configurado, no literal: un REVOKE sobre un rol que no es el de la app seria un no-op silencioso
    # (fail-open), a diferencia de un GRANT, que revienta si el rol no existe.
    app_role = validate_role_name(load_settings().db_app.user)
    for signature in _REVOKED_FUNCTIONS:
        op.execute(f'REVOKE EXECUTE ON FUNCTION {signature} FROM "{app_role}"')
    op.execute(f'REVOKE UPDATE ON TABLE public.restore_reconciliation FROM "{app_role}"')


def downgrade() -> None:
    app_role = validate_role_name(load_settings().db_app.user)
    op.execute(f'GRANT UPDATE ON TABLE public.restore_reconciliation TO "{app_role}"')
    for signature in _REVOKED_FUNCTIONS:
        op.execute(f'GRANT EXECUTE ON FUNCTION {signature} TO "{app_role}"')
