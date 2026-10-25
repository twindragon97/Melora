"""`routes/queue_rotation.py` (M15 S6b2), sin base real: traducción HTTP del servicio."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from uuid import UUID

import httpx
import pytest
from fastapi import FastAPI

from melora.acquisition.bulk_service import BulkNotFoundError
from melora.acquisition.queue_rotation import (
    DownloadRequestNotFoundError,
    NotInBulkError,
    NotQueuedError,
    RotationResult,
)
from melora.identity.permission_store import EffectivePermissions
from melora.identity.permissions import Permission
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
from melora.interfaces.http.routes.queue_rotation import build_queue_rotation_router
from melora.platform.errors import DatabaseUnavailableError

_USER_ID = uuid.uuid4()
_BULK_ID = uuid.uuid4()
_JOB_ID = uuid.uuid4()
_TRACK_ID = uuid.uuid4()
_SESSION = AuthenticatedSession(
    user_id=_USER_ID, session_id=uuid.uuid4(), role="listener", remember_device=False
)
_BULK_URL = f"/api/v1/me/bulk-downloads/{_BULK_ID}/rotate"
_ROW_URL = f"/api/v1/me/downloads/{_JOB_ID}/rotate"
_BULK_REQUEST = {"track_id": str(_TRACK_ID)}


class _FakePermissionStore:
    def __init__(self, permissions: frozenset[Permission]) -> None:
        self._permissions = permissions

    async def load(self, user_id: UUID, role: object) -> EffectivePermissions:
        return EffectivePermissions(permissions=self._permissions, version=1)


@dataclass
class _FakeService:
    result: RotationResult | Exception = field(
        default_factory=lambda: RotationResult(revision=4, version=9, wrote=True)
    )
    calls: list[tuple[str, dict[str, object]]] = field(default_factory=list)

    async def rotate_bulk_item(self, **kwargs: object) -> RotationResult:
        self.calls.append(("bulk", kwargs))
        if isinstance(self.result, Exception):
            raise self.result
        return self.result

    async def rotate_download_row(self, **kwargs: object) -> RotationResult:
        self.calls.append(("row", kwargs))
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def _app(
    service: _FakeService,
    *,
    limiter: RefreshSessionRateLimiter | None = None,
    permissions: frozenset[Permission] = frozenset({Permission.DOWNLOADS_MANAGE_OWN}),
    on_rotated: Callable[[], None] | None = None,
) -> FastAPI:
    app = FastAPI()
    app.include_router(
        build_queue_rotation_router(
            service,  # type: ignore[arg-type]
            limiter or RefreshSessionRateLimiter(limit_per_minute=100),
            on_rotated,
        )
    )
    app.state.permission_store = _FakePermissionStore(permissions)
    app.dependency_overrides[require_session] = lambda: _SESSION
    install_error_handlers(app)
    return app


def _client(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")


async def test_rotar_item_de_lote_200_con_revision_y_version() -> None:
    service = _FakeService()
    async with _client(_app(service)) as client:
        response = await client.post(_BULK_URL, json=_BULK_REQUEST)
    assert response.status_code == 200
    assert response.json() == {"revision": 4, "version": 9}
    assert service.calls == [
        (
            "bulk",
            {
                "user_id": _USER_ID,
                "bulk_id": _BULK_ID,
                "track_id": _TRACK_ID,
                "external_video_id": None,
            },
        )
    ]


async def test_rotar_fila_200_con_revision_y_version() -> None:
    service = _FakeService()
    async with _client(_app(service)) as client:
        response = await client.post(_ROW_URL)
    assert response.status_code == 200
    assert response.json() == {"revision": 4, "version": 9}
    assert service.calls == [("row", {"user_id": _USER_ID, "job_id": _JOB_ID})]


async def test_rotar_que_escribio_despierta_al_drenador_en_las_dos_rutas() -> None:
    wakes: list[str] = []
    service = _FakeService(result=RotationResult(revision=4, version=9, wrote=True))
    async with _client(_app(service, on_rotated=lambda: wakes.append("wake"))) as client:
        await client.post(_BULK_URL, json=_BULK_REQUEST)
        await client.post(_ROW_URL)
    assert wakes == ["wake", "wake"]


async def test_rotar_el_primero_no_escribe_y_no_despierta_al_drenador() -> None:
    wakes: list[str] = []
    service = _FakeService(result=RotationResult(revision=4, version=9, wrote=False))
    async with _client(_app(service, on_rotated=lambda: wakes.append("wake"))) as client:
        bulk = await client.post(_BULK_URL, json=_BULK_REQUEST)
        row = await client.post(_ROW_URL)
    assert (bulk.status_code, row.status_code) == (200, 200)
    assert wakes == []


async def test_cuerpo_invalido_o_con_claves_extra_422() -> None:
    service = _FakeService()
    async with _client(_app(service)) as client:
        no_uuid = await client.post(_BULK_URL, json={"track_id": "no-es-uuid"})
        extra = await client.post(_BULK_URL, json={**_BULK_REQUEST, "otra": 1})
        vacio = await client.post(_BULK_URL, json={})
    assert (no_uuid.status_code, extra.status_code, vacio.status_code) == (422, 422, 422)
    assert service.calls == []


async def test_rotar_por_external_video_id_200_y_pasa_solo_esa_referencia() -> None:
    service = _FakeService()
    async with _client(_app(service)) as client:
        response = await client.post(_BULK_URL, json={"external_video_id": "abcdefghijk"})
    assert response.status_code == 200
    assert service.calls == [
        (
            "bulk",
            {
                "user_id": _USER_ID,
                "bulk_id": _BULK_ID,
                "track_id": None,
                "external_video_id": "abcdefghijk",
            },
        )
    ]


async def test_cuerpo_con_ambas_referencias_o_ninguna_422() -> None:
    service = _FakeService()
    async with _client(_app(service)) as client:
        ambas = await client.post(
            _BULK_URL, json={**_BULK_REQUEST, "external_video_id": "abcdefghijk"}
        )
        ninguna = await client.post(_BULK_URL, json={"track_id": None})
        vacia = await client.post(_BULK_URL, json={"external_video_id": ""})
    assert (ambas.status_code, ninguna.status_code, vacia.status_code) == (422, 422, 422)
    assert service.calls == []


@pytest.mark.parametrize("video_id", ["abc def", "abc/def", "abc?x=1", "ábcdefghijk", "a" * 65])
async def test_external_video_id_fuera_del_patron_422(video_id: str) -> None:
    service = _FakeService()
    async with _client(_app(service)) as client:
        response = await client.post(_BULK_URL, json={"external_video_id": video_id})
    assert response.status_code == 422
    assert service.calls == []


async def test_lote_inexistente_404() -> None:
    async with _client(_app(_FakeService(result=BulkNotFoundError("no")))) as client:
        response = await client.post(_BULK_URL, json=_BULK_REQUEST)
    assert response.status_code == 404
    assert response.json()["code"] == "not_found"


async def test_fila_inexistente_404() -> None:
    async with _client(_app(_FakeService(result=DownloadRequestNotFoundError("no")))) as client:
        response = await client.post(_ROW_URL)
    assert response.status_code == 404
    assert response.json()["code"] == "not_found"


async def test_not_in_bulk_409_en_las_dos_rutas() -> None:
    async with _client(_app(_FakeService(result=NotInBulkError("x")))) as client:
        bulk = await client.post(_BULK_URL, json=_BULK_REQUEST)
        row = await client.post(_ROW_URL)
    for response in (bulk, row):
        assert response.status_code == 409
        assert response.json()["code"] == "conflict.not_in_bulk"


async def test_not_queued_409_en_las_dos_rutas() -> None:
    async with _client(_app(_FakeService(result=NotQueuedError("x")))) as client:
        bulk = await client.post(_BULK_URL, json=_BULK_REQUEST)
        row = await client.post(_ROW_URL)
    for response in (bulk, row):
        assert response.status_code == 409
        assert response.json()["code"] == "conflict.not_queued"


async def test_base_de_datos_caida_503_con_retry_after() -> None:
    async with _client(_app(_FakeService(result=DatabaseUnavailableError("down")))) as client:
        bulk = await client.post(_BULK_URL, json=_BULK_REQUEST)
        row = await client.post(_ROW_URL)
    for response in (bulk, row):
        assert response.status_code == 503
        assert response.headers["retry-after"] == "5"


async def test_sin_downloads_manage_own_403_y_no_llama_al_servicio() -> None:
    service = _FakeService()
    app = _app(service, permissions=frozenset({Permission.DOWNLOADS_REQUEST}))
    async with _client(app) as client:
        bulk = await client.post(_BULK_URL, json=_BULK_REQUEST)
        row = await client.post(_ROW_URL)
    assert (bulk.status_code, row.status_code) == (403, 403)
    assert service.calls == []


async def test_peticion_31_del_mismo_usuario_429_con_retry_after() -> None:
    service = _FakeService()
    limiter = RefreshSessionRateLimiter(limit_per_minute=30)
    async with _client(_app(service, limiter=limiter)) as client:
        statuses = [(await client.post(_ROW_URL)).status_code for _ in range(30)]
        thirty_first = await client.post(_ROW_URL)
    assert statuses == [200] * 30
    assert thirty_first.status_code == 429
    assert thirty_first.json()["code"] == "rate_limited"
    assert int(thirty_first.headers["retry-after"]) >= 1
    assert len(service.calls) == 30


async def test_el_limitador_es_compartido_por_las_dos_rutas() -> None:
    service = _FakeService()
    limiter = RefreshSessionRateLimiter(limit_per_minute=2)
    async with _client(_app(service, limiter=limiter)) as client:
        first = await client.post(_BULK_URL, json=_BULK_REQUEST)
        second = await client.post(_ROW_URL)
        third_bulk = await client.post(_BULK_URL, json=_BULK_REQUEST)
        third_row = await client.post(_ROW_URL)
    assert (first.status_code, second.status_code) == (200, 200)
    assert (third_bulk.status_code, third_row.status_code) == (429, 429)
    assert len(service.calls) == 2


async def test_app_expone_un_unico_limitador_de_cola_de_30_por_minuto() -> None:
    from melora.interfaces.http import app as app_module

    assert app_module._QUEUE_ACTION_RATE_LIMIT_PER_MINUTE == 30
