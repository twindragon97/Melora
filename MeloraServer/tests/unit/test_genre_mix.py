"""Genre mix."""

from __future__ import annotations

from datetime import UTC, datetime

from melora.personalization.batch_plan import DAILY, DEEP_CUTS, DISCOVERY, plan_batch, seeded_ref
from melora.personalization.deep_cuts import TopTrack
from melora.personalization.genre_mix import select_genre_mix, select_genre_tags, track_overlap
from melora.personalization.graph_provider_access import LASTFM, LISTENBRAINZ
from melora.personalization.profile import Profile, Seed
from melora.personalization.tag_fill import ArtistTag, TagTrack
from melora.personalization.wanted_tags import wanted_tags

ARTIST = "artist"
GENRE = "genre"
SYSTEM = "system"
NOW = datetime(2026, 11, 5, tzinfo=UTC)


def _seed(key: str, weight: int = 10) -> Seed:
    return Seed(artist_key=key, name=key.upper(), weight=weight, can_expand=True)


def _profile(*seeds: Seed, known=(), familiarity=None) -> Profile:
    return Profile(seeds=seeds, known_tracks=frozenset(known), track_familiarity=familiarity or {})


def _tag(name: str, count: int = 100) -> ArtistTag:
    return ArtistTag(tag_key=name.lower(), count=count, tag_name=name)


def _tag_tracks(tag_key: str, count: int = 30, prefix: str = "x") -> dict[str, list[TagTrack]]:
    """`count` pistas de `count` artistas distintos: ningún tope por artista las recorta."""
    return {tag_key: [TagTrack(f"{prefix}{tag_key}{i}", "song", i + 1) for i in range(1, count + 1)]}


def _keys(candidates) -> list[str]:
    return [candidate.genre_key for candidate in candidates]


# --- selección de etiquetas (pasos 1 a 5) -------------------------------------------------


def test_a_tag_of_a_single_user_artist_is_not_a_genre_mix():
    profile = _profile(_seed("a1"), _seed("a2"), _seed("a3"))
    tags = {"a1": [_tag("Folk Metal"), _tag("Metal")], "a2": [_tag("Metal")], "a3": [_tag("Metal")]}
    assert _keys(select_genre_tags(profile, tags)) == ["metal"]


def test_two_tags_almost_equal_by_artists_leave_only_the_heavier_one():
    seeds = [_seed(f"a{i}") for i in range(1, 7)]
    profile = _profile(*seeds)
    # «symphonic metal» cubre 5 de los 6 artistas de «metal»: Jaccard 5/6 >= 0,6.
    tags = {f"a{i}": [_tag("Metal", 100), _tag("Symphonic Metal", 50)] for i in range(1, 6)}
    tags["a6"] = [_tag("Metal", 100)]
    assert _keys(select_genre_tags(profile, tags)) == ["metal"]


def test_two_tags_with_little_artist_overlap_both_stay():
    profile = _profile(*(_seed(f"a{i}") for i in range(1, 7)))
    tags = {f"a{i}": [_tag("Metal")] for i in range(1, 5)}
    for key in ("a3", "a4", "a5", "a6"):
        tags[key] = [*tags.get(key, []), _tag("Jazz")]
    # metal {1,2,3,4}, jazz {3,4,5,6}: Jaccard 2/6 < 0,6.
    assert set(_keys(select_genre_tags(profile, tags))) == {"metal", "jazz"}


def test_country_and_decade_tags_never_come_out():
    profile = _profile(_seed("a1"), _seed("a2"))
    tags = {key: [_tag("german", 500), _tag("80s", 500), _tag("seen live", 500), _tag("Rock", 10)] for key in ("a1", "a2")}
    assert _keys(select_genre_tags(profile, tags)) == ["rock"]


def test_the_score_is_count_times_the_seed_weight():
    profile = _profile(_seed("a1", 100), _seed("a2", 1), _seed("a3", 1), _seed("a4", 1))
    tags = {
        "a1": [_tag("Rock", 10), _tag("Jazz", 5)],
        "a2": [_tag("Rock", 10)],
        "a3": [_tag("Jazz", 5)],
        "a4": [_tag("Jazz", 5)],
    }
    # a1 pesa tanto que, con «rock» en a1 y a2 y «jazz» en a1, a3 y a4, rock (1010+10) supera a jazz (500+5+5).
    # Solape de semillas {a1,a2} frente a {a1,a3,a4}: Jaccard 1/4, así que las dos salen y rock va primero.
    assert [candidate.score for candidate in select_genre_tags(profile, tags)] == [1010, 510]


def test_the_title_uses_the_heaviest_visible_variant():
    profile = _profile(_seed("a1"), _seed("a2"), _seed("a3"))
    tags = {
        "a1": [ArtistTag("post-hardcore", 90, "Post-Hardcore")],
        "a2": [ArtistTag("post-hardcore", 80, "Post-Hardcore")],
        "a3": [ArtistTag("post hardcore", 10, "post hardcore")],
    }
    (candidate,) = select_genre_tags(profile, tags)
    assert candidate.name == "Post-Hardcore"
    assert candidate.tag_keys == ("post-hardcore", "post hardcore")


