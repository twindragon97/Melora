"""M14 F-IT2: carreras del tope diario y de `track_recording` contra PostgreSQL real.

1. R1b-H2: un clic y el drenador del mismo usuario a cap-1. Determinista, no
   repetido: se fuerza el entrelazado. El primero en llegar cuenta el tope y se
   queda esperando en `_ensure_under_cap`; el segundo se lanza despues. Con la
   clave 5 el segundo no llega a contar hasta que el primero confirma (la espera
   del primero caduca sola); sin ella los dos cuentan 2 y los dos escriben (cap+1).
2. Carrera perdida entre usuarios distintos (la clave 5 ya no serializa a dos
   usuarios): una sola pista, un `confirmed` y un `reused`, sin huerfanos.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

import melora.catalog.search_result_materialization as materialization
from melora.audit.search_result_audit import SearchResultDailyCapReachedError
from melora.data.migrate import apply_migrations
from melora.platform.config import Settings
from tests.integration.test_bulk_download_service import (
    _TRUNCATE,
    _owner_execute,
    _owner_rows,
)
from tests.integration.test_bulk_drainer_provider import (
    _World,
    _create_external,
    _external,
    _items,
)
from tests.integration.test_search_result_materialization import (
    _CONFIRMED,
    _REUSED,
    _SESSION_ID,
    _CreditProvider,
    _details,
    _seed_audit_event,
)
from tests.integration.test_search_result_materialization_concurrency import (
    _Gate,
    _audit_counts,
    _gather,
    _orphan_artists,
    _video_id,
)

pytestmark = pytest.mark.asyncio

_PREFIX = "bulkfit2-"
_CAP = 3
_BIG_CAP = 10_000
_SECOND_TASK_WAIT_S = 1.5
_STEP_TIMEOUT_S = 30


@pytest.fixture(autouse=True)
async def _clean(test_db_env: Settings):
    await apply_migrations()
    await _wipe(test_db_env)
    yield
    await _wipe(test_db_env)


async def _wipe(settings: Settings) -> None:
    await _owner_execute(settings, _TRUNCATE)
    await _owner_execute(settings, "TRUNCATE audit_event, user_tombstone, security_journal_entry")
    await _owner_execute(settings, f"DELETE FROM app_user WHERE username LIKE '{_PREFIX}%'")


@pytest.fixture
async def world(test_db_env: Settings):
    holder = _World(test_db_env, cap=_CAP)
    yield holder
    await holder.dispose()


async def _make_user(settings: Settings) -> uuid.UUID:
    user_id = uuid.uuid4()
    username = f"{_PREFIX}{user_id.hex[:12]}"
    await _owner_execute(
        settings,
        "INSERT INTO app_user (id, username, email, display_name, password_hash, "
        "role, status, created_at, updated_at, subject_digest, digest_key_version) "
        "VALUES (:id, :u, :e, 'Fit2', "
        "'$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo', "
        "'listener', 'active', now(), now(), sha256(convert_to(CAST(CAST(:id AS uuid) AS text), 'UTF8')), 1)",
        {"id": user_id, "u": username, "e": f"{username}@example.test"},
    )
    return user_id


async def _count(settings: Settings, table: str) -> int:
    return int((await _owner_rows(settings, f"SELECT count(*) AS n FROM {table}"))[0]["n"])


@pytest.mark.parametrize("first", ["drainer", "click"])
async def test_clic_y_drenador_a_cap_menos_uno_no_superan_el_tope(
    test_db_env: Settings, world: _World, monkeypatch: pytest.MonkeyPatch, first: str
) -> None:
    user = await _make_user(test_db_env)
    for _ in range(_CAP - 1):
        await _seed_audit_event(test_db_env, user, _CONFIRMED)
    bulk_id = await _create_external(world, user, _external(1))
    drainer = world.drainer()
    click_engine = world._engine()

    arrivals = 0
    first_arrived = asyncio.Event()
    second_counted = asyncio.Event()
    release_first = asyncio.Event()
    original = materialization._ensure_under_cap

    async def counted_then_held(*args: Any, **kwargs: Any) -> None:
        nonlocal arrivals
        await original(*args, **kwargs)  # el recuento del tope: pasa a cap-1
        arrivals += 1
        if arrivals == 1:
            first_arrived.set()
            await release_first.wait()
        else:
            second_counted.set()

    monkeypatch.setattr(materialization, "_ensure_under_cap", counted_then_held)

    def start_drainer() -> asyncio.Task:
        return asyncio.create_task(drainer.run_turn())

    def start_click() -> asyncio.Task:
        return asyncio.create_task(
            materialization.materialize_search_result(
                click_engine,
                user_id=user,
                session_id=_SESSION_ID,
                details=_details(video_id=_video_id("click", 1)),
                cap=_CAP,
                provider=_CreditProvider(None),  # type: ignore[arg-type]
            )
        )

    starters = {"drainer": start_drainer, "click": start_click}
    other = "click" if first == "drainer" else "drainer"
    tasks: dict[str, asyncio.Task] = {first: starters[first]()}
    try:
        await asyncio.wait_for(first_arrived.wait(), _STEP_TIMEOUT_S)
        tasks[other] = starters[other]()
        try:  # sin la clave 5 el segundo cuenta aqui; con ella queda bloqueado
            await asyncio.wait_for(second_counted.wait(), _SECOND_TASK_WAIT_S)
        except asyncio.TimeoutError:
            pass
        release_first.set()
        done = await asyncio.wait_for(
            asyncio.gather(tasks["drainer"], tasks["click"], return_exceptions=True),
            _STEP_TIMEOUT_S,
        )
    finally:
        release_first.set()
        for task in tasks.values():
            if not task.done():
                task.cancel()
    drain_result, click_result = done

    click_ok = not isinstance(click_result, BaseException)
    if not click_ok:
        assert isinstance(click_result, SearchResultDailyCapReachedError), click_result
    assert not isinstance(drain_result, BaseException), drain_result
    drainer_ok = drain_result.admitted == 1

    counted = sum((await _audit_counts(test_db_env, user)).values())
    print(f"\nF-IT2.1 primero={first} click_ok={click_ok} drainer_ok={drainer_ok} audit={counted}")
    assert counted == _CAP
    assert click_ok != drainer_ok, "debe pasar exactamente uno de los dos"
    if not drainer_ok:
        assert drain_result.still_deferred == 1
        (item,) = await _items(test_db_env, bulk_id)
        assert (item["state"], item["deferred_reason"]) == ("deferred", "daily_cap")
        assert item["track_id"] is None


async def test_dos_usuarios_pulsan_el_mismo_video_nuevo_una_pista_un_confirmed_un_reused(
    test_db_env: Settings, world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    users = [await _make_user(test_db_env) for _ in range(2)]
    gate = _Gate(monkeypatch, parties=2)
    engine: AsyncEngine = world._engine()
    details = _details(video_id=_video_id("lost", 1))

    outcomes = await _gather(engine, [(user, details) for user in users], _BIG_CAP)

    assert not [o for o in outcomes if isinstance(o, BaseException)], outcomes
    assert gate.lost_races == 1, "la barrera debia forzar la carrera perdida sobre track_recording"
    assert sorted(o.kind for o in outcomes) == ["created", "reused"]
    assert outcomes[0].track_id == outcomes[1].track_id
    assert await _count(test_db_env, "track") == 1
    assert await _count(test_db_env, "track_recording") == 1
    assert await _count(test_db_env, "artist") == 1
    assert await _orphan_artists(test_db_env) == 0
    actions = sorted(
        row["action"]
        for row in await _owner_rows(
            test_db_env,
            "SELECT action FROM audit_event WHERE action IN (:c, :r)",
            {"c": _CONFIRMED, "r": _REUSED},
        )
    )
    assert actions == sorted([_CONFIRMED, _REUSED])
