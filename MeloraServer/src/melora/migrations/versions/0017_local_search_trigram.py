"""Índices GIN de trigramas para la búsqueda local de pistas (M7 S11).

Revision ID: 0017_local_search_trigram
Revises: 0016_acquisition
Create Date: 2026-10-14

ADR-0020 §3.4 / D-144. La búsqueda local compara la consulta, normalizada con
`normalize_v1` en Python, contra las columnas `*_normalized`, que se escribieron
con esa misma función. Los índices son sobre **esas columnas** y no sobre
`lower(unaccent(...))`: `unaccent`/`lower` de PostgreSQL no dan lo mismo que
`casefold` + NFKD de `normalize_v1`, y mezclar las dos formas haría que el índice
y la consulta hablaran de textos distintos.

Tres índices, uno por columna que la consulta mira con `%`: título de pista,
nombre de artista y título de álbum. `pg_trgm` ya existe desde `0001`.

Sin permisos que conceder: un índice no tiene `GRANT`.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0017_local_search_trigram"
down_revision: Union[str, None] = "0016_acquisition"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_INDEXES: tuple[tuple[str, str, str], ...] = (
    ("ix_track_title_normalized_trgm", "track", "title_normalized"),
    ("ix_artist_name_normalized_trgm", "artist", "name_normalized"),
    ("ix_album_title_normalized_trgm", "album", "title_normalized"),
)


def upgrade() -> None:
    for index_name, table, column in _INDEXES:
        op.execute(f"CREATE INDEX {index_name} ON {table} USING gin ({column} gin_trgm_ops)")


def downgrade() -> None:
    for index_name, _table, _column in reversed(_INDEXES):
        op.execute(f"DROP INDEX IF EXISTS {index_name}")
