"""Índices de las cascadas de playlist y CHECK de texto de `playlist` (M9).

Revision ID: 0026_playlist_idx_and_checks
Revises: 0025_listen_playlist_context
Create Date: 2026-10-17

Cuatro cosas que la revisión de M9 pidió después de que `0024` y `0025` ya
estuvieran comitadas y aplicadas en la base de pruebas:

- `ix_listen_context_playlist` (parcial): sin él, el `ON DELETE SET NULL` de
  `listen.context_playlist_id` recorría `listen` entera por cada playlist
  purgada.
- `ix_playlist_user` (completo): el parcial de `0024` excluye las playlists
  borradas en blando, y la cascada desde `app_user` sí las alcanza.
- `ix_listen_user_track (track_id, user_id)`: sirve a la rama de escuchas de
  `is_track_addable_by_user` (igualdad en las dos columnas) y al `RESTRICT` de
  `listen.track_id`, que sin él recorría `listen`. `track_id` va primero
  porque el `RESTRICT` filtra sólo por esa columna y Postgres 16 no tiene
  *skip scan*.
- Los CHECK de texto de `playlist` que repiten la validación del servicio
  (`library/rules.py`): nombre y descripción sin espacios en los extremos y sin
  caracteres de control `Cc`. Se escriben como rangos explícitos y no como
  `[[:cntrl:]]`, porque esa clase depende de la configuración regional y en
  glibc incluye U+2028/U+2029, que el servicio (categorías `Zl`/`Zp`) aceptaría.
  `btrim` quita sólo espacios ASCII y el servicio usa `str.strip()`, que quita
  más, así que lo que el servicio acepta cumple siempre el CHECK.

Por qué es una revisión nueva y no un cambio de `0025`: alembic no vuelve a
ejecutar una revisión ya aplicada. Añadirlos a `0025` dejaba sin ellos a
cualquier base que ya estuviera en la `0025` antigua, y el `DROP ... IF EXISTS`
del downgrade lo tapaba. **Una migración aplicada no se reescribe: se añade otra.**

`downgrade` los quita sin `IF EXISTS`: el estado previo es el de `0025`, conocido.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0026_playlist_idx_and_checks"
down_revision: Union[str, None] = "0025_listen_playlist_context"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_NO_CONTROL = r"~ '[\u0001-\u001f\u007f-\u009f]'"
_TEXT_CHECKS = (
    ("ck_playlist_name_trimmed", "name = btrim(name)"),
    ("ck_playlist_name_no_control", f"name !{_NO_CONTROL}"),
    ("ck_playlist_description_trimmed", "description IS NULL OR description = btrim(description)"),
    ("ck_playlist_description_no_control", f"description IS NULL OR description !{_NO_CONTROL}"),
)


def upgrade() -> None:
    op.create_index(
        "ix_listen_context_playlist",
        "listen",
        ["context_playlist_id"],
        postgresql_where=sa.text("context_playlist_id IS NOT NULL"),
    )
    op.create_index("ix_playlist_user", "playlist", ["user_id"])
    op.create_index("ix_listen_user_track", "listen", ["track_id", "user_id"])
    for name, condition in _TEXT_CHECKS:
        op.create_check_constraint(name, "playlist", condition)


def downgrade() -> None:
    for name, _ in _TEXT_CHECKS:
        op.drop_constraint(name, "playlist", type_="check")
    op.drop_index("ix_listen_user_track", table_name="listen")
    op.drop_index("ix_playlist_user", table_name="playlist")
    op.drop_index("ix_listen_context_playlist", table_name="listen")
