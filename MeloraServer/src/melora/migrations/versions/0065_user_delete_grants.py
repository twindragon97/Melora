"""M24a-5: DELETE para `melora_app` sobre seis tablas de estado privado.

El borrado de usuario por API (spec m24a-users.md 6.2) borra el estado privado como el rol de la app antes de llamar
a `delete_user_account`; a estas seis tablas les faltaba el permiso DELETE. Solo DELETE, solo al rol de la app.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

revision: str = "0065_user_delete_grants"
down_revision: Union[str, None] = "0064_delete_user_account"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLES = (
    "job_requester",
    "user_scheduler_state",
    "listen",
    "playlist",
    "personalization_settings",
    "recommendation_item",
)


def upgrade() -> None:
    app_role = validate_role_name(load_settings().db_app.user)
    for table in _TABLES:
        op.execute(f'GRANT DELETE ON public.{table} TO "{app_role}"')


def downgrade() -> None:
    app_role = validate_role_name(load_settings().db_app.user)
    for table in _TABLES:
        op.execute(f'REVOKE DELETE ON public.{table} FROM "{app_role}"')
