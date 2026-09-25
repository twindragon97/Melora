"""Como máximo un Owner, activo o no.

Revision ID: 0003_single_owner
Revises: 0002_identity
Create Date: 2026-09-25

Corrige `ux_app_user_single_active_owner` (revisión de código y auditoría de
seguridad de M3, A2): ese índice único parcial solo cubría `role = 'owner'
AND status = 'active'`, así que un Owner `disabled` y uno `active` convivían
sin chocar. La vía de recuperación documentada en
`docs/specifications/m3-login.md` §8.2 punto 5 es "borrar la fila del Owner y
reiniciar"; si alguien **desactiva** en vez de borrar, el bootstrap del
Owner (`identity/bootstrap.py`) no lo detecta (filtraba por `status =
'active'`) y crea un segundo Owner activo. Peor: si el nuevo username
coincide con el del Owner desactivado, el `INSERT` viola
`ux_app_user_username` y el arranque revienta sin abrir el puerto.

La invariante correcta (ADR-0006 §2, "un único Owner") no dice "un único
Owner activo": dice que solo puede existir un Owner, punto. Este índice deja
de filtrar por `status`: `role = 'owner'` ya es suficiente, porque `role` no
cambia con la desactivación de una cuenta.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0003_single_owner"
down_revision: Union[str, None] = "0002_identity"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("DROP INDEX ux_app_user_single_active_owner")
    op.execute(
        "CREATE UNIQUE INDEX ux_app_user_single_owner ON app_user (role) "
        "WHERE role = 'owner'"
    )


def downgrade() -> None:
    op.execute("DROP INDEX ux_app_user_single_owner")
    op.execute(
        "CREATE UNIQUE INDEX ux_app_user_single_active_owner "
        "ON app_user (role) WHERE role = 'owner' AND status = 'active'"
    )
