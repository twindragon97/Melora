"""Identidad por semilla, familias de solape y presentación del mix (M23c S2, m23c §2.1, §4.6, §4.7)."""

from __future__ import annotations

import pytest

from melora.personalization.batch_plan import (
    CROSS_FAMILY_MAX_SHARED,
    DAILY,
    DEEP_CUTS,
    DISCOVERY,
    family_of,
    limit_cross_family_overlap,
    overlap_sets,
    plan_batch,
    seed_of,
    seeded_ref,
)
from melora.personalization.deep_cuts import TopTrack
from melora.personalization.mix_models import MixKind, MixOrigin
from melora.personalization.mix_publisher_store import (
    MAX_TITLE_LENGTH,
    MixPresentation,
    _resolve_presentation,
    default_title,
)
from melora.personalization.profile import Profile, Seed

ARTIST_MIX = seeded_ref(MixKind.ARTIST.value, MixOrigin.SYSTEM.value, "ac-dc")
OTHER_ARTIST_MIX = seeded_ref(MixKind.ARTIST.value, MixOrigin.SYSTEM.value, "queen")
GENRE_MIX = seeded_ref(MixKind.GENRE.value, MixOrigin.SYSTEM.value, "power metal")
ON_DEMAND_RADIO = seeded_ref(MixKind.RADIO.value, MixOrigin.ON_DEMAND.value, "ac-dc")


def _keys(prefix: str, count: int) -> list[tuple[str, str]]:
    return [(prefix, f"t{n}") for n in range(count)]


def test_los_antiguos_conservan_la_identidad_de_dos_elementos_y_los_sembrados_llevan_la_semilla() -> None:
    assert seed_of((DAILY, 1)) is None
    assert ARTIST_MIX == ("artist", 0, "system", "ac-dc")
    assert seed_of(ARTIST_MIX) == ("system", "ac-dc")
    assert ARTIST_MIX != OTHER_ARTIST_MIX


def test_familias_del_solape() -> None:
    assert {family_of((DAILY, 1)), family_of((DISCOVERY, 0)), family_of((DEEP_CUTS, 0))} == {"classic"}
    assert family_of(ARTIST_MIX) == family_of(OTHER_ARTIST_MIX) == "artist"
    assert family_of(GENRE_MIX) == "genre"
    assert family_of(seeded_ref("radio", "system", "ac-dc")) == "radio"
    assert family_of(ON_DEMAND_RADIO) is None


def test_overlap_sets_separa_misma_familia_de_otras_y_salta_el_propio_mix_y_la_radio_on_demand() -> None:
    assigned = {(DAILY, 1): _keys("a", 2)}
    published = {
        (DISCOVERY, 0): _keys("b", 2),
        ARTIST_MIX: _keys("c", 2),
        (DAILY, 2): _keys("own", 1),
        ON_DEMAND_RADIO: _keys("d", 2),
    }

    same, other = overlap_sets((DAILY, 2), assigned, published)

    assert same == frozenset(_keys("a", 2) + _keys("b", 2))
    assert other == frozenset(_keys("c", 2))
    assert overlap_sets(ON_DEMAND_RADIO, assigned, published) == (frozenset(), frozenset())


def test_limit_cross_family_overlap_deja_pasar_hasta_el_tope_en_orden() -> None:
    candidates = _keys("x", 10)
    in_other_family = set(candidates[:8])

    kept = limit_cross_family_overlap(candidates, in_other_family, 5)

    assert kept == tuple(candidates[:5] + candidates[8:])


def _tracks(count: int = 30) -> list[TopTrack]:
    return [TopTrack(title=f"T{rank}", title_key=f"t{rank}", rank=rank) for rank in range(1, count + 1)]


def _plan(published: dict) -> dict:
    similars = {f"s{i}": 0.5 for i in range(6)}
    graph = {"r1": dict(similars), "r2": dict(similars)}
    seeds = (Seed(artist_key="r1", name="r1", weight=50, can_expand=True),
             Seed(artist_key="r2", name="r2", weight=40, can_expand=True))
    profile = Profile(seeds=seeds, known_tracks=frozenset(), track_familiarity={})
    top = {key: _tracks() for key in ("r1", "r2", *similars)}
    plan = plan_batch(profile, graph, top, {"r1", "r2"}, recent_tracks={}, recent_artists=frozenset(),
                      published_tracks=published)
    return {mix.ref: mix.candidates for mix in plan}


def test_el_solape_con_otra_familia_se_limita_a_cinco_y_no_a_uno() -> None:
    free = _plan({})[(DAILY, 1)]
    published_elsewhere = {ARTIST_MIX: frozenset(free[:10])}

    capped = _plan(published_elsewhere)[(DAILY, 1)]

    assert CROSS_FAMILY_MAX_SHARED == 5
    assert len(set(capped) & set(free[:10])) == CROSS_FAMILY_MAX_SHARED


def test_el_solape_dentro_de_la_familia_sigue_siendo_uno() -> None:
    free = _plan({})[(DAILY, 1)]
    published_in_family = {(DEEP_CUTS, 0): frozenset(free[:10])}

    replanned = _plan(published_in_family)

    assert len(set(replanned[(DAILY, 1)]) & published_in_family[(DEEP_CUTS, 0)]) <= 1


def test_los_titulos_de_los_antiguos_son_los_del_cliente() -> None:
    assert default_title("daily", 3) == "Daily Mix 3"
    assert default_title("discovery", 0) == "Discovery Mix"
    assert default_title("deep_cuts", 0) == "Deep Cuts"


def test_presentacion_de_un_antiguo_se_completa_sola_y_la_de_un_sembrado_se_exige() -> None:
    assert _resolve_presentation((DAILY, 2), None) == MixPresentation("Daily Mix 2", 0)
    with pytest.raises(ValueError):
        _resolve_presentation(ARTIST_MIX, None)
    with pytest.raises(ValueError):
        _resolve_presentation(ARTIST_MIX, MixPresentation(title="AC/DC Mix", seed_kind="artist"))
    shown = _resolve_presentation(
        ARTIST_MIX, MixPresentation(title="x" * 300, display_order=2, seed_kind="artist", seed_name="AC/DC")
    )
    assert len(shown.title) == MAX_TITLE_LENGTH and shown.display_order == 2 and shown.seed_name == "AC/DC"
