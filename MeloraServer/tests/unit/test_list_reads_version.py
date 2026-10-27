"""`version` en la raíz de `GET` playlist, Liked y álbum de catálogo (M19 S3a1).

La versión y la proyección de descargas salen de una transacción `versioned_read`
abierta **después** de cerrar la conexión de las lecturas con `FOR SHARE` (playlist)
o de las lecturas de usuario; lo que decide la disponibilidad se lee en ella.
Sin base: el motor y `versioned_read` son dobles que registran el orden.
"""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI

from melora.acquisition.service import OwnTrackAcquisitionStates
from melora.catalog.queries import AlbumDetail
from melora.identity.permission_store import EffectivePermissions
from melora.identity.permissions import Permission
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.list_bulk import NO_BULK
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
from melora.interfaces.http.routes import albums as albums_module
from melora.interfaces.http.routes import catalog as catalog_module
from melora.interfaces.http.routes import library as library_module
from melora.interfaces.http.routes import playlists as playlists_module
from melora.library.models import PlaylistDetail, PlaylistSummary

_VERSION = 44
_USER_ID = uuid.uuid4()
_SESSION = AuthenticatedSession(
    user_id=_USER_ID, session_id=uuid.uuid4(), role="listener", remember_device=False
)
_PLAYLIST_ID = uuid.UUID("00000000-0000-4000-8000-000000000001")
_ALBUM_ID = uuid.uuid4()
_PLAYLIST = PlaylistDetail(
    PlaylistSummary(
        id=_PLAYLIST_ID,
        name="Gym",
        description=None,
        track_count=0,
        created_at=datetime(2026, 10, 1, 8, 0, tzinfo=UTC),
        updated_at=datetime(2026, 10, 2, 9, 30, tzinfo=UTC),
        revision=7,
    ),
    [],
)
_ALBUM = AlbumDetail(
    id=_ALBUM_ID,
    title="Álbum",
    primary_artist_id=uuid.uuid4(),
    primary_artist_name="Artista",
    release_date=None,
    release_type="album",
    edition="standard",
    total_tracks=0,
    tracks=(),
)


class _Trace:
    """Orden de los eventos y qué conexión recibió cada lectura de descargas."""

    def __init__(self) -> None:
        self.events: list[str] = []
        self.versioned_connection = object()
        self.read_on: dict[str, object] = {}


@pytest.fixture
def trace() -> _Trace:
    return _Trace()


class _Engine:
    def __init__(self, trace: _Trace) -> None:
        self._trace = trace

    @asynccontextmanager
    async def connect(self):  # type: ignore[no-untyped-def]
        self._trace.events.append("connect-open")
        try:
            yield object()
        finally:
            self._trace.events.append("connect-close")


def _install(
    monkeypatch: pytest.MonkeyPatch, module: object, trace: _Trace, *, with_projections: bool
) -> None:
    @asynccontextmanager
    async def fake_versioned_read(engine, *, user_id):  # type: ignore[no-untyped-def]
        assert user_id == _USER_ID
        trace.events.append("versioned-open")
        yield trace.versioned_connection, _VERSION
        trace.events.append("versioned-close")

    async def fake_bulk_info(connection, *, user_id, source):  # type: ignore[no-untyped-def]
        trace.read_on["bulk_info"] = connection
        return NO_BULK

    async def fake_projections(connection, *, user_id, track_ids, progress_cache=None):  # type: ignore[no-untyped-def]
        trace.read_on["projections"] = connection
        return {}

    async def fake_user_states(connection, user_id, track_ids):  # type: ignore[no-untyped-def]
        return {}

    async def fake_metadata(connection, track_ids):  # type: ignore[no-untyped-def]
        return {}

    monkeypatch.setattr(module, "versioned_read", fake_versioned_read)
    monkeypatch.setattr(module, "load_list_bulk_info", fake_bulk_info)
    monkeypatch.setattr(module, "load_user_states", fake_user_states)
    if with_projections:
        monkeypatch.setattr(module, "load_track_projections", fake_projections)
        monkeypatch.setattr(module, "load_local_track_metadata", fake_metadata)


