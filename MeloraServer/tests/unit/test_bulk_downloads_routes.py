"""`routes/bulk_downloads.py` (M14 S6), sin base real.

Se sustituyen el servicio, el lector y la búsqueda externa por dobles: lo que se
comprueba es la **traducción HTTP** (códigos, cuerpos, permisos, limitadores y
la foto del álbum externo). La integración contra PostgreSQL es S8-IT.
"""

from __future__ import annotations

import dataclasses
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from uuid import UUID

import httpx
from fastapi import FastAPI

from melora.acquisition.bulk_service import (
    BulkCounts,
    BulkDeferralNotAcknowledgedError,
    BulkListNotFoundError,
    BulkNotFoundError,
    BulkPreview,
    CreateBulkOutcome,
    CreateBulkResult,
    UnsupportedBulkSourceError,
)
from melora.acquisition.bulk_store import BulkSnapshot
from melora.acquisition.models import BulkSourceKind, BulkState
from melora.identity.permission_store import EffectivePermissions
from melora.identity.permissions import Permission
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.external_search import ExternalStatus, FetchedAlbum
from melora.interfaces.http.bulk_reader import VersionedBulkBodies, VersionedBulkBody
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
from melora.interfaces.http.routes.bulk_downloads import build_bulk_downloads_router
from melora.platform.errors import DatabaseUnavailableError
from melora.providers.catalog import AlbumDetail, ArtistRef, CandidateTrack

_USER_ID = uuid.uuid4()
_BULK_ID = uuid.uuid4()
_PLAYLIST_ID = uuid.uuid4()
_SESSION = AuthenticatedSession(
    user_id=_USER_ID, session_id=uuid.uuid4(), role="listener", remember_device=False
)
_BROWSE_ID = "MPREb_abcdefghijk"
_NOW = datetime(2026, 10, 20, tzinfo=UTC)
_BULK_BODY: dict[str, object] = {
    "id": str(_BULK_ID),
    "source": {"kind": "playlist", "id": str(_PLAYLIST_ID)},
    "state": "in_progress",
    "created_at": "2026-10-20T00:00:00.000000Z",
    "item_count": 3,
    "download_summary": {
        "total": 3,
        "available": 1,
        "downloading": 0,
        "queued": 2,
        "needs_pick": 0,
        "failed": 0,
        "cancelled": 0,
    },
    "revision": None,
}


class _FakePermissionStore:
    def __init__(self, permissions: frozenset[Permission]) -> None:
        self._permissions = permissions

    async def load(self, user_id: UUID, role: object) -> EffectivePermissions:
        return EffectivePermissions(permissions=self._permissions, version=1)


def _snapshot() -> BulkSnapshot:
    return BulkSnapshot(
        id=_BULK_ID,
        user_id=_USER_ID,
        source_kind=BulkSourceKind.PLAYLIST,
        source_ref=str(_PLAYLIST_ID),
        created_session_id=None,
        state=BulkState.ACTIVE,
        created_at=_NOW,
        finished_at=None,
        cancelled_at=None,
        item_count=3,
    )


def _counts(total: int = 3, available: int = 1) -> BulkCounts:
    return BulkCounts(
        total=total, available=available, deferred=0, active=0, needs_pick=0, failed=0
    )


@dataclass
class _FakeService:
    create_result: CreateBulkResult | Exception | None = None
    preview_result: BulkPreview | Exception | None = None
    cancel_result: BulkSnapshot | Exception | None = None
    calls: list[tuple[str, dict[str, object]]] = field(default_factory=list)
    #: Pistas de la copia del catálogo; `None` = sin copia (S4c).
    copy_track_ids: list[UUID] | None = None
    copy_lookups: list[str] = field(default_factory=list)

    async def album_copy_track_ids(self, browse_id: str) -> list[UUID] | None:
        self.copy_lookups.append(browse_id)
        return self.copy_track_ids

    async def create_bulk(self, **kwargs: object) -> CreateBulkResult:
        self.calls.append(("create", kwargs))
        if isinstance(self.create_result, Exception):
            raise self.create_result
        assert self.create_result is not None
        return self.create_result

    async def preview_bulk(self, **kwargs: object) -> BulkPreview:
        self.calls.append(("preview", kwargs))
        if isinstance(self.preview_result, Exception):
            raise self.preview_result
        assert self.preview_result is not None
        return self.preview_result

    async def cancel_bulk(self, **kwargs: object) -> BulkSnapshot:
        self.calls.append(("cancel", kwargs))
        if isinstance(self.cancel_result, Exception):
            raise self.cancel_result
        assert self.cancel_result is not None
        return self.cancel_result