def test_genres_of_two_providers_are_interleaved_not_ranked_by_score():
    profile = _profile(*(_seed(f"a{i}") for i in range(1, 5)))
    tags = {
        "a1": [ArtistTag("pop", 100, "Pop", LASTFM)],
        "a2": [ArtistTag("pop", 100, "Pop", LASTFM)],
        "a3": [ArtistTag("rock", 500, "Rock", LISTENBRAINZ)],
        "a4": [ArtistTag("rock", 500, "Rock", LISTENBRAINZ)],
    }
    # pop puntúa 2000 y rock 10000, pero son escalas distintas: manda el orden fijo de proveedores.
    assert _keys(select_genre_tags(profile, tags)) == ["pop", "rock"]


def test_a_genre_in_both_providers_comes_out_once_with_the_union_of_tag_keys():
    profile = _profile(_seed("a1"), _seed("a2"))
    tags = {
        key: [
            ArtistTag("post-hardcore", 90, "Post-Hardcore", LASTFM),
            ArtistTag("post hardcore", 400, "post hardcore", LISTENBRAINZ),
        ]
        for key in ("a1", "a2")
    }
    (candidate,) = select_genre_tags(profile, tags)
    assert candidate.tag_keys == ("post-hardcore", "post hardcore")
    assert candidate.score == 1800  # la del primer proveedor, no una suma


# --- material ----------------------------------------------------------------------------


def test_the_material_is_half_known_from_the_seeds_with_the_tag_and_half_tag_top_tracks():
    known = [("a1", "k1"), ("a1", "k2"), ("a2", "k3"), ("a2", "k4"), ("zz", "other")]
    profile = _profile(_seed("a1"), _seed("a2"), known=known, familiarity={("a1", "k1"): 9})
    (candidate,) = select_genre_tags(profile, {"a1": [_tag("Rock")], "a2": [_tag("Rock")]})
    mix = select_genre_mix(profile, candidate, _tag_tracks("rock"), target=8)
    assert len(mix) == 8
    assert {track for track in mix if track in profile.known_tracks} == set(known[:4])
    assert mix[0] == ("a1", "k1")  # las conocidas, por familiaridad
    assert [track in profile.known_tracks for track in mix] == [True, False] * 4  # alternadas


def test_a_known_track_of_an_artist_without_the_tag_is_not_material():
    profile = _profile(_seed("a1"), _seed("a2"), _seed("a3"), known=[("a3", "k")])
    (candidate,) = select_genre_tags(profile, {"a1": [_tag("Rock")], "a2": [_tag("Rock")], "a3": [_tag("Jazz")]})
    assert ("a3", "k") not in select_genre_mix(profile, candidate, _tag_tracks("rock"), target=6)


def test_at_most_two_tracks_per_artist_across_known_and_tag_material():
    known = [("a1", f"k{i}") for i in range(5)]
    profile = _profile(_seed("a1"), _seed("a2"), known=known)
    (candidate,) = select_genre_tags(profile, {"a1": [_tag("Rock")], "a2": [_tag("Rock")]})
    tag_tracks = {"rock": [TagTrack("a1", f"n{i}", i + 1) for i in range(1, 6)] + [TagTrack("b", "s", 9)]}
    mix = select_genre_mix(profile, candidate, tag_tracks, target=10)
    assert [track[0] for track in mix].count("a1") == 2


def test_the_material_needs_no_tag_cache_to_exist():
    profile = _profile(_seed("a1"), _seed("a2"), known=[("a1", "k1"), ("a2", "k2")])
    (candidate,) = select_genre_tags(profile, {"a1": [_tag("Rock")], "a2": [_tag("Rock")]})
    assert set(select_genre_mix(profile, candidate, {}, target=6)) == {("a1", "k1"), ("a2", "k2")}


def test_track_overlap_is_the_common_fraction_of_the_shorter_mix():
    first = [("a", "1"), ("a", "2"), ("a", "3"), ("a", "4")]
    assert track_overlap(first, [("a", "1"), ("a", "2")]) == 1.0
    assert track_overlap(first, [("a", "1"), ("b", "x"), ("b", "y"), ("b", "z")]) == 0.25
    assert track_overlap(first, []) == 0.0


# --- la tanda ----------------------------------------------------------------


def _genre_world(genres: int):
    """`genres` géneros disjuntos de dos artistas cada uno; el género i pesa más cuanto menor es i."""
    seeds = [_seed(f"g{g}a{n}", 100 - g) for g in range(genres) for n in (1, 2)]
    names = ["Rock", "Jazz", "Blues", "Folk", "Punk", "Techno", "Reggae"]
    tags = {f"g{g}a{n}": [_tag(names[g])] for g in range(genres) for n in (1, 2)}
    tag_tracks: dict[str, list[TagTrack]] = {}
    for g in range(genres):
        tag_tracks |= _tag_tracks(names[g].lower(), prefix=f"p{g}")
    return _profile(*seeds), tags, tag_tracks