def _client(app: FastAPI) -> httpx.AsyncClient:
    app.dependency_overrides[require_session] = lambda: _SESSION
    install_error_handlers(app)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


class _PermissionStore:
    async def load(self, user_id, role):  # type: ignore[no-untyped-def]
        return EffectivePermissions(permissions=frozenset({Permission.PLAYBACK_USE}), version=1)


async def test_get_playlist_lleva_version_y_lee_descargas_en_su_transaccion(
    monkeypatch: pytest.MonkeyPatch, trace: _Trace
) -> None:
    _install(monkeypatch, playlists_module, trace, with_projections=True)

    async def fake_get_playlist(connection, user_id, playlist_id):  # type: ignore[no-untyped-def]
        trace.events.append("get_playlist")
        return _PLAYLIST

    monkeypatch.setattr(playlists_module, "get_playlist", fake_get_playlist)
    app = FastAPI()
    app.include_router(
        playlists_module.build_playlists_router(
            _Engine(trace),  # type: ignore[arg-type]
            _PermissionStore(),  # type: ignore[arg-type]
            RefreshSessionRateLimiter(),
        )
    )

    async with _client(app) as client:
        response = await client.get(f"/api/v1/me/playlists/{_PLAYLIST_ID}")

    assert response.status_code == 200
    assert response.json()["version"] == _VERSION
    assert response.headers["etag"] == '"7"'
    # `FOR SHARE` queda en la conexión anterior, ya cerrada: la versionada es de solo lectura.
    assert trace.events == [
        "connect-open",
        "get_playlist",
        "connect-close",
        "versioned-open",
        "versioned-close",
    ]
    assert trace.read_on == {
        "projections": trace.versioned_connection,
        "bulk_info": trace.versioned_connection,
    }


async def test_get_liked_lleva_version_y_lee_descargas_en_su_transaccion(
    monkeypatch: pytest.MonkeyPatch, trace: _Trace
) -> None:
    _install(monkeypatch, library_module, trace, with_projections=True)

    async def fake_list_liked(connection, user_id, *, cursor, limit):  # type: ignore[no-untyped-def]
        trace.events.append("list_liked")
        return []

    async def fake_all_ids(connection, user_id):  # type: ignore[no-untyped-def]
        return []

    monkeypatch.setattr(library_module, "list_liked_tracks", fake_list_liked)
    monkeypatch.setattr(library_module, "list_all_liked_track_ids", fake_all_ids)
    app = FastAPI()
    app.include_router(
        library_module.build_library_router(
            _Engine(trace),  # type: ignore[arg-type]
            RefreshSessionRateLimiter(),
            SimpleNamespace(),  # type: ignore[arg-type]
        )
    )

    async with _client(app) as client:
        response = await client.get("/api/v1/me/library/tracks")

    assert response.status_code == 200
    assert response.json()["version"] == _VERSION
    assert trace.events == [
        "connect-open",
        "list_liked",
        "connect-close",
        "versioned-open",
        "versioned-close",
    ]
    assert trace.read_on == {
        "projections": trace.versioned_connection,
        "bulk_info": trace.versioned_connection,
    }