@dataclass
class _FakeReader:
    bodies: list[dict[str, object]] = field(default_factory=list)
    error: Exception | None = None

    version: int = 7

    async def list_bodies(self, *, user_id: UUID) -> VersionedBulkBodies:
        if self.error is not None:
            raise self.error
        return VersionedBulkBodies(version=self.version, bodies=self.bodies)

    async def read_body(self, *, user_id: UUID, bulk_id: UUID) -> VersionedBulkBody | None:
        if self.error is not None:
            raise self.error
        body = next((b for b in self.bodies if b["id"] == str(bulk_id)), None)
        return None if body is None else VersionedBulkBody(version=self.version, body=body)

    async def body_of(self, bulk: BulkSnapshot) -> VersionedBulkBody:
        if self.error is not None:
            raise self.error
        return VersionedBulkBody(version=self.version, body=_BULK_BODY)

    async def read_version(self, *, user_id: UUID) -> int:
        if self.error is not None:
            raise self.error
        return self.version


@dataclass
class _FakeExternalSearch:
    fetched: FetchedAlbum = field(
        default_factory=lambda: FetchedAlbum(status=ExternalStatus.UNAVAILABLE)
    )
    calls: list[str] = field(default_factory=list)

    async def fetch_album(self, *, user_id: UUID, browse_id: str) -> FetchedAlbum:
        self.calls.append(browse_id)
        return self.fetched


def _candidate(video_id: str, video_type: str | None, duration_s: int | None = 200) -> CandidateTrack:
    return CandidateTrack(
        video_id=video_id,
        title=f"titulo {video_id}",
        artists=(ArtistRef(name="Artista"),),
        duration_s=duration_s,
        video_type=video_type,
    )


def _app(
    service: _FakeService,
    *,
    reader: _FakeReader | None = None,
    external: _FakeExternalSearch | None = None,
    permissions: frozenset[Permission] = frozenset(
        {Permission.DOWNLOADS_REQUEST, Permission.DOWNLOADS_MANAGE_OWN}
    ),
    create_limiter: RefreshSessionRateLimiter | None = None,
    cancel_limiter: RefreshSessionRateLimiter | None = None,
) -> FastAPI:
    app = FastAPI()
    app.include_router(
        build_bulk_downloads_router(
            service,  # type: ignore[arg-type]
            reader or _FakeReader(),  # type: ignore[arg-type]
            external or _FakeExternalSearch(),  # type: ignore[arg-type]
            create_limiter or RefreshSessionRateLimiter(limit_per_minute=100),
            cancel_limiter or RefreshSessionRateLimiter(limit_per_minute=100),
        )
    )
    app.state.permission_store = _FakePermissionStore(permissions)
    app.dependency_overrides[require_session] = lambda: _SESSION
    install_error_handlers(app)
    return app