def _plan(profile, artist_tags, tag_tracks, similar=None, top=None, **kwargs):
    return plan_batch(
        profile, similar or {}, top or {}, set(), recent_tracks={}, recent_artists=frozenset(),
        published_tracks={}, artist_tags=artist_tags, tag_tracks=tag_tracks, **kwargs,
    )


def _genre_mixes(plan):
    return [mix for mix in plan if mix.ref[0] == GENRE]


def test_the_cap_is_three_genre_mixes_by_default():
    profile, tags, tag_tracks = _genre_world(5)
    mixes = _genre_mixes(_plan(profile, tags, tag_tracks))
    assert [mix.ref for mix in mixes] == [seeded_ref(GENRE, SYSTEM, key) for key in ("rock", "jazz", "blues")]
    assert [mix.presentation.display_order for mix in mixes] == [0, 1, 2]


def test_the_cap_is_configurable_up_to_six():
    profile, tags, tag_tracks = _genre_world(7)
    assert len(_genre_mixes(_plan(profile, tags, tag_tracks, genre_mix_max=5))) == 5
    assert len(_genre_mixes(_plan(profile, tags, tag_tracks, genre_mix_max=50))) == 6
    assert _genre_mixes(_plan(profile, tags, tag_tracks, genre_mix_max=0)) == []


def test_the_presentation_carries_the_visible_title_the_tag_seed_and_its_order():
    profile, tags, tag_tracks = _genre_world(1)
    (mix,) = _genre_mixes(_plan(profile, tags, tag_tracks))
    assert mix.ref == seeded_ref(GENRE, SYSTEM, "rock")
    assert (mix.presentation.title, mix.presentation.seed_kind, mix.presentation.seed_name) == (
        "Rock Mix", "tag", "Rock",
    )
    assert mix.tag_keys == ("rock",)


def test_genre_comes_after_artist_and_after_the_classic_mixes():
    seeds = [_seed("a1", 90), _seed("a2", 80)]
    profile = _profile(*seeds)
    tags = {"a1": [_tag("Rock")], "a2": [_tag("Rock")]}
    similar = {key: {f"{key}-s{i}": 0.5 for i in range(6)} for key in ("a1", "a2")}
    top = {key: tuple(TopTrack(f"t{i}", f"t{i}", i) for i in range(1, 20)) for key in ("a1", "a2")}
    plan = _plan(profile, tags, _tag_tracks("rock"), similar=similar, top=top, artist_mix_max=1)
    kinds = [mix.ref[0] for mix in plan]
    assert kinds[-1] == GENRE
    assert ARTIST in kinds
    assert kinds.index(ARTIST) < kinds.index(GENRE)
    assert {DAILY, DISCOVERY, DEEP_CUTS} <= set(kinds[: kinds.index(ARTIST)])


def test_two_genres_with_the_same_material_leave_one_and_the_next_tag_takes_its_place():
    profile, tags, _ = _genre_world(3)
    # Rock y Jazz comparten las mismas 30 pistas de etiqueta; Blues tiene las suyas.
    shared = _tag_tracks("rock", prefix="same")["rock"]
    tag_tracks = {"rock": shared, "jazz": list(shared), **_tag_tracks("blues", prefix="own")}
    mixes = _genre_mixes(_plan(profile, tags, tag_tracks, genre_mix_max=2))
    assert [mix.ref[3] for mix in mixes] == ["rock", "blues"]
    assert [mix.presentation.display_order for mix in mixes] == [0, 1]


def test_two_genre_mixes_share_at_most_one_track_even_with_overlapping_material():
    profile, tags, _ = _genre_world(2)
    first = _tag_tracks("rock", prefix="same")["rock"]
    # Jazz repite 10 de 30 pistas de Rock (solape 0,33 < 0,4): salen los dos pero sólo con 1 común.
    tag_tracks = {"rock": first, "jazz": first[:10] + _tag_tracks("jazz", count=20, prefix="own")["jazz"]}
    rock, jazz = _genre_mixes(_plan(profile, tags, tag_tracks))
    assert len(set(rock.candidates) & set(jazz.candidates)) <= 1


def test_no_artist_tags_means_no_genre_mix():
    profile = _profile(_seed("a1"), _seed("a2"))
    assert _genre_mixes(_plan(profile, {}, {})) == []


# --- demanda de Last.fm -----------------------------------------------------


def test_wanted_tags_asks_for_the_genre_tags_even_without_needs_fill():
    profile, tags, tag_tracks = _genre_world(1)
    planned = _plan(profile, tags, tag_tracks)
    result = wanted_tags(profile, planned, set(), tags, {}, now=NOW, current_version=1)
    assert result == (("rock", "Rock"),)
