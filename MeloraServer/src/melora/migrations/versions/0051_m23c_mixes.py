"""Mixes de artista, género y radio, y «Save as playlist» (M23c S1).

Revision ID: 0051_m23c_mixes
Revises: 0050_loved_purge_function
Create Date: 2026-11-05

`docs/specifications/m23c-mixes.md` §2 (ADR-0038). Sólo esquema.

- `mix`: tres tipos nuevos (`artist`, `genre`, `radio`), semilla, título, origen
  (`system`/`on_demand`) y orden de pintado. La identidad de un mix con semilla es
  `(user_id, kind, origin, seed_key)`; la de los tres antiguos sigue siendo `(user_id, kind, slot)`.
- `playlist`: procedencia del guardado y su `Idempotency-Key`, sin FK a `mix`.
- Sin tablas nuevas con `user_id`.

Permisos. La API gana `INSERT` en `mix` y `UPDATE` por columnas (lo que toca «Go to radio»,
§4.5) en `mix` y en `mix_generation_state`. Los GRANT de tabla de `playlist` (0024) y los del
worker sobre `mix` (0047) ya cubren las columnas nuevas.

Downgrade: borra las filas de los tipos nuevos, quita columnas y restricciones nuevas y recrea
las de 0047 tal cual.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

revision: str = "0051_m23c_mixes"
down_revision: Union[str, None] = "0050_loved_purge_function"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_MIX_KINDS = ("daily", "discovery", "deep_cuts", "artist", "genre", "radio")
_MIX_SEED_KINDS = ("artist", "tag")
_MIX_ORIGINS = ("system", "on_demand")
_RADIO_ENTRY_KINDS = ("track", "album", "artist")
_PREVIOUS_MIX_KINDS = ("daily", "discovery", "deep_cuts")

_NEW_MIX_KINDS_SQL = "'artist', 'genre', 'radio'"
_MIX_API_UPDATE_COLUMNS = "last_requested_at, entry_kind, entry_ref, title"
_MIX_STATE_API_UPDATE_COLUMNS = "demand, not_before"
_PLAYLIST_SAVED_FROM_COLUMNS = (
    "saved_from_mix_kind",
    "saved_from_mix_title",
    "save_request_key",
    "save_request_mix_id",
    "save_request_generation",
)


def _in_list(column: str, values: tuple[str, ...]) -> str:
    rendered = ", ".join(f"'{value}'" for value in values)
    return f"{column} IN ({rendered})"


def upgrade() -> None:
    app_role = validate_role_name(load_settings().db_app.user)
    uuid_type = postgresql.UUID(as_uuid=True)

    # --- mix ---
    op.add_column("mix", sa.Column("title", sa.Text(), nullable=True))
    op.add_column("mix", sa.Column("seed_kind", sa.Text(), nullable=True))
    op.add_column("mix", sa.Column("seed_key", sa.Text(), nullable=True))
    op.add_column("mix", sa.Column("seed_name", sa.Text(), nullable=True))
    op.add_column(
        "mix", sa.Column("origin", sa.Text(), nullable=False, server_default="system")
    )
    op.add_column("mix", sa.Column("entry_kind", sa.Text(), nullable=True))
    op.add_column("mix", sa.Column("entry_ref", uuid_type, nullable=True))
    op.add_column(
        "mix", sa.Column("last_requested_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "mix",
        sa.Column("display_order", sa.SmallInteger(), nullable=False, server_default="0"),
    )

    op.drop_constraint("ck_mix_kind", "mix", type_="check")
    op.drop_constraint("uq_mix_user_kind_slot", "mix", type_="unique")
    op.create_check_constraint("ck_mix_kind", "mix", _in_list("kind", _MIX_KINDS))
    op.create_check_constraint(
        "ck_mix_title_length",
        "mix",
        "title IS NULL OR char_length(title) BETWEEN 1 AND 200",
    )
    op.create_check_constraint(
        "ck_mix_seed_kind", "mix", "seed_kind IS NULL OR " + _in_list("seed_kind", _MIX_SEED_KINDS)
    )
    op.create_check_constraint(
        "ck_mix_seed_matches_kind",
        "mix",
        "(kind IN ('daily', 'discovery', 'deep_cuts') "
        "AND seed_kind IS NULL AND seed_key IS NULL AND seed_name IS NULL) "
        "OR (kind IN ('artist', 'radio') AND seed_kind = 'artist' "
        "AND seed_key IS NOT NULL AND seed_name IS NOT NULL) "
        "OR (kind = 'genre' AND seed_kind = 'tag' "
        "AND seed_key IS NOT NULL AND seed_name IS NOT NULL)",
    )
    op.create_check_constraint(
        "ck_mix_origin", "mix", _in_list("origin", _MIX_ORIGINS) + " AND (origin = 'system' OR kind = 'radio')"
    )
    op.create_check_constraint(
        "ck_mix_on_demand_fields",
        "mix",
        "((origin = 'on_demand') = (entry_kind IS NOT NULL)) "
        "AND ((origin = 'on_demand') = (last_requested_at IS NOT NULL)) "
        "AND (entry_kind IS NULL OR " + _in_list("entry_kind", _RADIO_ENTRY_KINDS) + ")",
    )
    op.create_index(
        "uq_mix_user_kind_slot_unseeded",
        "mix",
        ["user_id", "kind", "slot"],
        unique=True,
        postgresql_where=sa.text("seed_key IS NULL"),
    )
    op.create_index(
        "uq_mix_user_kind_seed",
        "mix",
        ["user_id", "kind", "origin", "seed_key"],
        unique=True,
        postgresql_where=sa.text("seed_key IS NOT NULL"),
    )

    # --- playlist ---
    op.add_column("playlist", sa.Column("saved_from_mix_kind", sa.Text(), nullable=True))
    op.add_column("playlist", sa.Column("saved_from_mix_title", sa.Text(), nullable=True))
    op.add_column("playlist", sa.Column("save_request_key", uuid_type, nullable=True))
    op.add_column("playlist", sa.Column("save_request_mix_id", uuid_type, nullable=True))
    op.add_column("playlist", sa.Column("save_request_generation", sa.Integer(), nullable=True))
    op.create_check_constraint(
        "ck_playlist_saved_from_all_or_none",
        "playlist",
        "(saved_from_mix_kind IS NULL AND saved_from_mix_title IS NULL "
        "AND save_request_key IS NULL AND save_request_mix_id IS NULL "
        "AND save_request_generation IS NULL) "
        "OR (saved_from_mix_kind IS NOT NULL AND saved_from_mix_title IS NOT NULL "
        "AND save_request_key IS NOT NULL AND save_request_mix_id IS NOT NULL "
        "AND save_request_generation IS NOT NULL)",
    )
    op.create_check_constraint(
        "ck_playlist_saved_from_mix_kind",
        "playlist",
        "saved_from_mix_kind IS NULL OR " + _in_list("saved_from_mix_kind", _MIX_KINDS),
    )
    op.create_check_constraint(
        "ck_playlist_saved_from_title_length",
        "playlist",
        "saved_from_mix_title IS NULL OR char_length(saved_from_mix_title) BETWEEN 1 AND 200",
    )
    op.create_check_constraint(
        "ck_playlist_saved_from_not_imported",
        "playlist",
        "saved_from_mix_kind IS NULL OR origin_provider IS NULL",
    )
    # Parcial e incluye las borradas: reintentar un guardado cuya playlist se borró no la recrea.
    op.create_index(
        "uq_playlist_user_save_request",
        "playlist",
        ["user_id", "save_request_key"],
        unique=True,
        postgresql_where=sa.text("save_request_key IS NOT NULL"),
    )

    # --- permisos ---
    op.execute(f'GRANT INSERT ON mix TO "{app_role}"')
    op.execute(f'GRANT UPDATE ({_MIX_API_UPDATE_COLUMNS}) ON mix TO "{app_role}"')
    op.execute(
        f'GRANT UPDATE ({_MIX_STATE_API_UPDATE_COLUMNS}) ON mix_generation_state TO "{app_role}"'
    )


def downgrade() -> None:
    app_role = validate_role_name(load_settings().db_app.user)

    op.execute(
        f'REVOKE UPDATE ({_MIX_STATE_API_UPDATE_COLUMNS}) ON mix_generation_state FROM "{app_role}"'
    )
    op.execute(f'REVOKE UPDATE ({_MIX_API_UPDATE_COLUMNS}) ON mix FROM "{app_role}"')
    op.execute(f'REVOKE INSERT ON mix FROM "{app_role}"')

    op.drop_index("uq_playlist_user_save_request", table_name="playlist")
    for name in (
        "ck_playlist_saved_from_not_imported",
        "ck_playlist_saved_from_title_length",
        "ck_playlist_saved_from_mix_kind",
        "ck_playlist_saved_from_all_or_none",
    ):
        op.drop_constraint(name, "playlist", type_="check")
    for column in reversed(_PLAYLIST_SAVED_FROM_COLUMNS):
        op.drop_column("playlist", column)

    # mix_item cae por ON DELETE CASCADE.
    op.execute(f"DELETE FROM mix WHERE kind IN ({_NEW_MIX_KINDS_SQL})")
    op.drop_index("uq_mix_user_kind_seed", table_name="mix")
    op.drop_index("uq_mix_user_kind_slot_unseeded", table_name="mix")
    for name in (
        "ck_mix_on_demand_fields",
        "ck_mix_origin",
        "ck_mix_seed_matches_kind",
        "ck_mix_seed_kind",
        "ck_mix_title_length",
        "ck_mix_kind",
    ):
        op.drop_constraint(name, "mix", type_="check")
    for column in (
        "display_order",
        "last_requested_at",
        "entry_ref",
        "entry_kind",
        "origin",
        "seed_name",
        "seed_key",
        "seed_kind",
        "title",
    ):
        op.drop_column("mix", column)
    op.create_check_constraint("ck_mix_kind", "mix", _in_list("kind", _PREVIOUS_MIX_KINDS))
    op.create_unique_constraint("uq_mix_user_kind_slot", "mix", ["user_id", "kind", "slot"])
