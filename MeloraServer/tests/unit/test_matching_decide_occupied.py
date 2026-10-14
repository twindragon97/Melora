"""`decide`: el mejor elegible y la guarda del segundo candidato con ocupados.

ADR-0020 §4.1.3. Pura: los candidatos se construyen a mano, sin base ni red. Las
etiquetas distintas se fabrican en el titulo (`(Live)`), porque el filtro duro
que normalmente las separa no interviene aqui.
"""

from __future__ import annotations

import dataclasses

from melora.matching.models import (
    Band,
    DiscardedCandidate,
    DiscardReason,
    ResolutionState,
    ScoreBreakdown,
    ScoredCandidate,
    Stage,
)
from melora.matching.resolver import Ranking, decide
from melora.matching.settings import MatchingSettings
from melora.providers.catalog import ArtistRef, CandidateTrack

_SETTINGS = MatchingSettings()
_MARGIN = _SETTINGS.runner_up_margin
_STUDIO = "Walk On Water"
_LIVE = "Walk On Water (Live)"


def _scored(video_id: str, total: int, title: str = _STUDIO) -> ScoredCandidate:
    return ScoredCandidate(
        candidate=CandidateTrack(
            video_id=video_id, title=title, artists=(ArtistRef("Eminem"),)
        ),
        breakdown=ScoreBreakdown(title_core=total),
        band=Band.HIGH,
        stage=Stage.SEARCH,
    )


def _ranking(*items: ScoredCandidate) -> Ranking:
    """En el orden dado, con el `rank` que pondria el resolvedor."""
    ranked = tuple(
        dataclasses.replace(item, rank=position) for position, item in enumerate(items)
    )
    return Ranking(ranked=ranked, filtered=())


def _ids(items: tuple[ScoredCandidate, ...]) -> list[str]:
    return [item.candidate.video_id for item in items]


def test_sin_ocupados_decide_como_m11() -> None:
    ranking = _ranking(_scored("a", 90), _scored("b", 50))

    result = decide(ranking, _SETTINGS)

    assert result.state is ResolutionState.RESOLVED_AUTO
    assert result.chosen is not None and result.chosen.candidate.video_id == "a"
    assert _ids(result.alternatives) == ["b"]
    assert result.discarded == ()


def test_ocupado_pegado_por_encima_y_con_otras_etiquetas_no_es_automatica() -> None:
    ranking = _ranking(_scored("o", 90, _LIVE), _scored("b", 90 - _MARGIN, _STUDIO))

    result = decide(ranking, _SETTINGS, frozenset({"o"}))

    assert result.state is ResolutionState.NEEDS_CHOICE
    assert result.chosen is None
    assert _ids(result.alternatives) == ["b"]


def test_ocupado_por_encima_fuera_del_margen_es_automatica() -> None:
    ranking = _ranking(_scored("o", 90, _LIVE), _scored("b", 90 - _MARGIN - 1))

    result = decide(ranking, _SETTINGS, frozenset({"o"}))

    assert result.state is ResolutionState.RESOLVED_AUTO
    assert result.chosen is not None and result.chosen.candidate.video_id == "b"


def test_ocupado_pegado_con_las_mismas_etiquetas_no_duda() -> None:
    ranking = _ranking(_scored("o", 90), _scored("b", 89))

    result = decide(ranking, _SETTINGS, frozenset({"o"}))

    assert result.state is ResolutionState.RESOLVED_AUTO


def test_basta_un_ocupado_de_encima_con_duda_aunque_el_inmediato_no_la_tenga() -> None:
    """Todos los de encima cuentan, no solo el que esta justo antes."""
    ranking = _ranking(
        _scored("o1", 90, _LIVE),
        _scored("o2", 89, _STUDIO),
        _scored("b", 88, _STUDIO),
    )

    result = decide(ranking, _SETTINGS, frozenset({"o1", "o2"}))

    assert result.state is ResolutionState.NEEDS_CHOICE


