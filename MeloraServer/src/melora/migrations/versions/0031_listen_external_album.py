"""Contexto `external_album` en las escuchas (M10 v2 S7a, D-215).

Revision ID: 0031_listen_external_album
Revises: 0030_artist_identity
Create Date: 2026-10-18

«Playing from <álbum>» al reproducir desde una página de álbum de YouTube Music.
Ese álbum no tiene fila en `album`, así que el contexto no puede apuntar a un id
local: lleva el `browse_id` de YouTube Music (`MPREb_...`, el mismo formato que
valida `is_album_browse_id`) y una **foto del título**. Los demás contextos
resuelven el título uniendo con `album`/`artist`/`playlist`; aquí no hay nada
que unir sin llamar al proveedor, y Recently played no debe hacerlo.

Se rehacen `ck_listen_context_kind` (octavo valor) y `ck_listen_context_coherence`:
`external_album` exige `context_external_album_browse_id` y
`context_external_album_title` no nulos y todas las demás columnas de contexto
nulas; cualquier otro contexto exige ambas nulas.

`downgrade` vuelve a los siete contextos de `0028` y quita las columnas.
**Falla si hay escuchas con `context_kind = 'external_album'`**: reasignarlas o
borrarlas sería decidir por el operador qué hacer con su historial.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0031_listen_external_album"
down_revision: Union[str, None] = "0030_artist_identity"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Tupla literal y con este nombre: `tests/architecture` la lee con
# `ast.literal_eval` para compararla con el enum del dominio.
_LISTEN_CONTEXT_KINDS = (
    "album",
    "artist",
    "search",
    "genre",
    "playlist",
    "liked_songs",
    "external_album",
    "other",
)

_PREVIOUS_KINDS = ("album", "artist", "search", "genre", "playlist", "liked_songs", "other")


def _in_list(column: str, values: Sequence[str]) -> str:
    quoted = ", ".join(f"'{value}'" for value in values)
    return f"{column} IN ({quoted})"


_NO_EXTERNAL = "context_external_album_browse_id IS NULL AND context_external_album_title IS NULL"

_COHERENCE_CHECK = (
    "(context_kind = 'album' AND context_artist_id IS NULL AND context_genre IS NULL "
    f"AND context_playlist_id IS NULL AND {_NO_EXTERNAL}) "
    "OR (context_kind = 'artist' AND context_album_id IS NULL AND context_genre IS NULL "
    f"AND context_playlist_id IS NULL AND {_NO_EXTERNAL}) "
    "OR (context_kind = 'genre' AND context_album_id IS NULL AND context_artist_id IS NULL "
    f"AND context_playlist_id IS NULL AND {_NO_EXTERNAL}) "
    "OR (context_kind = 'playlist' AND context_album_id IS NULL AND context_artist_id IS NULL "
    f"AND context_genre IS NULL AND {_NO_EXTERNAL}) "
    "OR (context_kind IN ('search', 'liked_songs', 'other') AND context_album_id IS NULL "
    "AND context_artist_id IS NULL AND context_genre IS NULL AND context_playlist_id IS NULL "
    f"AND {_NO_EXTERNAL}) "
    "OR (context_kind = 'external_album' AND context_external_album_browse_id IS NOT NULL "
    "AND context_external_album_title IS NOT NULL AND context_album_id IS NULL "
    "AND context_artist_id IS NULL AND context_genre IS NULL AND context_playlist_id IS NULL)"
)

# La de `0028`: la que debe regir tras el downgrade.
_PREVIOUS_COHERENCE_CHECK = (
    "(context_kind = 'album' AND context_artist_id IS NULL AND context_genre IS NULL "
    "AND context_playlist_id IS NULL) "
    "OR (context_kind = 'artist' AND context_album_id IS NULL AND context_genre IS NULL "
    "AND context_playlist_id IS NULL) "
    "OR (context_kind = 'genre' AND context_album_id IS NULL AND context_artist_id IS NULL "
    "AND context_playlist_id IS NULL) "
    "OR (context_kind = 'playlist' AND context_album_id IS NULL AND context_artist_id IS NULL "
    "AND context_genre IS NULL) "
    "OR (context_kind IN ('search', 'liked_songs', 'other') AND context_album_id IS NULL "
    "AND context_artist_id IS NULL AND context_genre IS NULL AND context_playlist_id IS NULL)"
)

# Mismo patrón que `_ALBUM_BROWSE_ID_PATTERN` de `providers/youtube_music.py`.
_BROWSE_ID_CHECK = "context_external_album_browse_id ~ '^MPREb_[A-Za-z0-9_-]{1,32}$'"
_TITLE_CHECK = "char_length(context_external_album_title) BETWEEN 1 AND 500"


def _drop_context_checks() -> None:
    op.drop_constraint("ck_listen_context_kind", "listen", type_="check")
    op.drop_constraint("ck_listen_context_coherence", "listen", type_="check")


def _create_context_checks(kinds: Sequence[str], coherence: str) -> None:
    op.create_check_constraint("ck_listen_context_kind", "listen", _in_list("context_kind", kinds))
    op.create_check_constraint("ck_listen_context_coherence", "listen", coherence)


def upgrade() -> None:
    _drop_context_checks()
    op.add_column("listen", sa.Column("context_external_album_browse_id", sa.Text(), nullable=True))
    op.add_column("listen", sa.Column("context_external_album_title", sa.Text(), nullable=True))
    op.create_check_constraint(
        "ck_listen_context_external_album_browse_id", "listen", _BROWSE_ID_CHECK
    )
    op.create_check_constraint("ck_listen_context_external_album_title", "listen", _TITLE_CHECK)
    _create_context_checks(_LISTEN_CONTEXT_KINDS, _COHERENCE_CHECK)


def downgrade() -> None:
    # El CHECK de siete valores rechaza las filas `external_album` al recrearse, así
    # que el downgrade falla en vez de perderlas.
    _drop_context_checks()
    op.drop_constraint("ck_listen_context_external_album_title", "listen", type_="check")
    op.drop_constraint("ck_listen_context_external_album_browse_id", "listen", type_="check")
    op.drop_column("listen", "context_external_album_title")
    op.drop_column("listen", "context_external_album_browse_id")
    _create_context_checks(_PREVIOUS_KINDS, _PREVIOUS_COHERENCE_CHECK)
