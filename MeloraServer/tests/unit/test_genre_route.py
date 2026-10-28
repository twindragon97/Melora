"""`GET /api/v1/genres/{genre}` (M7 S15), sin base ni red.

Mismo andamiaje que `test_external_album_route.py`: dobles del proveedor, del
cruce con el catálogo y de la conexión. Las consultas SQL reales son la
integración (T8).
"""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from uuid import UUID

import httpx
import pytest
from fastapi import FastAPI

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
from melora.interfaces.http.external_track_filter import (
    ALLOWED_VIDEO_TYPES,
    CatalogTrackMatch,
    SplitTracks,
)
from melora.interfaces.http.local_track_metadata import LocalTrackMetadata
from melora.interfaces.http.local_track_search import TrackProjection
from melora.interfaces.http import catalog_rows as rows_module
from melora.interfaces.http.routes import external_pages as pages_module
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
from melora.interfaces.http.routes.albums import build_albums_router
from melora.interfaces.http.routes.external_pages import build_external_pages_router
from melora.interfaces.http.track_row import RowAvailability
from melora.library.models import TrackUserState
from melora.providers.catalog import AlbumDetail, CandidateTrack, GenreKey
from melora.providers.errors import RateLimited, UpstreamChanged, UpstreamUnavailable

_SESSION = AuthenticatedSession(
    user_id=uuid.uuid4(), session_id=uuid.uuid4(), role="listener", remember_device=False
)
_ATV = "MUSIC_VIDEO_TYPE_ATV"
_CATALOG_TRACK_ID = uuid.uuid4()
_EMPTY = {"genre": "rock", "tracks": [], "external": {"status": "unavailable"}}


class _CountingEngine:
    def __init__(self) -> None:
        self.open_now = 0
        self.opened = 0

    @asynccontextmanager
    async def connect(self):  # type: ignore[no-untyped-def]
        self.open_now += 1
        self.opened += 1
        try:
            yield object()
        finally:
            self.open_now -= 1


class _PermissionStore:
    async def load(self, user_id: UUID, role: object) -> EffectivePermissions:
        return EffectivePermissions(permissions=frozenset({Permission.DOWNLOADS_REQUEST}), version=1)


class _Provider:
    def __init__(self, engine: _CountingEngine, tracks: tuple[CandidateTrack, ...] = ()) -> None:
        self._engine = engine
        self.tracks = tracks
        self.error: Exception | None = None
        self.calls: list[GenreKey] = []
        self.open_during_calls: list[int] = []
        self.album: AlbumDetail | None = None

    async def get_genre_tracks(self, genre: GenreKey) -> tuple[CandidateTrack, ...]:
        self.calls.append(genre)
        self.open_during_calls.append(self._engine.open_now)
        if self.error is not None:
            raise self.error
        return self.tracks

    async def get_album(self, browse_id: str) -> AlbumDetail | None:
        self.calls.append(GenreKey.ROCK)
        return self.album


def _track(video_id: str, video_type: str | None = _ATV) -> CandidateTrack:
    return CandidateTrack(video_id, f"t-{video_id}", video_type=video_type)


@pytest.fixture
def engine() -> _CountingEngine:
    return _CountingEngine()


