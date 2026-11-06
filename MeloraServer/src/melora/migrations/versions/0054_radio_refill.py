"""La API puede devolver una radio cerrada sin material a «en llenado» (M23c R-sR1).

Revision ID: 0054_radio_refill
Revises: 0053_radio_album_entry
Create Date: 2026-11-06

Pedir otra vez una radio `on_demand` cerrada sin material («Not enough music», 0 ítems e `is_filling = false`)
debe ponerla de nuevo en llenado: sin `is_filling = true` el worker no la trata como radio sin construir (no
entra en `_UNBUILT_RADIO_SQL` ni en `_PARTIAL_RADIO_SQL`) y el resumen devuelto al cliente sigue diciendo
«Not enough music» en vez de «Building your radio…». La API sólo tenía permiso de columna sobre otras columnas de
`mix`; esto le da `UPDATE (is_filling)` y nada más.

Sin tablas nuevas y sin cambios de esquema.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

revision: str = "0054_radio_refill"
down_revision: Union[str, None] = "0053_radio_album_entry"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    app_role = validate_role_name(load_settings().db_app.user)
    op.execute(f'GRANT UPDATE (is_filling) ON mix TO "{app_role}"')


def downgrade() -> None:
    app_role = validate_role_name(load_settings().db_app.user)
    op.execute(f'REVOKE UPDATE (is_filling) ON mix FROM "{app_role}"')
