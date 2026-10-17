"""Likes de pista, álbumes guardados y artistas seguidos (M10 S1, ADR-0024).

Revision ID: 0027_library_saves
Revises: 0026_playlist_idx_and_checks
Create Date: 2026-10-17

Tres tablas privadas con la misma forma: la clave primaria `(user_id, entidad)`
es la unicidad (ADR-0001: los likes son una relación única) y la fecha es la del
momento de guardar.

`user_id` lleva `ON DELETE CASCADE` (D-24); la entidad lleva `ON DELETE
RESTRICT`, como `listen` y `playlist_item`: perder un like en silencio al
borrar o fusionar una pista no es aceptable, y el merge de M24 tiene que
reescribirlos de forma explícita. Por eso cada tabla tiene un índice por la
columna de la entidad: lo necesita el `RESTRICT`, que de otro modo recorrería la
tabla entera.

`melora_app` recibe `SELECT, INSERT, DELETE` y **no** `UPDATE`: el `PUT`
idempotente es `INSERT ... ON CONFLICT DO NOTHING`, y volver a guardar no cambia
la fecha. El worker no toca ninguna.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

revision: str = "0027_library_saves"
down_revision: Union[str, None] = "0026_playlist_idx_and_checks"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# (tabla, columna de la entidad, tabla de la entidad, columna de la fecha)
_SAVE_TABLES = (
    ("track_like", "track_id", "track", "liked_at"),
    ("saved_album", "album_id", "album", "saved_at"),
    ("followed_artist", "artist_id", "artist", "followed_at"),
)


def upgrade() -> None:
    app_role = validate_role_name(load_settings().db_app.user)
    for table, entity_column, entity_table, date_column in _SAVE_TABLES:
        op.create_table(
            table,
            sa.Column(
                "user_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("app_user.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                entity_column,
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey(f"{entity_table}.id", ondelete="RESTRICT"),
                nullable=False,
            ),
            sa.Column(
                date_column,
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.text("now()"),
            ),
            sa.PrimaryKeyConstraint("user_id", entity_column, name=f"pk_{table}"),
        )
        op.execute(
            f"CREATE INDEX ix_{table}_user_{date_column.removesuffix('_at')} "
            f"ON {table} (user_id, {date_column} DESC, {entity_column} DESC)"
        )
        op.create_index(f"ix_{table}_{entity_table}", table, [entity_column])
        op.execute(f'GRANT SELECT, INSERT, DELETE ON {table} TO "{app_role}"')


def downgrade() -> None:
    for table, _entity_column, _entity_table, _date_column in reversed(_SAVE_TABLES):
        op.drop_table(table)