@pytest.fixture(autouse=True)
def crossing(monkeypatch: pytest.MonkeyPatch) -> None:
    """`aaaaaaaaaaa` es del catálogo; el resto, externo. Respeta la lista de permitidos."""

    async def fake_split(connection: object, *, user_id: UUID, candidates: object):  # type: ignore[no-untyped-def]
        from melora.interfaces.http.external_track_filter import _external_row

        allowed = [c for c in candidates if c.video_type in ALLOWED_VIDEO_TYPES]  # type: ignore[attr-defined]
        return SplitTracks(
            catalog=tuple(
                CatalogTrackMatch(_CATALOG_TRACK_ID, c.video_id)
                for c in allowed
                if c.video_id == "aaaaaaaaaaa"
            ),
            external=tuple(_external_row(c) for c in allowed if c.video_id != "aaaaaaaaaaa"),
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

    async def fake_user_states(connection: object, user_id: UUID, track_ids: list[UUID]):  # type: ignore[no-untyped-def]
        empty = TrackUserState(is_liked=False, added_at=None, in_library=False)
        return {t: empty for t in track_ids}

    async def fake_projections(connection: object, *, user_id: UUID, track_ids: list[UUID], progress_cache: object = None):  # type: ignore[no-untyped-def]
        return {t: TrackProjection(RowAvailability.AVAILABLE, None) for t in track_ids}

    monkeypatch.setattr(pages_module, "read_album_copy", _no_copy)
    monkeypatch.setattr(pages_module, "split_external_tracks", fake_split)
    monkeypatch.setattr(rows_module, "load_local_track_metadata", fake_metadata)
    monkeypatch.setattr(rows_module, "load_track_projections", fake_projections)
    monkeypatch.setattr(rows_module, "load_user_states", fake_user_states)

    async def fake_own_items(connection: object, *, user_id: UUID, video_ids: list[str]):  # type: ignore[no-untyped-def]
        return {}

    monkeypatch.setattr(pages_module, "find_own_live_items_by_video_id", fake_own_items)


def _client(
    engine: _CountingEngine, provider: _Provider, *, rate_limit: int = 60
) -> httpx.AsyncClient:
    service = ExternalSearchService(
        provider,  # type: ignore[arg-type]
        ExternalSearchSettings(rate_limit_per_minute=rate_limit),
    )
    app = FastAPI()
    app.include_router(
        build_external_pages_router(  # type: ignore[arg-type]
            engine, _PermissionStore(), service, RefreshSessionRateLimiter(limit_per_minute=1000)
        )
    )
    app.include_router(
        build_albums_router(None, _PermissionStore(), engine, service)  # type: ignore[arg-type]
    )
    app.dependency_overrides[require_session] = lambda: _SESSION
    install_error_handlers(app)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")


@pytest.mark.parametrize("genre", ["pop", "Rock", "ROCK", "rock%20", "jazz", "rock.json"])
async def test_genero_desconocido_es_422_sin_proveedor_ni_cupo(
    engine: _CountingEngine, genre: str
) -> None:
    provider = _Provider(engine, (_track("bbbbbbbbbbb"),))
    async with _client(engine, provider, rate_limit=1) as client:
        response = await client.get(f"/api/v1/genres/{genre}")
        assert response.status_code == 422
        # El cupo de 1 sigue intacto: la petición válida siguiente pasa.
        ok = await client.get("/api/v1/genres/rock")

    assert provider.calls == [GenreKey.ROCK]
    assert ok.json()["external"]["status"] == "ok"
    assert engine.opened == 1


@pytest.mark.parametrize("genre", ["rock", "metal", "classical"])
async def test_los_tres_generos_llegan_al_proveedor_con_su_clave(
    engine: _CountingEngine, genre: str
) -> None:
    provider = _Provider(engine)
    async with _client(engine, provider) as client:
        response = await client.get(f"/api/v1/genres/{genre}")

    assert response.json() == {"genre": genre, "tracks": [], "external": {"status": "ok"}}
    assert provider.calls == [GenreKey(genre)]
    assert engine.opened == 0


async def test_genero_intercala_catalogo_y_externas_en_el_orden_del_proveedor(
    engine: _CountingEngine,
) -> None:
    provider = _Provider(
        engine,
        (
            _track("bbbbbbbbbbb"),
            _track("aaaaaaaaaaa"),
            _track("ccccccccccc"),
            _track("ugcugcugcug", video_type="MUSIC_VIDEO_TYPE_UGC"),
            _track("bbbbbbbbbbb"),
        ),
    )
    async with _client(engine, provider) as client:
        response = await client.get("/api/v1/genres/rock")

    body = response.json()
    assert response.status_code == 200
    assert body["genre"] == "rock"
    assert body["external"] == {"status": "ok"}
    kinds = [("track_id" in row, row.get("video_id")) for row in body["tracks"]]
    assert kinds == [(False, "bbbbbbbbbbb"), (True, "aaaaaaaaaaa"), (False, "ccccccccccc")]
    assert body["tracks"][1]["track_id"] == str(_CATALOG_TRACK_ID)
    assert body["tracks"][0]["duration_ms"] is None


@pytest.mark.parametrize(
    "error", [UpstreamChanged("x"), UpstreamUnavailable("x")], ids=["roto", "caido"]
)
async def test_proveedor_roto_es_200_unavailable_con_cuerpo_vacio(
    engine: _CountingEngine, error: Exception
) -> None:
    provider = _Provider(engine)
    provider.error = error
    async with _client(engine, provider) as client:
        response = await client.get("/api/v1/genres/rock")

    assert response.status_code == 200
    assert response.json() == _EMPTY
    assert engine.opened == 0


async def test_limite_del_proveedor_es_200_rate_limited(engine: _CountingEngine) -> None:
    provider = _Provider(engine)
    provider.error = RateLimited("429")
    async with _client(engine, provider) as client:
        response = await client.get("/api/v1/genres/rock")

    assert response.status_code == 200
    assert response.json() == {**_EMPTY, "external": {"status": "rate_limited"}}


async def test_comparte_cupo_con_las_demas_paginas_externas(
    engine: _CountingEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def not_saved(connection, user_id, browse_id):  # type: ignore[no-untyped-def]
        return None

    monkeypatch.setattr(pages_module, "saved_at_of_external_album", not_saved)
    provider = _Provider(engine, (_track("bbbbbbbbbbb"),))
    provider.album = None
    async with _client(engine, provider, rate_limit=1) as client:
        first = await client.get("/api/v1/albums/ytm:MPREb_abc123")
        second = await client.get("/api/v1/genres/rock")

    assert first.status_code == 200
    assert second.status_code == 200
    assert second.json() == {**_EMPTY, "external": {"status": "rate_limited"}}
    # Solo la llamada del álbum llegó al proveedor.
    assert provider.calls == [GenreKey.ROCK]
    assert provider.open_during_calls == []


async def test_limite_por_usuario_lleno_es_200_rate_limited_sin_llamar_al_proveedor(
    engine: _CountingEngine,
) -> None:
    provider = _Provider(engine, (_track("bbbbbbbbbbb"),))
    async with _client(engine, provider, rate_limit=1) as client:
        first = await client.get("/api/v1/genres/metal")
        second = await client.get("/api/v1/genres/metal")

    assert first.json()["external"]["status"] == "ok"
    assert second.status_code == 200
    assert second.json() == {"genre": "metal", "tracks": [], "external": {"status": "rate_limited"}}
    assert provider.calls == [GenreKey.METAL]


async def test_no_hay_conexion_abierta_mientras_se_espera_al_proveedor(
    engine: _CountingEngine,
) -> None:
    provider = _Provider(engine, (_track("bbbbbbbbbbb"),))
    async with _client(engine, provider) as client:
        response = await client.get("/api/v1/genres/classical")

    assert response.status_code == 200
    assert provider.open_during_calls == [0]
    assert engine.opened == 1
    assert engine.open_now == 0


async def test_el_genero_pasa_la_cache_de_progreso_a_la_proyeccion(
    engine: _CountingEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """M19 S7a3 (R8-2): sin esto las filas de género no ven el progreso en memoria."""
    sentinel = object()
    received: list[object] = []

    async def recording_projections(connection, *, user_id, track_ids, progress_cache=None):  # type: ignore[no-untyped-def]
        received.append(progress_cache)
        return {t: TrackProjection(RowAvailability.AVAILABLE, None) for t in track_ids}

    monkeypatch.setattr(pages_module, "progress_cache_of", lambda request: sentinel)
    monkeypatch.setattr(rows_module, "load_track_projections", recording_projections)
    provider = _Provider(engine, (_track("aaaaaaaaaaa"),))
    async with _client(engine, provider) as client:
        response = await client.get("/api/v1/genres/rock")

    assert response.status_code == 200
    assert received == [sentinel]


async def _no_copy(engine: object, browse_id: str) -> None:
    """Estas pruebas no tienen copia del álbum: la página sirve la del proveedor."""
    return None
