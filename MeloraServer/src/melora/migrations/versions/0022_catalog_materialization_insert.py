"""`melora_app` puede insertar en `artist`, `track` y `track_artist` (ADR-0020 §1.2).

La materialización de un resultado de búsqueda crea la pista en el catálogo
compartido. Solo **inserta**: ni `UPDATE` ni `DELETE`, para que el rol alcanzable
desde HTTP no pueda reescribir ni borrar catálogo que ven todos los usuarios.
Hasta `0021` el rol tenía solo `SELECT` sobre estas tres tablas (`0006`).

`downgrade` retira exactamente ese `INSERT` y deja el `SELECT` de `0006`.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

revision: str = "0022_catalog_insert_grant"
down_revision: Union[str, None] = "0021_match_discard_taken"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLES = "artist, track, track_artist"


def upgrade() -> None:
    app_role = validate_role_name(load_settings().db_app.user)
    op.execute(f'GRANT INSERT ON {_TABLES} TO "{app_role}"')


def downgrade() -> None:
    app_role = validate_role_name(load_settings().db_app.user)
    op.execute(f'REVOKE INSERT ON {_TABLES} FROM "{app_role}"')
