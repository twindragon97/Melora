"""M24d S1a: esquema del merge de duplicados (registro, filas movidas, descartes).

Revision ID: 0070_catalog_merge_schema
Revises: 0069_instance_read_grants

`docs/specifications/m24d-merge.md` 3.1.

- `track.merged_into_id` ya existe desde la 0006; aqui solo se le anade el CHECK de no apuntarse a si misma y el
  indice parcial (patron de la 0039 con `artwork.merged_into_id`). Hoy no hay ninguna pista fusionada.
- `catalog_merge` es solo catalogo y la app la lee. `catalog_merge_moved_row` guarda dato privado en reposo y
  `melora_app` no tiene ningun privilegio sobre ella: solo la tocan las funciones `SECURITY DEFINER` (0071).
  Por eso **no** entra en `USER_SCOPED_TABLES` (el borrado de usuario haria `DELETE ... WHERE user_id` como
  `melora_app` y exigiria darle DELETE y SELECT sobre el diario): su FK `user_id` -> `app_user` es
  `ON DELETE CASCADE` y las filas se van con la cuenta (`CASCADE_DELETED_USER_TABLES`).
- `_MOVED_TABLES` son las tablas que referencian `track` o `artist` (medido en `melora_ci`); `_PRIVATE_MOVED_TABLES`
  las que tienen dueno. En las privadas `user_id` no puede ser NULL (H3). Si la 0071 necesita mover filas de otra
  tabla, la lista se amplia en una migracion nueva (hoy son tuplas literales a proposito).
- Ningun `UPDATE` ni `DELETE` nuevo sobre tablas existentes.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

revision: str = "0070_catalog_merge_schema"
down_revision: Union[str, None] = "0069_instance_read_grants"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_MERGE_KINDS = ("track", "artist")
_AUDIO_OUTCOMES = ("keep_survivor", "take_absorbed", "none")
_MOVED_ACTIONS = ("updated", "deleted", "inserted")
_MOVED_TABLES = (
    "acquisition_job",
    "album",
    "album_track",
    "artist_provider_ref",
    "bulk_download_item",
    "followed_artist",
    "lastfm_love_queue",
    "lastfm_love_sent",
    "lastfm_loved_item",
    "listen",
    "match_resolution",
    "mix_candidate_resolution",
    "mix_item",
    "playlist_item",
    "recommendation_item",
    "track",
    "track_artist",
    "track_asset",
    "track_like",
    "track_recording",
)
_PRIVATE_MOVED_TABLES = (
    # Sin `user_id` propio: el dueno sale de `bulk_download_request.user_id` via `bulk_id`.
    # Es el lote de descarga de una persona, asi que su rastro tiene que morir con la cuenta (H3).
    "bulk_download_item",
    "followed_artist",
    "lastfm_love_queue",
    "lastfm_love_sent",
    "lastfm_loved_item",
    "listen",
    "match_resolution",
    "mix_item",
    "playlist_item",
    "recommendation_item",
    "track_like",
)


def _in_list(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{value}'" for value in values)


def upgrade() -> None:
    app_role = validate_role_name(load_settings().db_app.user)
    uuid_type = postgresql.UUID(as_uuid=True)

    op.create_check_constraint(
        "ck_track_not_merged_into_self", "track", "merged_into_id IS NULL OR merged_into_id <> id"
    )
    op.execute(
        "CREATE INDEX ix_track_merged_into ON track (merged_into_id) WHERE merged_into_id IS NOT NULL"
    )

    op.create_table(
        "catalog_merge",
        sa.Column("id", uuid_type, primary_key=True),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("absorbed_id", uuid_type, nullable=False),
        sa.Column("survivor_id", uuid_type, nullable=False),
        sa.Column(
            "actor_user_id",
            uuid_type,
            sa.ForeignKey("app_user.id", ondelete="SET NULL", name="fk_catalog_merge_actor"),
            nullable=True,
        ),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("audio_outcome", sa.Text(), nullable=False),
        sa.Column(
            "audio_asset_ids",
            postgresql.ARRAY(uuid_type),
            nullable=False,
            server_default=sa.text("'{}'::uuid[]"),
        ),
        sa.Column("download_cancelled", sa.Boolean(), nullable=False),
        sa.Column("merged_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("undone_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "undone_by_user_id",
            uuid_type,
            sa.ForeignKey("app_user.id", ondelete="SET NULL", name="fk_catalog_merge_undone_by"),
            nullable=True,
        ),
        sa.CheckConstraint(f"kind IN ({_in_list(_MERGE_KINDS)})", name="ck_catalog_merge_kind"),
        sa.CheckConstraint("absorbed_id <> survivor_id", name="ck_catalog_merge_distinct"),
        sa.CheckConstraint(
            f"audio_outcome IN ({_in_list(_AUDIO_OUTCOMES)})", name="ck_catalog_merge_audio_outcome"
        ),
        sa.CheckConstraint("reason IS NULL OR char_length(reason) <= 500", name="ck_catalog_merge_reason_len"),
    )
    op.execute(
        "CREATE INDEX ix_catalog_merge_survivor_live ON catalog_merge (survivor_id, merged_at DESC) "
        "WHERE undone_at IS NULL"
    )
    op.execute("CREATE INDEX ix_catalog_merge_merged_at ON catalog_merge (merged_at DESC)")

    op.create_table(
        "catalog_merge_moved_row",
        sa.Column(
            "merge_id",
            uuid_type,
            sa.ForeignKey("catalog_merge.id", ondelete="CASCADE", name="fk_catalog_merge_moved_row_merge"),
            nullable=False,
        ),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("table_name", sa.Text(), nullable=False),
        sa.Column(
            "user_id",
            uuid_type,
            sa.ForeignKey("app_user.id", ondelete="CASCADE", name="fk_catalog_merge_moved_row_user"),
            nullable=True,
        ),
        sa.Column("row_key", postgresql.JSONB(), nullable=False),
        sa.Column("before", postgresql.JSONB(), nullable=True),
        sa.Column("action", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("merge_id", "seq", name="pk_catalog_merge_moved_row"),
        sa.CheckConstraint(
            f"table_name IN ({_in_list(_MOVED_TABLES)})", name="ck_catalog_merge_moved_row_table"
        ),
        sa.CheckConstraint(
            f"action IN ({_in_list(_MOVED_ACTIONS)})", name="ck_catalog_merge_moved_row_action"
        ),
        sa.CheckConstraint(
            f"table_name NOT IN ({_in_list(_PRIVATE_MOVED_TABLES)}) OR user_id IS NOT NULL",
            name="ck_catalog_merge_moved_row_private_owner",
        ),
    )

    op.create_table(
        "catalog_duplicate_dismissal",
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("low_id", uuid_type, nullable=False),
        sa.Column("high_id", uuid_type, nullable=False),
        sa.Column(
            "dismissed_by_user_id",
            uuid_type,
            sa.ForeignKey("app_user.id", ondelete="SET NULL", name="fk_catalog_duplicate_dismissal_actor"),
            nullable=True,
        ),
        sa.Column("dismissed_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("kind", "low_id", "high_id", name="pk_catalog_duplicate_dismissal"),
        sa.CheckConstraint(f"kind IN ({_in_list(_MERGE_KINDS)})", name="ck_catalog_duplicate_dismissal_kind"),
        sa.CheckConstraint("low_id < high_id", name="ck_catalog_duplicate_dismissal_order"),
    )

    op.execute(f'GRANT SELECT ON catalog_merge TO "{app_role}"')
    op.execute(f'GRANT SELECT, INSERT, DELETE ON catalog_duplicate_dismissal TO "{app_role}"')


def downgrade() -> None:
    app_role = validate_role_name(load_settings().db_app.user)

    op.execute(f'REVOKE SELECT, INSERT, DELETE ON catalog_duplicate_dismissal FROM "{app_role}"')
    op.execute(f'REVOKE SELECT ON catalog_merge FROM "{app_role}"')
    op.drop_table("catalog_duplicate_dismissal")
    op.drop_table("catalog_merge_moved_row")
    op.drop_table("catalog_merge")
    op.execute("DROP INDEX ix_track_merged_into")
    op.drop_constraint("ck_track_not_merged_into_self", "track", type_="check")
