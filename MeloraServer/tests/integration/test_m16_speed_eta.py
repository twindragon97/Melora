"""M16 T1: velocidad y ETA de punta a punta (spec m16-progress §1, §8, §9).

Aviso `v` del worker -> `pg_notify` real -> escucha real -> caché/hub -> salidas:
`GET /me/downloads?view=rows` (`speed_bps`/`eta_s`), SSE `download.progress`
(`speed_bps`/`eta_s`) y filas de lista (`speed_bytes_per_second`/`eta_seconds`).
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import pytest

from melora.acquisition.models import JobPhase
from melora.acquisition.progress_notifier import PROGRESS_CHANNEL, build_progress_payload
from melora.interfaces.http.app import create_app
from melora.platform.config import Settings
from tests.integration.test_catalog_own_download_state import (
    _client,
    _owner_execute,
    _seed_album_con_una_pista,
)
from tests.integration.test_list_download_progress import (
    _account,
    _login,
    _seed_downloading_job,
)
from tests.integration.test_realtime_end_to_end import (
    SizedCall,
    _migrated_database,  # noqa: F401  (fixture autouse)
    _notify,
    _realtime_off,  # noqa: F401  (fixture autouse: escucha real activada)
    _running,
)

pytestmark = pytest.mark.asyncio

SPEED_BPS = 25
# Sembrado: 50/200 en la base; el aviso trae 100/200 a 25 B/s -> quedan 100 B -> 4 s.
NOTICE_DONE = 100
NOTICE_TOTAL = 200
EXPECTED_ETA_S = 4
CACHE_WAIT_S = 10.0


def _payload(job_id: uuid.UUID, *, seq: int = 1, speed_bps: int | None = SPEED_BPS) -> str:
    return build_progress_payload(
        job_id=job_id,
        attempt_no=1,
        seq=seq,
        bytes_done=NOTICE_DONE,
        bytes_total=NOTICE_TOTAL,
        phase=JobPhase.FETCHING,
        speed_bps=speed_bps,
    )


async def _wait_in_cache(app: Any, job_id: uuid.UUID) -> None:
    cache = app.state.realtime.progress_cache

    async def poll() -> None:
        while cache.get(job_id) is None:
            await asyncio.sleep(0.05)

    await asyncio.wait_for(poll(), CACHE_WAIT_S)


async def _row_of(client: Any, headers: dict[str, str], job_id: uuid.UUID) -> dict[str, Any]:
    response = await client.get("/api/v1/me/downloads?view=rows", headers=headers)
    assert response.status_code == 200, response.text
    (row,) = [r for r in response.json()["items"] if r["job_id"] == str(job_id)]
    return row


async def test_el_aviso_con_velocidad_llega_a_me_downloads_con_speed_y_eta(
    test_db_env: Settings,
) -> None:
    _, track_id, variant_key = await _seed_album_con_una_pista(test_db_env)
    owner, owner_id = await _account(test_db_env, "m16-rows")
    job_id = await _seed_downloading_job(
        test_db_env, track_id=track_id, variant_key=variant_key, user_id=owner_id
    )
    app = create_app(settings=test_db_env)

    async with _running(app, test_db_env), _client(app) as client:
        headers = await _login(client, owner)
        before = await _row_of(client, headers, job_id)
        assert (before["speed_bps"], before["eta_s"]) == (None, None)

        await _notify(test_db_env, PROGRESS_CHANNEL, _payload(job_id))
        await _wait_in_cache(app, job_id)

        row = await _row_of(client, headers, job_id)
        assert row["bytes_done"] == NOTICE_DONE
        assert row["speed_bps"] == SPEED_BPS
        assert row["eta_s"] == EXPECTED_ETA_S


async def test_el_aviso_con_velocidad_llega_por_sse_en_download_progress(
    test_db_env: Settings,
) -> None:
    _, track_id, variant_key = await _seed_album_con_una_pista(test_db_env)
    owner, owner_id = await _account(test_db_env, "m16-sse")
    job_id = await _seed_downloading_job(
        test_db_env, track_id=track_id, variant_key=variant_key, user_id=owner_id
    )
    app = create_app(settings=test_db_env)

    async with _running(app, test_db_env), _client(app) as client:
        headers = await _login(client, owner)
        call = SizedCall(app, "/api/v1/events", headers)
        call.start()
        try:
            await call.next_block()
            await call.next_block()
            await _notify(test_db_env, PROGRESS_CHANNEL, _payload(job_id))
            event, progress = await call.next_block()
            assert event == "download.progress"
            assert progress["job_id"] == str(job_id)
            assert progress["speed_bps"] == SPEED_BPS
            assert progress["eta_s"] == EXPECTED_ETA_S

            # Un aviso sin velocidad (`v` nulo) no inventa una.
            await _notify(test_db_env, PROGRESS_CHANNEL, _payload(job_id, seq=2, speed_bps=None))
            _, no_speed = await call.next_block()
            assert (no_speed["speed_bps"], no_speed["eta_s"]) == (None, None)
        finally:
            await call.disconnect()


async def test_job_compartido_a_ve_velocidad_y_b_pausado_ve_null_por_rows_y_sse(
    test_db_env: Settings,
) -> None:
    _, track_id, variant_key = await _seed_album_con_una_pista(test_db_env)
    user_a, a_id = await _account(test_db_env, "m16-a")
    user_b, b_id = await _account(test_db_env, "m16-b")
    job_id = await _seed_downloading_job(
        test_db_env, track_id=track_id, variant_key=variant_key, user_id=a_id
    )
    await _owner_execute(
        test_db_env,
        "INSERT INTO job_requester (id, job_id, user_id, origin, state) "
        "VALUES (gen_random_uuid(), :j, :u, 'explicit_download', 'paused')",
        {"j": job_id, "u": b_id},
    )
    app = create_app(settings=test_db_env)

    async with _running(app, test_db_env), _client(app) as client:
        headers_a = await _login(client, user_a)
        headers_b = await _login(client, user_b)
        call_a = SizedCall(app, "/api/v1/events", headers_a)
        call_b = SizedCall(app, "/api/v1/events", headers_b)
        call_a.start()
        call_b.start()
        try:
            for call in (call_a, call_b):
                await call.next_block()
                await call.next_block()

            await _notify(test_db_env, PROGRESS_CHANNEL, _payload(job_id))
            await _wait_in_cache(app, job_id)

            row_a = await _row_of(client, headers_a, job_id)
            row_b = await _row_of(client, headers_b, job_id)
            assert (row_a["speed_bps"], row_a["eta_s"]) == (SPEED_BPS, EXPECTED_ETA_S)
            assert (row_b["speed_bps"], row_b["eta_s"]) == (None, None)

            event, progress = await call_a.next_block()
            assert event == "download.progress"
            assert progress["speed_bps"] == SPEED_BPS
            # B pausó: su stream no recibe ni el aviso ni la velocidad del job de A.
            await call_b.expect_silence()
        finally:
            await call_b.disconnect()
            await call_a.disconnect()


async def test_la_fila_de_lista_del_album_lleva_speed_y_eta_y_el_ajeno_nada(
    test_db_env: Settings,
) -> None:
    album_id, track_id, variant_key = await _seed_album_con_una_pista(test_db_env)
    owner, owner_id = await _account(test_db_env, "m16-lista")
    stranger, _ = await _account(test_db_env, "m16-ajena")
    job_id = await _seed_downloading_job(
        test_db_env, track_id=track_id, variant_key=variant_key, user_id=owner_id
    )
    app = create_app(settings=test_db_env)

    async with _running(app, test_db_env), _client(app) as client:
        owner_headers = await _login(client, owner)
        stranger_headers = await _login(client, stranger)
        await _notify(test_db_env, PROGRESS_CHANNEL, _payload(job_id))
        await _wait_in_cache(app, job_id)

        own = await client.get(f"/api/v1/albums/{album_id}", headers=owner_headers)
        other = await client.get(f"/api/v1/albums/{album_id}", headers=stranger_headers)

    progress = own.json()["items"][0]["download_progress"]
    assert progress["downloaded_bytes"] == NOTICE_DONE
    assert progress["speed_bytes_per_second"] == SPEED_BPS
    assert progress["eta_seconds"] == EXPECTED_ETA_S
    assert other.json()["items"][0]["download_progress"] is None


async def test_sin_aviso_durante_mas_de_5_s_la_velocidad_y_el_eta_pasan_a_null(
    test_db_env: Settings,
) -> None:
    album_id, track_id, variant_key = await _seed_album_con_una_pista(test_db_env)
    owner, owner_id = await _account(test_db_env, "m16-caduca")
    job_id = await _seed_downloading_job(
        test_db_env, track_id=track_id, variant_key=variant_key, user_id=owner_id
    )
    app = create_app(settings=test_db_env)
    now = [1000.0]
    # El reloj de la caché es inyectable: se cambia antes del aviso para que la
    # llegada se selle con él. No hay que dormir 5 s reales.
    app.state.realtime.progress_cache._clock = lambda: now[0]

    async with _running(app, test_db_env), _client(app) as client:
        headers = await _login(client, owner)
        await _notify(test_db_env, PROGRESS_CHANNEL, _payload(job_id))
        await _wait_in_cache(app, job_id)

        now[0] += 4.9
        fresh = await _row_of(client, headers, job_id)
        assert (fresh["speed_bps"], fresh["eta_s"]) == (SPEED_BPS, EXPECTED_ETA_S)

        now[0] += 0.2  # 5.1 s desde la llegada
        stale = await _row_of(client, headers, job_id)
        assert (stale["speed_bps"], stale["eta_s"]) == (None, None)
        assert stale["bytes_done"] == NOTICE_DONE, "los bytes no caducan, sólo la velocidad"

        stale_list = await client.get(f"/api/v1/albums/{album_id}", headers=headers)
        list_progress = stale_list.json()["items"][0]["download_progress"]
        assert list_progress["speed_bytes_per_second"] is None
        assert list_progress["eta_seconds"] is None
