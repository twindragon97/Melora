"""El worker lee las posiciones de `album_track` (M23c S11d).

Revision ID: 0053_radio_album_entry
Revises: 0052_radio_demand_read
Create Date: 2026-11-05

La radio `on_demand` pedida desde un álbum empieza por la pista del álbum más escuchada por el usuario o, sin
escuchas, por la primera (`docs/specifications/m23c-mixes.md` §4.5). El worker ya lee de `listen`
`(user_id, track_id, started_at)` desde 0046; le falta saber qué pistas tiene el álbum y en qué orden.

Sólo las cuatro columnas que lee esa consulta: `album_id`, `track_id`, `disc_no` y `track_no`. Sin
`provider_video_id` ni `upstream_missing_since` (0040). Sin tablas nuevas, así que el `TRUNCATE` de las pruebas
no cambia.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

revision: str = "0053_radio_album_entry"
down_revision: Union[str, None] = "0052_radio_demand_read"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_ALBUM_TRACK_WORKER_COLUMNS = "album_id, track_id, disc_no, track_no"


def upgrade() -> None:
    worker_role = validate_role_name(load_settings().db_worker.user)
    op.execute(f'GRANT SELECT ({_ALBUM_TRACK_WORKER_COLUMNS}) ON album_track TO "{worker_role}"')


def downgrade() -> None:
    worker_role = validate_role_name(load_settings().db_worker.user)
    op.execute(f'REVOKE SELECT ({_ALBUM_TRACK_WORKER_COLUMNS}) ON album_track FROM "{worker_role}"')
