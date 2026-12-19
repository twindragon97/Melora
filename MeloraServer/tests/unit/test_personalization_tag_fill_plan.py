"""Relleno por etiquetas dentro del turno, con dobles en memoria."""

from __future__ import annotations

import uuid

import pytest

from melora.personalization import generation_turn
from melora.personalization.batch_plan import DAILY, DEEP_CUTS, DISCOVERY, PlannedMix
from melora.personalization.candidate_memory import Seconds
from melora.personalization.generation_snapshot_store import GenerationSnapshot
from melora.personalization.graph_provider_access import (
    ARTIST_TAGS,
    GRAPH_CAPABILITIES,
    GRAPH_PROVIDERS,
    TAG_TRACKS,
    TRACK_DURATION,
)
from melora.personalization.profile import Profile, Seed
from melora.personalization.tag_fill import TAG_FILL_UP_TO, ArtistTag, TagTrack
from melora.personalization.tag_fill_plan import add_tag_fill
from melora.personalization.turn_logic import assemble_mix_tracks

SEED = Seed("seed", "Seed", 10, True)


class FakeTagStore:
    def __init__(self, artists: int = 30, per_artist: int = 1) -> None:
        self.calls: list[str] = []
        self.readable: dict[str, tuple[str, ...]] = {}
        self._keys = [(f"fa{n}", f"ft{m}") for n in range(artists) for m in range(per_artist)]

    async def artist_tags(self, artist_keys, *, readable):
        self.calls.append("artist_tags")
        self.readable["artist_tags"] = tuple(readable)
        return {"seed": [ArtistTag("rock", 100, "rock")]}

    async def tag_top_tracks(self, tag_keys, *, readable):
        self.calls.append("tag_top_tracks")
        self.readable["tag_tracks"] = tuple(readable)
        tracks = {"rock": [TagTrack(a, t, rank) for rank, (a, t) in enumerate(self._keys, start=1)]}
        return tracks, {key: (f"Artist {key[0]}", f"Title {key[1]}") for key in self._keys}


class FakeMemory:
    def __init__(self) -> None:
        self.duration_calls: list[tuple[tuple[str, ...], dict]] = []

    async def decided(self, keys):
        return {}

    async def exact_catalog_matches(self, keys):
        return {}

    async def durations(self, keys, *, readable, preferred=None):
        self.duration_calls.append((readable, dict(preferred or {})))
        return {key: Seconds(200) for key in keys}


def normal_keys(count: int) -> tuple[tuple[str, str], ...]:
    return tuple((f"n{n}", "t") for n in range(count))


def snapshot(excluded: frozenset[str] = frozenset(), **overrides) -> GenerationSnapshot:
    return GenerationSnapshot(
        similar={}, top_tracks={}, discovery_excluded=excluded, recent_tracks={}, recent_artists=frozenset(),
        published_tracks={}, progress={}, artist_names={}, signal_names={}, **overrides,
    )


async def test_both_tag_reads_use_the_providers_readable_in_the_snapshot() -> None:
    store = FakeTagStore()
    keys = normal_keys(3)
    readable = {capability: GRAPH_PROVIDERS for capability in GRAPH_CAPABILITIES}
    readable[ARTIST_TAGS] = ("listenbrainz",)
    readable[TAG_TRACKS] = ("lastfm",)

    await add_tag_fill(
        (PlannedMix((DAILY, 1), keys, ("seed",)),),
        profile=Profile((SEED,), frozenset(), {}),
        snapshot=snapshot(readable=readable),
        tag_store=store,
        memory_store=FakeMemory(),
        memory={},
        catalog={key: uuid.uuid4() for key in keys},
        durations={},
        decided=set(keys),
    )

    assert store.readable == {"artist_tags": ("listenbrainz",), "tag_tracks": ("lastfm",)}


async def test_fill_durations_read_the_readable_providers_and_prefer_the_one_that_listed_the_track() -> None:
    memory = FakeMemory()
    keys = normal_keys(3)
    readable = {capability: GRAPH_PROVIDERS for capability in GRAPH_CAPABILITIES}
    readable[TRACK_DURATION] = ("listenbrainz",)

    await add_tag_fill(
        (PlannedMix((DAILY, 1), keys, ("seed",)),),
        profile=Profile((SEED,), frozenset(), {}),
        snapshot=snapshot(readable=readable),
        tag_store=FakeTagStore(artists=2),
        memory_store=memory,
        memory={},
        catalog={key: uuid.uuid4() for key in keys},
        durations={},
        decided=set(keys),
    )

    [(provider_list, preferred)] = memory.duration_calls
    assert provider_list == ("listenbrainz",)
    assert preferred == {("fa0", "ft0"): "lastfm", ("fa1", "ft0"): "lastfm"}


