"""Índice único sobre `track_recording.video_id` (M7 S1, ADR-0020 §4.2 punto 1).

Revision ID: 0020_recording_video_unique
Revises: 0019_recent_search
Create Date: 2026-10-14

Hasta `0019` solo `track_id` era único: dos pistas canónicas podían apuntar al
mismo `video_id`, y el filtro de pistas externas tenía que desempatar con
`DISTINCT ON`. Esta migración sustituye el índice no único
`ix_track_recording_video` por uno único.

**La migración no resuelve duplicados: falla.** Antes de crear el índice busca
`video_id` repetidos y, si los hay, aborta con un error que lista, por cada uno,
el `video_id`, los `track_id` que lo comparten y el título de cada pista.
Decidir cuál es la buena es una decisión sobre la pool global y no se automatiza.

Procedimiento de limpieza (se ejecuta con el **rol de migración**, no con `app`,
que no tiene `DELETE` sobre `track_recording`). Por cada `video_id` repetido:

1. Elegir la pista que se queda: la que tenga audio (`track_asset`) y, entre
   iguales, la de mayor `confidence_rank(confidence)`::

       SELECT tr.id AS recording_id, tr.track_id, t.title,
              EXISTS (SELECT 1 FROM track_asset ta WHERE ta.track_id = tr.track_id)
                  AS has_audio,
              confidence_rank(tr.confidence) AS rank
       FROM track_recording tr JOIN track t ON t.id = tr.track_id
       WHERE tr.video_id = '<video_id>'
       ORDER BY has_audio DESC, rank DESC, tr.track_id;

2. Si la perdedora **tiene audio propio** (`has_audio` verdadero), parar: ese
   caso es un merge de pistas (M24), no un borrado. No seguir con el paso 3.
3. Si no, **parar `api` y `worker`** antes de tocar nada (un alta concurrente
   podría darle audio a la perdedora entre la comprobación y el borrado) y, en
   una transacción, borrar el mapeo de la perdedora con la guarda puesta en el
   propio `DELETE`. Las variables de psql (definidas con el comando `set` de psql) van
   **entre comillas** (`:'loser_recording_id'`); o se sustituyen por literales
   UUID entre comillas::

       BEGIN;
       DELETE FROM track_recording
       WHERE id = :'loser_recording_id' AND video_id = :'video_id'
         AND track_id = :'loser_track_id'
         AND NOT EXISTS (SELECT 1 FROM track_asset ta
                         WHERE ta.track_id = track_recording.track_id);

   Según lo que devuelva el `DELETE`, **una u otra** (no las dos): con
   exactamente `DELETE 1`, `COMMIT;`; con cualquier otro resultado, `ROLLBACK;`.

   La perdedora vuelve a `metadata_only` (sin grabación confirmada). Antes de
   rearrancar el worker (con `api` y `worker` todavía parados), cancelar los
   `acquisition_job` vivos de la pista perdedora, porque chocarían con el
   índice único. Nunca `DELETE`: se pasan a `cancelled`, que existe en
   `ck_acquisition_job_state`, y el job queda como histórico::

       BEGIN;
       UPDATE acquisition_job
       SET state = 'cancelled', phase = NULL, locked_by = NULL,
           lease_expires_at = NULL, terminal_at = now()
       WHERE track_id = :'loser_track_id'
         AND state NOT IN ('available', 'failed', 'cancelled');

   Revisar el recuento que devuelve (`UPDATE n`): es el número de jobs vivos que
   se esperaba ver. Si es el esperado, `COMMIT;`; si no, `ROLLBACK;`.
4. Repetir el paso 3 **por cada** fila que no sea la ganadora de ese `video_id`
   (puede haber más de dos).
5. Dejar constancia de qué `recording_id` se borró y por qué (el `video_id`, la
   ganadora y la perdedora) hasta que exista M24: el borrado no se audita solo.
6. Repetir `alembic upgrade head` y volver a arrancar `api` y `worker`.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
from sqlalchemy import text

revision: str = "0020_recording_video_unique"
down_revision: Union[str, None] = "0019_recent_search"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_DUPLICATED_VIDEO_IDS_SQL = text(
    "SELECT tr.video_id AS video_id, tr.track_id AS track_id, t.title AS title "
    "FROM track_recording tr JOIN track t ON t.id = tr.track_id "
    "WHERE tr.video_id IN ("
    "  SELECT video_id FROM track_recording GROUP BY video_id HAVING count(*) > 1"
    ") ORDER BY tr.video_id, tr.track_id"
)


def _describe_duplicates(rows: Sequence) -> str:
    lines: list[str] = []
    current_video_id: str | None = None
    for row in rows:
        if row.video_id != current_video_id:
            current_video_id = row.video_id
            lines.append(f"video_id {row.video_id!r}:")
        lines.append(f"  track_id {row.track_id} - {row.title!r}")
    return "\n".join(lines)


def upgrade() -> None:
    duplicates = op.get_bind().execute(_DUPLICATED_VIDEO_IDS_SQL).all()
    if duplicates:
        raise RuntimeError(
            "0020: hay video_id repetidos en track_recording; el indice unico no se "
            "puede crear. Resuelvelos con el procedimiento del docstring de "
            "0020_track_recording_video_unique.py (rol de migracion) y repite el "
            "upgrade.\n" + _describe_duplicates(duplicates)
        )
    op.drop_index("ix_track_recording_video", table_name="track_recording")
    op.create_index(
        "ux_track_recording_video", "track_recording", ["video_id"], unique=True
    )


def downgrade() -> None:
    op.drop_index("ux_track_recording_video", table_name="track_recording")
    op.create_index("ix_track_recording_video", "track_recording", ["video_id"])
