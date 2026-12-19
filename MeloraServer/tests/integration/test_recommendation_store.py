"""`PostgresRecommendationStore` contra PostgreSQL real y con el rol del worker."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text

from melora.catalog.normalization import normalize_name
from melora.lastfm.personalization_notify import PERSONALIZATION_MIXES_CHANNEL
from melora.lastfm.signal_store import LinkGuard
from melora.personalization import recommendation_store
from melora.personalization.generation_state_store import TurnGuard
from melora.personalization.recommendation_store import PostgresRecommendationStore
from tests.integration.seed_playback import enlazar, insertar_asset
from tests.integration.test_readiness_evaluator import NOW, E, e  # noqa: F401  (fixture `e`)
from tests.integration.turn_state_fixture import with_turn_state  # noqa: F401  (fixture autouse)


async def _tracks(e: E, count: int) -> list[uuid.UUID]:  # noqa: F811
    artist = await e.artist(e.name("Artista"))
    return [await e.track(artist, f"Pista {n} {e.tag}") for n in range(count)]


async def _saved(e: E, guard: LinkGuard) -> list[uuid.UUID]:  # noqa: F811
    rows = await e.q(
        "SELECT track_id FROM recommendation_item WHERE user_id = :u AND surface = 'quick_picks' ORDER BY position",
        u=guard.user_id,
    )
    return [row["track_id"] for row in rows]


@asynccontextmanager
async def _listening(e: E) -> AsyncIterator[list[dict]]:  # noqa: F811
    received: list[dict] = []
    async with e.owner.connect() as connection:
        driver = (await connection.get_raw_connection()).driver_connection
        callback = lambda _c, _p, _ch, payload: received.append(json.loads(payload))  # noqa: E731
        await driver.add_listener(PERSONALIZATION_MIXES_CHANNEL, callback)
        try:
            yield received
        finally:
            await driver.remove_listener(PERSONALIZATION_MIXES_CHANNEL, callback)


async def test_guarda_y_reemplaza_el_conjunto_anterior(e: E) -> None:  # noqa: F811
    guard = await e.rdy()
    store = PostgresRecommendationStore(e.worker)
    tracks = await _tracks(e, 12)

    assert await store.save_quick_picks(guard, tracks[:10]) is True
    assert await _saved(e, guard) == tracks[:10]
    assert await store.previous_quick_picks(guard.user_id) == tuple(tracks[:10])

    assert await store.save_quick_picks(guard, tracks[2:8]) is True
    assert await _saved(e, guard) == tracks[2:8]


async def test_sin_cuenta_no_se_guarda_nada_y_no_se_lanza(e: E) -> None:  # noqa: F811
    gone = TurnGuard(uuid.uuid4(), 0)
    store = PostgresRecommendationStore(e.worker)
    tracks = await _tracks(e, 6)

    assert await store.save_quick_picks(gone, tracks) is False
    assert await store.save_because(gone, "artista", "Artista", ()) is False
    assert await e.q("SELECT 1 FROM recommendation_set WHERE user_id = :u", u=gone.user_id) == []


async def test_la_cuenta_borrada_tras_la_lectura_cae_en_la_clave_foranea_y_no_se_guarda(  # noqa: F811
    e: E, monkeypatch: pytest.MonkeyPatch
) -> None:
    gone = TurnGuard(uuid.uuid4(), 0)
    store = PostgresRecommendationStore(e.worker)
    tracks = await _tracks(e, 6)

    async def guard_holds(_connection, _guard) -> bool:
        return True

    monkeypatch.setattr(recommendation_store, "hold_turn_guard", guard_holds)

    assert await store.save_quick_picks(gone, tracks) is False
    assert await e.q("SELECT 1 FROM recommendation_set WHERE user_id = :u", u=gone.user_id) == []


async def test_con_menos_de_cuatro_borra_lo_anterior(e: E) -> None:  # noqa: F811
    guard = await e.rdy()
    store = PostgresRecommendationStore(e.worker)
    tracks = await _tracks(e, 6)
    await store.save_quick_picks(guard, tracks)

    assert await store.save_quick_picks(guard, tracks[:3]) is True

    assert await _saved(e, guard) == []
    sets = await e.q("SELECT 1 FROM recommendation_set WHERE user_id = :u", u=guard.user_id)
    assert sets == []


async def test_sin_cuenta_no_escribe_y_con_otra_clave_de_lastfm_si(e: E) -> None:  # noqa: F811
    guard = await e.rdy()
    store = PostgresRecommendationStore(e.worker)
    tracks = await _tracks(e, 6)
    await store.save_quick_picks(guard, tracks[:5])

    assert await store.save_quick_picks(TurnGuard(uuid.uuid4(), 0), tracks) is False
    assert await _saved(e, guard) == tracks[:5]

    other_key = TurnGuard(guard.user_id, guard.purge_epoch)
    assert await store.save_quick_picks(other_key, tracks) is True
    assert await _saved(e, guard) == tracks


async def test_avisa_a_los_clientes_de_que_los_mixes_cambiaron(e: E) -> None:  # noqa: F811
    guard = await e.rdy()
    store = PostgresRecommendationStore(e.worker)
    tracks = await _tracks(e, 5)
    async with _listening(e) as received:
        await store.save_quick_picks(guard, tracks)
        await asyncio.sleep(0.4)

    mine = [note for note in received if note["user_id"] == str(guard.user_id)]
    assert mine == [{"user_id": str(guard.user_id), "scope": "mixes"}]


async def test_tracks_with_audio_solo_devuelve_las_que_tienen_asset(e: E) -> None:  # noqa: F811
    store = PostgresRecommendationStore(e.worker)
    tracks = await _tracks(e, 3)
    async with e.owner.begin() as connection:
        asset = await insertar_asset(connection)
        await enlazar(connection, tracks[0], asset, is_primary=True, bound_at=datetime.now(UTC))

    try:
        assert await store.tracks_with_audio(tracks) == frozenset({tracks[0]})
        assert await store.tracks_with_audio([]) == frozenset()
    finally:
        await e.x("DELETE FROM track_asset WHERE track_id = :t", t=tracks[0])
        await e.x("DELETE FROM audio_asset WHERE id = :a", a=asset)


# --- «Because you played X» ---------------------------------------------------------------


async def _albums(e: E, artist_id: uuid.UUID, count: int) -> list[uuid.UUID]:  # noqa: F811
    ids = []
    for n in range(count):
        album_id = uuid.uuid4()
        await e.x(
            "INSERT INTO album (id, title, title_normalized, primary_artist_id, release_date, release_type, edition, "
            "total_tracks, normalizer_version, created_at) VALUES (:id, :t, :t, :a, NULL, 'album', 'standard', NULL, 1, now())",
            id=album_id, t=f"Album {n} {uuid.uuid4().hex[:6]}", a=artist_id,
        )
        ids.append(album_id)
    return ids


@asynccontextmanager
async def _catalog_albums(e: E, *counts: int) -> AsyncIterator[list[list[uuid.UUID]]]:  # noqa: F811
    """Un artista por cuenta, con sus álbumes; los álbumes se borran antes que los artistas (RESTRICT)."""
    groups = [await _albums(e, await e.artist(e.name(f"Art{n}")), count) for n, count in enumerate(counts)]
    try:
        yield groups
    finally:
        await e.x("DELETE FROM album WHERE id = ANY(:ids)", ids=[album for group in groups for album in group])


async def _because(e: E, guard: LinkGuard) -> dict | None:  # noqa: F811
    rows = await e.q(
        "SELECT seed_artist_key, seed_artist_name, seed_changed_at FROM recommendation_set "
        "WHERE user_id = :u AND surface = 'because_you_played'",
        u=guard.user_id,
    )
    return dict(rows[0]) if rows else None


async def _because_albums(e: E, guard: LinkGuard) -> list[uuid.UUID]:  # noqa: F811
    rows = await e.q(
        "SELECT album_id FROM recommendation_item WHERE user_id = :u AND surface = 'because_you_played' "
        "ORDER BY position",
        u=guard.user_id,
    )
    return [row["album_id"] for row in rows]


async def test_because_guarda_y_conserva_seed_changed_at_solo_si_x_no_cambia(e: E) -> None:  # noqa: F811
    guard = await e.rdy()
    store = PostgresRecommendationStore(e.worker)
    async with _catalog_albums(e, 4) as ((albums,)):
        assert await store.save_because(guard, "x", "X", albums[:3]) is True
        first = await _because(e, guard)
        assert await _because_albums(e, guard) == albums[:3]
        assert await store.previous_because_seed(guard.user_id) == "x"

        await e.x("UPDATE recommendation_set SET seed_changed_at = seed_changed_at - interval '3 days' WHERE user_id = :u", u=guard.user_id)
        old = (await _because(e, guard))["seed_changed_at"]
        assert old < first["seed_changed_at"]

        assert await store.save_because(guard, "x", "X", albums[1:4]) is True
        assert (await _because(e, guard))["seed_changed_at"] == old, "misma X: no cambia"
        assert await _because_albums(e, guard) == albums[1:4]

        assert await store.save_because(guard, "otra", "Otra", albums[:3]) is True
        assert (await _because(e, guard))["seed_changed_at"] > old, "otra X: cambia"


async def test_because_con_menos_de_tres_albumes_borra_el_conjunto(e: E) -> None:  # noqa: F811
    guard = await e.rdy()
    store = PostgresRecommendationStore(e.worker)
    async with _catalog_albums(e, 3) as ((albums,)):
        await store.save_because(guard, "x", "X", albums)

        assert await store.save_because(guard, "x", "X", albums[:2]) is True

        assert await _because(e, guard) is None
        assert await _because_albums(e, guard) == []


async def test_because_sin_cuenta_no_escribe_y_con_otra_clave_de_lastfm_si(e: E) -> None:  # noqa: F811
    guard = await e.rdy()
    store = PostgresRecommendationStore(e.worker)
    async with _catalog_albums(e, 3) as ((albums,)):
        assert await store.save_because(TurnGuard(uuid.uuid4(), 0), "x", "X", albums) is False
        assert await _because(e, guard) is None

        other_key = TurnGuard(guard.user_id, guard.purge_epoch)
        assert await store.save_because(other_key, "x", "X", albums) is True
        assert await _because(e, guard) is not None


async def test_albums_of_artists_lee_con_el_rol_del_worker_y_solo_los_pedidos(e: E) -> None:  # noqa: F811
    store = PostgresRecommendationStore(e.worker)
    async with _catalog_albums(e, 2, 1) as (first, other):
        key = (await e.q("SELECT name_normalized FROM artist WHERE id = (SELECT primary_artist_id FROM album WHERE id = :a)", a=first[0]))[0]["name_normalized"]

        found = await store.albums_of_artists([key])

        assert {album.album_id for album in found} == set(first)
        assert other[0] not in {album.album_id for album in found}
        assert {album.release_type for album in found} == {"album"}
        assert await store.albums_of_artists([]) == ()


async def test_artist_plays_30d_usa_listen_solo_con_el_interruptor_y_lastfm_siempre(e: E) -> None:  # noqa: F811
    guard = await e.rdy()
    store = PostgresRecommendationStore(e.worker)
    local_name = e.name("Local")
    local_track = await e.track(await e.artist(local_name), "Uno")
    await e.listens(guard, local_track, 4, days_ago=2)
    await e.listens(guard, await e.track(await e.artist(e.name("Vieja")), "Dos"), 9, days_ago=60)
    lastfm_key = e.key("Remoto")
    await e.put_signals(guard, [("recent_artist", "", lastfm_key, "", 7)])
    since = NOW - timedelta(days=30)

    on = await store.artist_plays_30d(guard.user_id, since, use_listening_history=True)
    off = await store.artist_plays_30d(guard.user_id, since, use_listening_history=False)

    local_key = normalize_name(local_name)
    assert on == {lastfm_key: 7, local_key: 4}, "las de hace 60 días no cuentan"
    assert off == {lastfm_key: 7}, "con el interruptor apagado `listen` no cuenta"
