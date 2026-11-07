"""M19 S9a: `GET /api/v1/events` contra la app real y `melora_ci`.

`httpx.ASGITransport` espera a que la aplicación termine antes de devolver el
cuerpo, así que un stream que no acaba no se puede leer con él. Estas pruebas
llaman a la aplicación ASGI con un `send` que reparte los fragmentos según
llegan y con un `receive` que simula la desconexión del cliente: es el mismo
camino de FastAPI/Starlette, sin servidor ni red.

El aviso `melora_downloads` lo da la escucha, que en pruebas está apagada
(`MELORA_REALTIME_ENABLED=false`): tras cancelar, la prueba hace lo que haría
ella, `hubs.notify_downloads_changed()`. La escucha real con el stream real es
asunto de S9-IT.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import MutableMapping
from typing import Any

import pytest
from sqlalchemy import text

from melora.data.engine import create_app_engine
from melora.data.migrate import apply_migrations
from melora.identity.permissions import Permission
from melora.interfaces.http.app import create_app
from melora.interfaces.http.event_stream_liveness import EventStreamLiveness
from melora.platform.config import Settings
from tests.integration.test_catalog_own_download_state import (
    _TRUNCATE,
    _client,
    _owner_execute,
    _seed_album_con_una_pista,
)
from tests.integration.test_list_download_progress import (
    _PREFIX,
    _account,
    _login,
    _seed_downloading_job,
)

pytestmark = pytest.mark.asyncio

TIMEOUT = 10.0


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


class StreamingCall:
    """Una petición ASGI abierta cuyo cuerpo se lee bloque a bloque."""

    def __init__(self, app: Any, path: str, headers: dict[str, str]) -> None:
        self._app = app
        self._scope = {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1",
            "method": "GET",
            "scheme": "http",
            "path": path,
            "raw_path": path.encode(),
            "query_string": b"",
            "root_path": "",
            "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
            "server": ("testserver", 80),
            "client": ("127.0.0.1", 12345),
        }
        self.status: int | None = None
        self._chunks: asyncio.Queue[bytes] = asyncio.Queue()
        self._buffer = b""
        self._disconnected = asyncio.Event()
        self._sent_request = False
        self._task: asyncio.Task[None] | None = None

    def start(self) -> None:
        self._task = asyncio.create_task(self._app(self._scope, self._receive, self._send))

    async def _receive(self) -> MutableMapping[str, Any]:
        if not self._sent_request:
            self._sent_request = True
            return {"type": "http.request", "body": b"", "more_body": False}
        await self._disconnected.wait()
        return {"type": "http.disconnect"}

    async def _send(self, message: MutableMapping[str, Any]) -> None:
        if message["type"] == "http.response.start":
            self.status = message["status"]
        elif message["type"] == "http.response.body":
            await self._chunks.put(message.get("body", b""))

    async def next_block(self) -> tuple[str, dict[str, Any]]:
        while True:
            while b"\n\n" not in self._buffer:
                self._buffer += await asyncio.wait_for(self._chunks.get(), TIMEOUT)
            block, _, self._buffer = self._buffer.partition(b"\n\n")
            if not block.startswith(b":"):  # latido `: ping` de FastAPI
                break
        lines = block.decode().split("\n")
        assert lines[0].startswith("event: ") and lines[1].startswith("data: "), lines
        assert len(lines) == 2
        event = lines[0].removeprefix("event: ")
        envelope = json.loads(lines[1].removeprefix("data: "))
        assert envelope["type"] == event and envelope["v"] == 1
        return event, envelope["data"]

    async def disconnect(self) -> None:
        self._disconnected.set()
        assert self._task is not None
        await asyncio.wait_for(self._task, TIMEOUT)


async def _wait_until(condition: Any) -> None:
    async def poll() -> None:
        while not condition():
            await asyncio.sleep(0.02)

    await asyncio.wait_for(poll(), TIMEOUT)


async def test_hello_foto_y_el_cancelar_llega_como_changed_con_la_fila_en_removed(
    test_db_env: Settings,
) -> None:
    _, track_id, variant_key = await _seed_album_con_una_pista(test_db_env)
    owner, owner_id = await _account(test_db_env, "stream")
    job_id = await _seed_downloading_job(
        test_db_env, track_id=track_id, variant_key=variant_key, user_id=owner_id
    )
    app = create_app(settings=test_db_env)
    hubs = app.state.realtime.hubs

    async with _client(app) as client:
        headers = await _login(client, owner)
        call = StreamingCall(app, "/api/v1/events", headers)
        call.start()
        try:
            hello, hello_data = await call.next_block()
            snapshot, snapshot_data = await call.next_block()
            assert hello == "hello"
            assert hello_data["event_schema_version"] == 1
            assert hello_data["heartbeat_s"] == 15
            assert 0 < hello_data["stream_ttl_s"] <= 3600
            assert snapshot == "downloads.snapshot"
            assert [row["track_id"] for row in snapshot_data["rows"]] == [str(track_id)]

            cancelled = await client.post(
                f"/api/v1/me/downloads/{job_id}/cancel", headers=headers
            )
            assert cancelled.status_code == 200, cancelled.text
            hubs.notify_downloads_changed()

            event, changed = await call.next_block()
            assert event == "downloads.changed"
            assert changed["version"] > snapshot_data["version"]
            assert [item["track_id"] for item in changed["removed"]] == [str(track_id)]
            assert changed["upserts"] == []
        finally:
            await call.disconnect()

    assert call.status == 200
    await _wait_until(lambda: len(hubs) == 0)


async def test_sin_token_no_hay_stream(test_db_env: Settings) -> None:
    app = create_app(settings=test_db_env)

    async with _client(app) as client:
        response = await client.get("/api/v1/events")

    assert response.status_code == 401
    assert len(app.state.realtime.hubs) == 0


async def test_el_stream_de_un_usuario_no_recibe_las_filas_de_otro(
    test_db_env: Settings,
) -> None:
    _, track_id, variant_key = await _seed_album_con_una_pista(test_db_env)
    owner, owner_id = await _account(test_db_env, "duena")
    stranger, _ = await _account(test_db_env, "ajena")
    await _seed_downloading_job(
        test_db_env, track_id=track_id, variant_key=variant_key, user_id=owner_id
    )
    app = create_app(settings=test_db_env)

    async with _client(app) as client:
        headers = await _login(client, stranger)
        call = StreamingCall(app, "/api/v1/events", headers)
        call.start()
        try:
            await call.next_block()
            _, snapshot = await call.next_block()
        finally:
            await call.disconnect()

    assert snapshot["rows"] == []


async def test_la_vivacidad_por_sesion_se_corta_al_revocar_y_al_quitar_el_permiso(
    test_db_env: Settings,
) -> None:
    owner, owner_id = await _account(test_db_env, "viva")
    app = create_app(settings=test_db_env)
    engine = create_app_engine(test_db_env)
    liveness = EventStreamLiveness(engine=engine)
    try:
        async with _client(app) as client:
            await _login(client, owner)
        async with engine.connect() as connection:
            session_id = (
                await connection.execute(
                    text("SELECT id FROM session WHERE user_id = :u"), {"u": owner_id}
                )
            ).scalar_one()

        assert await liveness.is_alive(session_id, owner_id, can_see_downloads=True)
        assert not await liveness.is_alive(uuid.uuid4(), owner_id, can_see_downloads=True)
        assert not await liveness.is_alive(session_id, uuid.uuid4(), can_see_downloads=True)

        await _owner_execute(
            test_db_env,
            "INSERT INTO user_permission_grant (user_id, permission, granted, created_at) "
            "VALUES (:u, :p, false, now())",
            {"u": owner_id, "p": Permission.DOWNLOADS_REQUEST.value},
        )
        # Admitido con el permiso y ahora sin él: el valor cambió, se cierra.
        assert not await liveness.is_alive(session_id, owner_id, can_see_downloads=True)

        await _owner_execute(
            test_db_env, "DELETE FROM user_permission_grant WHERE user_id = :u", {"u": owner_id}
        )
        assert await liveness.is_alive(session_id, owner_id, can_see_downloads=True)
        await _owner_execute(
            test_db_env, "UPDATE session SET revoked_at = now() WHERE id = :s", {"s": session_id}
        )
        assert not await liveness.is_alive(session_id, owner_id, can_see_downloads=True)
    finally:
        await engine.dispose()


async def _liveness_for_account(
    test_db_env: Settings, name: str, *, revoke_downloads: bool
) -> tuple[Any, uuid.UUID, uuid.UUID, Any]:
    owner, owner_id = await _account(test_db_env, name)
    app = create_app(settings=test_db_env)
    engine = create_app_engine(test_db_env)
    async with _client(app) as client:
        await _login(client, owner)
    async with engine.connect() as connection:
        session_id = (
            await connection.execute(
                text("SELECT id FROM session WHERE user_id = :u"), {"u": owner_id}
            )
        ).scalar_one()
    if revoke_downloads:
        await _owner_execute(
            test_db_env,
            "INSERT INTO user_permission_grant (user_id, permission, granted, created_at) "
            "VALUES (:u, :p, false, now())",
            {"u": owner_id, "p": Permission.DOWNLOADS_REQUEST.value},
        )
    return EventStreamLiveness(engine=engine), session_id, owner_id, engine


async def test_sin_el_permiso_de_descargas_el_stream_sigue_vivo_si_se_admitio_sin_el(
    test_db_env: Settings,
) -> None:
    liveness, session_id, user_id, engine = await _liveness_for_account(
        test_db_env, "sinperm", revoke_downloads=True
    )
    try:
        assert await liveness.is_alive(session_id, user_id, can_see_downloads=False)
    finally:
        await engine.dispose()


async def test_sin_el_permiso_pero_admitido_con_el_se_cierra(test_db_env: Settings) -> None:
    liveness, session_id, user_id, engine = await _liveness_for_account(
        test_db_env, "sinpermb", revoke_downloads=True
    )
    try:
        assert not await liveness.is_alive(session_id, user_id, can_see_downloads=True)
    finally:
        await engine.dispose()


async def test_con_el_permiso_pero_admitido_sin_el_se_cierra(test_db_env: Settings) -> None:
    liveness, session_id, user_id, engine = await _liveness_for_account(
        test_db_env, "conperm", revoke_downloads=False
    )
    try:
        assert not await liveness.is_alive(session_id, user_id, can_see_downloads=False)
        assert await liveness.is_alive(session_id, user_id, can_see_downloads=True)
    finally:
        await engine.dispose()


async def test_el_stream_nuevo_de_la_misma_sesion_desplaza_al_viejo_sin_503(
    test_db_env: Settings,
) -> None:
    owner, _ = await _account(test_db_env, "desplaza")
    app = create_app(settings=test_db_env)
    hubs = app.state.realtime.hubs

    async with _client(app) as client:
        headers = await _login(client, owner)
        old = StreamingCall(app, "/api/v1/events", headers)
        new = StreamingCall(app, "/api/v1/events", headers)
        old.start()
        try:
            await old.next_block()
            await old.next_block()
            new.start()
            try:
                closing = await old.next_block()
                assert closing == ("stream_closing", {"reason": "superseded", "retryable": False})
                await asyncio.wait_for(old._task, TIMEOUT)  # type: ignore[arg-type]
                assert (await new.next_block())[0] == "hello"
                assert new.status == 200
                assert len(hubs) == 1
            finally:
                await new.disconnect()
        finally:
            await old.disconnect()

    await _wait_until(lambda: len(hubs) == 0)


async def test_cinco_sesiones_de_un_usuario_el_quinto_stream_es_503_con_retry_after(
    test_db_env: Settings,
) -> None:
    owner, _ = await _account(test_db_env, "cinco")
    app = create_app(settings=test_db_env)
    hubs = app.state.realtime.hubs
    calls: list[StreamingCall] = []

    async with _client(app) as client:
        try:
            for _ in range(4):
                call = StreamingCall(app, "/api/v1/events", await _login(client, owner))
                calls.append(call)
                call.start()
                assert (await call.next_block())[0] == "hello"

            fifth = await client.get("/api/v1/events", headers=await _login(client, owner))
            assert fifth.status_code == 503
            assert fifth.headers["retry-after"] == "10"
            assert len(hubs) <= 1
        finally:
            for call in calls:
                await call.disconnect()

    await _wait_until(lambda: len(hubs) == 0)
