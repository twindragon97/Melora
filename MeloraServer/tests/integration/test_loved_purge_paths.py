"""Los tres caminos que purgan lo importado de los loved de un usuario, contra PostgreSQL real (M22b I8b).

P1 desvincular (rol `api`), P2 cambio de cuenta (roles `worker` y `api`) y P3 gracia de `auth_error` (rol `worker`),
spec `m22b-s8-purge.md` §1.4 y §1.3.1. Los `track_like` son biblioteca y no se tocan; los datos de otro usuario tampoco.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from contextlib import asynccontextmanager
from datetime import timedelta

import pytest

from melora.lastfm.link_store import LastFmLinkStore
from melora.lastfm.loved_sync_notify import LOVED_SYNC_CHANNEL
from melora.lastfm.signal_purge import RELINK_GRACE_PERIOD
from melora.lastfm.signal_store import LinkGuard
from tests.integration.test_signal_purge import P, p  # noqa: F401  (`p` es una fixture)
from tests.integration.test_signal_turns import NOW

STEP_TIMEOUT = 30
LONG_AGO = NOW - RELINK_GRACE_PERIOD - timedelta(days=1)
UNTOUCHED = {"items": 1, "syncs": 1, "likes": 1, "cases": ["queued"]}
PURGED = {"items": 0, "syncs": 0, "likes": 1, "cases": ["expired"]}


@pytest.fixture
async def lp(p: P):
    """`p` más la limpieza de lo de loved, que la de `p` no conoce y que impediría borrar al usuario."""
    yield p
    ids = p.user_ids
    await p.x("DELETE FROM match_resolution WHERE requested_by_user_id = ANY(:ids)", ids=ids)
    await p.x("DELETE FROM track_like WHERE user_id = ANY(:ids)", ids=ids)
    await p.x("DELETE FROM lastfm_loved_item WHERE user_id = ANY(:ids)", ids=ids)
    await p.x("DELETE FROM lastfm_loved_sync WHERE user_id = ANY(:ids)", ids=ids)


async def _seed_loved(p: P, guard: LinkGuard) -> None:
    """Sync, un ítem, un expediente `loved_sync` abierto y un like."""
    user = guard.user_id
    await p.x("INSERT INTO lastfm_loved_sync (user_id) VALUES (:u)", u=user)
    await p.x(
        "INSERT INTO lastfm_loved_item (user_id, artist_key, title_key, artist_name, title, normalizer_version, "
        "resolution_class, resolution_state) VALUES (:u, 'artist', 'song', 'Artist', 'song', 1, 'loved_bulk', "
        "'pending_resolution')",
        u=user,
    )
    await p.x(
        "INSERT INTO match_resolution (id, target_title, target_artists, source_reference, request_kind, "
        "requested_by_user_id, state) VALUES (:id, 'song', '[]'::jsonb, :s, 'loved_sync', :u, 'queued')",
        id=uuid.uuid4(),
        s=f"lastfm:loved:v1:test:{user.hex}",
        u=user,
    )
    track = await p.track(await p.artist(p.name("LArtist")), p.name("LTrack"))
    await p.x("INSERT INTO track_like (user_id, track_id, liked_at) VALUES (:u, :t, now())", u=user, t=track)


async def _count(p: P, table: str, user_id: uuid.UUID) -> int:
    return (await p.q(f"SELECT count(*) AS n FROM {table} WHERE user_id = :u", u=user_id))[0]["n"]


async def _loved_shape(p: P, guard: LinkGuard) -> dict:
    """Ítems, sync, likes y estado de los expedientes `loved_sync` del usuario."""
    user = guard.user_id
    cases = await p.q(
        "SELECT state FROM match_resolution WHERE requested_by_user_id = :u AND request_kind = 'loved_sync'", u=user
    )
    return {
        "items": await _count(p, "lastfm_loved_item", user),
        "syncs": await _count(p, "lastfm_loved_sync", user),
        "likes": await _count(p, "track_like", user),
        "cases": sorted(row["state"] for row in cases),
    }


@asynccontextmanager
async def _loved_listening(p: P):
    received: list[dict] = []
    async with p.owner.connect() as connection:
        driver = (await connection.get_raw_connection()).driver_connection

        def callback(_connection, _pid, _channel, payload) -> None:
            received.append(json.loads(payload))

        await driver.add_listener(LOVED_SYNC_CHANNEL, callback)
        try:
            yield received
        finally:
            await driver.remove_listener(LOVED_SYNC_CHANNEL, callback)


async def test_p1_unlink_purga_loved_conserva_likes_y_no_toca_a_otro(lp: P) -> None:
    guard, other = await lp.user(), await lp.user()
    for each in (guard, other):
        await _seed_loved(lp, each)
    assert await _loved_shape(lp, guard) == UNTOUCHED

    assert await asyncio.wait_for(lp.links.unlink(guard.user_id, None), STEP_TIMEOUT)

    assert await _loved_shape(lp, guard) == PURGED
    assert await _loved_shape(lp, other) == UNTOUCHED
    assert await lp.link_row(guard) is None


@pytest.mark.parametrize("role", ["worker", "api"])
async def test_p2_cambio_de_cuenta_purga_loved_conserva_likes_y_no_toca_a_otro(lp: P, role: str) -> None:
    store = LastFmLinkStore(lp.worker if role == "worker" else lp.api)
    guard, other = await lp.user(status="auth_error"), await lp.user()
    for each in (guard, other):
        await _seed_loved(lp, each)

    assert await asyncio.wait_for(lp.relink(store, guard, f"otra{uuid.uuid4().hex[:8]}"), STEP_TIMEOUT)

    assert await _loved_shape(lp, guard) == PURGED
    assert await _loved_shape(lp, other) == UNTOUCHED


async def test_p2_misma_cuenta_conserva_loved(lp: P) -> None:
    guard = await lp.user(status="auth_error")
    await _seed_loved(lp, guard)
    username = (await lp.link_row(guard))["lastfm_username"]

    assert await asyncio.wait_for(lp.relink(LastFmLinkStore(lp.worker), guard, username), STEP_TIMEOUT)

    assert await _loved_shape(lp, guard) == UNTOUCHED


async def test_p3_gracia_auth_error_vencida_purga_loved_y_conserva_likes(lp: P) -> None:
    guard, recent, other = await lp.user(status="auth_error"), await lp.user(status="auth_error"), await lp.user()
    for each in (guard, recent, other):
        await _seed_loved(lp, each)
    await lp.x("UPDATE lastfm_link SET status_changed_at = :t WHERE user_id = :u", u=guard.user_id, t=LONG_AGO)
    await lp.x("UPDATE lastfm_link SET status_changed_at = :t WHERE user_id = :u", u=recent.user_id, t=NOW)

    await asyncio.wait_for(lp.purger.purge_expired(NOW), STEP_TIMEOUT)

    assert await _loved_shape(lp, guard) == PURGED
    assert await lp.link_row(guard) is not None, "la gracia nunca desvincula"
    assert await _loved_shape(lp, recent) == UNTOUCHED
    assert await _loved_shape(lp, other) == UNTOUCHED


async def test_p3_unknown_user_vencido_no_purga_loved(lp: P) -> None:
    guard = await lp.user()
    await lp.fill(guard, recent_outcome="unknown_user", failing_since=LONG_AGO)
    await _seed_loved(lp, guard)

    await asyncio.wait_for(lp.purger.purge_expired(NOW), STEP_TIMEOUT)

    assert await lp.shape(guard) == (0, 0, 0, 1), "las señales sí se purgaron: el caso estaba vencido"
    assert await _loved_shape(lp, guard) == UNTOUCHED


async def test_deteccion_auth_error_vencido_con_solo_loved_sync_se_purga(lp: P) -> None:
    guard = await lp.user(status="auth_error")
    await lp.x("INSERT INTO lastfm_loved_sync (user_id) VALUES (:u)", u=guard.user_id)
    await lp.x("UPDATE lastfm_link SET status_changed_at = :t WHERE user_id = :u", u=guard.user_id, t=LONG_AGO)
    assert await lp.shape(guard) == (0, 0, 0, 0)

    await asyncio.wait_for(lp.purger.purge_expired(NOW), STEP_TIMEOUT)

    assert await _count(lp, "lastfm_loved_sync", guard.user_id) == 0


async def test_aviso_loved_sync_tras_unlink_solo_si_habia_algo_que_purgar(lp: P) -> None:
    with_data, without = await lp.user(), await lp.user()
    await _seed_loved(lp, with_data)

    async with _loved_listening(lp) as received:
        await asyncio.wait_for(lp.links.unlink(without.user_id, None), STEP_TIMEOUT)
        await asyncio.wait_for(lp.links.unlink(with_data.user_id, None), STEP_TIMEOUT)
        await asyncio.sleep(0.5)

    assert [note for note in received if note["user_id"] in {str(with_data.user_id), str(without.user_id)}] == [
        {"user_id": str(with_data.user_id)}
    ]
