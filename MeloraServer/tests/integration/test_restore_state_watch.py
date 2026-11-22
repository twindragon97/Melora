"""Defensa `LISTEN` de ADR-0010 §3.3.1 (M25 P4): `api` para cuando `restore_reconciliation` deja de ser `idle`.

`LISTEN` real contra `melora_ci` (como la prueba de la 0085). El interruptor
`MELORA_RESTORE_WATCH_ENABLED` está apagado por la fixture `autouse` del `conftest`; las pruebas
de `create_app` lo encienden a propósito.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

import asyncpg
import pytest

from melora.data.migrate import apply_migrations
from melora.platform.config import Settings
from melora.realtime.listener import connect_with_app_role
from melora.realtime.restore_state_watch import RESTORE_STATE_CHANNEL, RestoreStateWatcher
from tests.integration.test_scheduler_claim import _owner_run

_RESET_SQL = (
    "UPDATE restore_reconciliation SET state = 'idle', claimed_by = NULL, lease_expires_at = NULL, "
    "heartbeat_at = NULL, failed_step = NULL, error_code = NULL WHERE id = 1"
)
_TO_RUNNING_SQL = (
    "UPDATE restore_reconciliation SET state = 'running', claimed_by = 'replica-a', "
    "lease_expires_at = now() + interval '1 minute' WHERE id = 1"
)
_WAIT_SECONDS = 5.0
_QUIET_SECONDS = 0.7


@pytest.fixture
async def migrated(test_db_env: Settings) -> AsyncIterator[Settings]:
    await apply_migrations()
    await _owner_run(test_db_env, _RESET_SQL)
    yield test_db_env
    await _owner_run(test_db_env, _RESET_SQL)


async def _stop_watcher(task: "asyncio.Task[None]") -> None:
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass


async def _wait_listening(settings: Settings, connections: list[asyncpg.Connection], count: int) -> None:
    """Espera a que el vigilante tenga `count` conexiones abiertas y suscritas."""
    deadline = asyncio.get_running_loop().time() + _WAIT_SECONDS
    while len(connections) < count:
        assert asyncio.get_running_loop().time() < deadline, "el vigilante no llegó a conectar"
        await asyncio.sleep(0.05)
    await asyncio.sleep(0.2)  # el LISTEN va justo después de conectar


def _recording_connect(connections: list[asyncpg.Connection]):
    async def connect(settings: Settings) -> asyncpg.Connection:
        connection = await connect_with_app_role(settings)
        connections.append(connection)
        return connection

    return connect


async def test_un_cambio_real_de_estado_senala_la_parada(migrated: Settings) -> None:
    stop = asyncio.Event()
    connections: list[asyncpg.Connection] = []
    watcher = RestoreStateWatcher(migrated, stop, connect=_recording_connect(connections))
    task = asyncio.create_task(watcher.run())
    try:
        await _wait_listening(migrated, connections, 1)
        assert not stop.is_set()
        await _owner_run(migrated, _TO_RUNNING_SQL)
        await asyncio.wait_for(stop.wait(), _WAIT_SECONDS)
        await asyncio.wait_for(task, _WAIT_SECONDS)  # tras señalar, deja de escuchar
    finally:
        await _stop_watcher(task)


async def test_una_notificacion_idle_no_senala_nada(migrated: Settings) -> None:
    stop = asyncio.Event()
    connections: list[asyncpg.Connection] = []
    watcher = RestoreStateWatcher(migrated, stop, connect=_recording_connect(connections))
    task = asyncio.create_task(watcher.run())
    try:
        await _wait_listening(migrated, connections, 1)
        await _owner_run(migrated, "SELECT pg_notify(:channel, 'idle')", {"channel": RESTORE_STATE_CHANNEL})
        await asyncio.sleep(_QUIET_SECONDS)
        assert not stop.is_set()
        assert not task.done()
        # Control positivo: la conexión sí escucha, así que el silencio de arriba es de verdad.
        await _owner_run(migrated, _TO_RUNNING_SQL)
        await asyncio.wait_for(stop.wait(), _WAIT_SECONDS)
    finally:
        await _stop_watcher(task)


@pytest.mark.parametrize("payload", ["running", "pending", "failed", "algo-desconocido"])
async def test_un_aviso_falso_con_la_base_en_idle_no_para_nada(migrated: Settings, payload: str) -> None:
    """A-1: `NOTIFY` no está autenticado; el aviso es una pista y la base manda."""
    stop = asyncio.Event()
    connections: list[asyncpg.Connection] = []
    watcher = RestoreStateWatcher(migrated, stop, connect=_recording_connect(connections))
    task = asyncio.create_task(watcher.run())
    try:
        await _wait_listening(migrated, connections, 1)
        await _owner_run(migrated, "SELECT pg_notify(:channel, :payload)", {"channel": RESTORE_STATE_CHANNEL, "payload": payload})
        await asyncio.sleep(_QUIET_SECONDS)
        assert not stop.is_set()
        assert not task.done()
        # Control positivo: el vigilante sigue escuchando y un cambio real sí para.
        await _owner_run(migrated, _TO_RUNNING_SQL)
        await asyncio.wait_for(stop.wait(), _WAIT_SECONDS)
    finally:
        await _stop_watcher(task)


class _FailingFirstReads:
    """Delega en la conexión real, pero `fetchval` falla las primeras `failures` veces."""

    def __init__(self, connection: asyncpg.Connection, failures: int) -> None:
        self._connection = connection
        self.failures_left = failures
        self.attempts = 0

    def __getattr__(self, name: str):
        return getattr(self._connection, name)

    async def fetchval(self, *args, **kwargs):
        self.attempts += 1
        if self.failures_left > 0:
            self.failures_left -= 1
            raise OSError("la lectura falla")
        return await self._connection.fetchval(*args, **kwargs)


async def test_si_la_relectura_falla_no_para_y_sigue_escuchando(migrated: Settings) -> None:
    stop = asyncio.Event()
    proxies: list[_FailingFirstReads] = []

    async def connect(settings: Settings) -> asyncpg.Connection:
        proxy = _FailingFirstReads(await connect_with_app_role(settings), failures=1)
        proxies.append(proxy)
        return proxy  # type: ignore[return-value]

    watcher = RestoreStateWatcher(migrated, stop, connect=connect)
    task = asyncio.create_task(watcher.run())
    try:
        await _wait_listening(migrated, proxies, 1)
        # Cambio real, pero la primera lectura falla: una lectura fallida no es una confirmación.
        await _owner_run(migrated, _TO_RUNNING_SQL)
        deadline = asyncio.get_running_loop().time() + _WAIT_SECONDS
        while proxies[0].attempts < 1:
            assert asyncio.get_running_loop().time() < deadline, "no se intentó la relectura"
            await asyncio.sleep(0.05)
        await asyncio.sleep(_QUIET_SECONDS)
        assert not stop.is_set()
        assert not task.done()
        # Sigue vivo: el siguiente aviso, con la lectura ya sana, confirma y para.
        await _owner_run(migrated, "SELECT pg_notify(:channel, 'running')", {"channel": RESTORE_STATE_CHANNEL})
        await asyncio.wait_for(stop.wait(), _WAIT_SECONDS)
    finally:
        await _stop_watcher(task)


async def test_perder_la_conexion_no_para_nada_y_se_reintenta(migrated: Settings) -> None:
    stop = asyncio.Event()
    connections: list[asyncpg.Connection] = []
    watcher = RestoreStateWatcher(
        migrated, stop, connect=_recording_connect(connections), initial_delay_seconds=0.05, max_delay_seconds=0.1
    )
    task = asyncio.create_task(watcher.run())
    try:
        await _wait_listening(migrated, connections, 1)
        connections[0].terminate()
        await _wait_listening(migrated, connections, 2)
        assert not stop.is_set()
        assert not task.done()
        # La conexión nueva escucha de verdad.
        await _owner_run(migrated, _TO_RUNNING_SQL)
        await asyncio.wait_for(stop.wait(), _WAIT_SECONDS)
    finally:
        await _stop_watcher(task)


async def test_un_fallo_al_conectar_se_reintenta_sin_matar_la_tarea(migrated: Settings) -> None:
    stop = asyncio.Event()
    attempts: list[int] = []

    async def failing_connect(settings: Settings) -> asyncpg.Connection:
        attempts.append(1)
        raise OSError("base caida")

    watcher = RestoreStateWatcher(
        migrated, stop, connect=failing_connect, initial_delay_seconds=0.02, max_delay_seconds=0.05
    )
    task = asyncio.create_task(watcher.run())
    try:
        await asyncio.sleep(0.5)
        assert len(attempts) >= 3
        assert not task.done()
        assert not stop.is_set()
    finally:
        await _stop_watcher(task)


async def test_create_app_con_la_defensa_encendida_arranca_y_para_su_tarea(
    migrated: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    from melora.interfaces.http.app import create_app

    monkeypatch.setenv("MELORA_RESTORE_WATCH_ENABLED", "true")
    stop = asyncio.Event()
    app = create_app(migrated, restore_stop_event=stop)
    assert app.state.restore_state_watcher is not None
    async with app.router.lifespan_context(app):
        tasks = [t for t in asyncio.all_tasks() if t.get_name() == "restore-state-watch"]
        assert len(tasks) == 1
        await asyncio.sleep(0.3)
        await _owner_run(migrated, _TO_RUNNING_SQL)
        await asyncio.wait_for(stop.wait(), _WAIT_SECONDS)
    assert tasks[0].done()


async def test_el_servidor_pide_la_parada_ordenada_cuando_se_senala_la_restauracion() -> None:
    import uvicorn

    from melora.entrypoints.api_entrypoint import ShutdownAwareServer

    async def app(scope, receive, send):  # ASGI mínima; sin `lifespan` (lifespan="off")
        raise AssertionError("no se espera ninguna petición")

    shutdown_event = asyncio.Event()
    restore_stop_event = asyncio.Event()
    config = uvicorn.Config(app, host="127.0.0.1", port=0, lifespan="off", log_level="warning")
    server = ShutdownAwareServer(config, shutdown_event, restore_stop_event)
    serving = asyncio.create_task(server.serve())
    try:
        deadline = asyncio.get_running_loop().time() + _WAIT_SECONDS
        while not server.started:
            assert asyncio.get_running_loop().time() < deadline, "uvicorn no arrancó"
            await asyncio.sleep(0.05)
        assert not server.stopped_for_restore
        restore_stop_event.set()
        await asyncio.wait_for(serving, _WAIT_SECONDS)
        assert server.stopped_for_restore
        assert shutdown_event.is_set()
    finally:
        if not serving.done():
            server.should_exit = True
            await asyncio.wait_for(serving, _WAIT_SECONDS)


async def test_el_interruptor_apagado_no_construye_el_vigilante(
    migrated: Settings,
) -> None:
    from melora.interfaces.http.app import create_app

    app = create_app(migrated, restore_stop_event=asyncio.Event())
    assert app.state.restore_state_watcher is None
