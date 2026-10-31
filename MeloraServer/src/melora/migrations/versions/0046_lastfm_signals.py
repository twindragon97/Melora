"""Señales de Last.fm y preparación de la personalización (M23a S1).

Revision ID: 0046_lastfm_signals
Revises: 0045_lastfm_scrobbling
Create Date: 2026-10-31

`docs/specifications/m23a-signals.md` §4, ADR-0035. Sólo esquema: la lectura de
señales vive en piezas posteriores.

- Por usuario (privadas, `ON DELETE CASCADE` desde `app_user`): `personalization_signal`,
  `lastfm_signal_sync`, `personalization_readiness`, `personalization_settings`.
- Compartidas, sin `user_id`: `lastfm_artist_cache`, `lastfm_similar_artist`,
  `lastfm_artist_tag`, `lastfm_cache_usage`. Sólo las lee el worker.
- `lastfm_instance_state` gana `rate_per_second` y `success_streak`.

Permisos. El worker necesita leer `lastfm_link.lastfm_username` (la clave normalizada va en
minúsculas y que `user` no distinga mayúsculas no está medido) y `status_changed_at`; y
leer `listen`, `track_like`, `followed_artist`, `followed_external_artist` y `artist`, que
hasta ahora no leía (`track` ya lo lee desde 0016). Ninguna concesión de lectura se rebaja.

Downgrade: revoca lo de columnas y las lecturas añadidas, suelta las tablas y quita las
columnas nuevas de `lastfm_instance_state` dejando su fila única.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

revision: str = "0046_lastfm_signals"
down_revision: Union[str, None] = "0045_lastfm_scrobbling"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SIGNAL_KINDS = ("top_artist", "top_track", "loved", "recent_artist", "recent_track")
_SIGNAL_PERIODS = ("", "1month", "overall")
_LASTFM_SIGNALS = (
    "top_artists_1month",
    "top_artists_overall",
    "top_tracks_1month",
    "top_tracks_overall",
    "recent",
    "loved_incremental",
    "loved_full",
)
_SIGNAL_OUTCOMES = ("ok", "empty", "unknown_user", "unreadable", "transient", "malformed")
_PERSONALIZATION_STATES = ("insufficient", "warming", "ready")
_PERSONALIZATION_REASONS = (
    "not_linked",
    "insufficient_signals",
    "warming",
    "generation_not_available",
    "initial_generation_pending",
    "ready",
)
_ARTIST_CACHE_STATUSES = ("ok", "empty", "unknown")
_CACHE_CATEGORIES = ("loved", "profile", "graph", "charts")

_LINK_WORKER_READ_COLUMNS = "lastfm_username, status_changed_at"
# Lectura del worker por columna (CF9): sólo lo que lee el evaluador, no el resto de escuchas, likes ni artistas.
_WORKER_READ_COLUMNS = (
    ("listen", "user_id, track_id, started_at"),
    ("track_like", "user_id, track_id"),
    ("followed_artist", "user_id, artist_id"),
    ("followed_external_artist", "user_id, name"),
    ("artist", "id, name_normalized"),
)
# La API (CF9): lo que leen el avisador de cambios y `link_store`, más el `RETURNING` y el `WHERE`
# de la purga. `melora personalization` no cuenta: corre como propietario. Escribe sólo
# `next_eval_at` (PUT settings); el resto de `UPDATE` es del worker.
_API_SIGNAL_COLUMNS = "user_id"
_API_SYNC_COLUMNS = "user_id"
_API_READINESS_COLUMNS = "user_id, published_state, reason_code, evaluated_at"
_USER_TABLES = (
    "personalization_signal",
    "lastfm_signal_sync",
    "personalization_readiness",
    "personalization_settings",
)
_SHARED_TABLES = (
    "lastfm_similar_artist",
    "lastfm_artist_tag",
    "lastfm_artist_cache",
    "lastfm_cache_usage",
)


def _in_list(column: str, values: tuple[str, ...]) -> str:
    rendered = ", ".join(f"'{value}'" for value in values)
    return f"{column} IN ({rendered})"


def upgrade() -> None:
    app_role = validate_role_name(load_settings().db_app.user)
    worker_role = validate_role_name(load_settings().db_worker.user)
    uuid_type = postgresql.UUID(as_uuid=True)
    now = sa.text("now()")

    def user_fk() -> sa.ForeignKey:
        # Una instancia nueva por columna: SQLAlchemy no deja reutilizar un `ForeignKey`.
        return sa.ForeignKey("app_user.id", ondelete="CASCADE")

    op.create_table(
        "personalization_signal",
        sa.Column("user_id", uuid_type, user_fk(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("period", sa.Text(), nullable=False, server_default=""),
        sa.Column("artist_key", sa.Text(), nullable=False),
        sa.Column("title_key", sa.Text(), nullable=False, server_default=""),
        sa.Column("artist_name", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("playcount", sa.Integer(), nullable=True),
        sa.Column("rank", sa.Integer(), nullable=True),
        sa.Column("event_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("seen_pass", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("normalizer_version", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint(
            "user_id", "kind", "period", "artist_key", "title_key",
            name="pk_personalization_signal",
        ),
        sa.CheckConstraint(
            _in_list("kind", _SIGNAL_KINDS), name="ck_personalization_signal_kind"
        ),
        sa.CheckConstraint(
            _in_list("period", _SIGNAL_PERIODS), name="ck_personalization_signal_period"
        ),
        sa.CheckConstraint(
            "(kind IN ('top_artist', 'recent_artist')) = (title_key = '')",
            name="ck_personalization_signal_title_matches_kind",
        ),
        sa.CheckConstraint(
            "(kind IN ('top_artist', 'top_track')) = (period <> '')",
            name="ck_personalization_signal_period_matches_kind",
        ),
        sa.CheckConstraint(
            "playcount IS NULL OR playcount >= 0", name="ck_personalization_signal_playcount"
        ),
    )

    op.create_table(
        "lastfm_signal_sync",
        sa.Column("user_id", uuid_type, user_fk(), nullable=False),
        sa.Column("signal", sa.Text(), nullable=False),
        sa.Column("next_due_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_outcome", sa.Text(), nullable=True),
        sa.Column("consecutive_failures", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("consecutive_empty", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("failing_since", sa.DateTime(timezone=True), nullable=True),
        sa.Column("observed_total", sa.Integer(), nullable=True),
        sa.Column("page_cursor", sa.Integer(), nullable=True),
        sa.Column("current_pass", sa.BigInteger(), nullable=False, server_default="0"),
        sa.PrimaryKeyConstraint("user_id", "signal", name="pk_lastfm_signal_sync"),
        sa.CheckConstraint(
            _in_list("signal", _LASTFM_SIGNALS), name="ck_lastfm_signal_sync_signal"
        ),
        sa.CheckConstraint(
            "last_outcome IS NULL OR " + _in_list("last_outcome", _SIGNAL_OUTCOMES),
            name="ck_lastfm_signal_sync_outcome",
        ),
        sa.CheckConstraint(
            "consecutive_failures >= 0 AND consecutive_empty >= 0",
            name="ck_lastfm_signal_sync_counters",
        ),
    )
    op.create_index("ix_lastfm_signal_sync_due", "lastfm_signal_sync", ["next_due_at"])

    op.create_table(
        "personalization_readiness",
        sa.Column("user_id", uuid_type, user_fk(), primary_key=True),
        sa.Column("engine_state", sa.Text(), nullable=False, server_default="insufficient"),
        sa.Column("published_state", sa.Text(), nullable=False, server_default="insufficient"),
        sa.Column("reason_code", sa.Text(), nullable=False, server_default="not_linked"),
        sa.Column("coverage", sa.Numeric(), nullable=True),
        sa.Column("dimensions", postgresql.JSONB(), nullable=False),
        sa.Column("below_threshold_evals", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("initial_sweep_done_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_turn_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("next_eval_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("evaluated_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            _in_list("engine_state", _PERSONALIZATION_STATES),
            name="ck_personalization_readiness_engine_state",
        ),
        sa.CheckConstraint(
            _in_list("published_state", _PERSONALIZATION_STATES),
            name="ck_personalization_readiness_published_state",
        ),
        sa.CheckConstraint(
            _in_list("reason_code", _PERSONALIZATION_REASONS),
            name="ck_personalization_readiness_reason_code",
        ),
        sa.CheckConstraint(
            "below_threshold_evals >= 0", name="ck_personalization_readiness_below_threshold"
        ),
    )
    op.create_index(
        "ix_personalization_readiness_next_eval", "personalization_readiness", ["next_eval_at"]
    )

    op.create_table(
        "personalization_settings",
        sa.Column("user_id", uuid_type, user_fk(), primary_key=True),
        sa.Column(
            "use_listening_history", sa.Boolean(), nullable=False, server_default=sa.true()
        ),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=now),
    )

    op.create_table(
        "lastfm_artist_cache",
        sa.Column("artist_key", sa.Text(), primary_key=True),
        sa.Column("artist_name", sa.Text(), nullable=False),
        sa.Column("normalizer_version", sa.Integer(), nullable=False),
        sa.Column("similar_status", sa.Text(), nullable=True),
        sa.Column("tags_status", sa.Text(), nullable=True),
        sa.Column("similar_next_due_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("tags_next_due_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=False, server_default=now),
        sa.CheckConstraint(
            "similar_status IS NULL OR " + _in_list("similar_status", _ARTIST_CACHE_STATUSES),
            name="ck_lastfm_artist_cache_similar_status",
        ),
        sa.CheckConstraint(
            "tags_status IS NULL OR " + _in_list("tags_status", _ARTIST_CACHE_STATUSES),
            name="ck_lastfm_artist_cache_tags_status",
        ),
    )
    op.create_table(
        "lastfm_similar_artist",
        sa.Column(
            "artist_key",
            sa.Text(),
            sa.ForeignKey("lastfm_artist_cache.artist_key", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("similar_key", sa.Text(), nullable=False),
        sa.Column("similar_name", sa.Text(), nullable=False),
        sa.Column("match", sa.Float(), nullable=False),
        sa.PrimaryKeyConstraint("artist_key", "similar_key", name="pk_lastfm_similar_artist"),
        sa.CheckConstraint("match BETWEEN 0 AND 1", name="ck_lastfm_similar_artist_match"),
    )
    op.create_table(
        "lastfm_artist_tag",
        sa.Column(
            "artist_key",
            sa.Text(),
            sa.ForeignKey("lastfm_artist_cache.artist_key", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("tag_key", sa.Text(), nullable=False),
        sa.Column("tag_name", sa.Text(), nullable=False),
        sa.Column("weight", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("artist_key", "tag_key", name="pk_lastfm_artist_tag"),
        sa.CheckConstraint("weight >= 0", name="ck_lastfm_artist_tag_weight"),
    )
    op.create_table(
        "lastfm_cache_usage",
        sa.Column("category", sa.Text(), primary_key=True),
        sa.Column("bytes", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("measured_at", sa.DateTime(timezone=True), nullable=False, server_default=now),
        sa.CheckConstraint(
            _in_list("category", _CACHE_CATEGORIES), name="ck_lastfm_cache_usage_category"
        ),
        sa.CheckConstraint("bytes >= 0", name="ck_lastfm_cache_usage_bytes"),
    )

    op.add_column(
        "lastfm_instance_state",
        sa.Column("rate_per_second", sa.Float(), nullable=False, server_default="1.0"),
    )
    op.add_column(
        "lastfm_instance_state",
        sa.Column("success_streak", sa.Integer(), nullable=False, server_default="0"),
    )
    op.create_check_constraint(
        "ck_lastfm_instance_state_rate_per_second",
        "lastfm_instance_state",
        "rate_per_second > 0",
    )

    op.execute(f'GRANT DELETE ON personalization_signal, lastfm_signal_sync TO "{app_role}"')
    op.execute(f'GRANT SELECT ({_API_SIGNAL_COLUMNS}) ON personalization_signal TO "{app_role}"')
    op.execute(f'GRANT SELECT ({_API_SYNC_COLUMNS}) ON lastfm_signal_sync TO "{app_role}"')
    op.execute(f'GRANT DELETE ON personalization_readiness TO "{app_role}"')
    op.execute(
        f'GRANT SELECT ({_API_READINESS_COLUMNS}), UPDATE (next_eval_at) '
        f'ON personalization_readiness TO "{app_role}"'
    )
    op.execute(f'GRANT SELECT, INSERT, UPDATE ON personalization_settings TO "{app_role}"')
    op.execute(
        "GRANT SELECT, INSERT, UPDATE, DELETE ON "
        + ", ".join((*_USER_TABLES[:3], *_SHARED_TABLES))
        + f' TO "{worker_role}"'
    )
    op.execute(f'GRANT SELECT ON personalization_settings TO "{worker_role}"')
    op.execute(f'GRANT SELECT ({_LINK_WORKER_READ_COLUMNS}) ON lastfm_link TO "{worker_role}"')
    for table, columns in _WORKER_READ_COLUMNS:
        op.execute(f'GRANT SELECT ({columns}) ON {table} TO "{worker_role}"')


def downgrade() -> None:
    # Las concesiones de tabla propias caen con ellas; las de columna y las de lectura
    # sobre tablas anteriores, no.
    worker_role = validate_role_name(load_settings().db_worker.user)
    for table, columns in _WORKER_READ_COLUMNS:
        op.execute(f'REVOKE SELECT ({columns}) ON {table} FROM "{worker_role}"')
    op.execute(f'REVOKE SELECT ({_LINK_WORKER_READ_COLUMNS}) ON lastfm_link FROM "{worker_role}"')
    op.drop_constraint(
        "ck_lastfm_instance_state_rate_per_second", "lastfm_instance_state", type_="check"
    )
    op.drop_column("lastfm_instance_state", "success_streak")
    op.drop_column("lastfm_instance_state", "rate_per_second")
    for table in (*_SHARED_TABLES, *reversed(_USER_TABLES)):
        op.drop_table(table)
