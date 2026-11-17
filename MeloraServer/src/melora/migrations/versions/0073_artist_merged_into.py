"""M24d S9: redireccion de artistas fusionados (`artist.merged_into_id`).

Revision ID: 0073_artist_merged_into
Revises: 0072_catalog_undo_merge

`docs/specifications/m24d-merge.md` 3.3. Misma forma que `track.merged_into_id` (0006 + 0070): FK a la propia tabla
sin `ON DELETE` (un artista no se borra mientras algo apunte a el), CHECK de no apuntarse a si mismo e indice parcial.

- El diario de fusiones (`catalog_merge_moved_row`) registra el cambio de la propia fila A con
  `table_name = 'artist'`, asi que se recrea `ck_catalog_merge_moved_row_table` con `artist` anadido. La 0070 no se
  edita (esta en produccion): la lista se amplia aqui, como tupla literal, que es lo que su cabecera prometia.
- `artist` **no** entra en las tablas privadas: no tiene dueno, es catalogo.
- Ningun `UPDATE` ni `DELETE` sobre filas existentes.
- Dos grants para `melora_worker`, que necesita resolver el artista vivo **bajo bloqueo** (`FOR KEY SHARE`) al
  crear pistas/refs (generador de mixes y bucle de MusicBrainz, ADR-0036 15, ya escriben artistas):
  * `SELECT (merged_into_id)`: su SELECT sobre `artist` es por columnas (0046: `id`, `name_normalized`), y la
    columna nueva no entra sola.
  * `UPDATE (artwork_id)`: **no** es que el worker escriba caratulas de artista. PostgreSQL exige `UPDATE` sobre
    alguna columna para poder bloquear filas, y esta es la menos danina (replica lo que ya tiene en `track`, 0047).
    Es la misma dependencia que M24d-1 tiene del grant de 0039 para `melora_app`: **no quitarlo por parecer
    sobrante**, rompe el bloqueo (42501) en tiempo de ejecucion.
  Deliberadamente **no** se da `UPDATE (merged_into_id)`: redirigir artistas es lo que controla el merge.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

revision: str = "0073_artist_merged_into"
down_revision: Union[str, None] = "0072_catalog_undo_merge"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Lista de la 0070 mas `artist`, en orden alfabetico.
_MOVED_TABLES = (
    "acquisition_job",
    "album",
    "album_track",
    "artist",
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
_PREVIOUS_MOVED_TABLES = tuple(name for name in _MOVED_TABLES if name != "artist")


def _in_list(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{value}'" for value in values)


def _recreate_moved_table_check(values: tuple[str, ...]) -> None:
    op.drop_constraint("ck_catalog_merge_moved_row_table", "catalog_merge_moved_row", type_="check")
    op.create_check_constraint(
        "ck_catalog_merge_moved_row_table", "catalog_merge_moved_row", f"table_name IN ({_in_list(values)})"
    )


def upgrade() -> None:
    op.add_column(
        "artist",
        sa.Column(
            "merged_into_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("artist.id", name="artist_merged_into_id_fkey"),
            nullable=True,
        ),
    )
    op.create_check_constraint(
        "ck_artist_not_merged_into_self", "artist", "merged_into_id IS NULL OR merged_into_id <> id"
    )
    op.execute(
        "CREATE INDEX ix_artist_merged_into ON artist (merged_into_id) WHERE merged_into_id IS NOT NULL"
    )
    _recreate_moved_table_check(_MOVED_TABLES)
    worker_role = validate_role_name(load_settings().db_worker.user)
    op.execute(f"GRANT SELECT (merged_into_id) ON artist TO {worker_role}")
    op.execute(f"GRANT UPDATE (artwork_id) ON artist TO {worker_role}")


def downgrade() -> None:
    worker_role = validate_role_name(load_settings().db_worker.user)
    op.execute(f"REVOKE UPDATE (artwork_id) ON artist FROM {worker_role}")
    op.execute(f"REVOKE SELECT (merged_into_id) ON artist FROM {worker_role}")
    # Si el diario ya tiene filas de `artist`, recrear el CHECK sin ella falla: es lo correcto, no hay que
    # deshacer a ciegas una fusion de artistas.
    _recreate_moved_table_check(_PREVIOUS_MOVED_TABLES)
    op.execute("DROP INDEX ix_artist_merged_into")
    op.drop_constraint("ck_artist_not_merged_into_self", "artist", type_="check")
    op.drop_column("artist", "merged_into_id")
