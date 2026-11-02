"""`PostgresRecommendationStore` contra PostgreSQL real y con el rol del worker (M23b S13a)."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime

from melora.lastfm.personalization_notify import PERSONALIZATION_MIXES_CHANNEL
from melora.lastfm.signal_store import LinkGuard
from melora.personalization.recommendation_store import PostgresRecommendationStore
from tests.integration.seed_playback import enlazar, insertar_asset
from tests.integration.test_readiness_evaluator import E, e  # noqa: F401  (fixture `e`)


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


async def test_con_menos_de_cuatro_borra_lo_anterior(e: E) -> None:  # noqa: F811
    guard = await e.rdy()
    store = PostgresRecommendationStore(e.worker)
    tracks = await _tracks(e, 6)
    await store.save_quick_picks(guard, tracks)

    assert await store.save_quick_picks(guard, tracks[:3]) is True

    assert await _saved(e, guard) == []
    sets = await e.q("SELECT 1 FROM recommendation_set WHERE user_id = :u", u=guard.user_id)
    assert sets == []


async def test_con_la_guarda_cambiada_no_escribe(e: E) -> None:  # noqa: F811
    guard = await e.rdy()
    store = PostgresRecommendationStore(e.worker)
    tracks = await _tracks(e, 6)
    await store.save_quick_picks(guard, tracks[:5])

    stale = LinkGuard(guard.user_id, "otro-" + guard.username_key)
    assert await store.save_quick_picks(stale, tracks) is False

    assert await _saved(e, guard) == tracks[:5]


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