async def test_get_album_lleva_version_y_lee_el_estado_de_descarga_en_su_transaccion(
    monkeypatch: pytest.MonkeyPatch, trace: _Trace
) -> None:
    _install(monkeypatch, catalog_module, trace, with_projections=False)

    async def fake_saved_at(connection, user_id, album_id):  # type: ignore[no-untyped-def]
        return None

    async def fake_acquisition(connection, *, user_id, track_ids, progress_cache=None):  # type: ignore[no-untyped-def]
        trace.read_on["acquisition"] = connection
        return OwnTrackAcquisitionStates(
            active_job_states={}, previously_failed_track_ids=frozenset()
        )

    async def fake_picks(connection, *, user_id, track_ids):  # type: ignore[no-untyped-def]
        trace.read_on["picks"] = connection
        return frozenset()

    async def fake_paused(connection, *, user_id):  # type: ignore[no-untyped-def]
        trace.read_on["paused"] = connection
        return False

    async def fake_batch_items(connection, *, user_id, track_ids):  # type: ignore[no-untyped-def]
        trace.read_on["batch_items"] = connection
        return {}

    class _Store:
        async def get_album_with_tracks(self, album_id: uuid.UUID) -> AlbumDetail:
            trace.events.append("get_album")
            return _ALBUM

    async def fake_browse_ids(connection, album_ids):  # type: ignore[no-untyped-def]
        return {}

    monkeypatch.setattr(catalog_module, "saved_at_of_album", fake_saved_at)
    monkeypatch.setattr(albums_module, "browse_ids_by_album_id", fake_browse_ids)
    monkeypatch.setattr(catalog_module, "read_own_track_acquisition_states_on", fake_acquisition)
    monkeypatch.setattr(catalog_module, "find_pending_track_ids", fake_picks)
    monkeypatch.setattr(catalog_module, "find_own_live_items_by_track", fake_batch_items)
    monkeypatch.setattr(catalog_module, "read_is_paused", fake_paused)
    app = FastAPI()
    app.include_router(
        albums_module.build_albums_router(
            _Store(),  # type: ignore[arg-type]
            _PermissionStore(),  # type: ignore[arg-type]
            _Engine(trace),  # type: ignore[arg-type]
            SimpleNamespace(),  # type: ignore[arg-type]
        )
    )

    async with _client(app) as client:
        response = await client.get(f"/api/v1/albums/{_ALBUM_ID}")

    assert response.status_code == 200
    assert response.json()["version"] == _VERSION
    # La vista única mira primero si el UUID es una copia (una conexión) y luego lee el catálogo.
    assert trace.events == [
        "connect-open",
        "connect-close",
        "get_album",
        "connect-open",
        "connect-close",
        "versioned-open",
        "versioned-close",
    ]
    assert trace.read_on == {
        "acquisition": trace.versioned_connection,
        "picks": trace.versioned_connection,
        "batch_items": trace.versioned_connection,
        "paused": trace.versioned_connection,
        "bulk_info": trace.versioned_connection,
    }


async def test_get_playlist_pasa_la_cache_de_progreso_de_la_app_a_las_proyecciones(
    monkeypatch: pytest.MonkeyPatch, trace: _Trace
) -> None:
    """M19 S7a2: la cache sale de `app.state.realtime` (la misma del listener)."""
    _install(monkeypatch, playlists_module, trace, with_projections=True)
    cache = object()
    received: list[object] = []

    async def recording_projections(connection, *, user_id, track_ids, progress_cache=None):  # type: ignore[no-untyped-def]
        received.append(progress_cache)
        return {}

    async def fake_get_playlist(connection, user_id, playlist_id):  # type: ignore[no-untyped-def]
        return _PLAYLIST

    monkeypatch.setattr(playlists_module, "load_track_projections", recording_projections)
    monkeypatch.setattr(playlists_module, "get_playlist", fake_get_playlist)
    app = FastAPI()
    app.state.realtime = SimpleNamespace(progress_cache=cache)
    app.include_router(
        playlists_module.build_playlists_router(
            _Engine(trace),  # type: ignore[arg-type]
            _PermissionStore(),  # type: ignore[arg-type]
            RefreshSessionRateLimiter(),
        )
    )

    async with _client(app) as client:
        response = await client.get(f"/api/v1/me/playlists/{_PLAYLIST_ID}")

    assert response.status_code == 200
    assert received == [cache]
