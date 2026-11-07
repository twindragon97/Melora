"""`user_permission_grant`: INSERT por columnas para `melora_app` (M24a-2, auditoria F1).

Revision ID: 0061_permission_grant_column_privileges
Revises: 0060_permission_grant_writes
Create Date: 2026-11-07

La docstring de la 0060 afirmaba que conceder `INSERT, DELETE` impedia a una aplicacion comprometida escribir
`granted = true`. Era falso: un INSERT a nivel de tabla cubre todas las columnas y la 0005 no tiene CHECK sobre
`granted`, de modo que con las credenciales de `melora_app` se podia borrar y reinsertar la fila con `granted = true`.
La 0060 es inmutable y se queda como esta; esta migracion es el arreglo.

Se retira el INSERT de tabla y se concede solo sobre `(user_id, permission, created_at)`; `granted` toma su valor del
DEFAULT false, asi que la aplicacion solo puede crear retiradas. Se mantiene DELETE (devolver un permiso) y SELECT.
No se anade CHECK: D-35 dice que `downloads.request` es concedible y revocable por usuario, y las concesiones reales
podrian llegar mas adelante por el rol propietario o por migraciones. Nada para el worker.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

revision: str = "0061_permission_grant_column_privileges"
down_revision: Union[str, None] = "0060_permission_grant_writes"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    app_role = validate_role_name(load_settings().db_app.user)
    op.execute("ALTER TABLE user_permission_grant ALTER COLUMN granted SET DEFAULT false")
    op.execute(f'REVOKE INSERT ON user_permission_grant FROM "{app_role}"')
    op.execute(f'GRANT INSERT (user_id, permission, created_at) ON user_permission_grant TO "{app_role}"')


def downgrade() -> None:
    app_role = validate_role_name(load_settings().db_app.user)
    op.execute(f'REVOKE INSERT (user_id, permission, created_at) ON user_permission_grant FROM "{app_role}"')
    op.execute(f'GRANT INSERT ON user_permission_grant TO "{app_role}"')
    op.execute("ALTER TABLE user_permission_grant ALTER COLUMN granted DROP DEFAULT")
