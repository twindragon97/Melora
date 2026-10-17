"""Identidad de artista: referencias externas y cola de MusicBrainz (M10 S21, ADR-0025).

Revision ID: 0030_artist_identity
Revises: 0029_external_library
Create Date: 2026-10-17

`artist_provider_ref` es catálogo compartido (sin `user_id`): «el artista X tiene
el canal UC...» es un hecho público. La clave primaria `(provider, external_id)`
dice que un canal o un MBID es de **un** solo artista; un artista puede tener
varios canales (Topic, OAC, Vevo). El índice único parcial limita a un MBID por
artista. Es tabla y no columna `artist.mbid` porque rellenarla después exigiría
`UPDATE` sobre `artist`, que el rol de la API no tiene.

`musicbrainz_lookup` es la cola y caché pública del worker: la API encola
`pending` y el worker la actualiza.

Privilegios: `artist_provider_ref` -> `SELECT, INSERT` para `melora_app` y
`melora_worker`; nadie `UPDATE` ni `DELETE`. `musicbrainz_lookup` -> `SELECT,
INSERT` para la API y `SELECT, UPDATE` para el worker.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

revision: str = "0030_artist_identity"
down_revision: Union[str, None] = "0029_external_library"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_ARTIST_REF_PROVIDERS = ("youtube_music", "musicbrainz")
_ARTIST_REF_CONFIDENCES = (
    "provider_declared",
    "musicbrainz_url",
    "musicbrainz_search",
    "matched_manual",
)
_LOOKUP_STATUSES = ("pending", "resolved", "none", "failed")


def _in_list(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN (" + ", ".join(f"'{value}'" for value in values) + ")"


def upgrade() -> None:
    settings = load_settings()
    app_role = validate_role_name(settings.db_app.user)
    worker_role = validate_role_name(settings.db_worker.user)

    op.create_table(
        "artist_provider_ref",
        sa.Column(
            "artist_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("artist.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column("external_id", sa.Text(), nullable=False),
        sa.Column("confidence", sa.Text(), nullable=False),
        sa.Column(
            "first_seen_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.PrimaryKeyConstraint("provider", "external_id", name="pk_artist_provider_ref"),
        sa.CheckConstraint(
            _in_list("provider", _ARTIST_REF_PROVIDERS), name="ck_artist_provider_ref_provider"
        ),
        sa.CheckConstraint(
            "char_length(external_id) BETWEEN 1 AND 64", name="ck_artist_provider_ref_external_id"
        ),
        sa.CheckConstraint(
            _in_list("confidence", _ARTIST_REF_CONFIDENCES),
            name="ck_artist_provider_ref_confidence",
        ),
    )
    op.create_index("ix_artist_provider_ref_artist", "artist_provider_ref", ["artist_id"])
    op.execute(
        "CREATE UNIQUE INDEX ux_artist_provider_ref_one_mbid "
        "ON artist_provider_ref (artist_id) WHERE provider = 'musicbrainz'"
    )
    op.execute(f'GRANT SELECT, INSERT ON artist_provider_ref TO "{app_role}", "{worker_role}"')

    op.create_table(
        "musicbrainz_lookup",
        sa.Column("channel_id", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("mbid", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column(
            "next_attempt_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("channel_id", name="pk_musicbrainz_lookup"),
        sa.CheckConstraint(_in_list("status", _LOOKUP_STATUSES), name="ck_musicbrainz_lookup_status"),
    )
    op.create_index(
        "ix_musicbrainz_lookup_status_next", "musicbrainz_lookup", ["status", "next_attempt_at"]
    )
    op.execute(f'GRANT SELECT, INSERT ON musicbrainz_lookup TO "{app_role}"')
    op.execute(f'GRANT SELECT, UPDATE ON musicbrainz_lookup TO "{worker_role}"')


def downgrade() -> None:
    op.drop_table("musicbrainz_lookup")
    op.drop_table("artist_provider_ref")
