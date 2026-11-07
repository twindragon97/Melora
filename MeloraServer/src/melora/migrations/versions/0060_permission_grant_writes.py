"""`user_permission_grant`: escritura para `melora_app` (M24a-2 S4, m24a-users §3.2, ADR-0039 §8).

Revision ID: 0060_permission_grant_writes
Revises: 0059_user_avatar
Create Date: 2026-11-07

La tabla guarda **excepciones sobre el paquete del rol**: `granted = false` retira algo que el rol concede
(0005, D-35). La API de administracion solo escribe retiradas: retirar es INSERT de `granted = false` (tras borrar
cualquier fila previa del mismo permiso) y devolver es DELETE de esa fila, de modo que el usuario vuelve al paquete
de su rol. Se elige DELETE + INSERT y no `INSERT ... ON CONFLICT DO UPDATE` para no conceder `UPDATE`: una
aplicacion comprometida con UPDATE podria voltear filas a `granted = true` sin pasar por un borrado.

`INSERT, DELETE` solo a `melora_app`; nada al worker, que no edita permisos. No toca `audit_event` ni
`user_tombstone`: la 0009 sigue siendo la que fija que la aplicacion no puede seudonimizar.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

revision: str = "0060_permission_grant_writes"
down_revision: Union[str, None] = "0059_user_avatar"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    app_role = validate_role_name(load_settings().db_app.user)
    op.execute(f'GRANT INSERT, DELETE ON user_permission_grant TO "{app_role}"')


def downgrade() -> None:
    app_role = validate_role_name(load_settings().db_app.user)
    op.execute(f'REVOKE INSERT, DELETE ON user_permission_grant FROM "{app_role}"')
