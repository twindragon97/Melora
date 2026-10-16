"""Playlists por usuario y sus ítems (M9 S1, D-175, D-179, D-180).

Revision ID: 0024_playlist
Revises: 0023_listen
Create Date: 2026-10-17

`playlist` es del usuario (`user_id` con `ON DELETE CASCADE`, D-24). El borrado
es blando (`deleted_at`, D-180), así que `melora_app` no tiene `DELETE` sobre
ella; el borrado con la cuenta llega por la cascada, que ejecutan los
disparadores de integridad referencial con los permisos del dueño.

`playlist_item.id` es el `item_id` del contrato: estable ante reordenar.
`track_id` lleva `RESTRICT` (como `listen`): perder ítems en silencio al fusionar
pistas no es aceptable. No hay unicidad de pista dentro de una playlist (D-175).
El orden es un entero denso; `UNIQUE (playlist_id, position)` es diferido para
poder renumerar dentro de una transacción.

Quitar un ítem es un borrado real, de ahí `DELETE` sobre `playlist_item`.
El worker no toca ninguna de las dos.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

revision: str = "0024_playlist"
down_revision: Union[str, None] = "0023_listen"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "playlist",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("app_user.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("revision", sa.BigInteger(), nullable=False, server_default=sa.text("1")),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("char_length(name) BETWEEN 1 AND 100", name="ck_playlist_name_length"),
        sa.CheckConstraint(
            "description IS NULL OR char_length(description) BETWEEN 1 AND 300",
            name="ck_playlist_description_length",
        ),
    )
    op.execute(
        "CREATE INDEX ix_playlist_user_updated "
        "ON playlist (user_id, updated_at DESC, id DESC) WHERE deleted_at IS NULL"
    )

    op.create_table(
        "playlist_item",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "playlist_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("playlist.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "track_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("track.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column(
            "added_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.UniqueConstraint(
            "playlist_id",
            "position",
            name="uq_playlist_item_position",
            deferrable=True,
            initially="DEFERRED",
        ),
    )
    op.create_index("ix_playlist_item_track", "playlist_item", ["track_id"])

    app_role = validate_role_name(load_settings().db_app.user)
    op.execute(f'GRANT SELECT, INSERT, UPDATE ON playlist TO "{app_role}"')
    op.execute(f'GRANT SELECT, INSERT, UPDATE, DELETE ON playlist_item TO "{app_role}"')


def downgrade() -> None:
    op.drop_table("playlist_item")
    op.drop_table("playlist")
