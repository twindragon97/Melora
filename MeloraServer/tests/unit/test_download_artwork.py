"""Carátulas en descargas (M27 S9c): snapshot, filas de `/me/downloads` y tramas del stream.

Sin base ni red. Tres cosas que importan:

- el `artwork_id` del jsonb sale de las imágenes que el servidor leyó, y no se reenvía;
- la fila lleva el objeto firmado con la sesión de la petición;
- el *hub* guarda las filas sin URL, y cada stream firma una copia con su propia sesión.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import httpx
from fastapi import FastAPI

from melora.acquisition.bulk_store import BulkItemSnapshot
from melora.acquisition.models import BulkDeferredReason, BulkItemState
from melora.identity.permissions import Permission
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.artwork_serving import ArtworkServing
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.download_artwork import (
    sign_downloads_event,
    sign_row_bodies,
    unsigned_artwork,
)
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.external_search import ExternalStatus, FetchedAlbum
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
from melora.interfaces.http.routes.bulk_downloads import build_bulk_downloads_router
from melora.interfaces.http.routes.downloads import build_downloads_router
from melora.interfaces.http.routes.events import build_events_router
from melora.media.artwork_refs import ArtworkRef, ArtworkSigner
from melora.media.ticket import MediaResource, MediaTicketClaims, verify_media_ticket
from melora.providers.artwork_url import canonical_source_url
from melora.providers.catalog import AlbumDetail
from melora.realtime.downloads_delta import compute_delta
from melora.realtime.hub import HubRegistry
from melora.realtime.stream_registry import StreamRegistry
from tests.unit.test_artwork_route_wiring import _KEYRING, _NOW
from tests.unit.test_bulk_downloads_routes import (
    _BROWSE_ID,
    _URL as _BULK_URL,
    _body,
    _candidate,
    _created,
    _FakeExternalSearch,
    _FakePermissionStore as _BulkPermissionStore,
    _FakeReader,
    _FakeService,
)
from tests.unit.test_downloads_routes import (
    _FakeAcquisitionService,
    _FakePermissionStore,
    _load_metadata,
)
from tests.unit.test_events_route import FakeLiveness, FakePermissionStore, FakeReader
from tests.unit.test_external_library_artwork import _image, _Refs, _Store

_ROWS_URL = "/api/v1/me/downloads"
_SESSION_A = AuthenticatedSession(
    user_id=uuid.UUID(int=1), session_id=uuid.UUID(int=11), role="listener", remember_device=False
)
_SESSION_B = AuthenticatedSession(
    user_id=uuid.UUID(int=1), session_id=uuid.UUID(int=22), role="listener", remember_device=False
)
_SNAPSHOT_KEYS = {"title", "artists", "duration", "thumbnail", "artwork"}


def _serving(store: _Store | None = None, refs: _Refs | None = None) -> ArtworkServing:
    return ArtworkServing(
        refs or _Refs(), lambda: _KEYRING, clock=lambda: _NOW, store=store or _Store()  # type: ignore[arg-type]
    )


def _claims(artwork: dict[str, object]) -> MediaTicketClaims:
    ticket = parse_qs(urlsplit(str(artwork["url"])).query)["ticket"][0]
    verified = verify_media_ticket(
        _KEYRING,
        ticket,
        expected_resource=MediaResource.ARTWORK,
        expected_resource_id=str(artwork["artwork_id"]),
        expected_profile="original",
        now=_NOW,
    )
    assert isinstance(verified, MediaTicketClaims)
    return verified


# --- snapshot al crear ---------------------------------------------------------


def _bulk_client(external: _FakeExternalSearch, service: _FakeService, serving: ArtworkServing):  # type: ignore[no-untyped-def]
    app = FastAPI()
    app.include_router(
        build_bulk_downloads_router(
            service,  # type: ignore[arg-type]
            _FakeReader(),  # type: ignore[arg-type]
            external,  # type: ignore[arg-type]
            RefreshSessionRateLimiter(limit_per_minute=100),
            RefreshSessionRateLimiter(limit_per_minute=100),
            artwork=serving,
        )
    )
    app.state.permission_store = _BulkPermissionStore(
        frozenset({Permission.DOWNLOADS_REQUEST, Permission.DOWNLOADS_MANAGE_OWN})
    )
    app.dependency_overrides[require_session] = lambda: _SESSION_A
    install_error_handlers(app)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


def _album_with(images: tuple) -> _FakeExternalSearch:  # type: ignore[type-arg]
    album = AlbumDetail(
        browse_id=_BROWSE_ID,
        title="A",
        tracks=(
            _candidate("v1", "MUSIC_VIDEO_TYPE_ATV"),
            _candidate("v2", "MUSIC_VIDEO_TYPE_ATV"),
        ),
        images=images,
    )
    return _FakeExternalSearch(FetchedAlbum(status=ExternalStatus.OK, album=album))


async def test_crear_guarda_el_artwork_id_de_la_mayor_imagen_en_cada_item() -> None:
    from melora.acquisition.models import BulkSourceKind

    small, large = _image("peque", 60), _image("grande", 544)
    store, service = _Store(), _FakeService(create_result=_created_outcome())
    async with _bulk_client(_album_with((small, large)), service, _serving(store)) as client:
        response = await client.post(_BULK_URL, json=_body("external_album", _BROWSE_ID))
    assert response.status_code == 201
    expected = str(store.ids[canonical_source_url(large.url, "cover")])  # type: ignore[index]
    kwargs = service.calls[0][1]
    assert kwargs["source_kind"] is BulkSourceKind.EXTERNAL_ALBUM
    tracks = kwargs["external_tracks"]
    assert [t.display_snapshot["artwork_id"] for t in tracks] == [expected, expected]  # type: ignore[union-attr]
    # Una sola carátula por álbum: un solo registro, no uno por pista.
    assert store.calls == [[(large.url, "cover")]]


async def test_crear_sin_imagenes_guarda_artwork_id_null_y_no_registra_nada() -> None:
    store, service = _Store(), _FakeService(create_result=_created_outcome())
    async with _bulk_client(_album_with(()), service, _serving(store)) as client:
        response = await client.post(_BULK_URL, json=_body("external_album", _BROWSE_ID))
    assert response.status_code == 201
    tracks = service.calls[0][1]["external_tracks"]
    assert [t.display_snapshot["artwork_id"] for t in tracks] == [None, None]  # type: ignore[union-attr]
    assert store.calls == []


def _created_outcome():  # type: ignore[no-untyped-def]
    from melora.acquisition.bulk_service import CreateBulkOutcome

    return _created(CreateBulkOutcome.CREATED)


# --- filas de GET /me/downloads ------------------------------------------------


def _external_item(snapshot: dict[str, object], video_id: str) -> BulkItemSnapshot:
    return BulkItemSnapshot(
        id=uuid.uuid4(), bulk_id=uuid.uuid4(), position=0, track_id=None, variant_key=None,
        external_video_id=video_id, display_snapshot=snapshot, job_id=None,
        resolution_id=None, state=BulkItemState.DEFERRED,
        deferred_reason=BulkDeferredReason.QUOTA, failure_class=None, attempts=0,
        next_attempt_at=None, created_at=_NOW, resolved_at=None,
    )


def _snapshot(artwork_id: object) -> dict[str, object]:
    return {
        "title": "T",
        "artists": ["A"],
        "duration": 1000,
        "thumbnail": None,
        "artwork_id": artwork_id,
    }


def _rows_client(service: _FakeAcquisitionService, serving: ArtworkServing | None):  # type: ignore[no-untyped-def]
    app = FastAPI()
    app.include_router(
        build_downloads_router(
            service,  # type: ignore[arg-type]
            RefreshSessionRateLimiter(),
            _load_metadata,
            artwork=serving,
        )
    )
    app.state.permission_store = _FakePermissionStore(frozenset({Permission.DOWNLOADS_REQUEST}))
    app.dependency_overrides[require_session] = lambda: _SESSION_A
    install_error_handlers(app)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


async def test_la_fila_lleva_el_objeto_firmado_y_no_el_jsonb() -> None:
    alias, survivor = uuid.uuid4(), uuid.uuid4()
    refs = _Refs(aliases={alias: survivor})
    service = _FakeAcquisitionService(
        batch_items=[
            _external_item(_snapshot(str(alias)), "vid00000001"),
            _external_item(_snapshot(None), "vid00000002"),
        ]
    )
    async with _rows_client(service, _serving(refs=refs)) as client:
        response = await client.get(_ROWS_URL, params={"view": "rows"})
    assert response.status_code == 200
    # Las dos filas empatan en posición y desempatan por ids aleatorios: el orden
    # de la respuesta no es fijo, así que se buscan por su vídeo.
    by_video = {item["external_video_id"]: item for item in response.json()["items"]}
    with_art = by_video["vid00000001"]["display_snapshot"]
    without = by_video["vid00000002"]["display_snapshot"]
    # Solo las claves del contrato: ni el id del jsonb ni discriminadores del cliente.
    assert set(with_art) == _SNAPSHOT_KEYS == set(without)
    assert with_art["thumbnail"] is None
    assert with_art["artwork"]["artwork_id"] == str(survivor)
    assert _claims(with_art["artwork"]).session_id == _SESSION_A.session_id
    assert without["artwork"] is None
    # El alias del jsonb no aparece en ninguna parte de la respuesta.
    assert str(alias) not in response.text
    assert refs.touched == [[survivor]]


async def test_un_artwork_id_ilegible_en_el_jsonb_sale_como_null() -> None:
    service = _FakeAcquisitionService(
        batch_items=[_external_item(_snapshot("no-es-un-uuid"), "vid00000001")]
    )
    refs = _Refs()
    async with _rows_client(service, _serving(refs=refs)) as client:
        response = await client.get(_ROWS_URL, params={"view": "rows"})
    item = response.json()["items"][0]["display_snapshot"]
    assert item["artwork"] is None and "artwork_id" not in item
    assert refs.id_calls == []


async def test_sin_ids_no_hay_consulta_de_caratulas() -> None:
    service = _FakeAcquisitionService(batch_items=[_external_item(_snapshot(None), "vid00000001")])
    refs = _Refs()
    async with _rows_client(service, _serving(refs=refs)) as client:
        response = await client.get(_ROWS_URL, params={"view": "rows"})
    assert response.status_code == 200
    assert refs.id_calls == [] and refs.touched == []


# --- delta: sin URL (R-M5) -----------------------------------------------------

_KEY = ("external", "vid1")
_ARTWORK_ID = uuid.UUID(int=99)


def _artwork_ref(*, state: str = "pending", blurhash: str | None = None) -> ArtworkRef:
    return ArtworkRef(_ARTWORK_ID, state, blurhash, "none")  # type: ignore[arg-type]


def _unsigned_row(ref: ArtworkRef) -> dict[str, object]:
    return {
        "track_id": None,
        "variant_key": None,
        "external_video_id": "vid1",
        "row_state": "queued",
        "display_snapshot": {"title": "T", "artwork": unsigned_artwork(ref)},
    }


def _signer(session: AuthenticatedSession, now: datetime = _NOW) -> ArtworkSigner:
    return ArtworkSigner(
        user_id=session.user_id, session_id=session.session_id, keyring=_KEYRING, now=now
    )


def test_dos_lecturas_sin_cambio_no_dan_delta_aunque_los_tickets_difieran() -> None:
    first = sign_row_bodies([_unsigned_row(_artwork_ref())], _signer(_SESSION_A))[0]
    second = sign_row_bodies(
        [_unsigned_row(_artwork_ref())], _signer(_SESSION_A, _NOW + timedelta(minutes=5))
    )[0]
    assert first["display_snapshot"]["artwork"]["url"] != second["display_snapshot"]["artwork"]["url"]  # type: ignore[index]
    assert compute_delta({_KEY: first}, {_KEY: second}, {}).is_empty


def test_un_cambio_de_blurhash_da_delta() -> None:
    before = sign_row_bodies([_unsigned_row(_artwork_ref())], _signer(_SESSION_A))[0]
    after = sign_row_bodies(
        [_unsigned_row(_artwork_ref(state="available", blurhash="LEHV6nWB2yk8"))],
        _signer(_SESSION_A),
    )[0]
    assert compute_delta({_KEY: before}, {_KEY: after}, {}).upserts == [after]


def test_un_cambio_de_estado_o_de_id_da_delta() -> None:
    base = _unsigned_row(_artwork_ref())
    other_state = _unsigned_row(_artwork_ref(state="unavailable"))
    other_id = _unsigned_row(ArtworkRef(uuid.UUID(int=100), "pending", None, "none"))
    assert compute_delta({_KEY: base}, {_KEY: other_state}, {}).upserts == [other_state]
    assert compute_delta({_KEY: base}, {_KEY: other_id}, {}).upserts == [other_id]


def test_las_filas_del_hub_no_llevan_url() -> None:
    artwork = _unsigned_row(_artwork_ref())["display_snapshot"]["artwork"]  # type: ignore[index]
    assert set(artwork) == {"artwork_id", "state", "blurhash", "inherited"}  # type: ignore[arg-type]


# --- firma por stream ----------------------------------------------------------


def test_cada_stream_firma_con_su_sesion_sin_tocar_el_evento_compartido() -> None:
    event = {"version": 1, "upserts": [_unsigned_row(_artwork_ref())], "removed": []}
    for_a = sign_downloads_event(event, _signer(_SESSION_A))
    for_b = sign_downloads_event(event, _signer(_SESSION_B))
    claims_a = _claims(for_a["upserts"][0]["display_snapshot"]["artwork"])  # type: ignore[index]
    claims_b = _claims(for_b["upserts"][0]["display_snapshot"]["artwork"])  # type: ignore[index]
    assert claims_a.session_id == _SESSION_A.session_id
    assert claims_b.session_id == _SESSION_B.session_id
    # El evento del hub, base del delta siguiente, sigue sin URL.
    assert "url" not in event["upserts"][0]["display_snapshot"]["artwork"]  # type: ignore[index]


def test_una_caratula_unavailable_se_firma_sin_url() -> None:
    row = _unsigned_row(_artwork_ref(state="unavailable"))
    signed = sign_row_bodies([row], _signer(_SESSION_A))[0]
    artwork = signed["display_snapshot"]["artwork"]  # type: ignore[index]
    assert artwork["url"] is None and artwork["expires_at"] is None  # type: ignore[index]


async def _stream_snapshot_artwork(session: AuthenticatedSession) -> dict[str, object]:
    """Abre `GET /events` con esa sesión y devuelve `artwork` de la fila de la foto."""
    reader = FakeReader({_KEY: _unsigned_row(_artwork_ref())})
    registry = HubRegistry(reader=reader)
    app = FastAPI()
    app.include_router(
        build_events_router(
            FakeLiveness(),
            now=lambda: _NOW,
            registry=StreamRegistry(),
            min_ttl_for_snapshot_seconds=0.0,
            artwork=_serving(),
        )
    )
    app.state.permission_store = FakePermissionStore(frozenset({Permission.DOWNLOADS_REQUEST}))
    app.state.realtime = SimpleNamespace(hubs=registry)
    stream_session = AuthenticatedSession(
        user_id=session.user_id,
        session_id=session.session_id,
        role="listener",
        remember_device=False,
        access_token_expires_at=_NOW + timedelta(seconds=0.3),
    )
    app.dependency_overrides[require_session] = lambda: stream_session
    install_error_handlers(app)
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://t", timeout=5.0
        ) as client:
            body = (await client.get("/api/v1/events")).text
    finally:
        await asyncio.wait_for(registry.shutdown(), 5.0)
    for block in body.split("\n\n"):
        lines = block.split("\n")
        if lines[0] == "event: downloads.snapshot":
            data = json.loads(lines[1].removeprefix("data: "))["data"]
            return data["rows"][0]["display_snapshot"]["artwork"]
    raise AssertionError("el stream no entregó la foto")


async def test_el_stream_entrega_la_url_firmada_para_su_sesion() -> None:
    artwork_a = await _stream_snapshot_artwork(_SESSION_A)
    artwork_b = await _stream_snapshot_artwork(_SESSION_B)
    assert _claims(artwork_a).session_id == _SESSION_A.session_id
    assert _claims(artwork_b).session_id == _SESSION_B.session_id
    assert artwork_a["url"] != artwork_b["url"]
