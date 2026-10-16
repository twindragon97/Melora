"""Contexto `playlist` en las escuchas (M9 S7, m9-playlists §2.3).

Revision ID: 0025_listen_playlist_context
Revises: 0024_playlist
Create Date: 2026-10-17

`listen.context_playlist_id` apunta a `playlist(id)` con `ON DELETE SET NULL`,
como los contextos de álbum y artista. El borrado de una playlist es blando, así
que el id sobrevive a «borrarla»; el `SET NULL` sólo actúa si una purga futura
borra la fila.

Se rehacen `ck_listen_context_kind` (sexto valor) y `ck_listen_context_coherence`
(`playlist` exige sólo `context_playlist_id`; el resto lo exige nulo). No hay
índice para «Recently played»: recorre las últimas escuchas con
`ix_listen_user_started`.

Sí hay dos índices por las cascadas de borrado, que sin ellos recorrían la tabla
entera: `ix_listen_context_playlist` (parcial, para el `SET NULL` de
`listen.context_playlist_id`) e `ix_playlist_user` (completo; el parcial de `0024`
excluye las borradas en blando y la cascada desde `app_user` las alcanza).

También se añaden a `playlist` los CHECK de texto que repiten la validación del
servicio (`library/rules.py`): nombre sin espacios en los extremos y sin
caracteres de control `Cc`. Se escriben como rangos explícitos y no como
`[[:cntrl:]]`, porque esa clase depende de la configuración regional y en glibc
incluye U+2028/U+2029, que el servicio (categorías `Zl`/`Zp`) aceptaría.

`downgrade` vuelve a los cinco contextos y quita la columna. **Falla si hay
escuchas con `context_kind = 'playlist'`**: reasignarlas o borrarlas sería
decidir por el operador qué hacer con su historial.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0025_listen_playlist_context"
down_revision: Union[str, None] = "0024_playlist"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Tupla literal y con este nombre: `tests/architecture` la lee con
# `ast.literal_eval` para compararla con el enum del dominio.
_LISTEN_CONTEXT_KINDS = ("album", "artist", "search", "genre", "playlist", "other")

_PREVIOUS_KINDS = ("album", "artist", "search", "genre", "other")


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
    "OR (context_kind IN ('search', 'other') AND context_album_id IS NULL "
    "AND context_artist_id IS NULL AND context_genre IS NULL AND context_playlist_id IS NULL)"
)

# La de `0023`, sin la columna nueva: la que debe regir tras el downgrade.
_PREVIOUS_COHERENCE_CHECK = (
    "(context_kind = 'album' AND context_artist_id IS NULL AND context_genre IS NULL) "
    "OR (context_kind = 'artist' AND context_album_id IS NULL AND context_genre IS NULL) "
    "OR (context_kind = 'genre' AND context_album_id IS NULL AND context_artist_id IS NULL) "
    "OR (context_kind IN ('search', 'other') AND context_album_id IS NULL "
    "AND context_artist_id IS NULL AND context_genre IS NULL)"
)


# `btrim` quita sólo espacios ASCII; el servicio usa `str.strip()`, que quita más,
# así que lo que el servicio acepta cumple esto siempre.
_NO_CONTROL = "~ '[\\u0001-\\u001f\\u007f-\\u009f]'"
_TEXT_CHECKS = (
    ("ck_playlist_name_trimmed", "name = btrim(name)"),
    ("ck_playlist_name_no_control", f"name !{_NO_CONTROL}"),
    ("ck_playlist_description_trimmed", "description IS NULL OR description = btrim(description)"),
    ("ck_playlist_description_no_control", f"description IS NULL OR description !{_NO_CONTROL}"),
)


def _replace_checks(kinds: Sequence[str], coherence: str) -> None:
    op.drop_constraint("ck_listen_context_kind", "listen", type_="check")
    op.drop_constraint("ck_listen_context_coherence", "listen", type_="check")
    op.create_check_constraint("ck_listen_context_kind", "listen", _in_list("context_kind", kinds))
    op.create_check_constraint("ck_listen_context_coherence", "listen", coherence)


def upgrade() -> None:
    op.add_column(
        "listen",
        sa.Column(
            "context_playlist_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("playlist.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    _replace_checks(_LISTEN_CONTEXT_KINDS, _COHERENCE_CHECK)
    op.create_index(
        "ix_listen_context_playlist",
        "listen",
        ["context_playlist_id"],
        postgresql_where=sa.text("context_playlist_id IS NOT NULL"),
    )
    op.create_index("ix_playlist_user", "playlist", ["user_id"])
    for name, condition in _TEXT_CHECKS:
        op.create_check_constraint(name, "playlist", condition)


def downgrade() -> None:
    # `IF EXISTS`: esta migración ganó los índices y los CHECK de texto después de
    # aplicarse en alguna base (la de pruebas), cuyo `0025` antiguo no los tiene.
    for name, _ in _TEXT_CHECKS:
        op.execute(f"ALTER TABLE playlist DROP CONSTRAINT IF EXISTS {name}")
    op.execute("DROP INDEX IF EXISTS ix_playlist_user")
    op.execute("DROP INDEX IF EXISTS ix_listen_context_playlist")
    # Con el CHECK de cinco valores puesto antes de quitar la columna, una
    # escucha `playlist` hace fallar el downgrade en vez de perderse.
    _replace_checks(_PREVIOUS_KINDS, _PREVIOUS_COHERENCE_CHECK)
    op.drop_column("listen", "context_playlist_id")
