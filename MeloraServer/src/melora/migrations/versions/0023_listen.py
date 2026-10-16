"""Historial de escucha por usuario (M8 S1, D-163, D-167 a D-169).

Revision ID: 0023_listen
Revises: 0022_catalog_insert_grant
Create Date: 2026-10-16

Una fila por reproducción que cuenta. `UNIQUE (user_id, client_listen_id)` es la
idempotencia de la ingesta: el cliente genera el UUID y reenviarlo no duplica.

El CHECK de la regla D-167 (pista de más de 30 s y reproducida la mitad o 4
minutos, lo que ocurra antes) vive en la propia tabla: la base lo garantiza
aunque un camino futuro se salte el servicio.

`user_id` lleva `ON DELETE CASCADE` (D-24); `track_id`, `RESTRICT`, porque perder
historial en silencio al fusionar pistas (M24) no es aceptable.

Privilegios de `melora_app`: solo `SELECT, INSERT`. Una escucha no cambia y no se
borra (D-169); el borrado con la cuenta llega por la cascada, que ejecutan los
disparadores de integridad referencial con los permisos del dueño. El worker no
la toca.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

revision: str = "0023_listen"
down_revision: Union[str, None] = "0022_catalog_insert_grant"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Tupla literal y con este nombre: `tests/architecture` la lee con
# `ast.literal_eval` para comparar el CHECK vigente con el enum del dominio.
_LISTEN_CONTEXT_KINDS = ("album", "artist", "search", "genre", "other")

_LISTEN_GENRES = ("rock", "metal", "classical")


def _in_list(column: str, values: Sequence[str]) -> str:
    quoted = ", ".join(f"'{value}'" for value in values)
    return f"{column} IN ({quoted})"


_RULE_CHECK = (
    "duration_ms > 30000 "
    "AND played_ms >= LEAST(duration_ms / 2, 240000) "
    "AND played_ms <= duration_ms + 5000"
)

_CONTEXT_COHERENCE_CHECK = (
    "(context_kind = 'album' AND context_artist_id IS NULL AND context_genre IS NULL) "
    "OR (context_kind = 'artist' AND context_album_id IS NULL AND context_genre IS NULL) "
    "OR (context_kind = 'genre' AND context_album_id IS NULL AND context_artist_id IS NULL) "
    "OR (context_kind IN ('search', 'other') AND context_album_id IS NULL "
    "AND context_artist_id IS NULL AND context_genre IS NULL)"
)


def upgrade() -> None:
    op.create_table(
        "listen",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("app_user.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("client_listen_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "track_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("track.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("played_ms", sa.Integer(), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column("context_kind", sa.Text(), nullable=False),
        sa.Column(
            "context_album_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("album.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "context_artist_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("artist.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("context_genre", sa.Text(), nullable=True),
        sa.Column(
            "recorded_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.UniqueConstraint("user_id", "client_listen_id", name="uq_listen_user_client_listen"),
        sa.CheckConstraint(_RULE_CHECK, name="ck_listen_counts"),
        sa.CheckConstraint(
            _in_list("context_kind", _LISTEN_CONTEXT_KINDS), name="ck_listen_context_kind"
        ),
        sa.CheckConstraint(
            f"context_genre IS NULL OR {_in_list('context_genre', _LISTEN_GENRES)}",
            name="ck_listen_context_genre",
        ),
        sa.CheckConstraint(_CONTEXT_COHERENCE_CHECK, name="ck_listen_context_coherence"),
    )
    op.execute(
        "CREATE INDEX ix_listen_user_started "
        "ON listen (user_id, started_at DESC, id DESC)"
    )

    app_role = validate_role_name(load_settings().db_app.user)
    op.execute(f'GRANT SELECT, INSERT ON listen TO "{app_role}"')


def downgrade() -> None:
    op.drop_table("listen")