def _client(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")


def _body(kind: str = "playlist", source_id: str | None = None, **extra: object) -> dict[str, object]:
    return {
        "source": {"kind": kind, "id": source_id or str(_PLAYLIST_ID)},
        "scope": "missing",
        "item_order": None,
        "acknowledge_deferral": False,
        **extra,
    }


def _created(outcome: CreateBulkOutcome) -> CreateBulkResult:
    return CreateBulkResult(outcome=outcome, bulk=_snapshot(), counts=_counts())


_URL = "/api/v1/me/bulk-downloads"


# --- POST ---------------------------------------------------------------------


async def test_creado_201_con_el_lote() -> None:
    service = _FakeService(create_result=_created(CreateBulkOutcome.CREATED))
    async with _client(_app(service)) as client:
        response = await client.post(_URL, json=_body())
    assert response.status_code == 201
    assert response.json() == {"result": "created", "version": 7, "bulk": _BULK_BODY}
    kind, kwargs = service.calls[0]
    assert kind == "create"
    assert kwargs["source_kind"] is BulkSourceKind.PLAYLIST
    assert kwargs["source_ref"] == str(_PLAYLIST_ID)
    assert kwargs["session_id"] == _SESSION.session_id
    assert kwargs["external_tracks"] is None
    assert kwargs["acknowledge_deferral"] is False


async def test_unido_200_joined() -> None:
    service = _FakeService(create_result=_created(CreateBulkOutcome.JOINED))
    async with _client(_app(service)) as client:
        response = await client.post(_URL, json=_body("liked", "liked"))
    assert response.status_code == 200
    assert response.json() == {"result": "joined", "version": 7, "bulk": _BULK_BODY}


async def test_nada_que_descargar_200_con_resumen_de_siete_claves() -> None:
    service = _FakeService(
        create_result=CreateBulkResult(
            outcome=CreateBulkOutcome.NOTHING_MISSING, bulk=None, counts=_counts(5, 5)
        )
    )
    async with _client(_app(service)) as client:
        response = await client.post(_URL, json=_body())
    assert response.status_code == 200
    assert response.json() == {
        "result": "nothing_missing",
        "version": 7,
        "download_summary": {
            "total": 5,
            "available": 5,
            "downloading": 0,
            "queued": 0,
            "needs_pick": 0,
            "failed": 0,
            "cancelled": 0,
        },
    }


async def test_409_lleva_fits_today_y_later_en_la_raiz() -> None:
    service = _FakeService(
        create_result=BulkDeferralNotAcknowledgedError(fits_today=4, later=9)
    )
    external = _FakeExternalSearch(
        FetchedAlbum(
            status=ExternalStatus.OK,
            album=AlbumDetail(browse_id=_BROWSE_ID, title="A", tracks=()),
        )
    )
    async with _client(_app(service, external=external)) as client:
        response = await client.post(_URL, json=_body("external_album", _BROWSE_ID))
    assert response.status_code == 409
    body = response.json()
    assert body["code"] == "bulk.deferral_not_acknowledged"
    assert body["fits_today"] == 4
    assert body["later"] == 9
    assert "extra" not in body


async def test_lista_no_visible_404() -> None:
    service = _FakeService(create_result=BulkListNotFoundError("no"))
    async with _client(_app(service)) as client:
        response = await client.post(_URL, json=_body())
    assert response.status_code == 404
    assert response.json()["code"] == "not_found"


async def test_fuente_no_admitida_422() -> None:
    service = _FakeService(create_result=UnsupportedBulkSourceError("no"))
    async with _client(_app(service)) as client:
        response = await client.post(_URL, json=_body())
    assert response.status_code == 422


async def test_422_item_order_scope_y_kind_invalidos_sin_llamar_al_servicio() -> None:
    service = _FakeService()
    bodies = [
        _body(item_order=["a"]),
        _body(scope="all"),
        _body("artist"),
        _body(unexpected=1),
    ]
    async with _client(_app(service)) as client:
        for body in bodies:
            response = await client.post(_URL, json=body)
            assert response.status_code == 422, body
    assert service.calls == []


async def test_browse_id_mal_formado_422_sin_tocar_el_proveedor() -> None:
    service = _FakeService()
    external = _FakeExternalSearch()
    async with _client(_app(service, external=external)) as client:
        response = await client.post(_URL, json=_body("external_album", "no-es-un-album"))
    assert response.status_code == 422
    assert external.calls == []
    assert service.calls == []


async def test_base_de_datos_caida_503_con_retry_after() -> None:
    service = _FakeService(create_result=DatabaseUnavailableError("down"))
    async with _client(_app(service)) as client:
        response = await client.post(_URL, json=_body())
    assert response.status_code == 503
    assert response.headers["retry-after"] == "5"


async def test_sin_permiso_403_y_nunca_llama_al_servicio() -> None:
    service = _FakeService()
    async with _client(_app(service, permissions=frozenset())) as client:
        responses = [
            await client.post(_URL, json=_body()),
            await client.post(f"{_URL}/preview", json=_body()),
            await client.post(f"{_URL}/{_BULK_ID}/cancel"),
        ]
    assert [r.status_code for r in responses] == [403, 403, 403]
    assert all(r.json()["code"] == "auth.permission_denied" for r in responses)
    assert service.calls == []


async def test_limitador_compartido_por_post_y_preview_429() -> None:
    service = _FakeService(
        create_result=_created(CreateBulkOutcome.CREATED),
        preview_result=BulkPreview(False, 3, 2, 0, None, None),
    )
    limiter = RefreshSessionRateLimiter(limit_per_minute=1)
    async with _client(_app(service, create_limiter=limiter)) as client:
        first = await client.post(_URL, json=_body())
        second = await client.post(f"{_URL}/preview", json=_body())
    assert first.status_code == 201
    assert second.status_code == 429
    assert second.json()["code"] == "rate_limited"
    assert "retry-after" in second.headers
    assert [kind for kind, _ in service.calls] == ["create"]


# --- álbum externo ------------------------------------------------------------


async def test_album_externo_foto_filtrada_por_video_type_y_en_orden() -> None:
    service = _FakeService(create_result=_created(CreateBulkOutcome.CREATED))
    external = _FakeExternalSearch(
        FetchedAlbum(
            status=ExternalStatus.OK,
            album=AlbumDetail(
                browse_id=_BROWSE_ID,
                title="A",
                tracks=(
                    _candidate("v1", "MUSIC_VIDEO_TYPE_ATV"),
                    _candidate("v2", "MUSIC_VIDEO_TYPE_UGC"),
                    _candidate("v3", "MUSIC_VIDEO_TYPE_ATV", duration_s=None),
                ),
            ),
        )
    )
    async with _client(_app(service, external=external)) as client:
        response = await client.post(_URL, json=_body("external_album", _BROWSE_ID))
    assert response.status_code == 201
    kwargs = service.calls[0][1]
    assert kwargs["source_kind"] is BulkSourceKind.EXTERNAL_ALBUM
    assert kwargs["source_ref"] == f"ytmusic:{_BROWSE_ID}"
    tracks = kwargs["external_tracks"]
    assert [t.video_id for t in tracks] == ["v1", "v3"]  # type: ignore[union-attr]
    assert tracks[0].display_snapshot == {  # type: ignore[index]
        "title": "titulo v1",
        "artists": ["Artista"],
        "duration": 200_000,
        "thumbnail": None,
        "artwork_id": None,
    }
    assert tracks[1].display_snapshot["duration"] is None  # type: ignore[index]


async def test_album_externo_con_copia_usa_la_copia_y_no_llama_al_proveedor() -> None:
    copy_ids = [uuid.uuid4(), uuid.uuid4()]
    service = _FakeService(
        create_result=_created(CreateBulkOutcome.CREATED), copy_track_ids=copy_ids
    )
    external = _FakeExternalSearch()
    async with _client(_app(service, external=external)) as client:
        response = await client.post(_URL, json=_body("external_album", _BROWSE_ID))
    assert response.status_code == 201
    assert external.calls == []
    kwargs = service.calls[0][1]
    assert kwargs["source_kind"] is BulkSourceKind.EXTERNAL_ALBUM
    assert kwargs["source_ref"] == f"ytmusic:{_BROWSE_ID}"
    assert kwargs["copy_track_ids"] == copy_ids
    assert kwargs["external_tracks"] is None


async def test_album_externo_con_copia_tambien_en_preview() -> None:
    copy_ids = [uuid.uuid4()]
    service = _FakeService(
        preview_result=BulkPreview(
            would_join=False, total=1, missing=1, external_missing=0, fits_today=0, later=0
        ),
        copy_track_ids=copy_ids,
    )
    external = _FakeExternalSearch()
    async with _client(_app(service, external=external)) as client:
        response = await client.post(f"{_URL}/preview", json=_body("external_album", _BROWSE_ID))
    assert response.status_code == 200
    assert external.calls == []
    assert service.calls[0][1]["copy_track_ids"] == copy_ids


async def test_album_externo_sin_copia_sigue_llamando_al_proveedor() -> None:
    service = _FakeService(create_result=_created(CreateBulkOutcome.CREATED))
    external = _FakeExternalSearch(
        FetchedAlbum(
            status=ExternalStatus.OK,
            album=AlbumDetail(
                browse_id=_BROWSE_ID,
                title="A",
                tracks=(_candidate("v1", "MUSIC_VIDEO_TYPE_ATV"),),
            ),
        )
    )
    async with _client(_app(service, external=external)) as client:
        await client.post(_URL, json=_body("external_album", _BROWSE_ID))
    assert service.copy_lookups == [_BROWSE_ID]
    assert external.calls == [_BROWSE_ID]
    kwargs = service.calls[0][1]
    assert kwargs["copy_track_ids"] is None
    assert [t.video_id for t in kwargs["external_tracks"]] == ["v1"]  # type: ignore[union-attr]


async def test_album_externo_proveedor_caido_503_provider_unavailable() -> None:
    service = _FakeService()
    async with _client(_app(service)) as client:  # el doble devuelve UNAVAILABLE
        response = await client.post(_URL, json=_body("external_album", _BROWSE_ID))
    assert response.status_code == 503
    assert response.json()["code"] == "provider_unavailable"
    assert response.headers["retry-after"] == "5"
    assert service.calls == []


async def test_album_externo_sin_datos_404_sin_llamar_al_servicio() -> None:
    service = _FakeService()
    external = _FakeExternalSearch(FetchedAlbum(status=ExternalStatus.OK))
    async with _client(_app(service, external=external)) as client:
        response = await client.post(_URL, json=_body("external_album", _BROWSE_ID))
    assert response.status_code == 404
    assert service.calls == []


async def test_album_externo_con_cupo_agotado_429() -> None:
    service = _FakeService()
    external = _FakeExternalSearch(FetchedAlbum(status=ExternalStatus.RATE_LIMITED))
    async with _client(_app(service, external=external)) as client:
        response = await client.post(_URL, json=_body("external_album", _BROWSE_ID))
    assert response.status_code == 429
    assert service.calls == []


# --- preview ------------------------------------------------------------------


async def test_preview_200_con_las_seis_claves() -> None:
    service = _FakeService(preview_result=BulkPreview(True, 10, 4, 1, 3, 1))
    async with _client(_app(service)) as client:
        response = await client.post(f"{_URL}/preview", json=_body())
    assert response.status_code == 200
    assert response.json() == {
        "would_join": True,
        "total": 10,
        "missing": 4,
        "external_missing": 1,
        "fits_today": 3,
        "later": 1,
    }


async def test_preview_lista_no_visible_404() -> None:
    service = _FakeService(preview_result=BulkListNotFoundError("no"))
    async with _client(_app(service)) as client:
        response = await client.post(f"{_URL}/preview", json=_body())
    assert response.status_code == 404


# --- GET ----------------------------------------------------------------------


async def test_listar_devuelve_items() -> None:
    reader = _FakeReader(bodies=[_BULK_BODY])
    async with _client(_app(_FakeService(), reader=reader)) as client:
        response = await client.get(_URL)
    assert response.status_code == 200
    assert response.json() == {"version": 7, "items": [_BULK_BODY]}


async def test_leer_uno_200_y_ajeno_o_inexistente_404() -> None:
    reader = _FakeReader(bodies=[_BULK_BODY])
    async with _client(_app(_FakeService(), reader=reader)) as client:
        found = await client.get(f"{_URL}/{_BULK_ID}")
        missing = await client.get(f"{_URL}/{uuid.uuid4()}")
        malformed = await client.get(f"{_URL}/no-uuid")
    assert found.status_code == 200
    assert found.json() == {"version": 7, "bulk": _BULK_BODY}
    assert missing.status_code == 404
    assert missing.json()["code"] == "not_found"
    assert malformed.status_code == 422


async def test_los_get_solo_piden_sesion_aunque_falte_el_permiso() -> None:
    reader = _FakeReader(bodies=[_BULK_BODY])
    async with _client(_app(_FakeService(), reader=reader, permissions=frozenset())) as client:
        listed = await client.get(_URL)
        read = await client.get(f"{_URL}/{_BULK_ID}")
    assert (listed.status_code, read.status_code) == (200, 200)


async def test_get_con_base_de_datos_caida_503() -> None:
    reader = _FakeReader(error=DatabaseUnavailableError("down"))
    async with _client(_app(_FakeService(), reader=reader)) as client:
        listed = await client.get(_URL)
        read = await client.get(f"{_URL}/{_BULK_ID}")
    assert (listed.status_code, read.status_code) == (503, 503)


# --- cancel -------------------------------------------------------------------


async def test_cancelar_200_con_el_lote() -> None:
    service = _FakeService(cancel_result=_snapshot())
    # Solo `downloads.manage.own`: sin `downloads.request` se puede parar el lote.
    permissions = frozenset({Permission.DOWNLOADS_MANAGE_OWN})
    async with _client(_app(service, permissions=permissions)) as client:
        response = await client.post(f"{_URL}/{_BULK_ID}/cancel")
    assert response.status_code == 200
    assert response.json() == {"version": 7, "bulk": _BULK_BODY}
    assert service.calls == [("cancel", {"user_id": _USER_ID, "bulk_id": _BULK_ID})]


async def test_cancelar_ajeno_o_inexistente_404() -> None:
    service = _FakeService(cancel_result=BulkNotFoundError("no"))
    async with _client(_app(service)) as client:
        response = await client.post(f"{_URL}/{_BULK_ID}/cancel")
    assert response.status_code == 404
    assert response.json()["code"] == "not_found"


async def test_cancelar_tiene_limitador_propio_independiente_del_de_crear() -> None:
    service = _FakeService(
        create_result=_created(CreateBulkOutcome.CREATED), cancel_result=_snapshot()
    )
    create_limiter = RefreshSessionRateLimiter(limit_per_minute=1)
    cancel_limiter = RefreshSessionRateLimiter(limit_per_minute=1)
    async with _client(
        _app(service, create_limiter=create_limiter, cancel_limiter=cancel_limiter)
    ) as client:
        created = await client.post(_URL, json=_body())
        first = await client.post(f"{_URL}/{_BULK_ID}/cancel")
        second = await client.post(f"{_URL}/{_BULK_ID}/cancel")
    assert created.status_code == 201
    assert first.status_code == 200
    assert second.status_code == 429


async def test_cancelar_con_base_de_datos_caida_503() -> None:
    service = _FakeService(cancel_result=DatabaseUnavailableError("down"))
    async with _client(_app(service)) as client:
        response = await client.post(f"{_URL}/{_BULK_ID}/cancel")
    assert response.status_code == 503


async def test_cancelar_solo_con_downloads_request_403() -> None:
    service = _FakeService(cancel_result=_snapshot())
    permissions = frozenset({Permission.DOWNLOADS_REQUEST})
    async with _client(_app(service, permissions=permissions)) as client:
        response = await client.post(f"{_URL}/{_BULK_ID}/cancel")
    assert response.status_code == 403
    assert service.calls == []


async def test_cancelar_lleva_la_version_de_la_lectura_posterior_no_cero() -> None:
    service = _FakeService(cancel_result=_snapshot())
    async with _client(_app(service, reader=_FakeReader(version=44))) as client:
        response = await client.post(f"{_URL}/{_BULK_ID}/cancel")
    assert response.status_code == 200
    assert response.json()["version"] == 44


async def test_el_cuerpo_del_lote_lleva_la_revision_entera_de_la_base() -> None:
    from unittest.mock import AsyncMock, patch

    from melora.interfaces.http.bulk_reader import BulkReader

    snapshot = dataclasses.replace(_snapshot(), revision=7)
    with (
        patch("melora.interfaces.http.bulk_reader.bulk_store.list_bulk_items", AsyncMock(return_value=[])),
        patch("melora.interfaces.http.bulk_reader.bulk_store.read_job_states", AsyncMock(return_value={})),
    ):
        body = await BulkReader(None)._body(None, snapshot)  # type: ignore[arg-type]

    assert body["revision"] == 7


async def test_album_externo_inexistente_sigue_siendo_503_provider_unavailable() -> None:
    service = _FakeService()
    external = _FakeExternalSearch(FetchedAlbum(status=ExternalStatus.NOT_FOUND))
    async with _client(_app(service, external=external)) as client:
        response = await client.post(_URL, json=_body("external_album", _BROWSE_ID))
    assert response.status_code == 503
    assert response.json()["code"] == "provider_unavailable"
    assert service.calls == []
