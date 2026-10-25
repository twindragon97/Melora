"""Carátulas: `artwork`, `artwork_source` y las referencias nullable (M27 S2, ADR-0007).

Revision ID: 0039_artwork
Revises: 0038_scheduler_worker_grants
Create Date: 2026-10-25

`docs/specifications/m27-artwork.md` §1.2.

- `artwork` es identidad compartida de una imagen: nunca se borra una fila (las
  referencias privadas deben sobrevivir). **Sin `expires_at`** (R-L2): la caducidad
  es `last_accessed_at + artwork_ttl` y se deriva en la consulta de desalojo, igual
  que no hay `local_storage_reference` (la ruta se deriva de `content_hash`).
- `content_hash` es único sólo cuando existe (índice parcial) y, si existe, es un
  SHA-256 en hexadecimal minúscula.
- `merged_into_id` es el alias del colapso por hash (ADR-0007 §1). «Un alias nunca
  es destino de otro alias» es una invariante entre filas y no cabe en un `CHECK`:
  la mantiene la transacción del colapso.
- `artwork_source.artwork_id` es `DEFERRABLE INITIALLY DEFERRED`: lo necesita el
  `upsert` sin huérfanas (§1.5), que inserta la fuente antes que su `artwork`.
- Las cinco referencias son `uuid NULL` con `ON DELETE RESTRICT`. No hay
  `playlist.artwork_id`: la portada subida está fuera de v1 (D-10).
- Permisos: `melora_app` con `SELECT, INSERT, UPDATE` en las dos tablas, sin
  `DELETE`. `melora_worker` no recibe nada: la materialización corre en el proceso
  `api` (comprobado en S2). Tampoco se toca el `TRUNCATE` de `test_owner_bootstrap`:
  ninguna tabla nueva referencia `app_user`.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

revision: str = "0039_artwork"
down_revision: Union[str, None] = "0038_scheduler_worker_grants"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# `generated_mosaic` llega con los mosaicos.
_ARTWORK_KINDS = ("cover", "artist")
_ARTWORK_PERSISTENCE = ("temporary_ttl", "persistent")
_ARTWORK_STATES = ("pending", "available", "failed", "missing", "permanently_unavailable")
# Los valores no los fija la spec; el ADR sólo distingue «viva» de «404 permanente».
_ARTWORK_SOURCE_STATES = ("active", "gone")

_REFERENCING_TABLES = (
    "artist",
    "album",
    "track",
    "followed_external_artist",
    "saved_external_album",
)


def _in_list(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN (" + ", ".join(f"'{value}'" for value in values) + ")"


def upgrade() -> None:
    app_role = validate_role_name(load_settings().db_app.user)
    uuid_type = postgresql.UUID(as_uuid=True)
    now = sa.text("now()")

    op.create_table(
        "artwork",
        sa.Column("id", uuid_type, nullable=False),
        sa.Column("content_hash", sa.Text(), nullable=True),
        sa.Column("mime_type", sa.Text(), nullable=True),
        sa.Column("width", sa.Integer(), nullable=True),
        sa.Column("height", sa.Integer(), nullable=True),
        sa.Column("byte_size", sa.BigInteger(), nullable=True),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("persistence", sa.Text(), nullable=False, server_default="temporary_ttl"),
        sa.Column("state", sa.Text(), nullable=False, server_default="pending"),
        sa.Column("blurhash", sa.Text(), nullable=True),
        sa.Column("blurhash_computed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False, server_default=now),
        sa.Column(
            "last_accessed_at", sa.DateTime(timezone=True), nullable=False, server_default=now
        ),
        sa.Column("fetch_attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("fetch_claimed_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("evicted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("merged_into_id", uuid_type, nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_artwork"),
        sa.ForeignKeyConstraint(["merged_into_id"], ["artwork.id"], name="fk_artwork_merged_into"),
        sa.CheckConstraint("merged_into_id <> id", name="ck_artwork_not_self_alias"),
        sa.CheckConstraint("content_hash ~ '^[0-9a-f]{64}$'", name="ck_artwork_content_hash_hex"),
        sa.CheckConstraint(_in_list("kind", _ARTWORK_KINDS), name="ck_artwork_kind"),
        sa.CheckConstraint(
            _in_list("persistence", _ARTWORK_PERSISTENCE), name="ck_artwork_persistence"
        ),
        sa.CheckConstraint(_in_list("state", _ARTWORK_STATES), name="ck_artwork_state"),
        sa.CheckConstraint(
            "blurhash IS NULL OR char_length(blurhash) BETWEEN 6 AND 64",
            name="ck_artwork_blurhash_length",
        ),
    )
    op.execute(
        "CREATE UNIQUE INDEX ux_artwork_content_hash ON artwork (content_hash) "
        "WHERE content_hash IS NOT NULL"
    )
    op.execute(
        "CREATE INDEX ix_artwork_merged_into ON artwork (merged_into_id) "
        "WHERE merged_into_id IS NOT NULL"
    )

    op.create_table(
        "artwork_source",
        sa.Column("id", uuid_type, nullable=False),
        sa.Column("artwork_id", uuid_type, nullable=False),
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column("source_url_canonical", sa.Text(), nullable=False),
        sa.Column("url_normalizer_version", sa.Integer(), nullable=False),
        sa.Column("ingest_profile_version", sa.Integer(), nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("http_etag", sa.Text(), nullable=True),
        sa.Column("state", sa.Text(), nullable=False, server_default="active"),
        sa.PrimaryKeyConstraint("id", name="pk_artwork_source"),
        sa.ForeignKeyConstraint(
            ["artwork_id"],
            ["artwork.id"],
            name="fk_artwork_source_artwork",
            deferrable=True,
            initially="DEFERRED",
        ),
        sa.UniqueConstraint("provider", "source_url_canonical", name="ux_artwork_source_url"),
        sa.CheckConstraint(
            _in_list("state", _ARTWORK_SOURCE_STATES), name="ck_artwork_source_state"
        ),
    )
    op.create_index("ix_artwork_source_artwork", "artwork_source", ["artwork_id"])

    for table in _REFERENCING_TABLES:
        op.add_column(table, sa.Column("artwork_id", uuid_type, nullable=True))
        op.create_foreign_key(
            f"fk_{table}_artwork",
            table,
            "artwork",
            ["artwork_id"],
            ["id"],
            ondelete="RESTRICT",
        )

    op.execute(f'GRANT SELECT, INSERT, UPDATE ON artwork, artwork_source TO "{app_role}"')
    # La API escribe artwork_id (materializacion, backfill, follow/save, colapso) y nada
    # mas en estas tablas: privilegio de columna, patron de la 0038.
    for table in _REFERENCING_TABLES:
        op.execute(f'GRANT UPDATE (artwork_id) ON {table} TO "{app_role}"')


def downgrade() -> None:
    app_role = validate_role_name(load_settings().db_app.user)
    for table in reversed(_REFERENCING_TABLES):
        op.execute(f'REVOKE UPDATE (artwork_id) ON {table} FROM "{app_role}"')
        op.drop_constraint(f"fk_{table}_artwork", table, type_="foreignkey")
        op.drop_column(table, "artwork_id")
    op.drop_table("artwork_source")
    op.drop_table("artwork")
