"""«Try again» bajo carrera y sobre items de lote (M24c-5 I5c, spec §5.2.1 puntos 1 y 2, §5.7).

Mismo escenario que `test_try_again_does_not_touch_others.py`: A y B piden la misma pista, el job
`failed` es compartido y los dos conservan su fila `active` sobre él.
"""

from __future__ import annotations

import asyncio
import uuid

import pytest

from melora.acquisition import store
from melora.platform.config import Settings
from tests.integration.test_try_again_does_not_touch_others import (  # noqa: F401  (fixture autouse)
    _migrated,
    _click,
    _job_states,
    _owner_execute,
    _requester_rows,
    _rows,
    _Scene,
    _scene,
)


async def _variant(settings: Settings, job_id: uuid.UUID):
    (row,) = await _rows(
        settings,
        "SELECT track_id, variant_key FROM acquisition_job WHERE id = :j",
        {"j": job_id},
    )
    return row


async def _seed_bulk_item(
    settings: Settings,
    *,
    user_id: uuid.UUID,
    job_id: uuid.UUID,
    state: str,
    failure_class: str | None = None,
) -> uuid.UUID:
    """Un lote propio con un item sobre `job_id`. Un lote por item: el índice único
    `(bulk_id, track_id, variant_key)` impide dos items de la misma pista en un lote."""
    variant = await _variant(settings, job_id)
    bulk_id = uuid.uuid4()
    item_id = uuid.uuid4()
    await _owner_execute(
        settings,
        "INSERT INTO bulk_download_request (id, user_id, source_kind, source_ref, state, item_count) "
        "VALUES (:b, :u, 'playlist', :ref, 'active', 1)",
        {"b": bulk_id, "u": user_id, "ref": str(uuid.uuid4())},
    )
    await _owner_execute(
        settings,
        "INSERT INTO bulk_download_item (id, bulk_id, position, track_id, variant_key, job_id, "
        "state, failure_class) VALUES (:i, :b, 0, :t, :v, :j, :s, :f)",
        {
            "i": item_id,
            "b": bulk_id,
            "t": variant.track_id,
            "v": variant.variant_key,
            "j": job_id,
            "s": state,
            "f": failure_class,
        },
    )
    return item_id


async def _item(settings: Settings, item_id: uuid.UUID):
    (row,) = await _rows(
        settings,
        "SELECT job_id, state, failure_class FROM bulk_download_item WHERE id = :i",
        {"i": item_id},
    )
    return row


async def test_dos_reintentos_concurrentes_dejan_un_unico_job_vivo(
    test_db_env: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    scene = await _scene(test_db_env)

    # Barrera: las dos peticiones llegan al INSERT habiendo visto ya «no hay job vivo».
    original = store.create_job_if_absent
    arrived = 0
    both_arrived = asyncio.Event()

    async def _gated(*args: object, **kwargs: object):
        nonlocal arrived
        arrived += 1
        if arrived >= 2:
            both_arrived.set()
        await asyncio.wait_for(both_arrived.wait(), timeout=15)
        return await original(*args, **kwargs)

    monkeypatch.setattr(store, "create_job_if_absent", _gated)

    response_a, response_b = await asyncio.gather(
        _click(scene.app, scene.a, on_failed="retry"),
        _click(scene.app, scene.b, on_failed="retry"),
    )

    assert response_a.status_code == 202, response_a.json()
    assert response_b.status_code == 202, response_b.json()
    assert arrived == 2
    job_a = uuid.UUID(str(response_a.json()["download"]["job_id"]))
    job_b = uuid.UUID(str(response_b.json()["download"]["job_id"]))
    assert job_a == job_b != scene.failed_job
    states = await _job_states(test_db_env)
    assert set(states) == {scene.failed_job, job_a}
    assert states[scene.failed_job] == "failed"
    for person in (scene.a, scene.b):
        rows = await _requester_rows(test_db_env, person.user_id)
        assert {(r.job_id, r.state) for r in rows} == {
            (scene.failed_job, "cancelled"),
            (job_a, "active"),
        }


async def test_el_reapuntado_solo_mueve_el_item_active_propio(test_db_env: Settings) -> None:
    scene = await _scene(test_db_env)
    a_active = await _seed_bulk_item(
        test_db_env, user_id=scene.a.user_id, job_id=scene.failed_job, state="active"
    )
    a_failed = await _seed_bulk_item(
        test_db_env,
        user_id=scene.a.user_id,
        job_id=scene.failed_job,
        state="failed",
        failure_class="previous_failure",
    )
    b_active = await _seed_bulk_item(
        test_db_env, user_id=scene.b.user_id, job_id=scene.failed_job, state="active"
    )

    response = await _click(scene.app, scene.a, on_failed="retry")

    assert response.status_code == 202, response.json()
    new_job = uuid.UUID(str(response.json()["download"]["job_id"]))
    assert new_job != scene.failed_job
    moved = await _item(test_db_env, a_active)
    assert (moved.job_id, moved.state) == (new_job, "active")
    kept_failed = await _item(test_db_env, a_failed)
    assert (kept_failed.job_id, kept_failed.state) == (scene.failed_job, "failed")
    other = await _item(test_db_env, b_active)
    assert (other.job_id, other.state) == (scene.failed_job, "active")


async def test_el_reapuntado_tambien_ocurre_en_la_rama_de_convergencia(
    test_db_env: Settings,
) -> None:
    scene = await _scene(test_db_env)
    b_active = await _seed_bulk_item(
        test_db_env, user_id=scene.b.user_id, job_id=scene.failed_job, state="active"
    )
    a_response = await _click(scene.app, scene.a, on_failed="retry")
    assert a_response.status_code == 202, a_response.json()
    a_job = uuid.UUID(str(a_response.json()["download"]["job_id"]))
    assert (await _item(test_db_env, b_active)).job_id == scene.failed_job

    response = await _click(scene.app, scene.b, on_failed="retry")

    assert response.status_code == 202, response.json()
    assert uuid.UUID(str(response.json()["download"]["job_id"])) == a_job
    moved = await _item(test_db_env, b_active)
    assert (moved.job_id, moved.state) == (a_job, "active")