async def fill_of(ref, normals, *, store=None, excluded=frozenset(), known=frozenset()):
    keys = normal_keys(normals)
    mix = PlannedMix(ref, keys, ("seed",) if ref[0] == DAILY else ())
    catalog = {key: uuid.uuid4() for key in keys}
    result = await add_tag_fill(
        (mix,),
        profile=Profile((SEED,), known, {}),
        snapshot=snapshot(excluded),
        tag_store=store or FakeTagStore(),
        memory_store=FakeMemory(),
        memory={},
        catalog=catalog,
        durations={},
        decided=set(keys),
    )
    return result


def assembled_count(result) -> int:
    resolved = {key: uuid.uuid4() for mix in result.planned for key in mix.fill_candidates}
    tracks = assemble_mix_tracks(result.planned, result.memory, result.catalog, resolved)
    return len(tracks[result.planned[0].ref])


async def test_daily_with_five_normals_reaches_twelve_and_no_more() -> None:
    result = await fill_of((DAILY, 1), 5)

    (mix,) = result.planned
    assert mix.fill_candidates  # hay relleno
    assert len(mix.fill_candidates) > TAG_FILL_UP_TO - 5  # con holgura, porque algunas no resolverán
    assert assembled_count(result) == TAG_FILL_UP_TO
    assert set(mix.fill_candidates) <= set(result.names)  # se podrán buscar


async def test_mix_with_twelve_normals_gets_no_fill_and_reads_no_rows() -> None:
    store = FakeTagStore()

    result = await fill_of((DAILY, 1), 12, store=store)

    assert result.planned[0].fill_candidates == ()
    assert store.calls == []


async def test_discovery_never_takes_known_artists() -> None:
    result = await fill_of((DISCOVERY, 0), 3, excluded=frozenset({"fa0", "fa1", "fa2"}))

    fill = result.planned[0].fill_candidates
    assert fill and not {artist for artist, _ in fill} & {"fa0", "fa1", "fa2"}


async def test_deep_cuts_never_gets_fill() -> None:
    store = FakeTagStore()

    result = await fill_of((DEEP_CUTS, 0), 3, store=store)

    assert result.planned[0].fill_candidates == ()
    assert store.calls == []


async def test_fill_may_add_an_artist_whose_normal_candidates_were_rejected() -> None:
    """El tope por artista cuenta lo resuelto del mix, no los 40 candidatos."""
    rejected = tuple(("fa0", f"rejected{n}") for n in range(4))  # sin catalogo ni memoria: no resueltos
    resolved_keys = normal_keys(3)
    mix = PlannedMix((DAILY, 1), (*resolved_keys, *rejected), ("seed",))
    result = await add_tag_fill(
        (mix,),
        profile=Profile((SEED,), frozenset(), {}),
        snapshot=snapshot(),
        tag_store=FakeTagStore(artists=3),
        memory_store=FakeMemory(),
        memory={},
        catalog={key: uuid.uuid4() for key in resolved_keys},
        durations={},
        decided={*resolved_keys, *rejected},
    )

    assert ("fa0", "ft0") in result.planned[0].fill_candidates


async def test_assembly_caps_total_at_twelve_even_with_oversized_fill() -> None:
    mix = PlannedMix((DAILY, 1), normal_keys(5), (), fill_candidates=tuple((f"x{n}", "t") for n in range(40)))
    resolved = {key: uuid.uuid4() for key in (*mix.candidates, *mix.fill_candidates)}

    (tracks,) = assemble_mix_tracks((mix,), {}, {}, resolved).values()

    assert len(tracks) == TAG_FILL_UP_TO


async def test_assembly_adds_no_fill_to_a_mix_with_twelve_normals() -> None:
    mix = PlannedMix((DAILY, 1), normal_keys(14), (), fill_candidates=(("x", "t"),))
    resolved = {key: uuid.uuid4() for key in (*mix.candidates, *mix.fill_candidates)}

    (tracks,) = assemble_mix_tracks((mix,), {}, {}, resolved).values()

    assert len(tracks) == 14 and resolved[("x", "t")] not in tracks


async def test_without_flag_prepare_turn_reads_nothing_about_tags(monkeypatch: pytest.MonkeyPatch) -> None:
    keys = normal_keys(5)
    monkeypatch.setattr(generation_turn, "plan_batch", lambda *a, **k: (PlannedMix((DAILY, 1), keys, ("seed",)),))
    store = FakeTagStore()

    class Profiles:
        async def read_use_listening_history(self, user_id):
            return True

        async def load_profile(self, user_id):
            return Profile((SEED,), frozenset(), {})

    class Snapshots:
        async def load(self, user_id, profile, *, use_listening_history):
            return snapshot()

    inputs = await generation_turn.prepare_turn(
        uuid.uuid4(), profile_store=Profiles(), snapshot_store=Snapshots(), memory_store=FakeMemory(),
        tag_store=store, tag_fill=False,
    )

    assert store.calls == [] and inputs.planned[0].fill_candidates == ()
