"""Descargas masivas: `bulk_download_request` y `bulk_download_item` (M14 S1).

Revision ID: 0032_bulk_download
Revises: 0031_listen_external_album
Create Date: 2026-10-19

`docs/specifications/m14-download-all.md` §2 y §13, con la enmienda de ADR-0005
§16.2. Un lote es la foto de una lista (playlist, álbum, Liked, álbum externo...)
en el momento de pedir «Download all». Es estado **privado** del usuario: qué pidió
bajar y cuándo es atribución (D-34), así que cae con la cuenta (CASCADE, D-24).

- `bulk_download_request`: único parcial `(user_id, source_kind, source_ref)` sobre
  `state = 'active'`. Repetir con un lote activo **se une a él** (D-217); sólo cuando
  terminó se crea otro. `created_session_id` **no** tiene FK a sesiones: revocar una
  sesión no debe borrar el lote; sirve sólo para auditar al drenador.
- `bulk_download_item`: una fila por pista **que faltaba** en la foto (las ya
  `AVAILABLE` cuentan en `item_count` y no generan fila). Puede no tener `track_id`
  (canción de un álbum externo todavía sin materializar): entonces lleva
  `external_video_id` y la foto en `display_snapshot` para pintar la fila.
  `job_id` y `resolution_id` se ponen a NULL si el job o el expediente se purgan.

Sin concesiones a `melora_worker` (ADR-0003 frontera 7, como `job_requester` en
`0016`): el drenador vive en `melora-api`. `melora_app` recibe SELECT, INSERT,
UPDATE y DELETE: el drenador asienta estados y purga lotes viejos.

No se crean `eff_local_rank`/`eff_bulk_created_at`/`eff_bulk_id`: sin planificador
que los consuma (M15).
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

revision: str = "0032_bulk_download"
down_revision: Union[str, None] = "0031_listen_external_album"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Tuplas literales y con estos nombres: `tests/architecture` las lee con
# `ast.literal_eval`. Los nombres son distintos de los de `0016` (`_FAILURE_CLASSES`)
# a propósito: la prueba toma la definición más reciente de cada nombre.
_BULK_SOURCE_KINDS = (
    "playlist",
    "album",
    "artist",
    "mix",
    "liked",
    "search_result",
    "manual_selection",
    "playlist_import",
    "external_album",
)
_BULK_STATES = ("active", "finished", "cancelled")
_BULK_ITEM_STATES = ("deferred", "active", "needs_pick", "failed", "fulfilled", "cancelled")
_BULK_DEFERRED_REASONS = ("quota", "identity", "materialization", "daily_cap")
# `permission_revoked`: m14 §13.1, el usuario perdió `downloads.request` o se
# desactivó mientras el item esperaba; el item queda `cancelled`.
_BULK_FAILURE_CLASSES = (
    "previous_failure",
    "no_match",
    "pick_dismissed",
    "materialization_rejected",
    "provider_exhausted",
    "permission_revoked",
)


def _in_check(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN (" + ", ".join(f"'{value}'" for value in values) + ")"


def upgrade() -> None:
    app_role = validate_role_name(load_settings().db_app.user)

    op.create_table(
        "bulk_download_request",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("app_user.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("source_kind", sa.Text(), nullable=False),
        sa.Column("source_ref", sa.Text(), nullable=False),
        # Sin FK: ver docstring.
        sa.Column("created_session_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("item_count", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            _in_check("source_kind", _BULK_SOURCE_KINDS), name="ck_bulk_download_request_source_kind"
        ),
        sa.CheckConstraint(
            "char_length(source_ref) BETWEEN 1 AND 200", name="ck_bulk_download_request_source_ref"
        ),
        sa.CheckConstraint(_in_check("state", _BULK_STATES), name="ck_bulk_download_request_state"),
        sa.CheckConstraint("item_count >= 0", name="ck_bulk_download_request_item_count"),
    )
    # D-217 e I12: como mucho un lote activo por usuario y lista.
    op.create_index(
        "ux_bulk_download_request_one_active",
        "bulk_download_request",
        ["user_id", "source_kind", "source_ref"],
        unique=True,
        postgresql_where=sa.text("state = 'active'"),
    )

    op.create_table(
        "bulk_download_item",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "bulk_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("bulk_download_request.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column(
            "track_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("track.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("variant_key", sa.Text(), nullable=True),
        sa.Column("external_video_id", sa.Text(), nullable=True),
        sa.Column(
            "display_snapshot",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "job_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("acquisition_job.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "resolution_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("match_resolution.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("deferred_reason", sa.Text(), nullable=True),
        sa.Column("failure_class", sa.Text(), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("position >= 0", name="ck_bulk_download_item_position"),
        sa.CheckConstraint(
            "track_id IS NOT NULL OR external_video_id IS NOT NULL",
            name="ck_bulk_download_item_identity",
        ),
        # Sin `variant_key` el único parcial por pista no deduplicaría (NULL != NULL).
        sa.CheckConstraint(
            "track_id IS NULL OR variant_key IS NOT NULL", name="ck_bulk_download_item_variant_key"
        ),
        sa.CheckConstraint(
            _in_check("state", _BULK_ITEM_STATES), name="ck_bulk_download_item_state"
        ),
        sa.CheckConstraint(
            "deferred_reason IS NULL OR " + _in_check("deferred_reason", _BULK_DEFERRED_REASONS),
            name="ck_bulk_download_item_deferred_reason_value",
        ),
        sa.CheckConstraint(
            "failure_class IS NULL OR " + _in_check("failure_class", _BULK_FAILURE_CLASSES),
            name="ck_bulk_download_item_failure_class",
        ),
        sa.CheckConstraint(
            "(state = 'deferred') = (deferred_reason IS NOT NULL)",
            name="ck_bulk_download_item_deferred_reason",
        ),
        sa.CheckConstraint("attempts >= 0", name="ck_bulk_download_item_attempts"),
    )
    op.create_index(
        "ux_bulk_download_item_track",
        "bulk_download_item",
        ["bulk_id", "track_id", "variant_key"],
        unique=True,
        postgresql_where=sa.text("track_id IS NOT NULL"),
    )
    op.create_index(
        "ux_bulk_download_item_external",
        "bulk_download_item",
        ["bulk_id", "external_video_id"],
        unique=True,
        postgresql_where=sa.text("track_id IS NULL"),
    )
    op.create_index("ix_bulk_download_item_drain", "bulk_download_item", ["state", "next_attempt_at"])
    op.create_index("ix_bulk_download_item_job", "bulk_download_item", ["job_id"])

    op.execute(f'GRANT SELECT, INSERT, UPDATE, DELETE ON bulk_download_request TO "{app_role}"')
    op.execute(f'GRANT SELECT, INSERT, UPDATE, DELETE ON bulk_download_item TO "{app_role}"')


def downgrade() -> None:
    op.drop_table("bulk_download_item")
    op.drop_table("bulk_download_request")
