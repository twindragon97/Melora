"""Álbumes guardados copiados al servidor: `album_provider_ref` y columnas nuevas (D-257).

Revision ID: 0040_album_provider_ref
Revises: 0039_artwork
Create Date: 2026-10-27

`docs/specifications/saved-album-import.md` §1.1.

- `album_provider_ref` es catálogo compartido y **no tiene columna de usuario**: dice
  qué álbum del catálogo es el `browse_id` de YouTube Music, nada más. Por eso no entra
  en el `TRUNCATE` de `test_owner_bootstrap`.
- `album_id` es único: un álbum del catálogo tiene como mucho una identidad de proveedor,
  y la deduplicación a prueba de carreras es `INSERT ... ON CONFLICT DO NOTHING` sobre la
  clave primaria `(provider, external_id)`.
- `album.release_year`: el proveedor sólo da el año; inventar `YYYY-01-01` en
  `release_date` sería un dato falso.
- `album_track.upstream_missing_since` (nunca sale del servidor) y
  `album_track.provider_video_id` van en `album_track` y no en `track` porque la pista es
  compartida y puede estar en varios álbumes.
- Permisos de `melora_app`: `INSERT` y `UPDATE` por columnas, **sin `DELETE`** en ninguna
  tabla, y se retira `INSERT` sobre `saved_external_album` (la 0029 lo dio; el
  downgrade lo devuelve). `provider_video_id` y `last_failure_refresh_at` no se
  actualizan: lo primero solo se inserta; lo segundo llega con la pieza S7.
  `UPDATE (artwork_id)` sobre `album` ya lo concedió la 0039 y no se toca. Los
  permisos del worker llegan con la pieza S7 (§3.4).
- Comprobado en S1: ningún trabajo de fusión reescribe `album_track.track_id`, así que no
  se concede `UPDATE (track_id)`.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

revision: str = "0040_album_provider_ref"
down_revision: Union[str, None] = "0039_artwork"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_ALBUM_PROVIDERS = ("youtube_music",)

# Mismo formato que `context_external_album_browse_id` en la 0031.
_BROWSE_ID_CHECK = "external_id ~ '^MPREb_[A-Za-z0-9_-]{1,32}$'"

_REF_UPDATE_COLUMNS = (
    "fetched_at",
    "refresh_claimed_until",
    "upstream_suspect_since",
)
_ALBUM_UPDATE_COLUMNS = (
    "title",
    "title_normalized",
    "release_year",
    "total_tracks",
    "primary_artist_id",
)
_ALBUM_TRACK_UPDATE_COLUMNS = ("track_no", "upstream_missing_since")


def _in_list(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN (" + ", ".join(f"'{value}'" for value in values) + ")"


def upgrade() -> None:
    app_role = validate_role_name(load_settings().db_app.user)
    uuid_type = postgresql.UUID(as_uuid=True)
    timestamptz = sa.DateTime(timezone=True)

    op.create_table(
        "album_provider_ref",
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column("external_id", sa.Text(), nullable=False),
        sa.Column("album_id", uuid_type, nullable=False),
        sa.Column("fetched_at", timestamptz, nullable=True),
        sa.Column("refresh_claimed_until", timestamptz, nullable=True),
        sa.Column("upstream_suspect_since", timestamptz, nullable=True),
        sa.Column("last_failure_refresh_at", timestamptz, nullable=True),
        sa.Column("created_at", timestamptz, nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("provider", "external_id", name="pk_album_provider_ref"),
        sa.ForeignKeyConstraint(
            ["album_id"], ["album.id"], name="fk_album_provider_ref_album", ondelete="CASCADE"
        ),
        sa.UniqueConstraint("album_id", name="ux_album_provider_ref_album"),
        sa.CheckConstraint(
            _in_list("provider", _ALBUM_PROVIDERS), name="ck_album_provider_ref_provider"
        ),
        sa.CheckConstraint(_BROWSE_ID_CHECK, name="ck_album_provider_ref_external_id"),
    )

    op.add_column("album", sa.Column("release_year", sa.SmallInteger(), nullable=True))
    op.create_check_constraint(
        "ck_album_release_year", "album", "release_year BETWEEN 1000 AND 9999"
    )
    op.add_column("album_track", sa.Column("upstream_missing_since", timestamptz, nullable=True))
    op.add_column("album_track", sa.Column("provider_video_id", sa.Text(), nullable=True))

    op.execute(f'GRANT SELECT, INSERT ON album_provider_ref TO "{app_role}"')
    op.execute(
        f'GRANT UPDATE ({", ".join(_REF_UPDATE_COLUMNS)}) ON album_provider_ref TO "{app_role}"'
    )
    op.execute(f'GRANT INSERT ON album, album_track TO "{app_role}"')
    # Guardar un álbum ya no escribe `saved_external_album`: sin escritor no debe haber
    # vía a copias sin tope diario (la conversión de arranque importa cada fila heredada).
    op.execute(f'REVOKE INSERT ON saved_external_album FROM "{app_role}"')
    op.execute(f'GRANT UPDATE ({", ".join(_ALBUM_UPDATE_COLUMNS)}) ON album TO "{app_role}"')
    op.execute(
        f'GRANT UPDATE ({", ".join(_ALBUM_TRACK_UPDATE_COLUMNS)}) ON album_track TO "{app_role}"'
    )


def downgrade() -> None:
    app_role = validate_role_name(load_settings().db_app.user)

    op.execute(f'GRANT INSERT ON saved_external_album TO "{app_role}"')
    op.execute(
        f'REVOKE UPDATE ({", ".join(_ALBUM_TRACK_UPDATE_COLUMNS)}) ON album_track FROM "{app_role}"'
    )
    op.execute(f'REVOKE UPDATE ({", ".join(_ALBUM_UPDATE_COLUMNS)}) ON album FROM "{app_role}"')
    op.execute(f'REVOKE INSERT ON album, album_track FROM "{app_role}"')

    op.drop_table("album_provider_ref")
    op.drop_column("album_track", "provider_video_id")
    op.drop_column("album_track", "upstream_missing_since")
    op.drop_constraint("ck_album_release_year", "album", type_="check")
    op.drop_column("album", "release_year")
