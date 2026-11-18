"""`POST /api/v1/admin/catalog/{kind}/{id}/merge` contra `melora_ci` (M24d S7a, spec m24d-merge §2.3, §3.2, §4.5, §5.1).

Reutiliza el sembrador y los fixtures de `test_admin_catalog_duplicates`. El merge deja filas en `catalog_merge`
y `job_event` que referencian las pistas, asi que el fixture las borra antes de que el sembrador limpie el catalogo.
"""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timezone
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from tests.integration.test_admin_catalog_duplicates import (  # noqa: F401  (fixtures: pytest las resuelve por nombre)
    _audit,
    _Catalog,
)
from tests.integration.test_me_password_end_to_end import (  # noqa: F401
    _Env,
    _account,
    client,
    env,
)

_TRIGGER_FUNCTION = "m24d_s7a_fail_job_event"
_TRIGGER = "m24d_s7a_fail_job_event_trg"
def _create_failing_function(sqlstate: str) -> str:
    return (
        f"CREATE FUNCTION {_TRIGGER_FUNCTION}() RETURNS trigger LANGUAGE plpgsql AS $body$ BEGIN "
        f"RAISE EXCEPTION 'secret-message' USING ERRCODE = '{sqlstate}', DETAIL = 'Key (secret)=(detail)'; "
        "END $body$"
    )


def _path(kind: str, track_id: uuid.UUID) -> str:
    return f"/api/v1/admin/catalog/{kind}/{track_id}/merge"


@pytest.fixture
async def catalog(env: _Env) -> AsyncIterator[_Catalog]:
    seeded = _Catalog(env)
    try:
        yield seeded
    finally:
        async with env.owner_engine.begin() as connection:
            params = {"tracks": seeded.track_ids}
            await connection.execute(text(f"DROP TRIGGER IF EXISTS {_TRIGGER} ON job_event"))
            await connection.execute(text(f"DROP FUNCTION IF EXISTS {_TRIGGER_FUNCTION}()"))
            await connection.execute(
                text("DELETE FROM catalog_merge WHERE absorbed_id = ANY(:tracks) OR survivor_id = ANY(:tracks)"),
                params,
            )
            await connection.execute(
                text(
                    "DELETE FROM job_event WHERE job_id IN "
                    "(SELECT id FROM acquisition_job WHERE track_id = ANY(:tracks))"
                ),
                params,
            )
        await seeded.cleanup()


async def _job(env: _Env, track_id: uuid.UUID, state: str) -> uuid.UUID:
    job_id = uuid.uuid4()
    now = datetime.now(timezone.utc)
    async with env.owner_engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO acquisition_job (id, track_id, variant_key, state, attempts, lease_recoveries, "
                "bytes_done, created_at, first_eligible_at, cancel_requested) "
                "VALUES (:id, :t, :vk, :s, 0, 0, 0, :now, :now, false)"
            ),
            {"id": job_id, "t": track_id, "vk": uuid.uuid4().hex, "s": state, "now": now},
        )
    return job_id


async def _rows(env: _Env, sql: str, **params: Any) -> list[Any]:
    async with env.owner_engine.begin() as connection:
        return list((await connection.execute(text(sql), params)).all())


async def _job_row(env: _Env, job_id: uuid.UUID) -> tuple[Any, ...]:
    return tuple((await _rows(env, "SELECT state, cancel_requested FROM acquisition_job WHERE id = :j", j=job_id))[0])


async def _merged_into(env: _Env, track_id: uuid.UUID) -> uuid.UUID | None:
    return (await _rows(env, "SELECT merged_into_id FROM track WHERE id = :t", t=track_id))[0][0]


async def _pair(catalog: _Catalog) -> tuple[uuid.UUID, uuid.UUID]:
    artist_id = await catalog.artist()
    return await catalog.track(artist_id), await catalog.track(artist_id)


