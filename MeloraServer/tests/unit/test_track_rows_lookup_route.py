"""`POST /api/v1/catalog/track-rows/lookup` (M10 v2 S1), sin base ni red.

Validación del cuerpo, `null` para lo desconocido o no visible y que la fila es la
misma que pinta la página externa del álbum. Las consultas SQL reales son la
integración (I1).
"""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from uuid import UUID

import httpx
import pytest
from fastapi import FastAPI

from melora.interfaces.http.list_bulk import NO_BULK
from melora.catalog.availability import TrackAvailability
from melora.identity.permission_store import EffectivePermissions
from melora.identity.permissions import Permission
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.external_search import (
    ExternalSearchService,
    ExternalSearchSettings,
)
from melora.interfaces.http.external_track_filter import CatalogTrackMatch, SplitTracks
from melora.interfaces.http.local_track_metadata import LocalTrackMetadata
from melora.interfaces.http.local_track_search import TrackProjection
from melora.interfaces.http import catalog_rows as rows_module
from melora.interfaces.http.routes import external_pages as pages_module
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
from melora.interfaces.http.routes.albums import build_albums_router
from melora.interfaces.http.routes.external_pages import build_external_pages_router
from melora.interfaces.http.track_row import RowAvailability
from melora.library.models import TrackUserState
from melora.providers.catalog import AlbumDetail, ArtistRef, CandidateTrack

_SESSION = AuthenticatedSession(
    user_id=uuid.uuid4(), session_id=uuid.uuid4(), role="listener", remember_device=False
)
_URL = "/api/v1/catalog/track-rows/lookup"
_VISIBLE = "aaaaaaaaaaa"
_HIDDEN = "hhhhhhhhhhh"  # existe en el catálogo pero no es visible para el que llama
_UNKNOWN = "uuuuuuuuuuu"
_TRACK_ID = uuid.uuid4()
_HIDDEN_TRACK_ID = uuid.uuid4()
_ATV = "MUSIC_VIDEO_TYPE_ATV"
_VERSION = 44


class _Engine:
    @asynccontextmanager
    async def connect(self):  # type: ignore[no-untyped-def]
        yield object()


class _PermissionStore:
    async def load(self, user_id: UUID, role: object) -> EffectivePermissions:
        return EffectivePermissions(
            permissions=frozenset({Permission.DOWNLOADS_REQUEST, Permission.LIBRARY_MANAGE_OWN}),
            version=1,
        )


class _Provider:
    def __init__(self) -> None:
        self.calls = 0

    async def get_album(self, browse_id: str) -> AlbumDetail:
        self.calls += 1
        return AlbumDetail(
            browse_id=browse_id,
            title="Back in Black",
            artists=(ArtistRef("AC/DC"),),
            year=1980,
            tracks=(CandidateTrack(_VISIBLE, "Thunderstruck", video_type=_ATV),),
        )


