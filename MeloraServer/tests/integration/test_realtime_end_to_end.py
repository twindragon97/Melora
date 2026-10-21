"""M19 S9-IT: el canal en tiempo real de punta a punta, con la escucha real.

A diferencia de `test_events_stream.py`, aquí `MELORA_REALTIME_ENABLED=true`: el
`lifespan` de la app arranca la escucha `LISTEN` de verdad, y los avisos llegan
al stream por `melora_downloads` / `melora_progress` sin que la prueba llame a
mano a `hubs.notify_downloads_changed()`.

Cada prueba cierra sus streams y el `lifespan`, y comprueba que no queda ninguna
conexión `LISTEN` del rol de la API.
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.acquisition.models import JobPhase
from melora.acquisition.progress_notifier import PROGRESS_CHANNEL, build_progress_payload
from melora.data.migrate import apply_migrations
from melora.interfaces.http.app import create_app
from melora.platform.config import Settings
from tests.integration.test_catalog_own_download_state import (
    _TRUNCATE,
    _client,
    _owner_execute,
    _seed_album_con_una_pista,
)
from tests.integration.test_events_stream import StreamingCall
from tests.integration.test_list_download_progress import (
    _PREFIX,
    _account,
    _login,
    _seed_downloading_job,
)

pytestmark = pytest.mark.asyncio

TIMEOUT = 10.0
SNAPSHOT_TIMEOUT = 60.0
SILENCE_SECONDS = 1.5
MAX_SNAPSHOT_BYTES = 32 * 1024 * 1024
BIG_BATCH_ITEMS = 10_000


@pytest.fixture(autouse=True)
def _realtime_off(monkeypatch: pytest.MonkeyPatch) -> None:
    """Sobrescribe la fixture del `conftest`: aquí la escucha real va activada."""
    monkeypatch.setenv("MELORA_REALTIME_ENABLED", "true")


@pytest.fixture(autouse=True)
async def _migrated_database(test_db_env: Settings):
    async def clean() -> None:
        await _owner_execute(test_db_env, _TRUNCATE)
        await _owner_execute(test_db_env, "TRUNCATE audit_event")
        await _owner_execute(
            test_db_env, f"DELETE FROM app_user WHERE username LIKE '{_PREFIX}%'"
        )

    await apply_migrations()
    await clean()
    yield
    await clean()


class SizedCall(StreamingCall):
    """Como `StreamingCall`, pero con tiempo límite propio y tamaño del bloque."""

    last_block_bytes = 0

    async def next_sized_block(self, timeout: float) -> tuple[str, dict[str, Any]]:
        while True:
            while b"\n\n" not in self._buffer:
                self._buffer += await asyncio.wait_for(self._chunks.get(), timeout)
            block, _, self._buffer = self._buffer.partition(b"\n\n")
            if not block.startswith(b":"):  # latido `: ping` de FastAPI
                break
        self.last_block_bytes = len(block) + 2
        lines = block.decode().split("\n")
        assert len(lines) == 2, "una sola linea data:"
        event = lines[0].removeprefix("event: ")
        envelope = json.loads(lines[1].removeprefix("data: "))
        assert envelope["type"] == event
        return event, envelope["data"]

    async def expect_silence(self) -> None:
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(self.next_block(), SILENCE_SECONDS)


async def _backend_alive(settings: Settings, pid: int) -> bool:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            result = await connection.execute(
                text("SELECT count(*) FROM pg_stat_activity WHERE pid = :pid"), {"pid": pid}
            )
            return int(result.scalar_one()) > 0
    finally:
        await engine.dispose()


async def _wait_until(condition: Any) -> None:
    async def poll() -> None:
        while not await condition():
            await asyncio.sleep(0.05)

    await asyncio.wait_for(poll(), TIMEOUT)


@asynccontextmanager
async def _running(app: Any, settings: Settings) -> AsyncIterator[None]:
    """`lifespan` real de la app, con la escucha ya conectada; al salir, sin `LISTEN`.

    El rol del propietario no ve las consultas del rol de la API en
    `pg_stat_activity`, así que la conexion `LISTEN` se identifica por la que la
    propia escucha abre: se anota por el camino y se espera a que tenga los dos
    canales; al final su proceso en el servidor tiene que haber desaparecido.
    """
    listener = app.state.realtime.listener
    opened: list[Any] = []
    real_connect = listener._connect

    async def recording_connect() -> Any:
        connection = await real_connect()
        opened.append(connection)
        return connection

    listener._connect = recording_connect

    async def is_listening() -> bool:
        return bool(opened) and {"melora_downloads", "melora_progress"} <= set(
            opened[0]._listeners
        )

    async with app.router.lifespan_context(app):
        await _wait_until(is_listening)
        # Si se renombran las tareas, el filtro del final pasaría en vacío.
        assert _realtime_tasks(), "ninguna tarea `realtime-*` con el lifespan vivo"
        assert len(opened) == 1
        listen_pid = opened[0].get_server_pid()
        yield

    async def gone() -> bool:
        return opened[0].is_closed() and not await _backend_alive(settings, listen_pid)

    await _wait_until(gone)
    assert len(opened) == 1, "la escucha no debia reconectar"
    assert len(app.state.realtime.hubs) == 0
    assert not _realtime_tasks()


def _realtime_tasks() -> list[asyncio.Task[Any]]:
    return [t for t in asyncio.all_tasks() if t.get_name().startswith("realtime-")]


async def _notify(settings: Settings, channel: str, payload: str) -> None:
    await _owner_execute(settings, "SELECT pg_notify(:c, :p)", {"c": channel, "p": payload})


async def test_cancelar_llega_como_changed_con_la_fila_en_removed_por_la_escucha_real(
    test_db_env: Settings,
) -> None:
    _, track_id, variant_key = await _seed_album_con_una_pista(test_db_env)
    owner, owner_id = await _account(test_db_env, "e2e-cancel")
    job_id = await _seed_downloading_job(
        test_db_env, track_id=track_id, variant_key=variant_key, user_id=owner_id
    )
    app = create_app(settings=test_db_env)

    async with _running(app, test_db_env), _client(app) as client:
        headers = await _login(client, owner)
        call = SizedCall(app, "/api/v1/events", headers)
        call.start()
        try:
            hello, _ = await call.next_block()
            snapshot, snapshot_data = await call.next_block()
            assert (hello, snapshot) == ("hello", "downloads.snapshot")
            assert [row["track_id"] for row in snapshot_data["rows"]] == [str(track_id)]

            cancelled = await client.post(
                f"/api/v1/me/downloads/{job_id}/cancel", headers=headers
            )
            assert cancelled.status_code == 200, cancelled.text

            # Sin `hubs.notify_downloads_changed()` a mano: el aviso lo da el
            # trigger, lo recibe la escucha y ésta despierta al hub.
            event, changed = await call.next_block()
            assert event == "downloads.changed"
            assert changed["version"] >= cancelled.json()["version"]
            assert [item["track_id"] for item in changed["removed"]] == [str(track_id)]
            assert changed["upserts"] == []
        finally:
            await call.disconnect()


async def test_el_progreso_con_el_formato_real_llega_al_propio_y_no_al_ajeno(
    test_db_env: Settings,
) -> None:
    _, track_id, variant_key = await _seed_album_con_una_pista(test_db_env)
    owner, owner_id = await _account(test_db_env, "e2e-prog-a")
    _, stranger_id = await _account(test_db_env, "e2e-prog-b")
    own_job = await _seed_downloading_job(
        test_db_env, track_id=track_id, variant_key=variant_key, user_id=owner_id
    )
    _, other_track, other_variant = await _seed_album_con_una_pista(test_db_env)
    foreign_job = await _seed_downloading_job(
        test_db_env, track_id=other_track, variant_key=other_variant, user_id=stranger_id
    )
    app = create_app(settings=test_db_env)

    async with _running(app, test_db_env), _client(app) as client:
        headers = await _login(client, owner)
        call = SizedCall(app, "/api/v1/events", headers)
        call.start()
        try:
            await call.next_block()
            await call.next_block()

            foreign = build_progress_payload(
                job_id=foreign_job,
                attempt_no=1,
                seq=1,
                bytes_done=111,
                bytes_total=200,
                phase=JobPhase.FETCHING,
            )
            await _notify(test_db_env, PROGRESS_CHANNEL, foreign)
            await call.expect_silence()

            own = build_progress_payload(
                job_id=own_job,
                attempt_no=1,
                seq=1,
                bytes_done=120,
                bytes_total=200,
                phase=JobPhase.FETCHING,
            )
            await _notify(test_db_env, PROGRESS_CHANNEL, own)
            event, progress = await call.next_block()
            assert event == "download.progress"
            assert progress["job_id"] == str(own_job)
            assert progress["bytes_done"] == 120
            assert progress["bytes_total"] == 200
            assert progress["attempt"] == 1
            assert progress["progress_seq"] == 1
            await call.expect_silence()
        finally:
            await call.disconnect()


async def test_una_foto_de_10000_items_llega_entera_y_cabe_en_32_mib(
    test_db_env: Settings,
) -> None:
    owner, owner_id = await _account(test_db_env, "e2e-grande")
    bulk_id = uuid.uuid4()
    await _owner_execute(
        test_db_env,
        "INSERT INTO bulk_download_request (id, user_id, source_kind, source_ref, state, "
        "item_count) VALUES (:b, :u, 'playlist', 'p10000', 'active', :n)",
        {"b": bulk_id, "u": owner_id, "n": BIG_BATCH_ITEMS},
    )
    await _owner_execute(
        test_db_env,
        "INSERT INTO bulk_download_item (id, bulk_id, position, external_video_id, "
        "display_snapshot, state, deferred_reason) "
        "SELECT gen_random_uuid(), :b, g, 'vid' || g, "
        "jsonb_build_object('title', 'Pista de prueba numero ' || g, "
        "'artist', 'Artista de prueba', 'album', 'Album de prueba', "
        "'thumbnail_url', 'https://i.ytimg.com/vi/vid' || g || '/hqdefault.jpg'), "
        "'deferred', 'quota' FROM generate_series(1, :n) AS g",
        {"b": bulk_id, "n": BIG_BATCH_ITEMS},
    )
    app = create_app(settings=test_db_env)

    async with _running(app, test_db_env), _client(app) as client:
        headers = await _login(client, owner)
        call = SizedCall(app, "/api/v1/events", headers)
        started = time.monotonic()
        call.start()
        try:
            await call.next_sized_block(SNAPSHOT_TIMEOUT)
            event, snapshot = await call.next_sized_block(SNAPSHOT_TIMEOUT)
            elapsed = time.monotonic() - started
            size = call.last_block_bytes
            print(f"\nS9-IT foto: {len(snapshot['rows'])} filas, {size} bytes, {elapsed:.2f} s")
            assert event == "downloads.snapshot"
            assert len(snapshot["rows"]) == BIG_BATCH_ITEMS
            assert size < MAX_SNAPSHOT_BYTES
        finally:
            await call.disconnect()


async def test_un_segundo_stream_de_la_misma_sesion_cierra_el_primero_como_superseded(
    test_db_env: Settings,
) -> None:
    owner, _ = await _account(test_db_env, "e2e-desplaza")
    app = create_app(settings=test_db_env)

    async with _running(app, test_db_env), _client(app) as client:
        headers = await _login(client, owner)
        old = SizedCall(app, "/api/v1/events", headers)
        new = SizedCall(app, "/api/v1/events", headers)
        old.start()
        try:
            await old.next_block()
            await old.next_block()
            new.start()
            try:
                closing = await old.next_block()
                assert closing == ("stream_closing", {"reason": "superseded", "retryable": False})
                assert (await new.next_block())[0] == "hello"
            finally:
                await new.disconnect()
        finally:
            await old.disconnect()
