"""M19 S9a: `GET /api/v1/events` a nivel de ruta (sin base): permiso, 503 sin
registro y los bytes exactos del bloque SSE."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator, Callable, Collection, Mapping
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI

from melora.acquisition.models import JobPhase
from melora.identity.permission_store import EffectivePermissions, UnknownUserError
from melora.identity.permissions import Permission
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.routes.events import build_events_router
from melora.interfaces.http.routes.events import REVALIDATION_INTERVAL_SECONDS
from melora.platform.errors import DatabaseUnavailableError
from melora.realtime.downloads_delta import RowBody, RowKey
from melora.realtime.hub import DownloadsReading, HubRegistry
from melora.realtime.listener import AccountEvent, ProgressNotice
from melora.realtime.stream_registry import StreamRegistry

USER = uuid.UUID(int=1)
SESSION_ID = uuid.UUID(int=7)
NOW = datetime(2026, 10, 21, 10, 0, 0, 250000, tzinfo=timezone.utc)
TIMEOUT = 5.0


class FakeReader:
    def __init__(self, rows: dict[RowKey, RowBody] | None = None) -> None:
        self.users_read: list[uuid.UUID] = []
        self._rows = rows or {}

    async def read_user(
        self,
        user_id: uuid.UUID,
        *,
        previous_rows: Mapping[RowKey, RowBody],
        previous_bulk_ids: Collection[str],
    ) -> DownloadsReading:
        self.users_read.append(user_id)
        return DownloadsReading(
            version=3,
            rows=self._rows,
            summary={"queued": 0},
            bulks={},
            live_bulk_ids=frozenset(),
            removed_row_states={},
        )

    async def read_versions(self, user_ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
        return {}


class FakeLiveness:
    def __init__(self) -> None:
        self.calls = 0

    async def is_alive(
        self, session_id: uuid.UUID, user_id: uuid.UUID, *, can_see_downloads: bool
    ) -> bool:
        self.calls += 1
        return True


class FakePermissionStore:
    def __init__(self, permissions: frozenset[Permission]) -> None:
        self._permissions = permissions

    async def load(self, user_id: uuid.UUID, role: object) -> EffectivePermissions:
        return EffectivePermissions(permissions=self._permissions, version=1)


def _session(expires_in: float) -> AuthenticatedSession:
    return AuthenticatedSession(
        user_id=USER,
        session_id=SESSION_ID,
        role="listener",
        remember_device=False,
        access_token_expires_at=NOW + timedelta(seconds=expires_in),
    )


def _app(
    hubs: HubRegistry | None,
    liveness: FakeLiveness,
    *,
    expires_in: float = 0.3,
    permissions: frozenset[Permission] = frozenset({Permission.DOWNLOADS_REQUEST}),
    max_per_user: int = 4,
    registry: StreamRegistry | None = None,
    shutdown_event: asyncio.Event | None = None,
    min_ttl_for_snapshot_seconds: float = 0.0,
    revalidation_interval_seconds: float = REVALIDATION_INTERVAL_SECONDS,
) -> FastAPI:
    app = FastAPI()
    app.include_router(
        build_events_router(
            liveness,
            revalidation_interval_seconds=revalidation_interval_seconds,
            now=lambda: NOW,
            max_streams_per_user=max_per_user,
            registry=registry,
            shutdown_event=shutdown_event,
            min_ttl_for_snapshot_seconds=min_ttl_for_snapshot_seconds,
        )
    )
    app.state.permission_store = FakePermissionStore(permissions)
    app.state.realtime = SimpleNamespace(hubs=hubs)
    session = _session(expires_in)
    app.dependency_overrides[require_session] = lambda: session
    install_error_handlers(app)
    return app


def _client(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver", timeout=TIMEOUT
    )


@pytest.fixture
async def hubs() -> AsyncIterator[tuple[HubRegistry, FakeReader]]:
    reader = FakeReader()
    registry = HubRegistry(reader=reader)
    try:
        yield registry, reader
    finally:
        await asyncio.wait_for(registry.shutdown(), TIMEOUT)


_HELLO = (
    b"event: hello\n"
    b'data: {"v":1,"type":"hello","ts":"2026-10-21T10:00:00.250Z","data":'
    b'{"session_id":"00000000-0000-0000-0000-000000000007",'
    b'"server_time":"2026-10-21T10:00:00.250Z","event_schema_version":1,'
    b'"heartbeat_s":15,"stream_ttl_s":0}}\n\n'
)
_SNAPSHOT = (
    b"event: downloads.snapshot\n"
    b'data: {"v":1,"type":"downloads.snapshot","ts":"2026-10-21T10:00:00.250Z","data":'
    b'{"version":3,"rows":[],"summary":{"queued":0},"bulks":[],"paused_by_you":false}}\n\n'
)
_REAUTHORIZE = (
    b"event: reauthorize_required\n"
    b'data: {"v":1,"type":"reauthorize_required","ts":"2026-10-21T10:00:00.250Z",'
    b'"data":{"reason":"token_expired"}}\n\n'
)


async def test_los_bytes_del_stream_son_exactamente_los_del_contrato(
    hubs: tuple[HubRegistry, FakeReader],
) -> None:
    registry, reader = hubs
    app = _app(registry, FakeLiveness())

    async with _client(app) as client:
        response = await client.get("/api/v1/events")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.content == _HELLO + _SNAPSHOT + _REAUTHORIZE
    assert len(registry) == 0
    assert reader.users_read == [USER]  # el usuario sale de la sesión autenticada


async def test_cada_bloque_lleva_event_antes_que_data_una_sola_linea_y_sin_id(
    hubs: tuple[HubRegistry, FakeReader],
) -> None:
    registry, _ = hubs
    app = _app(registry, FakeLiveness())

    async with _client(app) as client:
        body = (await client.get("/api/v1/events")).text

    blocks = [block for block in body.split("\n\n") if block]
    assert len(blocks) == 3
    for block in blocks:
        lines = block.split("\n")
        assert [line.split(":", 1)[0] for line in lines] == ["event", "data"]
        assert all(len(line) <= 256 for line in lines if not line.startswith("data:"))
    assert "\nid:" not in body and not body.startswith("id:")


_SNAPSHOT_VACIO = (
    b"event: downloads.snapshot\n"
    b'data: {"v":1,"type":"downloads.snapshot","ts":"2026-10-21T10:00:00.250Z","data":'
    b'{"version":3,"rows":[],"summary":{"matching":0,"queued":0,"downloading":0,'
    b'"needs_pick":0,"failed":0},"bulks":[],"paused_by_you":false}}\n\n'
)


async def test_sin_permiso_de_descargas_el_stream_abre_con_foto_vacia_y_sin_filas() -> None:
    """Perder `downloads.request` no apaga el tiempo real: el stream abre (200 + hello) y la foto
    sale vacía, sin las filas del usuario."""
    reader = FakeReader({("k",): {"display_snapshot": {"title": "Secreta"}}})
    registry = HubRegistry(reader=reader)
    try:
        app = _app(registry, FakeLiveness(), permissions=frozenset())
        async with _client(app) as client:
            response = await client.get("/api/v1/events")
    finally:
        await asyncio.wait_for(registry.shutdown(), TIMEOUT)

    assert response.status_code == 200
    assert response.content == _HELLO + _SNAPSHOT_VACIO + _REAUTHORIZE
    assert b"Secreta" not in response.content


async def test_sin_permiso_de_descargas_siguen_llegando_los_eventos_de_cuenta() -> None:
    reader = FakeReader()
    registry = HubRegistry(reader=reader)
    shutdown = asyncio.Event()
    try:
        app = _app(
            registry,
            FakeLiveness(),
            permissions=frozenset(),
            expires_in=600.0,
            shutdown_event=shutdown,
        )
        async with _client(app) as client:
            request = asyncio.create_task(client.get("/api/v1/events"))
            await asyncio.wait_for(_until(lambda: len(registry) == 1), TIMEOUT)
            await asyncio.sleep(0.2)
            registry.notify_account_event(
                AccountEvent(USER, "account.permissions_changed", permissions_version=4)
            )
            await asyncio.sleep(0.2)
            shutdown.set()
            response = await asyncio.wait_for(request, TIMEOUT)
    finally:
        await asyncio.wait_for(registry.shutdown(), TIMEOUT)

    assert response.status_code == 200
    assert b"event: account.permissions_changed\n" in response.content


class ScriptedReader(FakeReader):
    """Lector cuya lectura cambia a mitad de la prueba, para que el hub emita deltas."""

    def __init__(self, reading: DownloadsReading) -> None:
        super().__init__()
        self.reading = reading

    async def read_user(
        self,
        user_id: uuid.UUID,
        *,
        previous_rows: Mapping[RowKey, RowBody],
        previous_bulk_ids: Collection[str],
    ) -> DownloadsReading:
        return self.reading

    async def read_versions(self, user_ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
        return {user_id: self.reading.version for user_id in user_ids}


_JOB = uuid.UUID(int=100)


def _scripted_reading(version: int, rows: dict[RowKey, RowBody]) -> DownloadsReading:
    return DownloadsReading(
        version=version,
        rows=rows,
        summary={"queued": len(rows)},
        bulks={},
        live_bulk_ids=frozenset(),
        removed_row_states={},
        open_attempts={_JOB: 1},
    )


async def test_sin_permiso_de_descargas_se_descartan_los_cambios_y_el_progreso_pero_el_stream_sigue() -> None:
    """`downloads.changed` y `download.progress` no llegan a quien no puede pedir descargas, y un
    evento posterior que no es de descargas sí: el stream sigue vivo tras descartarlos."""
    downloading: RowBody = {
        "job_id": str(_JOB),
        "track_id": "a",
        "variant_key": "default",
        "external_video_id": "vid",
        "state": "downloading",
        "row_state": "downloading",
        "phase": "fetching",
        "bytes_done": 0,
        "bytes_total": 1000,
        "attempt": None,
        "progress_seq": None,
    }
    queued: RowBody = {
        "track_id": "b",
        "variant_key": "default",
        "external_video_id": None,
        "row_state": "queued",
    }
    reader = ScriptedReader(_scripted_reading(1, {("a",): downloading}))
    registry = HubRegistry(reader=reader)
    shutdown = asyncio.Event()
    try:
        app = _app(
            registry,
            FakeLiveness(),
            permissions=frozenset(),
            expires_in=600.0,
            shutdown_event=shutdown,
        )
        async with _client(app) as client:
            request = asyncio.create_task(client.get("/api/v1/events"))
            await asyncio.wait_for(_until(lambda: len(registry) == 1), TIMEOUT)
            await asyncio.sleep(0.2)
            reader.reading = _scripted_reading(2, {("a",): downloading, ("b",): queued})
            registry.notify_downloads_changed()
            await asyncio.sleep(0.4)
            registry.notify_progress(
                ProgressNotice(
                    job_id=_JOB,
                    attempt_no=1,
                    seq=1,
                    bytes_done=250,
                    bytes_total=1000,
                    phase=JobPhase.FETCHING,
                )
            )
            await asyncio.sleep(0.2)
            registry.notify_account_event(
                AccountEvent(USER, "account.permissions_changed", permissions_version=4)
            )
            await asyncio.sleep(0.2)
            shutdown.set()
            response = await asyncio.wait_for(request, TIMEOUT)
    finally:
        await asyncio.wait_for(registry.shutdown(), TIMEOUT)

    assert response.status_code == 200
    assert b"event: download.progress\n" not in response.content
    assert b"event: downloads.changed\n" not in response.content
    assert b"event: account.permissions_changed\n" in response.content


class UnavailablePermissionStore:
    async def load(self, user_id: uuid.UUID, role: object) -> EffectivePermissions:
        raise DatabaseUnavailableError("base caída")


async def test_si_la_base_no_responde_al_comprobar_el_permiso_es_503_y_no_se_admite_el_stream(
    hubs: tuple[HubRegistry, FakeReader],
) -> None:
    registry, reader = hubs
    streams = StreamRegistry()
    app = _app(registry, FakeLiveness(), registry=streams)
    app.state.permission_store = UnavailablePermissionStore()

    async with _client(app) as client:
        response = await client.get("/api/v1/events")

    assert response.status_code == 503
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.json()["code"] == "unavailable"
    assert len(streams) == 0
    assert len(registry) == 0
    assert reader.users_read == []


class RevokingDuringReadPermissionStore:
    """Simula que el NOTIFY de una revocación llega mientras se leen los permisos."""

    def __init__(self, streams: StreamRegistry) -> None:
        self._streams = streams
        self.closed_streams = -1

    async def load(self, user_id: uuid.UUID, role: object) -> EffectivePermissions:
        self.closed_streams = self._streams.close_user_streams(user_id)
        return EffectivePermissions(permissions=frozenset(), version=2)


async def test_una_revocacion_que_llega_durante_la_lectura_de_permisos_cierra_el_stream(
    hubs: tuple[HubRegistry, FakeReader],
) -> None:
    registry, _ = hubs
    streams = StreamRegistry()
    # Caducidad lejana: si el stream acaba, es por el cierre de cuenta y no por el token.
    app = _app(registry, FakeLiveness(), expires_in=60.0, registry=streams)
    store = RevokingDuringReadPermissionStore(streams)
    app.state.permission_store = store

    async with _client(app) as client:
        response = await asyncio.wait_for(client.get("/api/v1/events"), TIMEOUT)

    assert store.closed_streams == 1  # el cierre encontró el ticket ya admitido
    assert response.status_code == 200
    assert response.content.endswith(
        b"event: reauthorize_required\n"
        b'data: {"v":1,"type":"reauthorize_required","ts":"2026-10-21T10:00:00.250Z",'
        b'"data":{"reason":"session_invalid"}}\n\n'
    )
    assert len(streams) == 0


class UnknownUserPermissionStore:
    async def load(self, user_id: uuid.UUID, role: object) -> EffectivePermissions:
        raise UnknownUserError(user_id)


async def test_si_el_usuario_no_existe_es_403_y_se_libera_el_ticket(
    hubs: tuple[HubRegistry, FakeReader],
) -> None:
    registry, reader = hubs
    streams = StreamRegistry()
    app = _app(registry, FakeLiveness(), registry=streams)
    app.state.permission_store = UnknownUserPermissionStore()

    async with _client(app) as client:
        response = await client.get("/api/v1/events")

    assert response.status_code == 403
    assert len(streams) == 0
    assert reader.users_read == []


async def test_sin_registro_de_hubs_es_503() -> None:
    app = _app(None, FakeLiveness())

    async with _client(app) as client:
        response = await client.get("/api/v1/events")

    assert response.status_code == 503
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.headers["retry-after"] == "10"
    assert response.json()["retry_after_s"] == 10


async def test_limite_por_usuario_es_503_con_retry_after_y_no_abre_stream(
    hubs: tuple[HubRegistry, FakeReader],
) -> None:
    registry, reader = hubs
    app = _app(registry, FakeLiveness(), max_per_user=0)

    async with _client(app) as client:
        response = await client.get("/api/v1/events")

    assert response.status_code == 503
    assert response.headers["retry-after"] == "10"
    assert reader.users_read == []
    assert len(registry) == 0


_SNAPSHOT_CON_TITULO_ACENTUADO = (
    b"event: downloads.snapshot\n"
    b'data: {"v":1,"type":"downloads.snapshot","ts":"2026-10-21T10:00:00.250Z","data":'
    b'{"version":3,"rows":[{"display_snapshot":{"title":"Canci\xc3\xb3n \xe2\x80\x94 '
    b'\xc3\x91and\xc3\xba"}}],"summary":{"queued":0},"bulks":[],"paused_by_you":false}}\n\n'
)


async def test_un_titulo_con_acentos_sale_en_utf8_sin_escapar() -> None:
    """R12-M1: `\\uXXXX` infla 6-12 unidades por carácter frente al tope del cliente."""
    reader = FakeReader({("k",): {"display_snapshot": {"title": "Canción — Ñandú"}}})
    registry = HubRegistry(reader=reader)
    try:
        async with _client(_app(registry, FakeLiveness())) as client:
            response = await client.get("/api/v1/events")
    finally:
        await asyncio.wait_for(registry.shutdown(), TIMEOUT)

    assert response.content == _HELLO + _SNAPSHOT_CON_TITULO_ACENTUADO + _REAUTHORIZE
    assert b"\\u" not in response.content


async def test_el_apagado_cierra_el_stream_abierto_y_deja_hub_y_registro_vacios(
    hubs: tuple[HubRegistry, FakeReader],
) -> None:
    hub_registry, _ = hubs
    streams = StreamRegistry()
    shutdown = asyncio.Event()
    app = _app(
        hub_registry, FakeLiveness(), expires_in=600.0, registry=streams, shutdown_event=shutdown
    )

    async with _client(app) as client:
        request = asyncio.create_task(client.get("/api/v1/events"))

        async def wait_until_open() -> None:
            while len(streams) == 0 or len(hub_registry) == 0:
                await asyncio.sleep(0.01)

        await asyncio.wait_for(wait_until_open(), TIMEOUT)
        started = asyncio.get_running_loop().time()
        shutdown.set()
        response = await asyncio.wait_for(request, TIMEOUT)

    assert asyncio.get_running_loop().time() - started < 10
    assert response.status_code == 200
    assert response.content.endswith(
        b"event: stream_closing\n"
        b'data: {"v":1,"type":"stream_closing","ts":"2026-10-21T10:00:00.250Z",'
        b'"data":{"reason":"server_unavailable","retryable":true}}\n\n'
    )
    assert len(streams) == 0
    assert len(hub_registry) == 0


async def test_el_desplazado_libera_su_sitio_cuando_su_respuesta_termina(
    hubs: tuple[HubRegistry, FakeReader],
) -> None:
    hub_registry, _ = hubs
    streams = StreamRegistry()
    shutdown = asyncio.Event()
    app = _app(
        hub_registry, FakeLiveness(), expires_in=600.0, registry=streams, shutdown_event=shutdown
    )

    async with _client(app) as client:
        first = asyncio.create_task(client.get("/api/v1/events"))
        await asyncio.wait_for(_until(lambda: len(streams) == 1), TIMEOUT)
        second = asyncio.create_task(client.get("/api/v1/events"))
        first_response = await asyncio.wait_for(first, TIMEOUT)
        await asyncio.wait_for(_until(lambda: len(streams) == 1), TIMEOUT)
        shutdown.set()
        await asyncio.wait_for(second, TIMEOUT)

    assert b'"reason":"superseded"' in first_response.content
    assert len(streams) == 0


class PermissionAwareLiveness:
    """Registra el flag recibido y responde como el servicio real: la sesión sigue viva sólo si
    el permiso efectivo actual (`has`) coincide con el que el stream admitió."""

    def __init__(self, *, has: bool) -> None:
        self.has = has
        self.received: list[bool] = []

    async def is_alive(
        self, session_id: uuid.UUID, user_id: uuid.UUID, *, can_see_downloads: bool
    ) -> bool:
        self.received.append(can_see_downloads)
        return self.has == can_see_downloads


async def test_sin_permiso_de_descargas_la_revalidacion_recibe_false_y_el_stream_no_se_reautoriza() -> None:
    """Regresión del bucle de reconexión: la ruta debe pasar al liveness el permiso real con el
    que admitió el stream; si pasara True, quien no tiene `downloads.request` sería expulsado."""
    reader = FakeReader()
    registry = HubRegistry(reader=reader)
    liveness = PermissionAwareLiveness(has=False)
    shutdown = asyncio.Event()
    try:
        app = _app(
            registry,
            liveness,  # type: ignore[arg-type]
            permissions=frozenset(),
            expires_in=600.0,
            shutdown_event=shutdown,
            revalidation_interval_seconds=0.05,
        )
        async with _client(app) as client:
            request = asyncio.create_task(client.get("/api/v1/events"))
            await asyncio.wait_for(_until(lambda: len(liveness.received) >= 2), TIMEOUT)
            assert not request.done()  # sigue abierto pasada la revalidación
            shutdown.set()
            response = await asyncio.wait_for(request, TIMEOUT)
    finally:
        await asyncio.wait_for(registry.shutdown(), TIMEOUT)

    assert set(liveness.received) == {False}
    assert b"event: reauthorize_required\n" not in response.content
    assert b"event: stream_closing\n" in response.content


async def _until(condition: Callable[[], bool]) -> None:
    while not condition():
        await asyncio.sleep(0.01)
