"""Duración de los «loved» y permisos de lectura de la resolución (M22b S4f).

Revision ID: 0049_loved_duration_grants
Revises: 0048_lastfm_loved_sync
Create Date: 2026-11-04

`docs/specifications/m22b-s4-resolution.md` §9 y D-317, ADR-0037 §8.

- `lastfm_loved_item.awaiting_duration_since`: desde cuándo espera un ítem a que exista su duración
  en la caché compartida; pasadas 24 h se busca sin ella. Sin valor por defecto ni índice.
- `worker`: lectura por columnas de `lastfm_loved_item` (nunca `resolution_id`, `track_id`...).
- `api`: lectura por columnas de `lastfm_track_duration` (nunca `source` ni `checked_at`).

Downgrade: revoca ambas concesiones por columnas y suelta la columna.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

revision: str = "0049_loved_duration_grants"
down_revision: Union[str, None] = "0048_lastfm_loved_sync"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_LOVED_ITEM_WORKER_COLUMNS = (
    "user_id, artist_key, title_key, artist_name, title, normalizer_version, resolution_class, "
    "resolution_state, not_before, first_seen_at, awaiting_duration_since"
)
_DURATION_API_COLUMNS = "artist_key, title_key, normalizer_version, duration_s, expires_at"


def upgrade() -> None:
    app_role = validate_role_name(load_settings().db_app.user)
    worker_role = validate_role_name(load_settings().db_worker.user)

    op.add_column(
        "lastfm_loved_item",
        sa.Column("awaiting_duration_since", sa.DateTime(timezone=True), nullable=True),
    )
    op.execute(
        f'GRANT SELECT ({_LOVED_ITEM_WORKER_COLUMNS}) ON lastfm_loved_item TO "{worker_role}"'
    )
    op.execute(
        f'GRANT SELECT ({_DURATION_API_COLUMNS}) ON lastfm_track_duration TO "{app_role}"'
    )


def downgrade() -> None:
    app_role = validate_role_name(load_settings().db_app.user)
    worker_role = validate_role_name(load_settings().db_worker.user)

    op.execute(
        f'REVOKE SELECT ({_DURATION_API_COLUMNS}) ON lastfm_track_duration FROM "{app_role}"'
    )
    op.execute(
        f'REVOKE SELECT ({_LOVED_ITEM_WORKER_COLUMNS}) ON lastfm_loved_item FROM "{worker_role}"'
    )
    op.drop_column("lastfm_loved_item", "awaiting_duration_since")
