"""Artistas y álbumes externos en la biblioteca (M10 S14, ADR-0024 §9).

Revision ID: 0029_external_library
Revises: 0028_listen_liked_songs_context
Create Date: 2026-10-17

`followed_external_artist` y `saved_external_album` son estado **privado**: un
usuario sigue a un artista o guarda un álbum que no está en el catálogo
(identificado por el `browse_id` del proveedor). Guardar un álbum externo es un
atajo vivo y privado: **no escribe el catálogo compartido**, así que no hay
`INSERT` nuevo sobre `album` ni `album_track`.

El `id` lo genera la aplicación y sólo desempata el cursor del listado
(`encode_cursor` conserva su formato). `melora_app` recibe `SELECT, INSERT,
DELETE` y **no** `UPDATE`: seguir o guardar es `INSERT ... ON CONFLICT DO
NOTHING` y no cambia la fecha. El worker no toca las tablas.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

revision: str = "0029_external_library"
down_revision: Union[str, None] = "0028_listen_liked_songs_context"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_EXTERNAL_PROVIDERS = ("youtube_music",)

_PROVIDER_CHECK = "provider IN (" + ", ".join(f"'{p}'" for p in _EXTERNAL_PROVIDERS) + ")"


def _user_scoped_columns() -> list[sa.Column]:
    return [
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("app_user.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column("browse_id", sa.Text(), nullable=False),
    ]


def upgrade() -> None:
    app_role = validate_role_name(load_settings().db_app.user)

    for table, date_column, text_columns in (
        ("followed_external_artist", "followed_at", (("name", False),)),
        ("saved_external_album", "saved_at", (("title", False), ("artist_name", True))),
    ):
        columns = _user_scoped_columns()
        constraints: list[sa.schema.SchemaItem] = [
            sa.PrimaryKeyConstraint("user_id", "provider", "browse_id", name=f"pk_{table}"),
            sa.UniqueConstraint("id", name=f"ux_{table}_id"),
            sa.CheckConstraint(_PROVIDER_CHECK, name=f"ck_{table}_provider"),
            sa.CheckConstraint(
                "char_length(browse_id) BETWEEN 1 AND 64", name=f"ck_{table}_browse_id"
            ),
        ]
        for column_name, is_nullable in text_columns:
            columns.append(sa.Column(column_name, sa.Text(), nullable=is_nullable))
            length_check = f"char_length({column_name}) BETWEEN 1 AND 500"
            if is_nullable:
                length_check = f"{column_name} IS NULL OR {length_check}"
            constraints.append(sa.CheckConstraint(length_check, name=f"ck_{table}_{column_name}"))
        columns.append(
            sa.Column(
                date_column,
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.text("now()"),
            )
        )
        op.create_table(table, *columns, *constraints)
        op.execute(
            f"CREATE INDEX ix_{table}_user_{date_column.removesuffix('_at')} "
            f"ON {table} (user_id, {date_column} DESC, id DESC)"
        )
        op.execute(f'GRANT SELECT, INSERT, DELETE ON {table} TO "{app_role}"')


def downgrade() -> None:
    op.drop_table("saved_external_album")
    op.drop_table("followed_external_artist")
