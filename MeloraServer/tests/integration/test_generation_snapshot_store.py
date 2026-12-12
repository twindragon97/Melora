"""`PostgresGenerationSnapshotStore` contra PostgreSQL real. Rol del worker; el propietario siembra."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from melora.catalog.normalization import normalize_title
from melora.personalization.batch_plan import DAILY, DEEP_CUTS, DISCOVERY
from melora.personalization.deep_cuts import TopTrack
from melora.personalization.generation_snapshot_store import PostgresGenerationSnapshotStore
from melora.personalization.graph_provider_access import GRAPH_CAPABILITIES
from melora.personalization.profile_store import PostgresProfileStore
from tests.integration.test_readiness_evaluator import E, e  # noqa: F401  (fixture `e`)

DUE = datetime(2030, 1, 1, tzinfo=timezone.utc)


async def similar(e: E, key: str, other: str, match: float = 0.9) -> None:
    await e.x(
        "INSERT INTO graph_similar_artist (artist_key, similar_key, similar_name, match) VALUES (:k, :s, :s, :m)",
        k=key,
        s=other,
        m=match,
    )


async def top_track(e: E, key: str, title: str, rank: int) -> None:
    await e.x(
        "INSERT INTO graph_artist_top_track (artist_key, title_key, title, rank) VALUES (:k, :t, :title, :r)",
        k=key,
        t=normalize_title(title),
        title=title,
        r=rank,
    )


async def mix(e: E, user_id, kind: str, slot: int, generation: int, *, filling: bool = False) -> uuid.UUID:
    mix_id = uuid.uuid4()
    await e.x(
        "INSERT INTO mix (id, user_id, kind, slot, current_generation, generated_at, is_filling, next_due_at) "
        "VALUES (:id, :u, :k, :s, :g, now(), :f, :d)",
        id=mix_id,
        u=user_id,
        k=kind,
        s=slot,
        g=generation,
        f=filling,
        d=DUE,
    )
    return mix_id


async def item(e: E, mix_id: uuid.UUID, generation: int, position: int, track_id: uuid.UUID) -> None:
    await e.x(
        "INSERT INTO mix_item (mix_id, generation, position, track_id) VALUES (:m, :g, :p, :t)",
        m=mix_id,
        g=generation,
        p=position,
        t=track_id,
    )


async def load(e: E, guard, *, use_history: bool = True, lastfm_key_configured: bool = True):
    profile = await PostgresProfileStore(e.worker).load_profile(guard.user_id)
    return await PostgresGenerationSnapshotStore(e.worker, lastfm_key_configured=lastfm_key_configured).load(
        guard.user_id, profile, use_listening_history=use_history
    )


async def seed_album_radio(e: E, g, tracks: list[uuid.UUID], artist: uuid.UUID) -> uuid.UUID:
    """Un álbum con `tracks` por posición y una radio `on_demand` pedida desde él. Devuelve el `album_id`."""
    album_id = uuid.uuid4()
    await e.x(
        "INSERT INTO album (id, title, title_normalized, primary_artist_id, release_date, release_type, edition, "
        "total_tracks, normalizer_version, created_at) VALUES (:id, 'Disco', 'disco', :a, NULL, 'album', 'standard', "
        ":n, 1, now())",
        id=album_id, a=artist, n=len(tracks),
    )
    for number, track_id in enumerate(tracks, start=1):
        await e.x(
            "INSERT INTO album_track (album_id, track_id, disc_no, track_no) VALUES (:al, :t, 1, :n)",
            al=album_id, t=track_id, n=number,
        )
    await e.x(
        "INSERT INTO mix (id, user_id, kind, slot, current_generation, generated_at, is_filling, next_due_at, "
        "title, seed_kind, seed_key, seed_name, origin, entry_kind, entry_ref, last_requested_at) "
        "VALUES (:i, :u, 'radio', 0, 1, now(), true, now() + interval '1 day', 'Radio', 'artist', :k, 'Band', "
        "'on_demand', 'album', :ref, now())",
        i=uuid.uuid4(), u=g.user_id, k=e.key("Band"), ref=album_id,
    )
    return album_id


async def test_album_radio_entry_is_the_most_listened_track_of_the_album_by_this_user(e: E) -> None:
    g, other = await e.user(), await e.user()
    artist = await e.artist(e.name("Band"))
    tracks = [await e.track(artist, f"Pista {n}") for n in range(1, 4)]
    album_id = await seed_album_radio(e, g, tracks, artist)
    try:
        await e.listens(g, tracks[1], 2)
        await e.listens(g, tracks[2], 1)
        await e.listens(other, tracks[2], 9)  # las escuchas de otro usuario no cuentan

        snapshot = await load(e, g)

        assert [radio.entry_key for radio in snapshot.on_demand_radios] == [(e.key("Band"), normalize_title("Pista 2"))]
    finally:
        await e.x("DELETE FROM album WHERE id = :id", id=album_id)


async def test_album_radio_entry_is_the_first_track_without_listens_or_with_history_off(e: E) -> None:
    g = await e.user()
    artist = await e.artist(e.name("Band"))
    tracks = [await e.track(artist, f"Pista {n}") for n in range(1, 4)]
    album_id = await seed_album_radio(e, g, tracks, artist)
    first = [(e.key("Band"), normalize_title("Pista 1"))]
    try:
        assert [radio.entry_key for radio in (await load(e, g)).on_demand_radios] == first  # sin escuchas

        await e.listens(g, tracks[2], 5)
        snapshot = await load(e, g, use_history=False)  # con escuchas, pero el historial apagado

        assert [radio.entry_key for radio in snapshot.on_demand_radios] == first
    finally:
        await e.x("DELETE FROM album WHERE id = :id", id=album_id)


async def test_similar_only_of_seeds_and_top_tracks_of_seeds_and_pool(e: E) -> None:
    g = await e.user()
    seed, pool, followed, stranger = e.key("Seed"), e.key("Pool"), e.key("Followed"), e.key("Stranger")
    weak = e.key("Weak")
    await e.put_signals(g, [("top_artist", "overall", seed, "", 100)])
    for key in (seed, pool, followed, stranger, weak):
        await e.graph(key, similars=0, tags=0)
    await similar(e, seed, pool)
    await similar(e, seed, followed)
    await similar(e, seed, weak, 0.01)  # bajo el suelo: fuera del pool
    await similar(e, stranger, e.key("Elsewhere"))
    await e.follow_external(g, e.name("Followed"))
    await top_track(e, seed, "Seed Song", 1)
    await top_track(e, pool, "Pool Song", 2)
    await top_track(e, pool, "Pool Hit", 1)
    await top_track(e, followed, "Followed Song", 1)  # seguido: es semilla, así que sus pistas se cargan
    await top_track(e, weak, "Weak Song", 1)
    await top_track(e, stranger, "Stranger Song", 1)

    snapshot = await load(e, g)

    lastfm_graph = snapshot.similar.by_provider["lastfm"]
    assert set(lastfm_graph) == {seed}
    assert lastfm_graph[seed] == {pool: 0.9, followed: 0.9, weak: 0.01}
    assert followed in snapshot.discovery_excluded and pool not in snapshot.discovery_excluded
    assert set(snapshot.top_tracks) == {seed, followed, pool}
    assert snapshot.top_tracks[pool] == (
        TopTrack("Pool Hit", normalize_title("Pool Hit"), 1),
        TopTrack("Pool Song", normalize_title("Pool Song"), 2),
    )
    assert snapshot.discovery_pool == ((pool, pool),)  # clave y nombre con los que Last.fm listó al artista


async def test_published_and_recent_by_generation_as_track_keys(e: E) -> None:
    g = await e.user()
    artist = await e.artist(e.name("Band"))
    tracks = {n: await e.track(artist, f"Song {n}") for n in range(4)}
    key = lambda n: (e.key("Band"), normalize_title(f"Song {n}"))  # noqa: E731
    daily = await mix(e, g.user_id, DAILY, 1, 3)
    discovery = await mix(e, g.user_id, DISCOVERY, 0, 1)
    await item(e, daily, 1, 0, tracks[0])  # demasiado antigua
    await item(e, daily, 2, 0, tracks[1])
    await item(e, daily, 3, 0, tracks[2])
    await item(e, discovery, 1, 0, tracks[3])

    snapshot = await load(e, g)

    assert snapshot.published_tracks[(DAILY, 1)] == {key(2)}
    assert snapshot.recent_tracks[(DAILY, 1)] == {key(1), key(2)}
    assert snapshot.recent_tracks[(DISCOVERY, 0)] == {key(3)}
    assert snapshot.recent_artists == {e.key("Band")}
    assert (DEEP_CUTS, 0) not in snapshot.progress


async def test_progress_published_and_filled(e: E) -> None:
    g = await e.user()
    artist = await e.artist(e.name("Band"))
    first, second = await e.track(artist, "Uno"), await e.track(artist, "Dos")
    filling = await mix(e, g.user_id, DAILY, 1, 1, filling=True)
    regenerating = await mix(e, g.user_id, DISCOVERY, 0, 2)
    await item(e, filling, 1, 0, first)
    await item(e, filling, 1, 1, second)
    await item(e, regenerating, 2, 0, first)

    snapshot = await load(e, g)

    assert (snapshot.progress[(DAILY, 1)].published, snapshot.progress[(DAILY, 1)].filled) == (True, 2)
    assert snapshot.progress[(DISCOVERY, 0)].filled == 0  # no está en llenado: la tanda nueva va aparte
    assert snapshot.progress[(DISCOVERY, 0)].due_at == DUE
    assert (DEEP_CUTS, 0) not in snapshot.progress


async def test_two_users_do_not_mix(e: E) -> None:
    first, second = await e.user(), await e.user()
    artist = await e.artist(e.name("Band"))
    track = await e.track(artist, "Solo")
    theirs = await mix(e, second.user_id, DAILY, 1, 1)
    await item(e, theirs, 1, 0, track)
    await e.put_signals(second, [("top_artist", "overall", e.key("Band"), "", 100)])

    snapshot = await load(e, first)

    assert snapshot.published_tracks == {} and snapshot.recent_tracks == {} and snapshot.progress == {}
    assert snapshot.discovery_excluded == frozenset()


async def test_names_for_known_tracks_and_for_cached_artists(e: E) -> None:
    g = await e.user()
    other = await e.user()
    seed = e.key("Seed")
    await e.put_signals(g, [("top_artist", "overall", seed, "", 100)])
    await e.graph(seed, similars=0, tags=0)
    await top_track(e, seed, "Seed Song", 1)
    rows = [
        (g, "top_track", "overall", e.key("Known"), "top song", "Known Artist", "Top Song"),
        (g, "loved", "", e.key("Known"), "loved song", "Known Artist", "Loved Song"),
        (g, "recent_track", "", e.key("Known"), "recent song", "Known Artist", "Recent Song"),
        (g, "top_track", "overall", e.key("Known"), "no title", "Known Artist", None),  # sin título: fuera
        (other, "loved", "", e.key("Known"), "theirs", "Their Artist", "Their Song"),  # de otro usuario
    ]
    for owner, kind, period, artist_key, title_key, artist_name, title in rows:
        await e.x(
            "INSERT INTO personalization_signal (user_id, kind, period, artist_key, title_key, artist_name, title, "
            "seen_pass, normalizer_version) VALUES (:u, :kind, :period, :a, :t, :an, :title, 0, 1)",
            u=owner.user_id, kind=kind, period=period, a=artist_key, t=title_key, an=artist_name, title=title,
        )

    snapshot = await load(e, g)

    known = e.key("Known")
    assert snapshot.signal_names == {
        (known, "top song"): ("Known Artist", "Top Song"),
        (known, "loved song"): ("Known Artist", "Loved Song"),
        (known, "recent song"): ("Known Artist", "Recent Song"),
    }
    assert snapshot.artist_names == {seed: seed}


async def test_progress_full_is_read_from_is_filling(e: E) -> None:
    g = await e.user()
    await mix(e, g.user_id, DAILY, 1, 1, filling=False)
    await mix(e, g.user_id, DAILY, 2, 1, filling=True)

    snapshot = await load(e, g)

    assert snapshot.progress[(DAILY, 1)].full is True
    assert snapshot.progress[(DAILY, 2)].full is False


async def test_lastfm_is_not_readable_while_the_gate_requires_pro(e: E) -> None:
    g = await e.user()
    try:
        await e.x(
            "UPDATE lastfm_instance_state SET pro_required_since = now(), pro_probe_due_at = now() WHERE id = 1"
        )

        snapshot = await load(e, g)

        assert set(snapshot.readable) == set(GRAPH_CAPABILITIES)
        assert all("lastfm" not in providers for providers in snapshot.readable.values())
    finally:
        await e.x("UPDATE lastfm_instance_state SET pro_required_since = NULL, pro_probe_due_at = NULL WHERE id = 1")


async def test_lastfm_is_not_readable_without_an_api_key(e: E) -> None:
    g = await e.user()

    snapshot = await load(e, g, lastfm_key_configured=False)

    assert all("lastfm" not in providers for providers in snapshot.readable.values())


async def test_lastfm_is_readable_with_a_key_and_a_clean_gate(e: E) -> None:
    g = await e.user()

    snapshot = await load(e, g, lastfm_key_configured=True)

    assert set(snapshot.readable) == set(GRAPH_CAPABILITIES)
    assert all("lastfm" in providers for providers in snapshot.readable.values())
