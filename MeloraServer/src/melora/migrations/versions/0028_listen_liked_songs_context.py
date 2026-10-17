"""Contexto `liked_songs` en las escuchas (M10 S12, m10-saves §2.3, D-196).

Revision ID: 0028_listen_liked_songs_context
Revises: 0027_library_saves
Create Date: 2026-10-17

«Playing from Liked Songs» es un contexto de escucha más. No lleva columna: la
Liked de un oyente es la del `user_id` de la propia escucha, así que no hay nada
a lo que apuntar. Se rehacen `ck_listen_context_kind` (séptimo valor) y
`ck_listen_context_coherence` (`liked_songs` exige **todas** las columnas de
contexto nulas, igual que `search` y `other`).

`downgrade` vuelve a los seis contextos de `0025`. **Falla si hay escuchas con
`context_kind = 'liked_songs'`**: reasignarlas o borrarlas sería decidir por el
operador qué hacer con su historial.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0028_listen_liked_songs_context"
down_revision: Union[str, None] = "0027_library_saves"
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
    "other",
)

_PREVIOUS_KINDS = ("album", "artist", "search", "genre", "playlist", "other")


def _in_list(column: str, values: Sequence[str]) -> str:
    quoted = ", ".join(f"'{value}'" for value in values)
    return f"{column} IN ({quoted})"


_COHERENCE_CHECK = (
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

# La de `0025`: la que debe regir tras el downgrade.
_PREVIOUS_COHERENCE_CHECK = (
    "(context_kind = 'album' AND context_artist_id IS NULL AND context_genre IS NULL "
    "AND context_playlist_id IS NULL) "
    "OR (context_kind = 'artist' AND context_album_id IS NULL AND context_genre IS NULL "
    "AND context_playlist_id IS NULL) "
    "OR (context_kind = 'genre' AND context_album_id IS NULL AND context_artist_id IS NULL "
    "AND context_playlist_id IS NULL) "
    "OR (context_kind = 'playlist' AND context_album_id IS NULL AND context_artist_id IS NULL "
    "AND context_genre IS NULL) "
    "OR (context_kind IN ('search', 'other') AND context_album_id IS NULL "
    "AND context_artist_id IS NULL AND context_genre IS NULL AND context_playlist_id IS NULL)"
)


def _replace_checks(kinds: Sequence[str], coherence: str) -> None:
    op.drop_constraint("ck_listen_context_kind", "listen", type_="check")
    op.drop_constraint("ck_listen_context_coherence", "listen", type_="check")
    op.create_check_constraint("ck_listen_context_kind", "listen", _in_list("context_kind", kinds))
    op.create_check_constraint("ck_listen_context_coherence", "listen", coherence)


def upgrade() -> None:
    _replace_checks(_LISTEN_CONTEXT_KINDS, _COHERENCE_CHECK)


def downgrade() -> None:
    # El CHECK de seis valores rechaza las filas `liked_songs` al recrearse, así
    # que el downgrade falla en vez de perderlas.
    _replace_checks(_PREVIOUS_KINDS, _PREVIOUS_COHERENCE_CHECK)
