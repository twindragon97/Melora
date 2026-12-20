"""La fotografía de generación lee el grafo sólo de los proveedores legibles, contra PostgreSQL real.

Cada consulta de lectura lleva su propia aserción: quitar el filtro de proveedor de cualquiera de ellas pone rojo
exactamente una.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from melora.catalog.normalization import normalize_title
from melora.lastfm.tag_cache_store import PostgresTagCacheStore
from melora.personalization.batch_plan import DAILY, DISCOVERY, seeded_ref
from melora.personalization.generation_snapshot_store import PostgresGenerationSnapshotStore, _read_artist_names
from melora.personalization.graph_provider_access import ARTIST_TAGS, TAG_TRACKS
from melora.personalization.mix_publisher_store import MixPresentation, PostgresMixPublisherStore
from melora.personalization.profile_store import PostgresProfileStore
from melora.personalization.recommendation_store import PostgresRecommendationStore
from tests.integration.test_recommendation_store import _because_albums, _catalog_albums
from tests.integration.test_generation_snapshot_store import seed_album_radio
from tests.integration.test_generation_turn_e2e import (  # noqa: F401  (`_clean` es un fixture autouse)
    _DUE_NOW,
    _clean,
    _items,
    _mixes,
    _Provider,
    _runner,
    _seed_user,
    _state,
)
from tests.integration.test_mix_publisher_store import tracks
from tests.integration.turn_state_fixture import with_turn_state  # noqa: F401  (fixture autouse)
from tests.integration.test_readiness_evaluator import E, e  # noqa: F401  (fixture `e`)

LASTFM = "lastfm"
LISTENBRAINZ = "listenbrainz"
TAG_KEY = "s29-rock"
SHARED_TITLE = "Hit"
DUE = datetime.now(timezone.utc) + timedelta(days=7)


async def block_lastfm_with_pro_required(e: E) -> None:
    await e.x("UPDATE lastfm_instance_state SET pro_required_since = now(), pro_probe_due_at = now() WHERE id = 1")


async def block_lastfm_with_stop_reason(e: E) -> None:
    await e.x("UPDATE lastfm_instance_state SET stop_reason = 'suspended', stopped_at = now() WHERE id = 1")


async def restore_gate(e: E) -> None:
    await e.x(
        "UPDATE lastfm_instance_state SET pro_required_since = NULL, pro_probe_due_at = NULL, stop_reason = NULL, "
        "stopped_at = NULL "
        "WHERE id = 1"
    )


async def fail_every_listenbrainz_capability(e: E) -> None:
    """Un fallo sostenido en todas las capacidades: con Last.fm bloqueado, a nadie se le puede pedir nada."""
    await e.x(
        "INSERT INTO listenbrainz_instance_state (capability, consecutive_failures, failing_since, "
        "last_failure_reason) SELECT c, 9, now() - interval '1 hour', 'unavailable' "
        "FROM unnest(ARRAY['similar_artists', 'artist_tags', 'artist_top_tracks', 'tag_tracks', 'track_duration']) AS c "
        "ON CONFLICT (capability) DO UPDATE SET consecutive_failures = 9, failing_since = now() - interval '1 hour'"
    )


async def restore_listenbrainz_health(e: E) -> None:
    await e.x("DELETE FROM listenbrainz_instance_state")


async def copy_durations_to_listenbrainz(e: E) -> None:
    """Con Last.fm bloqueado sus duraciones no se leen: el mismo dato, guardado por ListenBrainz, sí."""
    await e.x(
        "INSERT INTO graph_track_duration (provider, artist_key, title_key, normalizer_version, duration_s, source, "
        "checked_at, expires_at) SELECT 'listenbrainz', artist_key, title_key, normalizer_version, duration_s, "
        "source, checked_at, expires_at FROM graph_track_duration WHERE provider = 'lastfm' "
        "AND artist_key LIKE :p ON CONFLICT DO NOTHING",
        p=f"%{e.tag}%",
    )


async def drop_tag_rows(e: E) -> None:
    await e.x("DELETE FROM graph_tag WHERE tag_key = :k", k=TAG_KEY)  # las pistas caen en cascada


async def put_artist(
    e: E,
    provider: str,
    key: str,
    *,
    similar: bool = True,
    top_tracks: bool = True,
    tags: bool = True,
    similar_due: datetime | None = DUE,
) -> None:
    e.cache_keys.append(key)
    await e.x(
        "INSERT INTO graph_artist (provider, artist_key, artist_name, normalizer_version, similar_status, "
        "top_tracks_status, tags_status, similar_next_due_at, top_tracks_next_due_at, tags_next_due_at) "
        "VALUES (:p, :k, :n, 1, :s, :t, :g, :sd, :due, :due)",
        p=provider,
        k=key,
        n=f"{key} {provider}",
        s="ok" if similar else None,
        t="ok" if top_tracks else None,
        g="ok" if tags else None,
        sd=similar_due,
        due=DUE,
    )


async def put_similar(e: E, provider: str, key: str, other: str, match: float) -> None:
    await e.x(
        "INSERT INTO graph_similar_artist (provider, artist_key, similar_key, similar_name, match) "
        "VALUES (:p, :k, :o, :n, :m)",
        p=provider, k=key, o=other, n=f"{other} {provider}", m=match,
    )


async def put_top_track(e: E, provider: str, key: str, title: str, rank: int) -> None:
    await e.x(
        "INSERT INTO graph_artist_top_track (provider, artist_key, title_key, title, rank) "
        "VALUES (:p, :k, :t, :t, :r)",
        p=provider, k=key, t=title.lower(), r=rank,
    )


async def put_artist_tag(e: E, provider: str, key: str) -> None:
    await e.x(
        "INSERT INTO graph_artist_tag (provider, artist_key, tag_key, tag_name, weight) VALUES (:p, :k, :t, 'Rock', 50)",
        p=provider, k=key, t=TAG_KEY,
    )


async def put_tag_track(e: E, provider: str, artist_key: str, title: str) -> None:
    await e.x(
        "INSERT INTO graph_tag (provider, tag_key, tag_name, normalizer_version, status, next_due_at) "
        "VALUES (:p, :k, 'Rock', 1, 'ok', :due) ON CONFLICT DO NOTHING",
        p=provider, k=TAG_KEY, due=DUE,
    )
    await e.x(
        "INSERT INTO graph_tag_track (provider, tag_key, artist_key, title_key, artist_name, title, rank) "
        "VALUES (:p, :k, :a, :t, :a, :t, 1)",
        p=provider, k=TAG_KEY, a=artist_key, t=title.lower(),
    )


class Scene:
    """Dos semillas (`first`, `second`) y un vecino (`neighbour`) que sólo existe en el grafo."""

    def __init__(self, e: E) -> None:
        self.e = e
        self.first, self.second, self.neighbour = e.key("Ana"), e.key("Beto"), e.key("Xavi")

    async def sign_in(self):
        guard = await self.e.user()
        await self.e.put_signals(
            guard,
            [("top_artist", "overall", self.first, "", 100), ("top_artist", "overall", self.second, "", 80)],
        )
        return guard

    async def seed(self, provider: str, *, match: float, extra_title: str, shared_title: str = SHARED_TITLE) -> None:
        e = self.e
        for key in (self.first, self.second, self.neighbour):
            await put_artist(e, provider, key)
            if key != self.neighbour:
                await put_artist_tag(e, provider, key)
        await put_similar(e, provider, self.first, self.neighbour, match)
        for key in (self.first, self.neighbour):
            await put_top_track(e, provider, key, extra_title, 1)
        await put_top_track(e, provider, self.neighbour, shared_title, 2)
        await put_tag_track(e, provider, self.first, shared_title)
        await put_tag_track(e, provider, self.first, extra_title)


def set_listenbrainz_token_configured(monkeypatch: pytest.MonkeyPatch, configured: bool) -> None:
    """Fija si la instancia tiene token sin leer ninguno real: el `.env` de quien ejecuta no decide el resultado."""
    monkeypatch.setattr(
        "melora.personalization.graph_inputs_reader.listenbrainz_token_is_configured", lambda: configured
    )


@pytest.fixture(autouse=True)
def _no_listenbrainz_token_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    set_listenbrainz_token_configured(monkeypatch, False)


async def snapshot_of(e: E, guard, *, lastfm_key_configured: bool = True):
    profile = await PostgresProfileStore(e.worker).load_profile(guard.user_id)
    return await PostgresGenerationSnapshotStore(e.worker, lastfm_key_configured=lastfm_key_configured).load(
        guard.user_id, profile, use_listening_history=True
    )


async def assert_nothing_is_read(e: E, scene: Scene, snapshot) -> None:
    assert snapshot.similar.by_provider == {}
    assert snapshot.top_tracks == {}
    assert snapshot.artist_names == {}
    assert snapshot.artist_tags == {}
    assert snapshot.tag_tracks == {}
    assert snapshot.discovery_pool == ()
    assert snapshot.seed_graph_known == frozenset()
    assert all(LASTFM not in providers for providers in snapshot.contributing.values())
    store = PostgresTagCacheStore(e.worker)
    assert not await store.artist_tags([scene.first, scene.second], readable=snapshot.readable[ARTIST_TAGS])
    tracks, names = await store.tag_top_tracks([TAG_KEY], readable=snapshot.readable[TAG_TRACKS])
    assert not any(tracks.values()) and not names


async def test_lastfm_rows_are_ignored_while_the_gate_requires_pro(e: E) -> None:
    scene = Scene(e)
    guard = await scene.sign_in()
    await drop_tag_rows(e)
    try:
        await scene.seed(LASTFM, match=0.3, extra_title="Solo Lastfm")
        await block_lastfm_with_pro_required(e)

        await assert_nothing_is_read(e, scene, await snapshot_of(e, guard))
    finally:
        await restore_gate(e)
        await drop_tag_rows(e)


async def test_listenbrainz_rows_are_read_while_lastfm_is_blocked(e: E) -> None:
    scene = Scene(e)
    guard = await scene.sign_in()
    await drop_tag_rows(e)
    try:
        await scene.seed(LASTFM, match=0.3, extra_title="Solo Lastfm")
        await scene.seed(LISTENBRAINZ, match=0.9, extra_title="Solo LB")
        await block_lastfm_with_pro_required(e)

        snapshot = await snapshot_of(e, guard)

        assert set(snapshot.similar.by_provider) == {LISTENBRAINZ}
        assert snapshot.similar.by_provider[LISTENBRAINZ][scene.first] == {scene.neighbour: 0.9}
        assert {track.provider for tracks in snapshot.top_tracks.values() for track in tracks} == {LISTENBRAINZ}
        assert {tag.provider for tags in snapshot.artist_tags.values() for tag in tags} == {LISTENBRAINZ}
        assert {track.provider for tracks in snapshot.tag_tracks.values() for track in tracks} == {LISTENBRAINZ}
        assert snapshot.discovery_pool == ((scene.neighbour, f"{scene.neighbour} {LISTENBRAINZ}"),)
        assert snapshot.artist_names[scene.neighbour] == f"{scene.neighbour} {LISTENBRAINZ}"
        assert snapshot.seed_graph_known == {scene.first, scene.second}
        assert all(providers == (LISTENBRAINZ,) for providers in snapshot.contributing.values())
    finally:
        await restore_gate(e)
        await drop_tag_rows(e)


async def test_lastfm_rows_are_ignored_with_a_stop_reason(e: E) -> None:
    scene = Scene(e)
    guard = await scene.sign_in()
    await drop_tag_rows(e)
    try:
        await scene.seed(LASTFM, match=0.3, extra_title="Solo Lastfm")
        await block_lastfm_with_stop_reason(e)

        await assert_nothing_is_read(e, scene, await snapshot_of(e, guard))
    finally:
        await restore_gate(e)
        await drop_tag_rows(e)


async def test_lastfm_rows_are_ignored_without_an_api_key(e: E) -> None:
    scene = Scene(e)
    guard = await scene.sign_in()
    await drop_tag_rows(e)
    try:
        await scene.seed(LASTFM, match=0.3, extra_title="Solo Lastfm")

        await assert_nothing_is_read(e, scene, await snapshot_of(e, guard, lastfm_key_configured=False))
    finally:
        await drop_tag_rows(e)


async def test_both_providers_readable_merge_the_same_neighbour_track_and_tag_track_once(e: E) -> None:
    scene = Scene(e)
    guard = await scene.sign_in()
    await drop_tag_rows(e)
    try:
        await scene.seed(LASTFM, match=0.3, extra_title="Solo Lastfm")
        await scene.seed(LISTENBRAINZ, match=0.9, extra_title="Solo LB")

        snapshot = await snapshot_of(e, guard)

        assert set(snapshot.similar.by_provider) == {LASTFM, LISTENBRAINZ}
        assert [key for key, _ in snapshot.discovery_pool] == [scene.neighbour]
        assert dict(snapshot.discovery_pool)[scene.neighbour] == f"{scene.neighbour} {LASTFM}"  # nombre de Last.fm
        titles = [track.title_key for track in snapshot.top_tracks[scene.neighbour]]
        assert titles.count(SHARED_TITLE.lower()) == 1
        assert {"solo lastfm", "solo lb"} <= set(titles)
        assert snapshot.artist_names[scene.neighbour] == f"{scene.neighbour} {LASTFM}"
        shared = [
            track for track in snapshot.tag_tracks[TAG_KEY]
            if (track.artist_key, track.title_key) == (scene.first, SHARED_TITLE.lower())
        ]
        assert len(shared) == 1
        assert set(snapshot.contributing[ARTIST_TAGS]) == {LASTFM, LISTENBRAINZ}
    finally:
        await drop_tag_rows(e)


async def seed_similar_row(e: E, provider: str, similar_due: datetime | None):
    """Una semilla con un vecino guardado por `provider`, con ese plazo de refresco en la fila de la semilla."""
    scene = Scene(e)
    guard = await scene.sign_in()
    await put_artist(e, provider, scene.first, similar_due=similar_due)
    await put_artist(e, provider, scene.neighbour)
    await put_similar(e, provider, scene.first, scene.neighbour, 0.8)
    return scene, guard


async def set_similar_due(e: E, scene: Scene, due: datetime | None) -> None:
    await e.x("UPDATE graph_artist SET similar_next_due_at = :d WHERE artist_key = :k", d=due, k=scene.first)


async def test_listenbrainz_similar_rows_are_read_only_while_not_stale(e: E) -> None:
    now = datetime.now(timezone.utc)
    scene, guard = await seed_similar_row(e, LISTENBRAINZ, now + timedelta(days=1))

    fresh = await snapshot_of(e, guard)
    assert set(fresh.similar.by_provider) == {LISTENBRAINZ}
    assert scene.first in fresh.seed_graph_known and fresh.discovery_pool

    await set_similar_due(e, scene, now - timedelta(days=59))  # dentro de la gracia
    assert set((await snapshot_of(e, guard)).similar.by_provider) == {LISTENBRAINZ}

    await set_similar_due(e, scene, now - timedelta(days=61))  # pasada la gracia
    stale = await snapshot_of(e, guard)
    assert stale.similar.by_provider == {}
    assert stale.discovery_pool == ()
    assert scene.first not in stale.seed_graph_known


async def test_listenbrainz_similar_rows_without_a_due_date_are_not_read(e: E) -> None:
    scene, guard = await seed_similar_row(e, LISTENBRAINZ, None)

    snapshot = await snapshot_of(e, guard)

    assert snapshot.similar.by_provider == {}
    assert snapshot.discovery_pool == ()
    assert scene.first not in snapshot.seed_graph_known


async def test_lastfm_similar_rows_are_read_even_when_long_overdue(e: E) -> None:
    scene, guard = await seed_similar_row(e, LASTFM, datetime.now(timezone.utc) - timedelta(days=61))

    snapshot = await snapshot_of(e, guard)

    assert set(snapshot.similar.by_provider) == {LASTFM}
    assert snapshot.discovery_pool
    assert scene.first in snapshot.seed_graph_known


PAST_GRACE = timedelta(days=61)


async def set_listenbrainz_artist_due(e: E, column: str, due: datetime | None) -> None:
    """Cambia el plazo de refresco de una capacidad en las filas de ListenBrainz de esta prueba."""
    await e.x(
        f"UPDATE graph_artist SET {column} = :d WHERE provider = 'listenbrainz' AND artist_key LIKE :p",
        d=due,
        p=f"%{e.tag}%",
    )


async def set_listenbrainz_tag_due(e: E, due: datetime | None) -> None:
    await e.x("UPDATE graph_tag SET next_due_at = :d WHERE provider = 'listenbrainz' AND tag_key = :k", d=due, k=TAG_KEY)


async def test_listenbrainz_top_tracks_are_read_only_while_not_stale(e: E) -> None:
    scene = Scene(e)
    guard = await scene.sign_in()
    await drop_tag_rows(e)
    try:
        await scene.seed(LISTENBRAINZ, match=0.9, extra_title="Solo LB")

        fresh = await snapshot_of(e, guard)
        assert {track.provider for tracks in fresh.top_tracks.values() for track in tracks} == {LISTENBRAINZ}
        assert scene.first in fresh.top_tracks and scene.first in fresh.artist_names

        for stale in (datetime.now(timezone.utc) - PAST_GRACE, None):
            await set_listenbrainz_artist_due(e, "top_tracks_next_due_at", stale)
            snapshot = await snapshot_of(e, guard)
            assert snapshot.top_tracks == {}, stale
            assert snapshot.artist_names == {}, stale
            assert snapshot.discovery_pool  # los similares siguen vigentes: sólo caducó la capacidad de pistas
    finally:
        await drop_tag_rows(e)


async def test_listenbrainz_top_tracks_still_in_grace_are_read(e: E) -> None:
    scene = Scene(e)
    guard = await scene.sign_in()
    await drop_tag_rows(e)
    try:
        await scene.seed(LISTENBRAINZ, match=0.9, extra_title="Solo LB")
        await set_listenbrainz_artist_due(e, "top_tracks_next_due_at", datetime.now(timezone.utc) - timedelta(days=59))

        assert scene.first in (await snapshot_of(e, guard)).top_tracks
    finally:
        await drop_tag_rows(e)


async def test_artist_names_ignore_a_stale_listenbrainz_row(e: E) -> None:
    """Por `load` no se ve: un artista sin pistas vigentes no llega a esta consulta, así que se ejerce directa."""
    key = e.key("Ana")
    await put_artist(e, LISTENBRAINZ, key)

    async with e.worker.connect() as connection:
        assert await _read_artist_names(connection, [key], (LISTENBRAINZ,)) == {key: f"{key} {LISTENBRAINZ}"}

        for stale in (datetime.now(timezone.utc) - PAST_GRACE, None):
            await set_listenbrainz_artist_due(e, "top_tracks_next_due_at", stale)
            assert await _read_artist_names(connection, [key], (LISTENBRAINZ,)) == {}, stale


async def test_pool_names_ignore_a_stale_listenbrainz_neighbour_list(e: E) -> None:
    scene = Scene(e)
    guard = await scene.sign_in()
    await put_artist(e, LISTENBRAINZ, scene.first, similar_due=datetime.now(timezone.utc) - PAST_GRACE)
    await put_artist(e, LISTENBRAINZ, scene.second)
    await put_artist(e, LISTENBRAINZ, scene.neighbour)
    insert = (
        "INSERT INTO graph_similar_artist (provider, artist_key, similar_key, similar_name, match) "
        "VALUES (:p, :k, :o, :n, :m)"
    )
    # La lista caducada es la de mayor `match`: si se leyera, daría el nombre del vecino.
    await e.x(insert, p=LISTENBRAINZ, k=scene.first, o=scene.neighbour, n="Nombre caducado", m=0.99)
    await e.x(insert, p=LISTENBRAINZ, k=scene.second, o=scene.neighbour, n="Nombre vigente", m=0.5)

    snapshot = await snapshot_of(e, guard)

    assert snapshot.discovery_pool == ((scene.neighbour, "Nombre vigente"),)


async def test_listenbrainz_artist_tags_are_read_only_while_not_stale(e: E) -> None:
    scene = Scene(e)
    guard = await scene.sign_in()
    await drop_tag_rows(e)
    try:
        await scene.seed(LISTENBRAINZ, match=0.9, extra_title="Solo LB")
        assert (await snapshot_of(e, guard)).artist_tags

        for stale in (datetime.now(timezone.utc) - PAST_GRACE, None):
            await set_listenbrainz_artist_due(e, "tags_next_due_at", stale)
            assert (await snapshot_of(e, guard)).artist_tags == {}, stale
    finally:
        await drop_tag_rows(e)


async def test_listenbrainz_tag_tracks_are_read_only_while_their_tag_is_not_stale(e: E) -> None:
    scene = Scene(e)
    guard = await scene.sign_in()
    await drop_tag_rows(e)
    try:
        await scene.seed(LISTENBRAINZ, match=0.9, extra_title="Solo LB")
        fresh = await snapshot_of(e, guard)
        assert fresh.tag_tracks[TAG_KEY] and fresh.artist_tags

        await set_listenbrainz_tag_due(e, datetime.now(timezone.utc) - PAST_GRACE)
        stale = await snapshot_of(e, guard)
        assert stale.tag_tracks == {}
        assert stale.artist_tags  # las etiquetas de los artistas siguen vigentes: sólo caducó la lista de la etiqueta
    finally:
        await drop_tag_rows(e)


async def test_radio_graph_needs_fresh_listenbrainz_top_tracks_while_lastfm_can_still_answer(e: E) -> None:
    guard = await e.user()
    artist = await e.artist(e.name("Band"))
    tracks = [await e.track(artist, f"Pista {n}") for n in range(1, 3)]
    album_id = await seed_album_radio(e, guard, tracks, artist)
    seed_key = e.key("Band")
    try:
        await put_artist(e, LISTENBRAINZ, seed_key)
        assert seed_key in (await snapshot_of(e, guard)).radio_graph_known

        await set_listenbrainz_artist_due(e, "top_tracks_next_due_at", datetime.now(timezone.utc) - PAST_GRACE)
        assert seed_key not in (await snapshot_of(e, guard)).radio_graph_known  # Last.fm aún puede dar las pistas
    finally:
        await e.x("DELETE FROM album WHERE id = :id", id=album_id)


async def test_on_demand_radio_graph_is_known_when_only_listenbrainz_answered_and_top_tracks_cannot_be_fetched(
    e: E,
) -> None:
    guard = await e.user()
    artist = await e.artist(e.name("Band"))
    tracks = [await e.track(artist, f"Pista {n}") for n in range(1, 3)]
    album_id = await seed_album_radio(e, guard, tracks, artist)
    seed_key = e.key("Band")
    try:
        await put_artist(e, LISTENBRAINZ, seed_key, top_tracks=False, tags=False)

        open_gate = await snapshot_of(e, guard)
        await block_lastfm_with_pro_required(e)
        blocked_gate = await snapshot_of(e, guard)

        assert seed_key not in open_gate.radio_graph_known  # Last.fm aún puede dar las pistas: falta leerlas
        assert seed_key in blocked_gate.radio_graph_known  # nadie puede pedirlas
    finally:
        await restore_gate(e)
        await e.x("DELETE FROM album WHERE id = :id", id=album_id)


async def test_on_demand_radio_graph_is_not_known_with_lastfm_blocked_when_listenbrainz_has_a_token(
    e: E, monkeypatch: pytest.MonkeyPatch
) -> None:
    set_listenbrainz_token_configured(monkeypatch, True)
    guard = await e.user()
    artist = await e.artist(e.name("Band"))
    tracks = [await e.track(artist, f"Pista {n}") for n in range(1, 3)]
    album_id = await seed_album_radio(e, guard, tracks, artist)
    seed_key = e.key("Band")
    try:
        await put_artist(e, LISTENBRAINZ, seed_key, top_tracks=False, tags=False)
        await block_lastfm_with_pro_required(e)

        assert seed_key not in (await snapshot_of(e, guard)).radio_graph_known  # ListenBrainz aún puede dar las pistas
    finally:
        await restore_gate(e)
        await e.x("DELETE FROM album WHERE id = :id", id=album_id)


async def test_on_demand_radio_graph_is_known_with_lastfm_blocked_and_no_listenbrainz_rows(e: E) -> None:
    guard = await e.user()
    artist = await e.artist(e.name("Band"))
    tracks = [await e.track(artist, f"Pista {n}") for n in range(1, 3)]
    album_id = await seed_album_radio(e, guard, tracks, artist)
    seed_key = e.key("Band")
    try:
        await put_artist(e, LASTFM, seed_key)
        await block_lastfm_with_pro_required(e)
        await fail_every_listenbrainz_capability(e)

        assert seed_key in (await snapshot_of(e, guard)).radio_graph_known
    finally:
        await restore_listenbrainz_health(e)
        await restore_gate(e)
        await e.x("DELETE FROM album WHERE id = :id", id=album_id)


async def test_on_demand_radio_seed_without_any_graph_row_is_known_when_nothing_can_be_fetched(e: E) -> None:
    guard = await e.user()
    artist = await e.artist(e.name("Band"))
    tracks = [await e.track(artist, f"Pista {n}") for n in range(1, 3)]
    album_id = await seed_album_radio(e, guard, tracks, artist)
    seed_key = e.key("Band")
    try:
        open_gate = await snapshot_of(e, guard)
        await block_lastfm_with_pro_required(e)
        await fail_every_listenbrainz_capability(e)
        blocked_gate = await snapshot_of(e, guard)

        assert seed_key not in open_gate.radio_graph_known  # Last.fm aún puede responder
        assert seed_key in blocked_gate.radio_graph_known
    finally:
        await restore_listenbrainz_health(e)
        await restore_gate(e)
        await e.x("DELETE FROM album WHERE id = :id", id=album_id)


async def test_surplus_daily_slots_survive_a_full_turn_when_the_graph_cannot_be_read(e: E) -> None:
    """Sin grafo legible el plan sólo ve el Daily 1: el Daily 2 publicado no se borra.

    Aquí el usuario no tiene pistas conocidas, así que no se publica ningún Daily y «Because» no llega a renovarse;
    lo que ejerce esa rama son las dos pruebas siguientes.
    """
    guard = await _seed_user(e, demand="regeneration")
    pool = await tracks(e, 14)
    store = PostgresMixPublisherStore(e.worker)
    await drop_tag_rows(e)
    try:
        async with _catalog_albums(e, 3) as ((albums,)):
            for slot in (1, 2):
                made = await store.publish_initial(guard, (DAILY, slot), pool[:12], jitter_fraction=0.0)
                assert made.published, slot
                await e.x("UPDATE mix SET next_due_at = now() - interval '1 minute' WHERE id = :m", m=made.mix_id)
            assert await PostgresRecommendationStore(e.worker).save_because(guard, "x", "X", albums) is True
            await block_lastfm_with_pro_required(e)
            before = {(mix["kind"], mix["slot"]): await _items(e, mix) for mix in await _mixes(e, guard)}
            assert before[(DAILY, 2)] and before[(DAILY, 1)]

            runner = _runner(e, _Provider(), with_recommendations=True)
            for _ in range(8):
                await e.x(_DUE_NOW, u=guard.user_id)
                await runner.run_once()
                if (await _state(e, guard))["demand"] == "none":
                    break
            assert (await _state(e, guard))["demand"] == "none"

            after = {(mix["kind"], mix["slot"]): await _items(e, mix) for mix in await _mixes(e, guard)}
            assert after == before
            assert await _because_albums(e, guard) == albums
    finally:
        await restore_gate(e)
        await drop_tag_rows(e)


_KNOWN_SEEDS = 8  # el Daily admite 3 pistas por artista y necesita 12 como mínimo
_KNOWN_TRACKS_PER_SEED = 8


async def seed_known_tracks(e: E, guard) -> None:
    """El usuario conoce las pistas de sus semillas: es lo único con lo que un Daily se arma sin grafo."""
    for seed in range(_KNOWN_SEEDS):
        artist_key = e.key(f"Seed{seed}")
        for rank in range(_KNOWN_TRACKS_PER_SEED):
            title = f"{artist_key} hit {rank}"
            await e.x(
                "INSERT INTO personalization_signal (user_id, kind, period, artist_key, title_key, artist_name, "
                "title, playcount, seen_pass, normalizer_version) "
                "VALUES (:u, 'top_track', 'overall', :a, :t, :a, :title, :p, 0, 1)",
                u=guard.user_id, a=artist_key, t=normalize_title(title), title=title, p=50 - rank,
            )


async def run_until_idle(e: E, guard, runner) -> None:
    for _ in range(10):
        await e.x(_DUE_NOW, u=guard.user_id)
        await runner.run_once()
        if (await _state(e, guard))["demand"] == "none":
            return
    raise AssertionError(f"la demanda no se agotó; estado={await _state(e, guard)}")


async def quick_picks_of(e: E, guard) -> list:
    rows = await e.q(
        "SELECT track_id FROM recommendation_item WHERE user_id = :u AND surface = 'quick_picks' ORDER BY position",
        u=guard.user_id,
    )
    return [row["track_id"] for row in rows]


async def test_published_due_dailies_keep_their_tracks_without_a_readable_graph(e: E) -> None:
    """Daily vencido con pistas conocidas y con candidatos de sobra: sin grafo legible no se regenera."""
    guard = await _seed_user(e, seeds_count=_KNOWN_SEEDS)
    await seed_known_tracks(e, guard)
    runner = _runner(e, _Provider(), with_recommendations=True)
    await drop_tag_rows(e)
    try:
        async with _catalog_albums(e, 3) as ((albums,)):
            await run_until_idle(e, guard, runner)
            dailies = {mix["slot"]: mix for mix in await _mixes(e, guard) if mix["kind"] == DAILY}
            assert 1 in dailies
            for mix in dailies.values():
                assert await _items(e, mix)
            assert len(await quick_picks_of(e, guard)) >= 4
            assert await PostgresRecommendationStore(e.worker).save_because(guard, "x", "X", albums) is True

            await block_lastfm_with_pro_required(e)
            await e.x("UPDATE mix SET next_due_at = now() - interval '1 minute' WHERE user_id = :u", u=guard.user_id)
            await e.x("UPDATE mix_generation_state SET demand = 'regeneration', cycle_turns = 0 WHERE user_id = :u", u=guard.user_id)
            before = {(mix["kind"], mix["slot"]): await _items(e, mix) for mix in await _mixes(e, guard)}
            picks_before = await quick_picks_of(e, guard)

            await run_until_idle(e, guard, runner)

            after = {(mix["kind"], mix["slot"]): await _items(e, mix) for mix in await _mixes(e, guard)}
            assert {key: after[key] for key in before if key[0] == DAILY} == {
                key: items for key, items in before.items() if key[0] == DAILY
            }
            assert await quick_picks_of(e, guard) == picks_before
            assert await _because_albums(e, guard) == albums
    finally:
        await restore_gate(e)
        await drop_tag_rows(e)


async def test_first_daily_publication_without_a_readable_graph_leaves_quick_picks_and_because_alone(e: E) -> None:
    """Se publica un Daily nuevo con lo conocido, pero las listas que dependen del grafo no se tocan."""
    guard = await _seed_user(e, seeds_count=_KNOWN_SEEDS, demand="initial")
    await seed_known_tracks(e, guard)
    pool = await tracks(e, 8)
    store = PostgresRecommendationStore(e.worker)
    runner = _runner(e, _Provider(), with_recommendations=True)
    await drop_tag_rows(e)
    try:
        async with _catalog_albums(e, 3) as ((albums,)):
            assert await store.save_quick_picks(guard, pool) is True
            assert await store.save_because(guard, "x", "X", albums) is True
            await block_lastfm_with_pro_required(e)
            await copy_durations_to_listenbrainz(e)

            await run_until_idle(e, guard, runner)

            assert [mix for mix in await _mixes(e, guard) if mix["kind"] == DAILY], "no se publicó ningún Daily"
            assert await quick_picks_of(e, guard) == pool
            assert await _because_albums(e, guard) == albums
    finally:
        await restore_gate(e)
        await drop_tag_rows(e)


async def test_published_mixes_survive_a_full_turn_when_the_graph_cannot_be_read(e: E) -> None:
    """Last.fm exige Pro, no hay filas de ListenBrainz y las de Last.fm siguen en la base: el grafo no se puede leer,
    y los mixes ya publicados (incluidos los vencidos y sembrados) no se borran ni se vacían."""
    guard = await _seed_user(e, demand="regeneration")
    pool = await tracks(e, 14)
    store = PostgresMixPublisherStore(e.worker)
    seed_key = e.key("Seed0")
    past = "UPDATE mix SET next_due_at = now() - interval '1 minute' WHERE id = :m"
    refs = {
        "daily": ((DAILY, 1), None),
        "discovery": ((DISCOVERY, 0), None),
        "artist": (
            seeded_ref("artist", "system", seed_key),
            MixPresentation(title="Seed Mix", display_order=1, seed_kind="artist", seed_name="Seed"),
        ),
        "genre": (
            seeded_ref("genre", "system", TAG_KEY),
            MixPresentation(title="Rock Mix", display_order=2, seed_kind="tag", seed_name="Rock"),
        ),
    }
    await drop_tag_rows(e)
    try:
        published = {}
        for name, (ref, presentation) in refs.items():
            made = await store.publish_initial(guard, ref, pool[:12], jitter_fraction=0.0, presentation=presentation)
            assert made.published, name
            await e.x(past, m=made.mix_id)
            published[name] = made.mix_id
        await block_lastfm_with_pro_required(e)
        assert (await snapshot_of(e, guard)).seed_graph_known == frozenset()
        before = {mix["id"]: await _items(e, mix) for mix in await _mixes(e, guard)}
        assert set(before) == set(published.values()) and all(len(items) == 12 for items in before.values())

        runner = _runner(e, _Provider())
        for _ in range(8):
            await e.x(_DUE_NOW, u=guard.user_id)
            await runner.run_once()
            if (await _state(e, guard))["demand"] == "none":
                break
        assert (await _state(e, guard))["demand"] == "none"  # el turno llegó al punto que borra los sembrados vencidos

        after = {mix["id"]: await _items(e, mix) for mix in await _mixes(e, guard)}
        assert after == before
    finally:
        await restore_gate(e)
        await drop_tag_rows(e)
