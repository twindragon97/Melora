"""`DiscardedCandidate` solo lleva puntuacion con `taken_by_other_track`."""

from __future__ import annotations

import pytest

from melora.matching.models import (
    Band,
    DiscardedCandidate,
    DiscardReason,
    ScoreBreakdown,
    ScoredCandidate,
    Stage,
)
from melora.providers.catalog import ArtistRef, CandidateTrack

_CANDIDATE = CandidateTrack(
    video_id="aaaaaaaaaaa", title="T", artists=(ArtistRef("A"),)
)
_SCORED = ScoredCandidate(
    candidate=_CANDIDATE,
    breakdown=ScoreBreakdown(title_core=30),
    band=Band.LOW,
    stage=Stage.SEARCH,
)


def test_motivo_de_filtro_sin_puntuacion_es_valido() -> None:
    discarded = DiscardedCandidate(_CANDIDATE, DiscardReason.UNAVAILABLE, Stage.SEARCH)
    assert discarded.scored is None


def test_motivo_de_filtro_con_puntuacion_se_rechaza() -> None:
    with pytest.raises(ValueError):
        DiscardedCandidate(
            _CANDIDATE, DiscardReason.UNAVAILABLE, Stage.SEARCH, scored=_SCORED
        )


def test_ocupado_con_puntuacion_es_valido() -> None:
    discarded = DiscardedCandidate(
        _CANDIDATE, DiscardReason.TAKEN_BY_OTHER_TRACK, Stage.SEARCH, scored=_SCORED
    )
    assert discarded.scored is _SCORED


def test_ocupado_sin_puntuacion_se_rechaza() -> None:
    with pytest.raises(ValueError):
        DiscardedCandidate(_CANDIDATE, DiscardReason.TAKEN_BY_OTHER_TRACK, Stage.SEARCH)
