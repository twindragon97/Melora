"""Búsquedas recientes por usuario (M7 S19, D-148).

Revision ID: 0019_recent_search
Revises: 0018_local_search_unaccent
Create Date: 2026-10-14

Una fila por `(usuario, forma única de la búsqueda)`. `query` es el texto tal
como lo escribió el usuario (la última vez); `query_key` es la forma única de
§4.3 punto 7 de `m7-search.md`: `normalize_v1` en Python y después
`immutable_unaccent` (`0018`) en PostgreSQL, así que «Metallica», «metallica» y
«Métallica» comparten clave.

`user_id` lleva `ON DELETE CASCADE` como `job_requester`: es dato privado y se
va con la cuenta (D-24). La tabla también se declara en `USER_SCOPED_TABLES`.

Privilegios de `melora_app`: `SELECT, INSERT, DELETE` y `UPDATE` solo de
`query` y `searched_at`, que es lo que cambia el `ON CONFLICT DO UPDATE` de la
repetida. `user_id` y `query_key` no se pueden reatribuir. El worker no la toca.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

revision: str = "0019_recent_search"
down_revision: Union[str, None] = "0018_local_search_unaccent"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "recent_search",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("app_user.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("query", sa.Text(), nullable=False),
        sa.Column("query_key", sa.Text(), nullable=False),
        sa.Column(
            "searched_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.UniqueConstraint("user_id", "query_key", name="uq_recent_search_user_key"),
    )
    op.execute(
        "CREATE INDEX ix_recent_search_user_recent "
        "ON recent_search (user_id, searched_at DESC)"
    )

    app_role = validate_role_name(load_settings().db_app.user)
    op.execute(f'GRANT SELECT, INSERT, DELETE ON recent_search TO "{app_role}"')
    op.execute(f'GRANT UPDATE (query, searched_at) ON recent_search TO "{app_role}"')


def downgrade() -> None:
    op.drop_table("recent_search")
