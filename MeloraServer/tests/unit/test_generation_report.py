"""La línea de proveedores y el recuento de similares por proveedor del informe de generación."""

from __future__ import annotations

from melora.personalization.generation_report import GenerationReport, count_similar, render_generation_report
from melora.personalization.scoring import ProviderSimilar


def _report(providers: tuple[tuple[str, tuple[str, ...]], ...]) -> GenerationReport:
    return GenerationReport(
        daily_sizes=(10,),
        discovery_size=5,
        deep_cuts_size=5,
        demand="none",
        last_outcome="none",
        group_count=1,
        group_seed_sizes=(3,),
        unassigned_seeds=0,
        providers=providers,
        similar_candidates=4,
        similar_above_floor=2,
        fill_daily=0,
        fill_discovery=0,
        tag_tracks_used=0,
        resolved=0,
        rejected=0,
        no_match=0,
        no_duration=0,
        wanted=0,
        cached=0,
        cached_get_info=0,
        cached_tag=0,
        cached_null=0,
        quick_picks=0,
        because_you_played=0,
    )


def test_render_shows_the_providers_of_each_capability() -> None:
    lines = render_generation_report(
        _report(
            (
                ("similar_artists", ("lastfm", "listenbrainz")),
                ("artist_top_tracks", ("lastfm",)),
                ("artist_tags", ("listenbrainz",)),
                ("tag_tracks", ()),
            )
        )
    ).splitlines()

    assert "providers: similar lastfm,listenbrainz  top_tracks lastfm  tags listenbrainz  tag_tracks -" in lines


def test_render_shows_a_dash_when_no_provider_contributed() -> None:
    lines = render_generation_report(
        _report(
            (("similar_artists", ()), ("artist_top_tracks", ()), ("artist_tags", ()), ("tag_tracks", ()))
        )
    ).splitlines()

    assert "providers: similar -  top_tracks -  tags -  tag_tracks -" in lines


def test_a_neighbour_at_0_4_only_in_listenbrainz_is_not_above_its_floor() -> None:
    similar = ProviderSimilar(by_provider={"listenbrainz": {"seed": {"other": 0.4}}})

    assert count_similar({"seed"}, {"seed"}, similar) == (1, 0)


def test_a_neighbour_at_0_4_in_lastfm_is_above_its_floor() -> None:
    similar = ProviderSimilar(by_provider={"lastfm": {"seed": {"other": 0.4}}})

    assert count_similar({"seed"}, {"seed"}, similar) == (1, 1)


def test_the_union_counts_a_shared_neighbour_once_and_judges_each_provider_by_its_floor() -> None:
    similar = ProviderSimilar(
        by_provider={
            "lastfm": {"seed": {"shared": 0.1, "only_lastfm": 0.3}},
            "listenbrainz": {"seed": {"shared": 0.9, "only_lb": 0.4, "excluded": 0.9}},
        }
    )

    assert count_similar({"seed"}, {"seed", "excluded"}, similar) == (3, 2)