def test_por_debajo_solo_cuenta_el_inmediato_siguiente() -> None:
    ranking = _ranking(
        _scored("b", 90),
        _scored("n1", 89),
        _scored("n2", 88, _LIVE),
    )

    result = decide(ranking, _SETTINGS)

    assert result.state is ResolutionState.RESOLVED_AUTO


def test_por_debajo_un_ocupado_inmediato_con_duda_tambien_cuenta() -> None:
    ranking = _ranking(_scored("b", 90), _scored("o", 89, _LIVE))

    result = decide(ranking, _SETTINGS, frozenset({"o"}))

    assert result.state is ResolutionState.NEEDS_CHOICE


def test_todos_ocupados_es_sin_candidatos_con_su_puntuacion() -> None:
    ranking = _ranking(_scored("a", 90), _scored("b", 70))

    result = decide(ranking, _SETTINGS, frozenset({"a", "b"}))

    assert result.state is ResolutionState.NO_CANDIDATES
    assert result.chosen is None and result.alternatives == ()
    assert [d.candidate.video_id for d in result.discarded] == ["a", "b"]
    assert all(d.reason is DiscardReason.TAKEN_BY_OTHER_TRACK for d in result.discarded)
    assert [d.scored.score for d in result.discarded if d.scored] == [90, 70]


def test_los_filtrados_por_un_filtro_no_entran_en_la_guarda_pero_se_conservan() -> None:
    filtered = DiscardedCandidate(
        candidate=CandidateTrack(video_id="f", title=_LIVE, artists=(ArtistRef("X"),)),
        reason=DiscardReason.TITLE_MISMATCH,
        stage=Stage.SEARCH,
    )
    ranking = dataclasses.replace(_ranking(_scored("a", 90)), filtered=(filtered,))

    result = decide(ranking, _SETTINGS)

    assert result.state is ResolutionState.RESOLVED_AUTO
    assert result.discarded == (filtered,)


def test_baseline_mode_no_tiene_guarda() -> None:
    ranking = _ranking(_scored("o", 90, _LIVE), _scored("b", 90, _STUDIO))
    settings = dataclasses.replace(_SETTINGS, baseline_mode=True)

    result = decide(ranking, settings, frozenset({"o"}))

    assert result.state is ResolutionState.RESOLVED_AUTO


def test_una_sola_candidata_no_tiene_guarda() -> None:
    result = decide(_ranking(_scored("a", 90)), _SETTINGS)

    assert result.state is ResolutionState.RESOLVED_AUTO


def test_recalculo_con_el_ocupado_nuevo_sobre_los_mismos_candidatos() -> None:
    """S4: el elegido choca, se decide otra vez con `occupied | {v}` sin proveedor."""
    ranking = _ranking(_scored("a", 90), _scored("b", 60), _scored("c", 50))
    first = decide(ranking, _SETTINGS)
    assert first.chosen is not None and first.chosen.candidate.video_id == "a"

    second = decide(ranking, _SETTINGS, frozenset() | {"a"})

    assert second.state is ResolutionState.RESOLVED_AUTO
    assert second.chosen is not None and second.chosen.candidate.video_id == "b"
    assert _ids(second.alternatives) == ["c"]
    assert [d.candidate.video_id for d in second.discarded] == ["a"]


def test_el_rank_es_la_posicion_en_ranked_con_los_ocupados_intercalados() -> None:
    ranking = _ranking(_scored("a", 90), _scored("o", 60), _scored("c", 30))

    result = decide(ranking, _SETTINGS, frozenset({"o"}))

    assert result.chosen is not None and result.chosen.rank == 0
    assert [alt.rank for alt in result.alternatives] == [2]
    assert [d.scored.rank for d in result.discarded if d.scored] == [1]


def test_con_ocupado_arriba_el_elegido_ya_no_es_rank_cero() -> None:
    ranking = _ranking(_scored("o", 90), _scored("b", 50))

    result = decide(ranking, _SETTINGS, frozenset({"o"}))

    assert result.chosen is not None and result.chosen.rank == 1
