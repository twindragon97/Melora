"""Sincronización de «Loved tracks» de Last.fm hacia los Me gusta (M22b S1).

Revision ID: 0048_lastfm_loved_sync
Revises: 0047_mix_generation
Create Date: 2026-11-04

`docs/specifications/m22b-loved-sync.md` §3, ADR-0037. Sólo esquema.

- Por usuario (privadas, `ON DELETE CASCADE` desde `app_user`): `lastfm_loved_item`,
  `lastfm_loved_sync`.
- `ytm_background_budget` (fila única) gana un subcubo propio de «loved» y dos sellos de demanda.
- Permisos de `melora_app` (proceso `api`): lectura por columnas de lo que ya escribe el worker y
  escritura de las tablas nuevas. El worker no toca las tablas nuevas, y su `SELECT, UPDATE` sobre
  `ytm_background_budget` ya cubre las columnas nuevas.

Downgrade: revoca cada concesión de columna sobre tablas anteriores, suelta las columnas de
`ytm_background_budget` y las dos tablas.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

revision: str = "0048_lastfm_loved_sync"
down_revision: Union[str, None] = "0047_mix_generation"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_LOVED_RESOLUTION_CLASSES = ("loved_incremental", "loved_bulk")
_LOVED_RESOLUTION_STATES = (
    "pending_resolution",
    "needs_pick",
    "no_match",
    "failed",
    "resolved",
)
_LOVED_LIKE_OUTCOMES = ("imported", "already_liked")

_NEW_TABLES = ("lastfm_loved_item", "lastfm_loved_sync")
_BUDGET_NEW_COLUMNS = (
    "loved_tokens",
    "loved_refilled_at",
    "loved_incremental_demand_until",
    "loved_bulk_demand_until",
)
# Concesiones de columna a la API sobre tablas anteriores (los nombres exactos de §3.4).
# `user_id` ya lo tenía de 0046 y no se revoca.
_SIGNAL_API_COLUMNS = "kind, artist_key, title_key, artist_name, title, event_at, normalizer_version"
_SYNC_API_COLUMNS = (
    "signal, next_due_at, last_success_at, last_outcome, consecutive_failures, failing_since"
)
_LOVE_SENT_UPDATE_COLUMNS = "artist, track, sent_at"
_CANDIDATE_API_COLUMNS = "artist_key, title_key, normalizer_version, outcome, track_id"
_CACHE_USAGE_API_COLUMNS = "category, bytes"


def _in_list(column: str, values: tuple[str, ...]) -> str:
    rendered = ", ".join(f"'{value}'" for value in values)
    return f"{column} IN ({rendered})"


def upgrade() -> None:
    app_role = validate_role_name(load_settings().db_app.user)
    uuid_type = postgresql.UUID(as_uuid=True)
    now = sa.text("now()")

    op.create_table(
        "lastfm_loved_item",
        sa.Column(
            "user_id",
            uuid_type,
            sa.ForeignKey("app_user.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("artist_key", sa.Text(), nullable=False),
        sa.Column("title_key", sa.Text(), nullable=False),
        sa.Column("artist_name", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("loved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("normalizer_version", sa.Integer(), nullable=False),
        sa.Column("resolution_class", sa.Text(), nullable=False),
        sa.Column(
            "resolution_state", sa.Text(), nullable=False, server_default="pending_resolution"
        ),
        sa.Column(
            "resolution_id",
            uuid_type,
            sa.ForeignKey("match_resolution.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "track_id", uuid_type, sa.ForeignKey("track.id", ondelete="CASCADE"), nullable=True
        ),
        sa.Column("like_outcome", sa.Text(), nullable=True),
        sa.Column("removed_locally_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("transient_failures", sa.SmallInteger(), nullable=False, server_default="0"),
        sa.Column("not_before", sa.DateTime(timezone=True), nullable=True),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False, server_default=now),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=now),
        sa.PrimaryKeyConstraint("user_id", "artist_key", "title_key", name="pk_lastfm_loved_item"),
        sa.CheckConstraint(
            _in_list("resolution_class", _LOVED_RESOLUTION_CLASSES),
            name="ck_lastfm_loved_item_resolution_class",
        ),
        sa.CheckConstraint(
            _in_list("resolution_state", _LOVED_RESOLUTION_STATES),
            name="ck_lastfm_loved_item_resolution_state",
        ),
        sa.CheckConstraint(
            "like_outcome IS NULL OR " + _in_list("like_outcome", _LOVED_LIKE_OUTCOMES),
            name="ck_lastfm_loved_item_like_outcome",
        ),
        sa.CheckConstraint(
            "(resolution_state = 'resolved') = (track_id IS NOT NULL)",
            name="ck_lastfm_loved_item_track_matches_state",
        ),
        sa.CheckConstraint(
            "like_outcome IS NULL OR resolution_state = 'resolved'",
            name="ck_lastfm_loved_item_outcome_needs_resolved",
        ),
        sa.CheckConstraint(
            "removed_locally_at IS NULL OR like_outcome IS NOT NULL",
            name="ck_lastfm_loved_item_removed_needs_outcome",
        ),
        sa.CheckConstraint(
            "transient_failures >= 0", name="ck_lastfm_loved_item_transient_failures"
        ),
    )
    op.create_index(
        "ix_lastfm_loved_item_pending",
        "lastfm_loved_item",
        ["resolution_class", "not_before"],
        postgresql_where=sa.text("resolution_state = 'pending_resolution'"),
    )
    op.create_index(
        "ix_lastfm_loved_item_user_track",
        "lastfm_loved_item",
        ["user_id", "track_id"],
        postgresql_where=sa.text("track_id IS NOT NULL"),
    )

    op.create_table(
        "lastfm_loved_sync",
        sa.Column(
            "user_id",
            uuid_type,
            sa.ForeignKey("app_user.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("initial_completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sync_now_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_resolution_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=now),
    )

    op.add_column(
        "ytm_background_budget",
        sa.Column("loved_tokens", sa.Float(), nullable=False, server_default="5"),
    )
    op.add_column(
        "ytm_background_budget",
        sa.Column("loved_refilled_at", sa.DateTime(timezone=True), nullable=False, server_default=now),
    )
    op.add_column(
        "ytm_background_budget",
        sa.Column("loved_incremental_demand_until", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "ytm_background_budget",
        sa.Column("loved_bulk_demand_until", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_check_constraint(
        "ck_ytm_background_budget_loved_tokens", "ytm_background_budget", "loved_tokens >= 0"
    )

    op.execute(f'GRANT SELECT, INSERT, UPDATE, DELETE ON {", ".join(_NEW_TABLES)} TO "{app_role}"')
    op.execute(f'GRANT SELECT ({_SIGNAL_API_COLUMNS}) ON personalization_signal TO "{app_role}"')
    op.execute(
        f'GRANT SELECT ({_SYNC_API_COLUMNS}), UPDATE (next_due_at) '
        f'ON lastfm_signal_sync TO "{app_role}"'
    )
    op.execute(
        f'GRANT INSERT, UPDATE ({_LOVE_SENT_UPDATE_COLUMNS}) ON lastfm_love_sent TO "{app_role}"'
    )
    op.execute(
        f'GRANT SELECT ({_CANDIDATE_API_COLUMNS}) ON mix_candidate_resolution TO "{app_role}"'
    )
    op.execute(f'GRANT SELECT ({_CACHE_USAGE_API_COLUMNS}) ON lastfm_cache_usage TO "{app_role}"')
    op.execute(f'GRANT SELECT, UPDATE ON ytm_background_budget TO "{app_role}"')


def downgrade() -> None:
    app_role = validate_role_name(load_settings().db_app.user)
    op.execute(f'REVOKE SELECT, UPDATE ON ytm_background_budget FROM "{app_role}"')
    op.execute(f'REVOKE SELECT ({_CACHE_USAGE_API_COLUMNS}) ON lastfm_cache_usage FROM "{app_role}"')
    op.execute(
        f'REVOKE SELECT ({_CANDIDATE_API_COLUMNS}) ON mix_candidate_resolution FROM "{app_role}"'
    )
    op.execute(
        f'REVOKE INSERT, UPDATE ({_LOVE_SENT_UPDATE_COLUMNS}) ON lastfm_love_sent FROM "{app_role}"'
    )
    op.execute(
        f'REVOKE SELECT ({_SYNC_API_COLUMNS}), UPDATE (next_due_at) '
        f'ON lastfm_signal_sync FROM "{app_role}"'
    )
    op.execute(f'REVOKE SELECT ({_SIGNAL_API_COLUMNS}) ON personalization_signal FROM "{app_role}"')

    op.drop_constraint("ck_ytm_background_budget_loved_tokens", "ytm_background_budget", type_="check")
    for column in reversed(_BUDGET_NEW_COLUMNS):
        op.drop_column("ytm_background_budget", column)
    for table in reversed(_NEW_TABLES):
        op.drop_table(table)
