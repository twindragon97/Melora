"""Fuera la lista antigua de álbumes guardados: `saved_external_album` (D-268).

Revision ID: 0041_drop_saved_external_album
Revises: 0040_album_provider_ref
Create Date: 2026-10-28

`docs/specifications/single-library-list.md`.

- Desde la 0040 nadie escribe `saved_external_album` y la conversión de arranque
  del servidor anterior copia cada fila al catálogo y la borra. Esta migración sólo
  la elimina cuando está **vacía**: si quedan filas, abortar sin tocar nada es mejor
  que perder los álbumes guardados de un usuario.
- El downgrade la recrea tal como estaba en la 0040: columnas de la 0029, índice
  `ix_saved_external_album_user_saved`, `artwork_id` con su clave foránea de la 0039,
  y permisos `SELECT, DELETE` y `UPDATE (artwork_id)` (sin `INSERT`, retirado por la
  0040). Los datos no se recuperan.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

revision: str = "0041_drop_saved_external_album"
down_revision: Union[str, None] = "0040_album_provider_ref"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLE = "saved_external_album"


def upgrade() -> None:
    remaining = op.get_bind().execute(sa.text(f"SELECT count(*) FROM {_TABLE}")).scalar_one()
    if remaining > 0:
        raise RuntimeError(
            f"quedan {remaining} guardados antiguos sin convertir: arranca el servidor "
            "anterior para que la conversión los vacíe y repite la migración"
        )
    op.drop_table(_TABLE)


def downgrade() -> None:
    app_role = validate_role_name(load_settings().db_app.user)
    uuid_type = postgresql.UUID(as_uuid=True)

    op.create_table(
        _TABLE,
        sa.Column("id", uuid_type, nullable=False),
        sa.Column(
            "user_id",
            uuid_type,
            sa.ForeignKey("app_user.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column("browse_id", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("artist_name", sa.Text(), nullable=True),
        sa.Column(
            "saved_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.Column("artwork_id", uuid_type, nullable=True),
        sa.PrimaryKeyConstraint("user_id", "provider", "browse_id", name=f"pk_{_TABLE}"),
        sa.UniqueConstraint("id", name=f"ux_{_TABLE}_id"),
        sa.CheckConstraint("provider IN ('youtube_music')", name=f"ck_{_TABLE}_provider"),
        sa.CheckConstraint(
            "char_length(browse_id) BETWEEN 1 AND 64", name=f"ck_{_TABLE}_browse_id"
        ),
        sa.CheckConstraint("char_length(title) BETWEEN 1 AND 500", name=f"ck_{_TABLE}_title"),
        sa.CheckConstraint(
            "artist_name IS NULL OR char_length(artist_name) BETWEEN 1 AND 500",
            name=f"ck_{_TABLE}_artist_name",
        ),
        sa.ForeignKeyConstraint(
            ["artwork_id"], ["artwork.id"], name=f"fk_{_TABLE}_artwork", ondelete="RESTRICT"
        ),
    )
    op.execute(
        f"CREATE INDEX ix_{_TABLE}_user_saved ON {_TABLE} (user_id, saved_at DESC, id DESC)"
    )
    op.execute(f'GRANT SELECT, DELETE ON {_TABLE} TO "{app_role}"')
    op.execute(f'GRANT UPDATE (artwork_id) ON {_TABLE} TO "{app_role}"')
