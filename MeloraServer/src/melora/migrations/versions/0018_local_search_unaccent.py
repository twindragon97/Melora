"""La búsqueda local ignora los acentos (arreglo de M7 S11/S12).

Revision ID: 0018_local_search_unaccent
Revises: 0017_local_search_trigram
Create Date: 2026-10-14

`normalize_v1` conserva los acentos y está congelada (es la base de
`variant_key`, ADR-0001 §3), así que «album» no encontraba «Álbum de Prueba».
La forma única es: `normalize_v1` en Python sobre la consulta y después
`immutable_unaccent` en PostgreSQL sobre el parámetro **y** sobre la columna.

`unaccent()` está marcada `STABLE` porque depende del diccionario, y un índice
de expresión exige `IMMUTABLE`. El envoltorio fija el diccionario **cualificado
con el esquema** (`public.unaccent`): sin eso la función no sería de verdad
inmutable, porque su resultado cambiaría con `search_path`.

Los tres índices de `0017` (sobre la columna a secas) quedarían muertos, porque
la consulta ya no compara la columna sino `immutable_unaccent(columna)`: se
sustituyen. El downgrade los restaura.

Operación: la extensión `unaccent` debe estar en el esquema `public` (`0001` la
crea sin esquema, así que cae en el primero del `search_path`). Y actualizar
`unaccent` o sus reglas exige `REINDEX` de los tres índices: la inmutabilidad la
declaramos nosotros, PostgreSQL no la verifica y los índices no se enterarían.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0018_local_search_unaccent"
down_revision: Union[str, None] = "0017_local_search_trigram"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# (índice de 0017, índice nuevo, tabla, columna)
_INDEXES: tuple[tuple[str, str, str, str], ...] = (
    (
        "ix_track_title_normalized_trgm",
        "ix_track_title_unaccent_trgm",
        "track",
        "title_normalized",
    ),
    (
        "ix_artist_name_normalized_trgm",
        "ix_artist_name_unaccent_trgm",
        "artist",
        "name_normalized",
    ),
    (
        "ix_album_title_normalized_trgm",
        "ix_album_title_unaccent_trgm",
        "album",
        "title_normalized",
    ),
)


def upgrade() -> None:
    op.execute(
        "CREATE OR REPLACE FUNCTION immutable_unaccent(text) RETURNS text "
        "LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE "
        "AS $$ SELECT public.unaccent('public.unaccent'::regdictionary, $1) $$"
    )
    for old_name, new_name, table, column in _INDEXES:
        op.execute(
            f"CREATE INDEX {new_name} ON {table} "
            f"USING gin (immutable_unaccent({column}) gin_trgm_ops)"
        )
        op.execute(f"DROP INDEX IF EXISTS {old_name}")


def downgrade() -> None:
    for old_name, new_name, table, column in reversed(_INDEXES):
        op.execute(f"CREATE INDEX {old_name} ON {table} USING gin ({column} gin_trgm_ops)")
        op.execute(f"DROP INDEX IF EXISTS {new_name}")
    op.execute("DROP FUNCTION IF EXISTS immutable_unaccent(text)")