async def test_merge_returns_the_four_fields_and_they_match_catalog_merge(
    env: _Env, client: httpx.AsyncClient, catalog: _Catalog
) -> None:
    admin = await _account(env, "owner")
    absorbed, survivor = await _pair(catalog)

    response = await client.post(
        _path("track", absorbed), json={"into_id": str(survivor), "reason": "same song"}, headers=admin.headers
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {"merge_id", "survivor_id", "audio_outcome", "download_cancelled"}
    assert body["survivor_id"] == str(survivor)
    stored = await _rows(
        env,
        "SELECT id, absorbed_id, survivor_id, audio_outcome, download_cancelled, reason FROM catalog_merge "
        "WHERE absorbed_id = :a",
        a=absorbed,
    )
    assert len(stored) == 1
    merge_id, absorbed_id, survivor_id, audio_outcome, download_cancelled, reason = stored[0]
    assert str(merge_id) == body["merge_id"]
    assert (absorbed_id, survivor_id) == (absorbed, survivor)
    assert audio_outcome == body["audio_outcome"]
    assert download_cancelled is body["download_cancelled"]
    assert reason == "same song"
    assert await _merged_into(env, absorbed) == survivor


async def test_repeating_the_same_request_is_409_stale(env: _Env, client: httpx.AsyncClient, catalog: _Catalog) -> None:
    admin = await _account(env, "owner")
    absorbed, survivor = await _pair(catalog)
    request = {"into_id": str(survivor)}

    first = await client.post(_path("track", absorbed), json=request, headers=admin.headers)
    second = await client.post(_path("track", absorbed), json=request, headers=admin.headers)

    assert first.status_code == 200, first.text
    assert second.status_code == 409, second.text
    assert second.json()["code"] == "merge.stale"
    assert len(await _audit(env, "catalog.track.merged")) == 1


async def test_audit_carries_only_the_four_ids_and_no_user_or_counts(
    env: _Env, client: httpx.AsyncClient, catalog: _Catalog
) -> None:
    admin = await _account(env, "owner")
    absorbed, survivor = await _pair(catalog)

    response = await client.post(_path("track", absorbed), json={"into_id": str(survivor)}, headers=admin.headers)

    assert response.status_code == 200, response.text
    events = await _audit(env, "catalog.track.merged")
    assert len(events) == 1
    event = events[0]
    summary = event["change_summary"]
    assert set(summary) == {"merge_id", "kind", "absorbed_id", "survivor_id"}
    assert summary == {
        "merge_id": response.json()["merge_id"],
        "kind": "track",
        "absorbed_id": str(absorbed),
        "survivor_id": str(survivor),
    }
    assert not any(isinstance(value, (int, float)) for value in summary.values())
    assert str(admin.user_id) not in json.dumps(summary)
    assert event["resource_type"] == "track"
    assert event["resource_id"] == str(absorbed)
    assert event["actor_user_id"] == admin.user_id
    assert event["target_user_id"] is None


async def test_failure_after_cancelling_leaves_the_job_alive_and_no_merge(
    env: _Env, client: httpx.AsyncClient, catalog: _Catalog, caplog: pytest.LogCaptureFixture
) -> None:
    admin = await _account(env, "owner")
    absorbed, survivor = await _pair(catalog)
    job_id = await _job(env, absorbed, "queued")
    # La funcion cancela el job (UPDATE) y despues inserta el `job_event`: un fallo de integridad ahi llega
    # cuando el job ya esta cancelado dentro de la transaccion.
    async with env.owner_engine.begin() as connection:
        await connection.execute(text(_create_failing_function("23505")))
        await connection.execute(
            text(f"CREATE TRIGGER {_TRIGGER} BEFORE INSERT ON job_event FOR EACH ROW EXECUTE FUNCTION {_TRIGGER_FUNCTION}()")
        )

    with caplog.at_level(logging.DEBUG):
        response = await client.post(_path("track", absorbed), json={"into_id": str(survivor)}, headers=admin.headers)

    assert response.status_code == 409, response.text
    assert response.json()["code"] == "merge.conflict"
    assert "Nothing was changed" in response.json()["detail"]
    assert await _job_row(env, job_id) == ("queued", False)
    assert await _rows(env, "SELECT 1 FROM catalog_merge WHERE absorbed_id = :a", a=absorbed) == []
    assert await _merged_into(env, absorbed) is None
    assert await _audit(env, "catalog.track.merged") == []
    assert "secret" not in response.text and "message_detail" not in response.text
    assert "secret" not in caplog.text and "message_detail" not in caplog.text


async def test_downloading_ends_in_cancel_requested_and_validating_is_untouched(
    env: _Env, client: httpx.AsyncClient, catalog: _Catalog
) -> None:
    admin = await _account(env, "owner")
    downloading_absorbed, survivor = await _pair(catalog)
    downloading_job = await _job(env, downloading_absorbed, "downloading")
    validating_absorbed, other_survivor = await _pair(catalog)
    validating_job = await _job(env, validating_absorbed, "validating")

    first = await client.post(
        _path("track", downloading_absorbed), json={"into_id": str(survivor)}, headers=admin.headers
    )
    second = await client.post(
        _path("track", validating_absorbed), json={"into_id": str(other_survivor)}, headers=admin.headers
    )

    assert first.status_code == 200 and second.status_code == 200, (first.text, second.text)
    assert first.json()["download_cancelled"] is True
    assert await _job_row(env, downloading_job) == ("downloading", True)
    assert second.json()["download_cancelled"] is False
    assert await _job_row(env, validating_job) == ("validating", False)


async def test_a_listener_without_catalog_correct_gets_403_and_nothing_changes(
    env: _Env, client: httpx.AsyncClient, catalog: _Catalog
) -> None:
    listener = await _account(env, "listener")
    absorbed, survivor = await _pair(catalog)

    response = await client.post(_path("track", absorbed), json={"into_id": str(survivor)}, headers=listener.headers)

    assert response.status_code == 403
    assert await _merged_into(env, absorbed) is None


async def test_validation_not_found_and_artist_kind(env: _Env, client: httpx.AsyncClient, catalog: _Catalog) -> None:
    admin = await _account(env, "owner")
    absorbed, survivor = await _pair(catalog)

    same = await client.post(_path("track", absorbed), json={"into_id": str(absorbed)}, headers=admin.headers)
    long_reason = await client.post(
        _path("track", absorbed), json={"into_id": str(survivor), "reason": "x" * 501}, headers=admin.headers
    )
    missing = await client.post(_path("track", survivor), json={"into_id": str(uuid.uuid4())}, headers=admin.headers)
    missing_absorbed = await client.post(
        _path("track", uuid.uuid4()), json={"into_id": str(survivor)}, headers=admin.headers
    )
    # Desde S12-4 la vista previa de artistas tambien esta abierta, asi que ya no queda ninguna puerta
    # `catalog.duplicates_kind_unavailable`: con ids de PISTA pedidos como artista, lo correcto es un 404 normal.
    artist = await client.get(
        f"/api/v1/admin/catalog/artist/{absorbed}/merge-preview", params={"into": str(survivor)}, headers=admin.headers
    )
    at_limit = await client.post(
        _path("track", absorbed), json={"into_id": str(survivor), "reason": "x" * 500}, headers=admin.headers
    )

    assert same.status_code == 422, same.text
    assert same.json()["code"] == "validation_error"
    assert long_reason.status_code == 422, long_reason.text
    assert missing.status_code == 404 and missing_absorbed.status_code == 404
    assert missing.json()["code"] == "not_found"
    assert artist.status_code == 404
    assert artist.json()["code"] == "not_found"
    assert at_limit.status_code == 200, at_limit.text


async def test_a_locked_row_gives_409_busy_instead_of_waiting_forever(
    env: _Env, client: httpx.AsyncClient, catalog: _Catalog
) -> None:
    admin = await _account(env, "owner")
    absorbed, survivor = await _pair(catalog)

    async with env.owner_engine.connect() as holder:
        async with holder.begin():
            await holder.execute(text("SELECT id FROM track WHERE id = :t FOR UPDATE"), {"t": survivor})
            # Sin `SET LOCAL lock_timeout` la peticion esperaria al bloqueo para siempre: el limite de la
            # prueba convierte ese cuelgue en un fallo visible.
            response = await asyncio.wait_for(
                client.post(_path("track", absorbed), json={"into_id": str(survivor)}, headers=admin.headers),
                timeout=20,
            )

    assert response.status_code == 409, response.text
    assert response.json()["code"] == "merge.busy"
    assert await _merged_into(env, absorbed) is None
    assert await _audit(env, "catalog.track.merged") == []


async def test_a_deadlock_sqlstate_is_translated_to_busy_without_leaking_detail(
    env: _Env, client: httpx.AsyncClient, catalog: _Catalog, caplog: pytest.LogCaptureFixture
) -> None:
    """Prueba el MAPEO de `40P01` a `merge.busy`, no un interbloqueo real: el error lo inyecta un disparador
    con ese `SQLSTATE` (real para el driver, pero no nacido de dos transacciones cruzadas)."""
    admin = await _account(env, "owner")
    absorbed, survivor = await _pair(catalog)
    job_id = await _job(env, absorbed, "queued")
    async with env.owner_engine.begin() as connection:
        await connection.execute(text(_create_failing_function("40P01")))
        await connection.execute(
            text(f"CREATE TRIGGER {_TRIGGER} BEFORE INSERT ON job_event FOR EACH ROW EXECUTE FUNCTION {_TRIGGER_FUNCTION}()")
        )

    with caplog.at_level(logging.DEBUG):
        response = await client.post(_path("track", absorbed), json={"into_id": str(survivor)}, headers=admin.headers)

    assert response.status_code == 409, response.text
    assert response.json()["code"] == "merge.busy"
    assert await _job_row(env, job_id) == ("queued", False)
    assert await _merged_into(env, absorbed) is None
    assert "secret" not in response.text and "secret" not in caplog.text
