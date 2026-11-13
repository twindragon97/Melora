"""M24d I1c-3: paso 11 de `catalog_merge_tracks` (cancelacion de la descarga de A) contra `melora_ci`.

Importa los helpers del esqueleto. `actor` se importa tambien para que pytest resuelva el fixture en este modulo.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest

from melora.platform.config import Settings
from tests.integration.test_catalog_merge_tracks_shared import _journal
from tests.integration.test_catalog_merge_tracks_skeleton import (  # noqa: F401
    _MARK,
    _merge,
    _owner,
    _owner_rows,
    _track,
    actor,
)
from tests.integration.test_user_deletion import _insert_user

_NOW = datetime.now(timezone.utc)
_SOURCE_REF = "m24d-i1c3"


@pytest.fixture
async def cancel(test_db_env: Settings, actor):
    """Devuelve la lista de usuarios extra y limpia jobs y lotes antes de que `actor` borre pistas y artista."""
    extra_users: list[uuid.UUID] = []
    yield extra_users
    tracks = f"SELECT id FROM track WHERE title = '{_MARK}'"
    jobs = f"SELECT id FROM acquisition_job WHERE track_id IN ({tracks})"
    await _owner(test_db_env, f"DELETE FROM bulk_download_request WHERE source_ref LIKE '{_SOURCE_REF}%'", {})
    await _owner(test_db_env, f"DELETE FROM job_requester WHERE job_id IN ({jobs})", {})
    await _owner(test_db_env, f"DELETE FROM job_event WHERE job_id IN ({jobs})", {})
    await _owner(test_db_env, f"DELETE FROM acquisition_job WHERE track_id IN ({tracks})", {})
    for user_id in extra_users:
        await _owner(test_db_env, "DELETE FROM app_user WHERE id = :id", {"id": user_id})


async def _job(
    settings: Settings, track_id: uuid.UUID, state: str, *, variant_key: str | None = None
) -> uuid.UUID:
    job_id = uuid.uuid4()
    await _owner(
        settings,
        "INSERT INTO acquisition_job (id, track_id, variant_key, state, attempts, lease_recoveries, bytes_done, "
        "created_at, first_eligible_at, cancel_requested) "
        "VALUES (:id, :t, COALESCE(:v, (SELECT variant_key FROM track WHERE id = :t)), :s, 0, 0, 0, :now, :now, "
        "false)",
        {"id": job_id, "t": track_id, "v": variant_key, "s": state, "now": _NOW},
    )
    return job_id


async def _requester(settings: Settings, job_id: uuid.UUID, user_id: uuid.UUID, state: str) -> uuid.UUID:
    requester_id = uuid.uuid4()
    await _owner(
        settings,
        "INSERT INTO job_requester (id, job_id, user_id, origin, state, requested_at, eff_local_rank) "
        "VALUES (:id, :j, :u, 'explicit_download', :s, :now, 0)",
        {"id": requester_id, "j": job_id, "u": user_id, "s": state, "now": _NOW},
    )
    return requester_id


async def _job_row(settings: Settings, job_id: uuid.UUID) -> tuple:
    rows = await _owner_rows(
        settings,
        "SELECT state, cancel_requested, terminal_at IS NOT NULL FROM acquisition_job WHERE id = :j",
        {"j": job_id},
    )
    return tuple(rows[0])


async def _events(settings: Settings, job_id: uuid.UUID) -> list[tuple]:
    rows = await _owner_rows(
        settings,
        "SELECT kind, from_state, to_state FROM job_event WHERE job_id = :j ORDER BY occurred_at",
        {"j": job_id},
    )
    return [tuple(row) for row in rows]


async def _download_cancelled(settings: Settings, merge_id: uuid.UUID) -> bool:
    rows = await _owner_rows(settings, "SELECT download_cancelled FROM catalog_merge WHERE id = :m", {"m": merge_id})
    return rows[0][0]


async def _bulk(settings: Settings, user_id: uuid.UUID) -> uuid.UUID:
    bulk_id = uuid.uuid4()
    await _owner(
        settings,
        "INSERT INTO bulk_download_request (id, user_id, source_kind, source_ref, state, item_count) "
        f"VALUES (:id, :u, 'playlist', :ref, 'active', 3)",
        {"id": bulk_id, "u": user_id, "ref": f"{_SOURCE_REF}-{bulk_id}"},
    )
    return bulk_id


async def _item(
    settings: Settings,
    bulk_id: uuid.UUID,
    position: int,
    track_id: uuid.UUID,
    state: str,
    *,
    job_id: uuid.UUID | None = None,
    deferred_reason: str | None = None,
) -> uuid.UUID:
    item_id = uuid.uuid4()
    await _owner(
        settings,
        "INSERT INTO bulk_download_item (id, bulk_id, position, track_id, variant_key, job_id, state, "
        "deferred_reason) VALUES (:id, :b, :p, :t, (SELECT variant_key FROM track WHERE id = :t), :j, :s, :r)",
        {"id": item_id, "b": bulk_id, "p": position, "t": track_id, "j": job_id, "s": state, "r": deferred_reason},
    )
    return item_id


async def _item_row(settings: Settings, item_id: uuid.UUID) -> tuple:
    rows = await _owner_rows(
        settings,
        "SELECT state, deferred_reason, resolved_at IS NOT NULL FROM bulk_download_item WHERE id = :i",
        {"i": item_id},
    )
    return tuple(rows[0])


@pytest.mark.parametrize(
    ("state", "expected_job", "expected_events", "expected_cancelled"),
    [
        ("queued", ("cancelled", False, True), [("merge_cancelled", "queued", "cancelled")], True),
        (
            "downloading",
            ("downloading", True, False),
            [("merge_cancel_requested", "downloading", "downloading")],
            True,
        ),
        ("validating", ("validating", False, False), [], False),
    ],
)
async def test_each_job_state_ends_in_its_own_destination(
    test_db_env: Settings, actor, cancel, state, expected_job, expected_events, expected_cancelled
) -> None:
    a, b = [await _track(test_db_env) for _ in range(2)]
    job_id = await _job(test_db_env, a, state)

    merge_id = await _merge(test_db_env, actor, a, b)

    assert await _job_row(test_db_env, job_id) == expected_job
    assert await _events(test_db_env, job_id) == expected_events
    assert await _download_cancelled(test_db_env, merge_id) is expected_cancelled
    journal = await _journal(test_db_env, merge_id, "acquisition_job")
    assert len(journal) == (1 if expected_events else 0)
    if expected_events:
        assert journal[0][0] is None
        assert journal[0][1] == {"id": str(job_id)}
        assert journal[0][2] == (
            {"state": "queued"} if state == "queued" else {"cancel_requested": False}
        )
        assert journal[0][3] == "updated"


async def test_a_merge_without_any_job_reports_no_cancellation(test_db_env: Settings, actor, cancel) -> None:
    a, b = [await _track(test_db_env) for _ in range(2)]

    merge_id = await _merge(test_db_env, actor, a, b)

    assert await _download_cancelled(test_db_env, merge_id) is False
    assert await _journal(test_db_env, merge_id, "acquisition_job") == []


async def test_all_live_requesters_are_cancelled_and_leave_no_journal(
    test_db_env: Settings, actor, cancel
) -> None:
    first, _ = await _insert_user(test_db_env)
    second, _ = await _insert_user(test_db_env)
    third, _ = await _insert_user(test_db_env)
    cancel.extend([first, second, third])
    a, b = [await _track(test_db_env) for _ in range(2)]
    job_id = await _job(test_db_env, a, "queued")
    live_one = await _requester(test_db_env, job_id, first, "active")
    live_two = await _requester(test_db_env, job_id, second, "paused")
    already = await _requester(test_db_env, job_id, third, "cancelled")

    merge_id = await _merge(test_db_env, actor, a, b)

    rows = await _owner_rows(
        test_db_env, "SELECT id, state, resolved_at IS NOT NULL FROM job_requester WHERE job_id = :j", {"j": job_id}
    )
    by_id = {row[0]: (row[1], row[2]) for row in rows}
    assert by_id[live_one] == ("cancelled", True)
    assert by_id[live_two] == ("cancelled", True)
    assert by_id[already][0] == "cancelled"
    assert await _journal(test_db_env, merge_id, "job_requester") == []
    in_journal = await _owner_rows(
        test_db_env, "SELECT count(*) FROM catalog_merge_moved_row WHERE table_name = 'job_requester'"
    )
    assert in_journal[0][0] == 0


async def test_bulk_items_of_the_job_and_deferred_of_the_variant_are_cancelled_and_others_kept(
    test_db_env: Settings, actor, cancel
) -> None:
    owner_of_bulk, _ = await _insert_user(test_db_env)
    cancel.append(owner_of_bulk)
    a, b, other_track = [await _track(test_db_env) for _ in range(3)]
    job_id = await _job(test_db_env, a, "queued")
    other_job = await _job(test_db_env, other_track, "queued")
    bulk_id = await _bulk(test_db_env, owner_of_bulk)
    active = await _item(test_db_env, bulk_id, 1, a, "active", job_id=job_id)
    deferred = await _item(
        test_db_env, await _bulk(test_db_env, owner_of_bulk), 1, a, "deferred", deferred_reason="quota"
    )
    untouched = await _item(test_db_env, bulk_id, 3, other_track, "active", job_id=other_job)

    merge_id = await _merge(test_db_env, actor, a, b)

    assert await _item_row(test_db_env, active) == ("cancelled", None, True)
    assert await _item_row(test_db_env, deferred) == ("cancelled", None, True)
    assert await _item_row(test_db_env, untouched) == ("active", None, False)
    assert await _job_row(test_db_env, other_job) == ("queued", False, False)
    journal = await _journal(test_db_env, merge_id, "bulk_download_item")
    assert {row[1]["id"]: (row[0], row[2]) for row in journal} == {
        str(active): (owner_of_bulk, {"state": "active", "deferred_reason": None}),
        str(deferred): (owner_of_bulk, {"state": "deferred", "deferred_reason": "quota"}),
    }
    assert all(row[3] == "updated" for row in journal)


async def test_several_live_jobs_of_the_absorbed_are_each_treated_by_their_own_branch(
    test_db_env: Settings, actor, cancel
) -> None:
    a, b = [await _track(test_db_env) for _ in range(2)]
    queued = await _job(test_db_env, a, "queued")
    downloading = await _job(test_db_env, a, "downloading", variant_key=f"other-{uuid.uuid4().hex}")

    merge_id = await _merge(test_db_env, actor, a, b)

    assert await _job_row(test_db_env, queued) == ("cancelled", False, True)
    assert await _job_row(test_db_env, downloading) == ("downloading", True, False)
    assert [row[0] for row in await _events(test_db_env, queued)] == ["merge_cancelled"]
    assert [row[0] for row in await _events(test_db_env, downloading)] == ["merge_cancel_requested"]
    assert len(await _journal(test_db_env, merge_id, "acquisition_job")) == 2
    assert await _download_cancelled(test_db_env, merge_id) is True