@pytest.fixture(autouse=True)
def database_doubles(monkeypatch: pytest.MonkeyPatch) -> None:
    """Un único `video_id` visible; el oculto no lo devuelve la regla de visibilidad."""

    async def fake_visible(connection: object, *, user_id: UUID, video_ids: object):  # type: ignore[no-untyped-def]
        return {v: _TRACK_ID for v in video_ids if v == _VISIBLE}  # type: ignore[attr-defined]

    async def fake_split(connection: object, *, user_id: UUID, candidates: object):  # type: ignore[no-untyped-def]
        return SplitTracks(
            catalog=tuple(
                CatalogTrackMatch(_TRACK_ID, c.video_id)  # type: ignore[attr-defined]
                for c in candidates  # type: ignore[attr-defined]
                if c.video_id == _VISIBLE  # type: ignore[attr-defined]
            ),
            external=(),
        )

    async def fake_metadata(connection: object, track_ids: list[UUID]):  # type: ignore[no-untyped-def]
        return {
            track_id: LocalTrackMetadata(
                track_id=track_id,
                title="Thunderstruck",
                duration_ms=292_000,
                variant={},
                variant_key="vk",
                album_id=None,
                album_title=None,
                artists=(),
                shared_availability=TrackAvailability.AVAILABLE,
            )
            for track_id in track_ids
        }

    async def fake_projections(connection: object, *, user_id: UUID, track_ids: list[UUID], progress_cache: object = None):  # type: ignore[no-untyped-def]
        return {t: TrackProjection(RowAvailability.AVAILABLE, None) for t in track_ids}

    async def fake_states(connection: object, user_id: UUID, track_ids: list[UUID]):  # type: ignore[no-untyped-def]
        return {t: TrackUserState(is_liked=False, added_at=None, in_library=False) for t in track_ids}

    async def fake_saved_at(connection: object, user_id: UUID, browse_id: str) -> None:
        return None

    monkeypatch.setattr(pages_module, "saved_at_of_external_album", fake_saved_at)
    monkeypatch.setattr(pages_module, "find_visible_catalog_tracks", fake_visible)
    monkeypatch.setattr(pages_module, "read_album_copy", _no_copy)
    monkeypatch.setattr(pages_module, "split_external_tracks", fake_split)

    @asynccontextmanager
    async def fake_versioned_read(engine, *, user_id):  # type: ignore[no-untyped-def]
        async with engine.connect() as connection:
            yield connection, _VERSION

    monkeypatch.setattr(pages_module, "versioned_read", fake_versioned_read)
    monkeypatch.setattr(rows_module, "load_local_track_metadata", fake_metadata)
    monkeypatch.setattr(rows_module, "load_track_projections", fake_projections)
    monkeypatch.setattr(rows_module, "load_user_states", fake_states)

    async def fake_own_items(connection: object, *, user_id: UUID, video_ids: list[str]):  # type: ignore[no-untyped-def]
        return {}

    async def fake_bulk_info(connection: object, *, user_id: UUID, source):  # type: ignore[no-untyped-def]
        return NO_BULK

    monkeypatch.setattr(pages_module, "find_own_live_items_by_video_id", fake_own_items)
    monkeypatch.setattr(pages_module, "load_list_bulk_info", fake_bulk_info)


def _client(
    provider: _Provider | None = None, *, authenticated: bool = True, limit_per_minute: int = 1000
) -> httpx.AsyncClient:
    service = ExternalSearchService(
        provider or _Provider(),  # type: ignore[arg-type]
        ExternalSearchSettings(rate_limit_per_minute=60),
    )
    app = FastAPI()
    app.include_router(
        build_external_pages_router(  # type: ignore[arg-type]
            _Engine(), _PermissionStore(), service, RefreshSessionRateLimiter(limit_per_minute=limit_per_minute)
        )
    )
    app.include_router(
        build_albums_router(None, _PermissionStore(), _Engine(), service)  # type: ignore[arg-type]
    )
    if authenticated:
        app.dependency_overrides[require_session] = lambda: _SESSION
    install_error_handlers(app)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")


def _ids(count: int) -> list[str]:
    return [f"{n:011d}" for n in range(count)]


@pytest.mark.parametrize(
    "body",
    [
        {"video_ids": []},
        {"video_ids": _ids(201)},
        {"video_ids": [_VISIBLE, _VISIBLE]},
        {"video_ids": ["corto"]},
        {"video_ids": [_VISIBLE, "con espacios"]},
        {"video_ids": ["aaaaaaaaaa\n"]},
        {"video_ids": [123]},
        {},
        {"video_ids": [_VISIBLE], "extra": 1},
    ],
)
async def test_cuerpo_no_valido_es_422(body: dict[str, object]) -> None:
    async with _client() as client:
        response = await client.post(_URL, json=body)
    assert response.status_code == 422


async def test_doscientos_distintos_es_valido() -> None:
    async with _client() as client:
        response = await client.post(_URL, json={"video_ids": _ids(200)})
    assert response.status_code == 200
    assert set(response.json()["rows"]) == set(_ids(200))


