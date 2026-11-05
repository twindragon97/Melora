"""La API puede leer `mix_generation_state.demand` (M23c S10).

Revision ID: 0052_radio_demand_read
Revises: 0051_m23c_mixes
Create Date: 2026-11-05

«Go to radio» (`docs/specifications/m23c-mixes.md` §4.5) marca demanda sólo si el usuario no tiene
ninguna (`WHERE demand = 'none'`) y sube `filling` a `regeneration` cuando la radio pedida está vieja.
Un `UPDATE` con un predicado sobre una columna exige `SELECT` sobre ella, y 0047 sólo daba a la API
`SELECT (user_id)`. Sin este permiso la condición «nunca rebajar `initial` ni `regeneration`» no se
puede expresar sin un `INSERT ... ON CONFLICT` ciego o sin pisar la demanda.

Sólo `demand`: `not_before`, `last_outcome` y el resto del estado siguen sin ser legibles por la API.
Sin tablas nuevas y sin cambios de esquema.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

revision: str = "0052_radio_demand_read"
down_revision: Union[str, None] = "0051_m23c_mixes"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    app_role = validate_role_name(load_settings().db_app.user)
    op.execute(f'GRANT SELECT (demand) ON mix_generation_state TO "{app_role}"')


def downgrade() -> None:
    app_role = validate_role_name(load_settings().db_app.user)
    op.execute(f'REVOKE SELECT (demand) ON mix_generation_state FROM "{app_role}"')
