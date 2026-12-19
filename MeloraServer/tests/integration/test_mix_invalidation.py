"""El aviso `personalization.invalidated`, del publicador al stream.

Publicador: rol del worker contra `melora_ci`, con un `LISTEN` real sobre los dos canales. Reenvío: escucha
real, hub real y streams `/api/v1/events` abiertos de verdad, como en `test_personalization_api`.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import uuid
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.interfaces.http.app import create_app
from melora.lastfm.personalization_notify import (
    PERSONALIZATION_CHANNEL,
    PERSONALIZATION_MIXES_CHANNEL,
    notify_mixes_invalidated,
)
from melora.lastfm.signal_store import LinkGuard
from melora.personalization.generation_state_store import TurnGuard
from melora.personalization.batch_plan import DAILY, DISCOVERY
from melora.personalization.mix_publisher_store import PostgresMixPublisherStore
from melora.platform.config import Settings
from tests.integration.test_catalog_own_download_state import _client, _owner_execute
from tests.integration.test_list_download_progress import _account
from tests.integration.test_personalization_api import (  # noqa: F401  (fixture autouse y ayudantes)
    _drain,
    _migrated_and_clean,
    _open,
    _owner_rows,
    _seed_link,
    realtime_on,
)
from tests.integration.test_readiness_evaluator import E, e  # noqa: F401  (fixture `e`)
from tests.integration.test_realtime_end_to_end import _notify, _running
from tests.integration.turn_state_fixture import with_turn_state  # noqa: F401  (fixture autouse)

pytestmark = pytest.mark.asyncio

EVENT = "personalization.invalidated"
RESYNC_EVENTS = ("account.link_changed", "lastfm.scrobbling_changed", EVENT)


# 1. Publicador ---------------------------------------------------------------------------------------


@contextlib.asynccontextmanager
async def _listening(e: E):
    received: list[tuple[str, dict]] = []
    async with e.owner.connect() as connection:
        driver = (await connection.get_raw_connection()).driver_connection

        def callback(_connection, _pid, channel, payload) -> None:
            received.append((channel, json.loads(payload)))

        for channel in (PERSONALIZATION_CHANNEL, PERSONALIZATION_MIXES_CHANNEL):
            await driver.add_listener(channel, callback)
        try:
            yield received
        finally:
            for channel in (PERSONALIZATION_CHANNEL, PERSONALIZATION_MIXES_CHANNEL):
                await driver.remove_listener(channel, callback)


async def _tracks(e: E, count: int) -> list[uuid.UUID]:
    artist = await e.artist(e.name("Band"))
    return [await e.track(artist, f"Song {n}") for n in range(count)]


async def _of(e: E, received: list[tuple[str, dict]], guard: LinkGuard) -> list[tuple[str, dict]]:
    await asyncio.sleep(0.4)
    return [(channel, note) for channel, note in received if note["user_id"] == str(guard.user_id)]


async def test_publicar_pasa_a_ready_y_avisa_del_estado_y_de_los_mixes(e: E) -> None:
    guard = await e.rdy(engine="ready")
    store = PostgresMixPublisherStore(e.worker)
    pool = await _tracks(e, 12)
    async with _listening(e) as received:
        result = await store.publish_initial(guard, (DISCOVERY, 0), pool, jitter_fraction=0.0)
        notes = await _of(e, received, guard)

    assert result.published is True
    assert (await e.row(guard))["published_state"] == "ready"
    assert sorted(channel for channel, _ in notes) == [PERSONALIZATION_CHANNEL, PERSONALIZATION_MIXES_CHANNEL]
    mixes = [note for channel, note in notes if channel == PERSONALIZATION_MIXES_CHANNEL]
    assert mixes == [{"user_id": str(guard.user_id), "scope": "mixes"}]


async def test_sin_cuenta_no_llega_ningun_aviso_ni_cambia_el_estado_de_otro_usuario(e: E) -> None:
    guard = await e.rdy(engine="ready")
    store = PostgresMixPublisherStore(e.worker)
    pool = await _tracks(e, 12)
    gone = TurnGuard(uuid.uuid4(), 0)
    async with _listening(e) as received:
        result = await store.publish_initial(gone, (DISCOVERY, 0), pool, jitter_fraction=0.0)
        assert result.published is False
        assert (await store.append(gone, (DISCOVERY, 0), pool)).published is False
        assert await store.remove_surplus_daily(gone, ()) == ()
        notes = await _of(e, received, gone)
        others = await _of(e, received, guard)

    assert notes == [] and others == []
    assert (await e.row(guard))["published_state"] == "insufficient"


async def test_sin_escritura_no_hay_aviso(e: E) -> None:
    """Con 11 pistas no se publica nada, y no hay nada que avisar."""
    guard = await e.rdy(engine="ready")
    store = PostgresMixPublisherStore(e.worker)
    pool = await _tracks(e, 11)
    async with _listening(e) as received:
        assert (await store.publish_initial(guard, (DAILY, 1), pool, jitter_fraction=0.0)).published is False
        notes = await _of(e, received, guard)

    assert notes == []


# 2. Reenvío al stream --------------------------------------------------------------------------------


async def _seed_mix(settings: Settings, user_id: uuid.UUID, slot: int = 0) -> uuid.UUID:
    mix_id = uuid.uuid4()
    await _owner_execute(
        settings,
        "INSERT INTO mix (id, user_id, kind, slot, current_generation, generated_at, is_filling, next_due_at) "
        "VALUES (:i, :u, 'discovery', :s, 1, now(), false, now() + interval '1 day')",
        {"i": mix_id, "u": user_id, "s": slot},
    )
    return mix_id


async def _emit(settings: Settings, user_id: uuid.UUID, scope: str) -> None:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await notify_mixes_invalidated(connection, user_id, scope)
    finally:
        await engine.dispose()


async def test_llega_con_los_ids_releidos_y_no_al_ajeno(realtime_on: None, test_db_env: Settings) -> None:
    owner, owner_id = await _account(test_db_env, "mx-a")
    stranger, stranger_id = await _account(test_db_env, "mx-b")
    mine = await _seed_mix(test_db_env, owner_id)
    await _seed_mix(test_db_env, stranger_id)
    app = create_app(settings=test_db_env)
    async with _running(app, test_db_env), _client(app) as client:
        own_call = await _open(app, client, owner)
        foreign_call = await _open(app, client, stranger)
        try:
            await _emit(test_db_env, owner_id, "mixes")
            assert await own_call.next_block() == (EVENT, {"scope": "mixes", "mix_ids": [str(mine)]})
            assert await _drain(foreign_call, 1.5) == []
        finally:
            await own_call.disconnect()
            await foreign_call.disconnect()


async def test_una_carga_con_ids_falsificados_no_cambia_lo_entregado(
    realtime_on: None, test_db_env: Settings
) -> None:
    owner, owner_id = await _account(test_db_env, "mx-forged")
    stranger, stranger_id = await _account(test_db_env, "mx-forged-b")
    mine = await _seed_mix(test_db_env, owner_id)
    foreign = await _seed_mix(test_db_env, stranger_id)
    app = create_app(settings=test_db_env)
    async with _running(app, test_db_env), _client(app) as client:
        call = await _open(app, client, owner)
        try:
            forged = json.dumps({"user_id": str(owner_id), "scope": "mixes", "mix_ids": [str(foreign)]})
            await _notify(test_db_env, PERSONALIZATION_MIXES_CHANNEL, forged)
            assert await _drain(call, 1.5) == []  # claves de más: se descarta
            await _emit(test_db_env, owner_id, "mixes")
            assert await call.next_block() == (EVENT, {"scope": "mixes", "mix_ids": [str(mine)]})
        finally:
            await call.disconnect()


async def test_scope_all_va_sin_ids(realtime_on: None, test_db_env: Settings) -> None:
    owner, owner_id = await _account(test_db_env, "mx-all")
    await _seed_mix(test_db_env, owner_id)
    app = create_app(settings=test_db_env)
    async with _running(app, test_db_env), _client(app) as client:
        call = await _open(app, client, owner)
        try:
            await _emit(test_db_env, owner_id, "all")
            assert await call.next_block() == (EVENT, {"scope": "all", "mix_ids": []})
        finally:
            await call.disconnect()


async def test_una_carga_invalida_se_descarta_sin_tirar_el_puente(
    realtime_on: None, test_db_env: Settings
) -> None:
    owner, owner_id = await _account(test_db_env, "mx-bad")
    mine = await _seed_mix(test_db_env, owner_id)
    app = create_app(settings=test_db_env)
    async with _running(app, test_db_env), _client(app) as client:
        call = await _open(app, client, owner)
        try:
            for payload in (
                "no es json",
                "[]",
                json.dumps({"user_id": str(owner_id), "scope": "otro"}),
                json.dumps({"user_id": "no-uuid", "scope": "mixes"}),
                json.dumps({"user_id": str(owner_id)}),
                json.dumps({"user_id": str(uuid.uuid4()), "scope": "mixes"}),  # válida pero sin usuario
            ):
                await _notify(test_db_env, PERSONALIZATION_MIXES_CHANNEL, payload)
            assert await _drain(call, 1.5) == []
            await _emit(test_db_env, owner_id, "mixes")
            assert await call.next_block() == (EVENT, {"scope": "mixes", "mix_ids": [str(mine)]})
        finally:
            await call.disconnect()


# 3. Reconexión ---------------------------------------------------------------------------------------


async def test_tras_caer_la_escucha_todos_los_conectados_reciben_scope_all(
    realtime_on: None, test_db_env: Settings
) -> None:
    owner, owner_id = await _account(test_db_env, "mx-re-a")
    other, other_id = await _account(test_db_env, "mx-re-b")
    app = create_app(settings=test_db_env)
    listener = app.state.realtime.listener
    opened: list[Any] = []
    real_connect = listener._connect

    async def recording_connect() -> Any:
        connection = await real_connect()
        opened.append(connection)
        return connection

    listener._connect = recording_connect

    def listening(index: int) -> bool:
        return len(opened) > index and PERSONALIZATION_MIXES_CHANNEL in opened[index]._listeners

    async def until(condition: Any) -> None:
        async with asyncio.timeout(15):
            while not condition():
                await asyncio.sleep(0.05)

    async with app.router.lifespan_context(app), _client(app) as client:
        await until(lambda: listening(0))
        calls = [await _open(app, client, owner), await _open(app, client, other)]
        try:
            opened[0].terminate()
            await until(lambda: listening(1))
            for call in calls:
                seen = [item for item in await _drain(call, 3.0) if item[0] in RESYNC_EVENTS]
                assert sorted(seen, key=lambda item: item[0]) == [
                    ("account.link_changed", {"provider": "lastfm", "state": None}),
                    ("lastfm.scrobbling_changed", {}),
                    (EVENT, {"scope": "all", "mix_ids": []}),
                ]
        finally:
            for call in calls:
                await call.disconnect()
