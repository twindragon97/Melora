"""Importar de Spotify (M20 S1): origen de playlist, filas sin pista y `playlist_import`.

Revision ID: 0042_spotify_import
Revises: 0041_drop_saved_external_album
Create Date: 2026-10-29

ADR-0032 §1-§4 y `docs/specifications/m20-spotify-import.md` §3.

- `playlist`: columnas de origen con CHECK «todas o ninguna» (salvo `origin_revision`,
  que puede faltar por D-53) e índice parcial **no único** por usuario (D-282.3 b
  permite dos copias vivas de la misma playlist).
- `playlist_item.track_id` anulable + `resolution_id` (`RESTRICT`) + CHECK de que la
  fila nunca está vacía.
- `match_resolution`: estado `queued`, índice único parcial de expedientes abiertos
  sin pista e índice por `source_reference` para reutilizar lo ya resuelto.
- `playlist_import`: el trabajo, privado del usuario. Sin concesiones a
  `melora_worker` (ADR-0003 frontera 7, como `bulk_download_request` en la 0032).

Downgrade: se **niega** si hay filas de playlist sin `track_id` o expedientes en
`queued`, porque devolver `NOT NULL` / el CHECK viejo las rompería o las perdería en
silencio. Lo que sí descarta, y no se recupera: las columnas de origen de `playlist`,
`playlist_item.resolution_id` y la tabla `playlist_import` entera.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

revision: str = "0042_spotify_import"
down_revision: Union[str, None] = "0041_drop_saved_external_album"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

#: Los de la 0011 más `queued` (expediente creado con la fila, aún sin resolver).
_STATES = (
    "queued",
    "resolved_auto",
    "needs_choice",
    "no_candidates",
    "transient_failure",
    "insufficient_metadata",
    "resolved_manual",
    "dismissed",
    "expired",
)
_STATES_BEFORE = tuple(state for state in _STATES if state != "queued")

_PLAYLIST_ORIGIN_PROVIDERS = ("spotify",)
_PLAYLIST_IMPORT_STATES = ("reading", "resolving", "finished", "failed")
_PLAYLIST_IMPORT_FAILURES = (
    "not_found",
    "unavailable",
    "provider_changed",
    "incomplete",
    "rate_limited",
    "upstream_timeout",
    "too_large",
    "interrupted",
)

_OPEN_STATES_SQL = "'queued', 'needs_choice', 'transient_failure'"
_EXTERNAL_ID_REGEX = "^[0-9A-Za-z]{22}$"


def _in_list(column: str, values: tuple[str, ...]) -> str:
    rendered = ", ".join(f"'{value}'" for value in values)
    return f"{column} IN ({rendered})"


def _replace_resolution_state_check(states: tuple[str, ...]) -> None:
    op.drop_constraint("ck_match_resolution_state", "match_resolution", type_="check")
    op.create_check_constraint(
        "ck_match_resolution_state", "match_resolution", _in_list("state", states)
    )


def upgrade() -> None:
    app_role = validate_role_name(load_settings().db_app.user)
    uuid_type = postgresql.UUID(as_uuid=True)

    # --- playlist: origen -------------------------------------------------------
    op.add_column("playlist", sa.Column("origin_provider", sa.Text(), nullable=True))
    op.add_column("playlist", sa.Column("origin_external_id", sa.Text(), nullable=True))
    op.add_column("playlist", sa.Column("origin_revision", sa.Text(), nullable=True))
    op.add_column("playlist", sa.Column("imported_at", sa.DateTime(timezone=True), nullable=True))
    op.create_check_constraint(
        "ck_playlist_origin_all_or_none",
        "playlist",
        "(origin_provider IS NULL AND origin_external_id IS NULL AND imported_at IS NULL "
        "AND origin_revision IS NULL) OR "
        "(origin_provider IS NOT NULL AND origin_external_id IS NOT NULL "
        "AND imported_at IS NOT NULL)",
    )
    op.create_check_constraint(
        "ck_playlist_origin_provider",
        "playlist",
        "origin_provider IS NULL OR " + _in_list("origin_provider", _PLAYLIST_ORIGIN_PROVIDERS),
    )
    op.create_check_constraint(
        "ck_playlist_origin_external_id",
        "playlist",
        f"origin_external_id IS NULL OR origin_external_id ~ '{_EXTERNAL_ID_REGEX}'",
    )
    op.create_check_constraint(
        "ck_playlist_origin_revision_length",
        "playlist",
        "origin_revision IS NULL OR char_length(origin_revision) BETWEEN 1 AND 200",
    )
    op.execute(
        "CREATE INDEX ix_playlist_user_origin "
        "ON playlist (user_id, origin_provider, origin_external_id) "
        "WHERE deleted_at IS NULL AND origin_provider IS NOT NULL"
    )

    # --- match_resolution: `queued` + índices ------------------------------------
    _replace_resolution_state_check(_STATES)
    op.create_index(
        "uq_match_resolution_open_per_source",
        "match_resolution",
        ["requested_by_user_id", "source_reference"],
        unique=True,
        postgresql_where=sa.text(f"track_id IS NULL AND state IN ({_OPEN_STATES_SQL})"),
    )
    op.create_index(
        "ix_match_resolution_source_reference",
        "match_resolution",
        ["source_reference"],
        postgresql_where=sa.text("track_id IS NOT NULL"),
    )

    # --- playlist_item: filas sin pista -------------------------------------------
    op.alter_column("playlist_item", "track_id", existing_type=uuid_type, nullable=True)
    op.add_column(
        "playlist_item",
        sa.Column(
            "resolution_id",
            uuid_type,
            sa.ForeignKey(
                "match_resolution.id", name="fk_playlist_item_resolution", ondelete="RESTRICT"
            ),
            nullable=True,
        ),
    )
    op.create_check_constraint(
        "ck_playlist_item_track_or_resolution",
        "playlist_item",
        "track_id IS NOT NULL OR resolution_id IS NOT NULL",
    )
    op.create_index(
        "ix_playlist_item_resolution",
        "playlist_item",
        ["resolution_id"],
        postgresql_where=sa.text("resolution_id IS NOT NULL"),
    )

    # --- playlist_import -----------------------------------------------------------
    op.create_table(
        "playlist_import",
        sa.Column("id", uuid_type, primary_key=True),
        sa.Column(
            "user_id",
            uuid_type,
            sa.ForeignKey("app_user.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("origin_provider", sa.Text(), nullable=False),
        sa.Column("origin_external_id", sa.Text(), nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("failure_class", sa.Text(), nullable=True),
        sa.Column(
            "playlist_id",
            uuid_type,
            sa.ForeignKey("playlist.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("download_requested", sa.Boolean(), nullable=False),
        sa.Column(
            "bulk_id",
            uuid_type,
            sa.ForeignKey("bulk_download_request.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("source_total", sa.Integer(), nullable=True),
        sa.Column("skipped_local", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("skipped_episode", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            _in_list("origin_provider", _PLAYLIST_ORIGIN_PROVIDERS),
            name="ck_playlist_import_origin_provider",
        ),
        sa.CheckConstraint(
            f"origin_external_id ~ '{_EXTERNAL_ID_REGEX}'", name="ck_playlist_import_external_id"
        ),
        sa.CheckConstraint(
            _in_list("state", _PLAYLIST_IMPORT_STATES), name="ck_playlist_import_state"
        ),
        sa.CheckConstraint(
            "failure_class IS NULL OR " + _in_list("failure_class", _PLAYLIST_IMPORT_FAILURES),
            name="ck_playlist_import_failure_class",
        ),
        sa.CheckConstraint(
            "(state = 'failed') = (failure_class IS NOT NULL)",
            name="ck_playlist_import_failure_only_when_failed",
        ),
        sa.CheckConstraint(
            "(source_total IS NULL OR source_total >= 0) "
            "AND skipped_local >= 0 AND skipped_episode >= 0",
            name="ck_playlist_import_counts",
        ),
    )
    op.execute(
        "CREATE INDEX ix_playlist_import_user_created "
        "ON playlist_import (user_id, created_at DESC, id DESC)"
    )
    op.execute(
        "CREATE INDEX ix_playlist_import_active ON playlist_import (user_id) "
        "WHERE state IN ('reading', 'resolving')"
    )
    op.execute(f'GRANT SELECT, INSERT, UPDATE, DELETE ON playlist_import TO "{app_role}"')


def downgrade() -> None:
    bind = op.get_bind()
    unresolved = bind.execute(
        sa.text("SELECT count(*) FROM playlist_item WHERE track_id IS NULL")
    ).scalar_one()
    if unresolved > 0:
        raise RuntimeError(
            f"hay {unresolved} filas de playlist sin pista (importaciones de Spotify sin "
            "resolver): resuélvelas o bórralas antes de bajar de la 0042"
        )
    queued = bind.execute(
        sa.text("SELECT count(*) FROM match_resolution WHERE state = 'queued'")
    ).scalar_one()
    if queued > 0:
        raise RuntimeError(
            f"hay {queued} expedientes en estado 'queued': deja que se resuelvan antes de "
            "bajar de la 0042"
        )

    op.drop_table("playlist_import")

    op.drop_index("ix_playlist_item_resolution", table_name="playlist_item")
    op.drop_constraint("ck_playlist_item_track_or_resolution", "playlist_item", type_="check")
    op.drop_column("playlist_item", "resolution_id")
    op.alter_column(
        "playlist_item", "track_id", existing_type=postgresql.UUID(as_uuid=True), nullable=False
    )

    op.drop_index("ix_match_resolution_source_reference", table_name="match_resolution")
    op.drop_index("uq_match_resolution_open_per_source", table_name="match_resolution")
    _replace_resolution_state_check(_STATES_BEFORE)

    op.drop_index("ix_playlist_user_origin", table_name="playlist")
    for constraint in (
        "ck_playlist_origin_revision_length",
        "ck_playlist_origin_external_id",
        "ck_playlist_origin_provider",
        "ck_playlist_origin_all_or_none",
    ):
        op.drop_constraint(constraint, "playlist", type_="check")
    for column in ("imported_at", "origin_revision", "origin_external_id", "origin_provider"):
        op.drop_column("playlist", column)
