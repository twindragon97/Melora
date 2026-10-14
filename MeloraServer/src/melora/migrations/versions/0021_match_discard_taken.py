"""Motivo de descarte `taken_by_other_track` en `match_candidate` (ADR-0020 §4.1.2).

Un candidato puede estar bien puntuado y aun así no ser de esta pista: su
`video_id` ya está asignado a otra (índice único de `0020`). Ese candidato se
guarda **con su `score`** y con el motivo nuevo, para que la pantalla pueda
explicar por qué no se ofreció.

Hay que tocar los dos CHECK de `0011` (`0013` no los modifica):

1. `ck_match_candidate_discard_reason` pasa de seis a siete valores.
2. `ck_match_candidate_scored_xor_discarded` deja de ser un XOR puro: con el
   motivo nuevo exige `score IS NOT NULL`; con cualquier otro mantiene la regla
   de siempre, de modo que «puntuada y descartada» sigue siendo imposible para
   los seis motivos anteriores.

`downgrade` **no borra ni reescribe** filas con el motivo nuevo: si las hay,
falla contando cuántas son. Quien baje de versión decide qué hacer con ellas.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
from sqlalchemy import text

revision: str = "0021_match_discard_taken"
down_revision: Union[str, None] = "0020_recording_video_unique"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_NEW_REASON = "taken_by_other_track"
_OLD_REASONS = (
    "no_video_id",
    "negative_keyword",
    "title_mismatch",
    "artist_mismatch",
    "duration_out_of_range",
    "unavailable",
)
# Tupla literal y con este nombre: `tests/architecture` la lee con
# `ast.literal_eval` para comparar el CHECK vigente con `DiscardReason`.
_DISCARD_REASONS = (
    "no_video_id",
    "negative_keyword",
    "title_mismatch",
    "artist_mismatch",
    "duration_out_of_range",
    "unavailable",
    "taken_by_other_track",
)

_REASON_CHECK = "ck_match_candidate_discard_reason"
_XOR_CHECK = "ck_match_candidate_scored_xor_discarded"


def _reason_condition(reasons: tuple[str, ...]) -> str:
    rendered = ", ".join(f"'{reason}'" for reason in reasons)
    return f"discard_reason IS NULL OR discard_reason IN ({rendered})"


def _replace_checks(reasons: tuple[str, ...], scored_xor_condition: str) -> None:
    op.drop_constraint(_REASON_CHECK, "match_candidate", type_="check")
    op.drop_constraint(_XOR_CHECK, "match_candidate", type_="check")
    op.create_check_constraint(_REASON_CHECK, "match_candidate", _reason_condition(reasons))
    op.create_check_constraint(_XOR_CHECK, "match_candidate", scored_xor_condition)


def upgrade() -> None:
    _replace_checks(
        _DISCARD_REASONS,
        f"CASE WHEN discard_reason = '{_NEW_REASON}' THEN score IS NOT NULL "
        "ELSE (discard_reason IS NULL) <> (score IS NULL) END",
    )


def downgrade() -> None:
    taken = op.get_bind().execute(
        text("SELECT count(*) FROM match_candidate WHERE discard_reason = :reason"),
        {"reason": _NEW_REASON},
    ).scalar_one()
    if taken:
        raise RuntimeError(
            f"No se puede bajar de 0021: hay {taken} fila(s) de match_candidate con "
            f"discard_reason = '{_NEW_REASON}'. La migración no las borra ni las "
            "reescribe; decide qué hacer con ellas y repite el downgrade."
        )
    _replace_checks(_OLD_REASONS, "(discard_reason IS NULL) <> (score IS NULL)")
