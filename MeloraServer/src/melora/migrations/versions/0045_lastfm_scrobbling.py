"""Scrobbling a Last.fm (M22 S3): outbox, cola y registro de loves, estado de la instancia.

Revision ID: 0045_lastfm_scrobbling
Revises: 0044_lastfm_link
Create Date: 2026-10-30

ADR-0034 puntos 1, 2, 3 y 7; `docs/specifications/m22-scrobbling.md` §3. Sólo esquema: el
envío vive en piezas posteriores.

- `scrobble_outbox`: una fila por escucha que hay que entregar. `listen_id` es único y no
  tiene FK a `listen` (ADR-0034 punto 3). Al llegar a un estado terminal se vacían los
  nombres y la duración: la lápida sólo sirve para contar y para «Recently scrobbled».
  `ignored_code <> 5`: un 5 ahí sería una confusión con el `error` 5 de Last.fm (DM-8).
- `lastfm_love_queue` y `lastfm_love_sent`: la cola de loves y lo ya enviado (ADR §7).
- `lastfm_instance_state`: una sola fila (`id = 1`) que esta migración inserta; un `UPDATE`
  sobre cero filas sería un fallo silencioso.
- Ninguna cuelga de `lastfm_link`: FK a `app_user` con `CASCADE`, porque revincular borra
  esa fila.

Permisos (ADR-0034 punto 1). **Este GRANT deja sin vigor el comentario de
`0044_lastfm_link.py:155-158`**: el worker ya no se limita a `user_id` y `status` de
`lastfm_link`. Para enviar necesita la `sk` cifrada y su versión de llavero, el nombre
normalizado y `linked_at`, y para marcar `auth_error` puede actualizar `status` y
`status_changed_at` (y nada más). Coste aceptado: un worker comprometido puede descifrar
todas las `sk`. `SELECT ... FOR SHARE` exige `UPDATE` en alguna columna; el worker lo tiene
en dos. El worker sigue sin acceso a `listen`, `track_like` ni catálogo.

Downgrade: revoca los GRANT de columnas sobre `lastfm_link` (no caen con ninguna tabla) y
descarta las cuatro tablas con su contenido: la cola de entrega pendiente se pierde.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

revision: str = "0045_lastfm_scrobbling"
down_revision: Union[str, None] = "0044_lastfm_link"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SCROBBLE_OUTBOX_STATES = (
    "pending",
    "sending",
    "accepted",
    "ignored",
    "unconfirmed",
    "dropped",
)
_SCROBBLE_DROP_REASONS = (
    "rejected",
    "expired",
    "retries_exhausted",
    "unconfirmed_expired",
    "account_changed",
)
_LOVE_ACTIONS = ("love", "unlove")
_LOVE_QUEUE_STATES = ("pending", "sending")
_LASTFM_STOP_REASONS = ("suspended", "invalid_key", "bad_signature")

_LINK_WORKER_READ_COLUMNS = "session_key_ciphertext, session_key_key_version, lastfm_username_key, linked_at"
_LINK_WORKER_WRITE_COLUMNS = "status, status_changed_at"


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
        "scrobble_outbox",
        sa.Column("id", uuid_type, primary_key=True),
        sa.Column("user_id", uuid_type, user_fk(), nullable=False),
        sa.Column("listen_id", uuid_type, nullable=False),
        sa.Column("artist", sa.Text(), nullable=True),
        sa.Column("track", sa.Text(), nullable=True),
        sa.Column("album", sa.Text(), nullable=True),
        sa.Column("duration_s", sa.Integer(), nullable=True),
        sa.Column("timestamp_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("state", sa.Text(), nullable=False, server_default="pending"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=False, server_default=now),
        sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ignored_code", sa.Integer(), nullable=True),
        sa.Column("drop_reason", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=now),
        sa.UniqueConstraint("listen_id", name="uq_scrobble_outbox_listen_id"),
        sa.CheckConstraint(
            _in_list("state", _SCROBBLE_OUTBOX_STATES), name="ck_scrobble_outbox_state"
        ),
        sa.CheckConstraint(
            "drop_reason IS NULL OR " + _in_list("drop_reason", _SCROBBLE_DROP_REASONS),
            name="ck_scrobble_outbox_drop_reason",
        ),
        sa.CheckConstraint(
            "(state = 'dropped') = (drop_reason IS NOT NULL)",
            name="ck_scrobble_outbox_drop_reason_matches_state",
        ),
        sa.CheckConstraint(
            "ignored_code IS NULL OR (ignored_code >= 1 AND ignored_code <> 5)",
            name="ck_scrobble_outbox_ignored_code",
        ),
        sa.CheckConstraint(
            "(state = 'ignored') = (ignored_code IS NOT NULL)",
            name="ck_scrobble_outbox_ignored_code_matches_state",
        ),
        sa.CheckConstraint(
            "(state = 'sending') = (claimed_at IS NOT NULL)",
            name="ck_scrobble_outbox_claimed_matches_state",
        ),
        sa.CheckConstraint(
            "(state IN ('accepted', 'ignored', 'dropped')) = (resolved_at IS NOT NULL)",
            name="ck_scrobble_outbox_resolved_matches_state",
        ),
        sa.CheckConstraint("attempts >= 0", name="ck_scrobble_outbox_attempts"),
        sa.CheckConstraint(
            "duration_s IS NULL OR duration_s > 0", name="ck_scrobble_outbox_duration"
        ),
        # Vivo: lleva los nombres. Terminal: la lápida no conserva ninguno.
        sa.CheckConstraint(
            "(state IN ('pending', 'sending', 'unconfirmed') "
            "AND artist IS NOT NULL AND track IS NOT NULL) "
            "OR (state IN ('accepted', 'ignored', 'dropped') "
            "AND artist IS NULL AND track IS NULL AND album IS NULL AND duration_s IS NULL)",
            name="ck_scrobble_outbox_names_match_state",
        ),
    )
    op.create_index(
        "ix_scrobble_outbox_pending",
        "scrobble_outbox",
        ["user_id", "timestamp_utc", "id"],
        postgresql_where=sa.text("state = 'pending'"),
    )
    op.create_index(
        "ix_scrobble_outbox_sending",
        "scrobble_outbox",
        ["claimed_at"],
        postgresql_where=sa.text("state = 'sending'"),
    )
    op.create_index(
        "ix_scrobble_outbox_window",
        "scrobble_outbox",
        ["timestamp_utc"],
        postgresql_where=sa.text("state IN ('pending', 'unconfirmed')"),
    )
    op.create_index(
        "ix_scrobble_outbox_resolved",
        "scrobble_outbox",
        ["resolved_at"],
        postgresql_where=sa.text("resolved_at IS NOT NULL"),
    )
    op.create_index(
        "ix_scrobble_outbox_recent_accepted",
        "scrobble_outbox",
        ["user_id", sa.text("timestamp_utc DESC"), sa.text("id DESC")],
        postgresql_where=sa.text("state = 'accepted'"),
    )
    op.create_index("ix_scrobble_outbox_user_state", "scrobble_outbox", ["user_id", "state"])

    op.create_table(
        "lastfm_love_queue",
        sa.Column("user_id", uuid_type, user_fk(), primary_key=True),
        sa.Column(
            "track_id",
            uuid_type,
            sa.ForeignKey("track.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("artist", sa.Text(), nullable=True),
        sa.Column("track", sa.Text(), nullable=True),
        sa.Column("state", sa.Text(), nullable=False, server_default="pending"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=False, server_default=now),
        sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.BigInteger(), nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=now),
        sa.CheckConstraint(_in_list("action", _LOVE_ACTIONS), name="ck_lastfm_love_queue_action"),
        sa.CheckConstraint(
            _in_list("state", _LOVE_QUEUE_STATES), name="ck_lastfm_love_queue_state"
        ),
        sa.CheckConstraint(
            "(action = 'love') = (artist IS NOT NULL AND track IS NOT NULL)",
            name="ck_lastfm_love_queue_names_match_action",
        ),
        sa.CheckConstraint(
            "(state = 'sending') = (claimed_at IS NOT NULL)",
            name="ck_lastfm_love_queue_claimed_matches_state",
        ),
        sa.CheckConstraint("attempts >= 0", name="ck_lastfm_love_queue_attempts"),
    )
    op.create_index(
        "ix_lastfm_love_queue_pending",
        "lastfm_love_queue",
        ["next_attempt_at"],
        postgresql_where=sa.text("state = 'pending'"),
    )
    op.create_index(
        "ix_lastfm_love_queue_sending",
        "lastfm_love_queue",
        ["claimed_at"],
        postgresql_where=sa.text("state = 'sending'"),
    )

    op.create_table(
        "lastfm_love_sent",
        sa.Column("user_id", uuid_type, user_fk(), primary_key=True),
        sa.Column(
            "track_id",
            uuid_type,
            sa.ForeignKey("track.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("artist", sa.Text(), nullable=False),
        sa.Column("track", sa.Text(), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "lastfm_instance_state",
        sa.Column("id", sa.SmallInteger(), primary_key=True, server_default="1"),
        sa.Column("stopped_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("stop_reason", sa.Text(), nullable=True),
        sa.Column("rate_limited_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("consecutive_rate_limits", sa.Integer(), nullable=False, server_default="0"),
        sa.CheckConstraint("id = 1", name="ck_lastfm_instance_state_single_row"),
        sa.CheckConstraint(
            "stop_reason IS NULL OR " + _in_list("stop_reason", _LASTFM_STOP_REASONS),
            name="ck_lastfm_instance_state_stop_reason",
        ),
        sa.CheckConstraint(
            "(stopped_at IS NULL) = (stop_reason IS NULL)",
            name="ck_lastfm_instance_state_stop_matches_reason",
        ),
        sa.CheckConstraint(
            "consecutive_rate_limits >= 0", name="ck_lastfm_instance_state_rate_limits"
        ),
    )
    op.execute("INSERT INTO lastfm_instance_state (id) VALUES (1)")

    op.execute(
        f'GRANT SELECT, INSERT, UPDATE, DELETE ON scrobble_outbox, lastfm_love_queue TO "{app_role}"'
    )
    op.execute(
        f'GRANT SELECT, UPDATE, DELETE ON scrobble_outbox, lastfm_love_queue TO "{worker_role}"'
    )
    op.execute(f'GRANT SELECT, DELETE ON lastfm_love_sent TO "{app_role}"')
    op.execute(f'GRANT SELECT, INSERT, DELETE ON lastfm_love_sent TO "{worker_role}"')
    op.execute(f'GRANT SELECT, UPDATE ON lastfm_instance_state TO "{app_role}", "{worker_role}"')
    op.execute(f'GRANT SELECT ({_LINK_WORKER_READ_COLUMNS}) ON lastfm_link TO "{worker_role}"')
    op.execute(f'GRANT UPDATE ({_LINK_WORKER_WRITE_COLUMNS}) ON lastfm_link TO "{worker_role}"')


def downgrade() -> None:
    # Las concesiones de tabla caen con ellas; las de columna de `lastfm_link` no.
    worker_role = validate_role_name(load_settings().db_worker.user)
    op.execute(f'REVOKE UPDATE ({_LINK_WORKER_WRITE_COLUMNS}) ON lastfm_link FROM "{worker_role}"')
    op.execute(f'REVOKE SELECT ({_LINK_WORKER_READ_COLUMNS}) ON lastfm_link FROM "{worker_role}"')
    op.drop_table("lastfm_instance_state")
    op.drop_table("lastfm_love_sent")
    op.drop_table("lastfm_love_queue")
    op.drop_table("scrobble_outbox")