async def test_sin_sesion_es_401() -> None:
    async with _client(authenticated=False) as client:
        response = await client.post(_URL, json={"video_ids": [_VISIBLE]})
    assert response.status_code == 401


async def test_desconocido_y_no_visible_son_null_y_el_visible_es_fila() -> None:
    async with _client() as client:
        response = await client.post(_URL, json={"video_ids": [_UNKNOWN, _VISIBLE, _HIDDEN]})
    rows = response.json()["rows"]
    assert response.status_code == 200
    assert rows[_UNKNOWN] is None
    assert rows[_HIDDEN] is None
    assert rows[_VISIBLE]["track_id"] == str(_TRACK_ID)
    # El lookup se indexa por vídeo: la fila repite el que se pidió.
    assert rows[_VISIBLE]["video_id"] == _VISIBLE


async def test_la_fila_es_la_de_la_pagina_del_album_para_la_misma_pista() -> None:
    provider = _Provider()
    async with _client(provider) as client:
        album = await client.get("/api/v1/albums/ytm:MPREb_abc123")
        lookup = await client.post(_URL, json={"video_ids": [_VISIBLE]})

    album_row = album.json()["items"][0]
    lookup_row = lookup.json()["rows"][_VISIBLE]
    # Solo cambia el identificador de elemento: depende de la página que pinta la fila.
    assert album_row.pop("item_id") == "external-album-1"
    assert lookup_row.pop("item_id") == "track-lookup-1"
    assert lookup_row == album_row
    assert album_row["video_id"] == _VISIBLE
    assert lookup_row["available_actions"]


async def test_el_lookup_no_llama_al_proveedor() -> None:
    provider = _Provider()
    async with _client(provider) as client:
        await client.post(_URL, json={"video_ids": [_VISIBLE]})
    assert provider.calls == 0


async def test_pasado_el_limite_da_429_con_retry_after() -> None:
    async with _client(limit_per_minute=2) as client:
        first = await client.post(_URL, json={"video_ids": [_VISIBLE]})
        second = await client.post(_URL, json={"video_ids": [_VISIBLE]})
        third = await client.post(_URL, json={"video_ids": [_VISIBLE]})
    assert (first.status_code, second.status_code, third.status_code) == (200, 200, 429)
    assert third.json()["code"] == "rate_limited"
    assert 1 <= int(third.headers["Retry-After"]) <= 60


async def test_lookup_lleva_version_en_la_raiz_y_lee_en_la_transaccion_versionada(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[str] = []
    versioned_connection = object()
    seen: list[object] = []

    @asynccontextmanager
    async def tracing_versioned_read(engine, *, user_id):  # type: ignore[no-untyped-def]
        events.append("versioned-open")
        yield versioned_connection, _VERSION
        events.append("versioned-close")

    original_visible = pages_module.find_visible_catalog_tracks

    async def spy_visible(connection, *, user_id, video_ids):  # type: ignore[no-untyped-def]
        seen.append(connection)
        return await original_visible(connection, user_id=user_id, video_ids=video_ids)

    monkeypatch.setattr(pages_module, "versioned_read", tracing_versioned_read)
    monkeypatch.setattr(pages_module, "find_visible_catalog_tracks", spy_visible)

    async with _client() as client:
        response = await client.post(_URL, json={"video_ids": [_VISIBLE, _UNKNOWN]})

    body = response.json()
    assert response.status_code == 200
    assert body["version"] == _VERSION
    assert set(body) == {"version", "rows"}
    assert set(body["rows"]) == {_VISIBLE, _UNKNOWN}
    assert seen == [versioned_connection]
    assert events == ["versioned-open", "versioned-close"]


async def _no_copy(engine: object, browse_id: str) -> None:
    """Estas pruebas no tienen copia del álbum: la página sirve la del proveedor."""
    return None
