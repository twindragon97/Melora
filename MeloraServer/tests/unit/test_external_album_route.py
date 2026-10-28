"""`routes/external_pages.py` (M7 S21), sin base ni red.

Se comprueba la composición HTTP con dobles: validación del `browse_id` en la
ruta, degradación a 200 sin 404, cupo compartido con la búsqueda, orden del
proveedor con las dos clases intercaladas y que no hay conexión prestada
mientras se espera al proveedor. Las consultas SQL reales son la integración (T10).
"""

from __future__ import annotations

import uuid
from dataclasses import replace
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from uuid import UUID

import httpx
import pytest
from fastapi import FastAPI
from starlette.background import BackgroundTask

from melora.catalog.album_copy_read import AlbumCopy, CopyPosition
from melora.catalog.availability import TrackAvailability
from melora.identity.permission_store import EffectivePermissions
from melora.identity.permissions import Permission
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.catalog.queries import AlbumSummary
from melora.interfaces.http.artist_on_server import ArtistOnServer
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
from melora.acquisition.models import BulkSourceKind
from melora.interfaces.http import catalog_rows as rows_module
from melora.interfaces.http.list_bulk import NO_BULK, ListBulkInfo
from melora.interfaces.http.routes import external_pages as pages_module
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
from melora.interfaces.http.routes.albums import build_albums_router
from melora.interfaces.http.routes.external_pages import build_external_pages_router
from melora.interfaces.http.track_row import RowAvailability
from melora.library.models import TrackUserState
from melora.providers.catalog import (
    AlbumDetail,
    AlbumRef,
    ArtistPage,
    ArtistRef,
    CandidateTrack,
    ExternalArtistRef,
)
from melora.providers.errors import RateLimited, UpstreamChanged, UpstreamUnavailable

_SESSION = AuthenticatedSession(
    user_id=uuid.uuid4(), session_id=uuid.uuid4(), role="listener", remember_device=False
)
_BROWSE_ID = "MPREb_abc123"
_ATV = "MUSIC_VIDEO_TYPE_ATV"
_VERSION = 44
_CATALOG_TRACK_ID = uuid.uuid4()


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
    permissions = frozenset({Permission.DOWNLOADS_REQUEST, Permission.LIBRARY_MANAGE_OWN})

    async def load(self, user_id: UUID, role: object) -> EffectivePermissions:
        return EffectivePermissions(permissions=self.permissions, version=1)


class _Provider:
    def __init__(self, engine: _CountingEngine, album: AlbumDetail | None = None) -> None:
        self._engine = engine
        self.album = album
        self.error: Exception | None = None
        self.calls: list[str] = []
        self.open_during_calls: list[int] = []

    async def get_album(self, browse_id: str) -> AlbumDetail | None:
        self.calls.append(browse_id)
        self.open_during_calls.append(self._engine.open_now)
        if self.error is not None:
            raise self.error
        return self.album


def _album(*tracks: CandidateTrack) -> AlbumDetail:
    return AlbumDetail(
        browse_id=_BROWSE_ID,
        title="Back in Black",
        artists=(ArtistRef("AC/DC"), ArtistRef("Otro")),
        year=1980,
        tracks=tracks,
    )


def _track(video_id: str, video_type: str | None = _ATV) -> CandidateTrack:
    return CandidateTrack(video_id, f"t-{video_id}", video_type=video_type)


@pytest.fixture
def engine() -> _CountingEngine:
    return _CountingEngine()


class _StateProbe:
    """Doble de `load_user_states`: quién tiene likeada la pista y cuántas veces se llamó."""

    def __init__(self) -> None:
        self.likers: set[UUID] = set()
        self.calls: list[tuple[UUID, list[UUID]]] = []
        # M14 S7b: items de lote propios por vídeo y el lote de la lista.
        self.own_items_by_video: dict[str, list[tuple[str, str | None]]] = {}
        self.bulk_info: ListBulkInfo = NO_BULK
        self.bulk_sources: list[tuple[UUID, tuple[BulkSourceKind, str]]] = []

    async def load(
        self, connection: object, user_id: UUID, track_ids: list[UUID]
    ) -> dict[UUID, TrackUserState]:
        self.calls.append((user_id, list(track_ids)))
        liked = user_id in self.likers
        return {
            track_id: TrackUserState(
                is_liked=liked,
                added_at=datetime(2026, 10, 3, tzinfo=UTC) if liked else None,
                in_library=liked,
            )
            for track_id in track_ids
        }


@pytest.fixture(autouse=True)
def crossing(monkeypatch: pytest.MonkeyPatch, engine: _CountingEngine) -> _StateProbe:
    """`aaaaaaaaaaa` es del catálogo; el resto, externo. Respeta la lista de permitidos."""
    probe = _StateProbe()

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

    async def fake_projections(connection: object, *, user_id: UUID, track_ids: list[UUID], progress_cache: object = None):  # type: ignore[no-untyped-def]
        return {t: TrackProjection(RowAvailability.AVAILABLE, None) for t in track_ids}

    monkeypatch.setattr(pages_module, "split_external_tracks", fake_split)

    @asynccontextmanager
    async def fake_versioned_read(engine, *, user_id):  # type: ignore[no-untyped-def]
        async with engine.connect() as connection:
            yield connection, _VERSION

    monkeypatch.setattr(pages_module, "versioned_read", fake_versioned_read)
    monkeypatch.setattr(rows_module, "load_local_track_metadata", fake_metadata)
    monkeypatch.setattr(rows_module, "load_track_projections", fake_projections)
    monkeypatch.setattr(rows_module, "load_user_states", probe.load)

    async def fake_own_items(connection: object, *, user_id: UUID, video_ids: list[str]):  # type: ignore[no-untyped-def]
        return {v: probe.own_items_by_video[v] for v in video_ids if v in probe.own_items_by_video}

    async def fake_bulk_info(connection: object, *, user_id: UUID, source):  # type: ignore[no-untyped-def]
        probe.bulk_sources.append((user_id, source))
        return probe.bulk_info

    monkeypatch.setattr(pages_module, "find_own_live_items_by_video_id", fake_own_items)
    monkeypatch.setattr(pages_module, "load_list_bulk_info", fake_bulk_info)
    return probe


def _client(
    engine: _CountingEngine,
    provider: _Provider,
    *,
    rate_limit: int = 60,
    permission_store: _PermissionStore = _PermissionStore(),
    album_refresher: object | None = None,
) -> httpx.AsyncClient:
    service = ExternalSearchService(
        provider,  # type: ignore[arg-type]
        ExternalSearchSettings(rate_limit_per_minute=rate_limit),
    )
    app = FastAPI()
    app.include_router(
        build_external_pages_router(  # type: ignore[arg-type]
            engine,
            permission_store,
            service,
            RefreshSessionRateLimiter(limit_per_minute=1000),
        )
    )
    app.include_router(
        build_albums_router(  # type: ignore[arg-type]
            None,
            permission_store,
            engine,
            service,
            album_refresher=album_refresher,
        )
    )
    app.dependency_overrides[require_session] = lambda: _SESSION
    install_error_handlers(app)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")


def _degraded_view(body: dict[str, object]) -> dict[str, object]:
    """La vista única añade campos fijos (§2.3); aquí importa lo que no cambia."""
    return {key: body[key] for key in ("album", "items", "external")}


async def test_la_ruta_vieja_de_album_externo_ya_no_existe(engine: _CountingEngine) -> None:
    async with _client(engine, _Provider(engine, _album())) as client:
        response = await client.get(f"/api/v1/external/albums/{_BROWSE_ID}")

    assert response.status_code == 404


@pytest.mark.parametrize(
    "browse_id",
    ["UCabcdefghijklmnopqrstuv", "MPREb_", "MPREb_a b", "MPREb_" + "a" * 33, "MPREb_ab%0A", "xMPREb_ab"],
)
async def test_ref_fuera_de_formato_es_404_sin_proveedor_ni_cupo(
    engine: _CountingEngine, browse_id: str
) -> None:
    provider = _Provider(engine, _album())
    async with _client(engine, provider, rate_limit=1) as client:
        response = await client.get(f"/api/v1/albums/ytm:{browse_id}")
        assert response.status_code == 404
        # El cupo de 1 sigue intacto: la petición válida siguiente pasa.
        ok = await client.get(f"/api/v1/albums/ytm:{_BROWSE_ID}")

    assert provider.calls == [_BROWSE_ID]
    assert ok.json()["external"]["status"] == "ok"


async def test_album_con_pistas_mezcladas_conserva_el_orden_del_proveedor(
    engine: _CountingEngine,
) -> None:
    provider = _Provider(
        engine,
        _album(
            _track("bbbbbbbbbbb"),
            _track("aaaaaaaaaaa"),
            _track("ccccccccccc"),
            _track("ugcugcugcug", video_type="MUSIC_VIDEO_TYPE_UGC"),
            _track("bbbbbbbbbbb"),
        ),
    )
    async with _client(engine, provider) as client:
        response = await client.get(f"/api/v1/albums/ytm:{_BROWSE_ID}")

    body = response.json()
    assert response.status_code == 200
    assert body["album"]["browse_id"] == _BROWSE_ID
    assert body["album"]["title"] == "Back in Black"
    assert [a["name"] for a in body["album"]["artists"]] == ["AC/DC", "Otro"]
    assert body["album"]["year"] == 1980
    assert body["album"]["artwork"] is None
    assert body["external"] == {"status": "ok"}
    kinds = [("track_id" in row, row.get("video_id")) for row in body["items"]]
    assert kinds == [(False, "bbbbbbbbbbb"), (True, "aaaaaaaaaaa"), (False, "ccccccccccc")]
    assert body["items"][1]["track_id"] == str(_CATALOG_TRACK_ID)


async def test_la_fila_local_lleva_el_estado_del_solicitante_y_las_externas_no(
    engine: _CountingEngine, crossing: _StateProbe
) -> None:
    provider = _Provider(engine, _album(_track("bbbbbbbbbbb"), _track("aaaaaaaaaaa")))
    crossing.likers = {_SESSION.user_id}
    async with _client(engine, provider) as client:
        mine = (await client.get(f"/api/v1/albums/ytm:{_BROWSE_ID}")).json()["items"]
    crossing.likers = {uuid.uuid4()}
    async with _client(engine, provider) as client:
        theirs = (await client.get(f"/api/v1/albums/ytm:{_BROWSE_ID}")).json()["items"]

    assert mine[1]["user_state"]["is_liked"] is True
    assert mine[1]["user_state"]["added_at"].endswith("Z")
    assert theirs[1]["user_state"] == {"is_liked": False, "in_library": False, "added_at": None}
    assert "user_state" not in mine[0]


async def test_el_estado_se_carga_una_vez_por_pagina_solo_con_pistas_del_catalogo(
    engine: _CountingEngine, crossing: _StateProbe
) -> None:
    provider = _Provider(
        engine,
        _album(_track("bbbbbbbbbbb"), _track("aaaaaaaaaaa"), _track("ccccccccccc")),
    )
    async with _client(engine, provider) as client:
        response = await client.get(f"/api/v1/albums/ytm:{_BROWSE_ID}")

    assert response.status_code == 200
    assert crossing.calls == [(_SESSION.user_id, [_CATALOG_TRACK_ID])]


@pytest.mark.parametrize(
    "error", [UpstreamChanged("x"), UpstreamUnavailable("x")], ids=["roto", "caido"]
)
async def test_proveedor_roto_es_200_unavailable_con_cuerpo_vacio(
    engine: _CountingEngine, error: Exception
) -> None:
    provider = _Provider(engine)
    provider.error = error
    async with _client(engine, provider) as client:
        response = await client.get(f"/api/v1/albums/ytm:{_BROWSE_ID}")

    assert response.status_code == 200
    assert _degraded_view(response.json()) == {"album": None, "items": [], "external": {"status": "unavailable"}}


async def test_album_inexistente_none_es_200_unavailable(engine: _CountingEngine) -> None:
    async with _client(engine, _Provider(engine, None)) as client:
        response = await client.get(f"/api/v1/albums/ytm:{_BROWSE_ID}")

    assert response.status_code == 200
    assert _degraded_view(response.json()) == {"album": None, "items": [], "external": {"status": "unavailable"}}


async def test_limite_del_proveedor_es_200_rate_limited(engine: _CountingEngine) -> None:
    provider = _Provider(engine)
    provider.error = RateLimited("429")
    async with _client(engine, provider) as client:
        response = await client.get(f"/api/v1/albums/ytm:{_BROWSE_ID}")

    assert response.status_code == 200
    assert response.json()["external"] == {"status": "rate_limited"}


async def test_limite_por_usuario_lleno_es_200_rate_limited_sin_llamar_al_proveedor(
    engine: _CountingEngine,
) -> None:
    provider = _Provider(engine, _album(_track("bbbbbbbbbbb")))
    async with _client(engine, provider, rate_limit=1) as client:
        first = await client.get(f"/api/v1/albums/ytm:{_BROWSE_ID}")
        second = await client.get(f"/api/v1/albums/ytm:{_BROWSE_ID}")

    assert first.json()["external"]["status"] == "ok"
    assert second.status_code == 200
    assert _degraded_view(second.json()) == {"album": None, "items": [], "external": {"status": "rate_limited"}}
    assert len(provider.calls) == 1


async def test_no_hay_conexion_abierta_mientras_se_espera_al_proveedor(
    engine: _CountingEngine,
) -> None:
    provider = _Provider(engine, _album(_track("bbbbbbbbbbb")))
    async with _client(engine, provider) as client:
        response = await client.get(f"/api/v1/albums/ytm:{_BROWSE_ID}")

    assert response.status_code == 200
    assert provider.open_during_calls == [0]
    # estado del usuario y una sola transacción versionada (pistas y lote), tras el proveedor
    assert engine.opened == 2
    assert engine.open_now == 0


async def test_degradado_no_mantiene_conexion_durante_la_llamada_al_proveedor(
    engine: _CountingEngine,
) -> None:
    provider = _Provider(engine, None)
    async with _client(engine, provider) as client:
        await client.get(f"/api/v1/albums/ytm:{_BROWSE_ID}")

    # El estado «guardado» se lee en la base después, nunca durante la llamada externa.
    assert provider.open_during_calls == [0]
    assert engine.open_now == 0


# --- S22: página externa de artista -------------------------------------------

_ARTIST_ID = "UC" + "a" * 22
_EMPTY_ARTIST = {
    "artist": None,
    "top_tracks": [],
    "albums": [],
    "singles": [],
    "related": [],
    "external": {"status": "unavailable"},
}


class _ArtistProvider(_Provider):
    def __init__(self, engine: _CountingEngine, page: ArtistPage | None = None) -> None:
        super().__init__(engine)
        self.page = page
        self.languages: list[str] = []

    async def get_artist(self, browse_id: str, *, language: str = "en") -> ArtistPage:
        self.calls.append(browse_id)
        self.languages.append(language)
        self.open_during_calls.append(self._engine.open_now)
        if self.error is not None:
            raise self.error
        assert self.page is not None
        return self.page


def _page(*tracks: CandidateTrack) -> ArtistPage:
    return ArtistPage(
        browse_id=_ARTIST_ID,
        name="AC/DC",
        monthly_listeners="36.7M",
        top_tracks=tracks,
        albums=(AlbumRef("MPREb_a", "Back in Black", ("AC/DC",), 1980),),
        singles=(AlbumRef("MPREb_s", "Single", ("AC/DC",), None),),
        related=(ExternalArtistRef("UC" + "b" * 22, "Kiss"),),
    )


@pytest.mark.parametrize(
    "browse_id",
    ["MPREb_abc123", "UC", "UC" + "a" * 21, "UC" + "a" * 23, "UC" + "a" * 22 + "%0A", "xUC" + "a" * 22],
)
async def test_artista_browse_id_fuera_de_formato_es_422_sin_proveedor_ni_cupo(
    engine: _CountingEngine, browse_id: str
) -> None:
    provider = _ArtistProvider(engine, _page())
    async with _client(engine, provider, rate_limit=1) as client:
        response = await client.get(f"/api/v1/external/artists/{browse_id}")
        assert response.status_code == 422
        ok = await client.get(f"/api/v1/external/artists/{_ARTIST_ID}")

    assert provider.calls == [_ARTIST_ID]
    assert ok.json()["external"]["status"] == "ok"


async def test_artista_compone_secciones_y_top_tracks_en_orden_del_proveedor(
    engine: _CountingEngine,
) -> None:
    provider = _ArtistProvider(
        engine,
        _page(
            _track("bbbbbbbbbbb"),
            _track("aaaaaaaaaaa"),
            _track("ugcugcugcug", video_type="MUSIC_VIDEO_TYPE_UGC"),
            _track("bbbbbbbbbbb"),
        ),
    )
    async with _client(engine, provider) as client:
        response = await client.get(f"/api/v1/external/artists/{_ARTIST_ID}")

    body = response.json()
    assert response.status_code == 200
    assert body["artist"] == {
        "browse_id": _ARTIST_ID,
        "name": "AC/DC",
        "monthly_listeners": "36.7M",
        "description": None,
        "artwork": None,
    }
    assert body["albums"] == [
        {
            "browse_id": "MPREb_a",
            "title": "Back in Black",
            "artists": ["AC/DC"],
            "year": 1980,
            "artwork": None,
        }
    ]
    assert body["singles"][0]["year"] is None
    assert body["related"] == [{"browse_id": "UC" + "b" * 22, "name": "Kiss", "artwork": None}]
    assert body["external"] == {"status": "ok"}
    kinds = [("track_id" in row, row.get("video_id")) for row in body["top_tracks"]]
    assert kinds == [(False, "bbbbbbbbbbb"), (True, "aaaaaaaaaaa")]
    assert provider.open_during_calls == [0]
    # Una para las pistas y otra para el estado del usuario, las dos tras el proveedor.
    assert engine.opened == 2


async def test_artista_sin_top_tracks_abre_la_transaccion_versionada_y_la_del_estado(
    engine: _CountingEngine,
) -> None:
    async with _client(engine, _ArtistProvider(engine, _page())) as client:
        response = await client.get(f"/api/v1/external/artists/{_ARTIST_ID}")

    assert response.json()["top_tracks"] == []
    assert engine.opened == 2


@pytest.mark.parametrize(
    "error", [UpstreamChanged("x"), UpstreamUnavailable("x")], ids=["roto", "caido"]
)
async def test_artista_proveedor_roto_es_200_unavailable_con_cuerpo_vacio(
    engine: _CountingEngine, error: Exception
) -> None:
    provider = _ArtistProvider(engine)
    provider.error = error
    async with _client(engine, provider) as client:
        response = await client.get(f"/api/v1/external/artists/{_ARTIST_ID}")

    assert response.status_code == 200
    assert response.json() == _EMPTY_ARTIST
    assert engine.opened == 0


async def test_artista_limite_del_proveedor_es_200_rate_limited(engine: _CountingEngine) -> None:
    provider = _ArtistProvider(engine)
    provider.error = RateLimited("429")
    async with _client(engine, provider) as client:
        response = await client.get(f"/api/v1/external/artists/{_ARTIST_ID}")

    assert response.status_code == 200
    assert response.json() == {**_EMPTY_ARTIST, "external": {"status": "rate_limited"}}


async def test_artista_comparte_cupo_con_el_album(engine: _CountingEngine) -> None:
    provider = _ArtistProvider(engine, _page())
    provider.album = _album()
    async with _client(engine, provider, rate_limit=1) as client:
        first = await client.get(f"/api/v1/albums/ytm:{_BROWSE_ID}")
        second = await client.get(f"/api/v1/external/artists/{_ARTIST_ID}")

    assert first.json()["external"]["status"] == "ok"
    assert second.status_code == 200
    assert second.json() == {**_EMPTY_ARTIST, "external": {"status": "rate_limited"}}
    assert provider.calls == [_BROWSE_ID]


# --- S17: estado del usuario en la página externa de artista -------------------

_CATALOG_ARTIST = uuid.uuid4()
_EXTERNAL_AT = datetime(2026, 5, 1, tzinfo=UTC)
_CATALOG_AT = datetime(2026, 2, 1, tzinfo=UTC)


class _FollowWorld:
    def __init__(self) -> None:
        self.external_at: datetime | None = None
        self.identity: UUID | None = None
        self.catalog_at: datetime | None = None
        self.on_server = ArtistOnServer([], [], 0)
        self.loaded_for: list[list[UUID]] = []


@pytest.fixture(autouse=True)
def follows(monkeypatch: pytest.MonkeyPatch) -> _FollowWorld:
    world = _FollowWorld()

    async def external(connection, user_id, browse_id):  # type: ignore[no-untyped-def]
        return world.external_at

    async def resolve(connection, browse_ids):  # type: ignore[no-untyped-def]
        return {b: world.identity for b in browse_ids if world.identity is not None}

    async def identity_at(connection, user_id, artist_id):  # type: ignore[no-untyped-def]
        assert artist_id == world.identity
        return world.catalog_at

    async def on_server(connection, *, user_id, artist_ids):  # type: ignore[no-untyped-def]
        world.loaded_for.append(list(artist_ids))
        return world.on_server if artist_ids else ArtistOnServer([], [], 0)

    monkeypatch.setattr(pages_module, "load_artist_on_server", on_server)
    monkeypatch.setattr(pages_module, "followed_at_of_external_artist", external)
    monkeypatch.setattr(pages_module, "resolve_catalog_artists", resolve)
    monkeypatch.setattr(pages_module, "followed_at_of_identity", identity_at)
    return world


async def _artist_body(engine: _CountingEngine, **client_args: object) -> dict[str, object]:
    async with _client(engine, _ArtistProvider(engine, _page()), **client_args) as client:  # type: ignore[arg-type]
        return (await client.get(f"/api/v1/external/artists/{_ARTIST_ID}")).json()


async def test_artista_no_seguido_con_permiso_ofrece_seguir(
    engine: _CountingEngine, follows: _FollowWorld
) -> None:
    body = await _artist_body(engine)
    assert body["user_state"] == {"is_followed": False, "followed_at": None}
    assert body["available_actions"] == ["follow_artist"]


async def test_artista_seguido_como_externo(engine: _CountingEngine, follows: _FollowWorld) -> None:
    follows.external_at = _EXTERNAL_AT
    body = await _artist_body(engine)
    assert body["user_state"] == {
        "is_followed": True,
        "followed_at": "2026-05-01T00:00:00.000000Z",
    }


async def test_artista_seguido_solo_en_el_catalogo_cuenta_y_toma_la_fecha_mas_antigua(
    engine: _CountingEngine, follows: _FollowWorld
) -> None:
    follows.identity = _CATALOG_ARTIST
    follows.catalog_at = _CATALOG_AT
    assert (await _artist_body(engine))["user_state"] == {
        "is_followed": True,
        "followed_at": "2026-02-01T00:00:00.000000Z",
    }
    follows.external_at = _EXTERNAL_AT
    assert (await _artist_body(engine))["user_state"]["followed_at"] == "2026-02-01T00:00:00.000000Z"  # type: ignore[index]


async def test_artista_sin_permiso_no_ofrece_seguir(
    engine: _CountingEngine, follows: _FollowWorld
) -> None:
    store = _PermissionStore()
    store.permissions = frozenset({Permission.DOWNLOADS_REQUEST})
    body = await _artist_body(engine, permission_store=store)
    assert body["available_actions"] == []
    assert "user_state" in body


async def test_artista_el_estado_se_lee_despues_del_proveedor(
    engine: _CountingEngine, follows: _FollowWorld
) -> None:
    provider = _ArtistProvider(engine, _page())
    async with _client(engine, provider) as client:
        await client.get(f"/api/v1/external/artists/{_ARTIST_ID}")
    assert provider.open_during_calls == [0]
    assert engine.opened == 2


# --- S20': estado del usuario en la página externa de álbum --------------------

_SAVED_AT = datetime(2026, 4, 1, tzinfo=UTC)


@pytest.fixture(autouse=True)
def saved(monkeypatch: pytest.MonkeyPatch) -> dict[str, datetime | None]:
    world: dict[str, datetime | None] = {"saved_at": None}

    async def saved_at(connection, user_id, browse_id):  # type: ignore[no-untyped-def]
        return world["saved_at"]

    monkeypatch.setattr(pages_module, "saved_at_of_external_album", saved_at)
    return world


async def _album_body(engine: _CountingEngine, **client_args: object) -> dict[str, object]:
    provider = _Provider(engine, _album())
    async with _client(engine, provider, **client_args) as client:  # type: ignore[arg-type]
        return (await client.get(f"/api/v1/albums/ytm:{_BROWSE_ID}")).json()


async def test_album_no_guardado_con_permiso_ofrece_guardar(engine: _CountingEngine) -> None:
    body = await _album_body(engine)
    assert body["user_state"] == {"is_saved": False, "saved_at": None}
    assert body["available_actions"] == ["save_album"]


async def test_album_guardado_lleva_la_fecha(
    engine: _CountingEngine, saved: dict[str, datetime | None]
) -> None:
    saved["saved_at"] = _SAVED_AT
    body = await _album_body(engine)
    assert body["user_state"] == {"is_saved": True, "saved_at": "2026-04-01T00:00:00.000000Z"}


async def test_album_sin_permiso_no_ofrece_guardar(engine: _CountingEngine) -> None:
    store = _PermissionStore()
    store.permissions = frozenset({Permission.DOWNLOADS_REQUEST})
    body = await _album_body(engine, permission_store=store)
    assert body["available_actions"] == []
    assert "user_state" in body


async def test_album_degradado_no_lleva_version_pero_si_estado_de_guardado(engine: _CountingEngine) -> None:
    provider = _Provider(engine)
    provider.error = UpstreamUnavailable("x")
    async with _client(engine, provider) as client:
        body = (await client.get(f"/api/v1/albums/ytm:{_BROWSE_ID}")).json()
    assert body["album"] is None
    assert body["user_state"] == {"is_saved": False, "saved_at": None}
    assert body["available_actions"] == ["save_album"]
    assert "version" not in body


# --- S4 (M10 v2): `on_your_server` en la página externa de artista -------------

_ALBUM_SUMMARY = AlbumSummary(
    id=uuid.uuid4(),
    title="Back in Black",
    release_date=None,
    release_type="album",
    edition="standard",
    total_tracks=10,
)


async def test_on_your_server_con_identidad_lleva_filas_albumes_y_total(
    engine: _CountingEngine, follows: _FollowWorld
) -> None:
    follows.identity = _CATALOG_ARTIST
    follows.on_server = ArtistOnServer([_CATALOG_TRACK_ID], [_ALBUM_SUMMARY], 7)

    section = (await _artist_body(engine))["on_your_server"]

    assert follows.loaded_for == [[_CATALOG_ARTIST]]
    assert section["total_tracks"] == 7  # type: ignore[index]
    assert [t["track_id"] for t in section["tracks"]] == [str(_CATALOG_TRACK_ID)]  # type: ignore[index]
    assert section["tracks"][0]["item_id"] == "external-artist-on-server-1"  # type: ignore[index]
    # Sin mapeo confirmado no hay vídeo: `null`, no ausente.
    assert section["tracks"][0]["video_id"] is None  # type: ignore[index]
    assert section["albums"] == [  # type: ignore[index]
        {
            "id": str(_ALBUM_SUMMARY.id),
            "title": "Back in Black",
            "release_date": None,
            "release_type": "album",
            "edition": "standard",
            "total_tracks": 10,
            "artwork": None,
        }
    ]


async def test_on_your_server_lleva_el_video_id_confirmado_de_la_pista(
    engine: _CountingEngine, follows: _FollowWorld
) -> None:
    follows.identity = _CATALOG_ARTIST
    follows.on_server = ArtistOnServer(
        [_CATALOG_TRACK_ID], [], 1, video_ids={_CATALOG_TRACK_ID: "rrrrrrrrrrr"}
    )

    section = (await _artist_body(engine))["on_your_server"]

    assert section["tracks"][0]["video_id"] == "rrrrrrrrrrr"  # type: ignore[index]


async def test_on_your_server_sin_identidad_va_vacio_y_con_total_cero(
    engine: _CountingEngine, follows: _FollowWorld
) -> None:
    body = await _artist_body(engine)
    assert body["on_your_server"] == {"tracks": [], "albums": [], "total_tracks": 0}
    assert follows.loaded_for == [[]]


async def test_on_your_server_pista_sin_metadatos_visibles_no_sale(
    engine: _CountingEngine, follows: _FollowWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    hidden_track_id = uuid.uuid4()
    follows.identity = _CATALOG_ARTIST
    follows.on_server = ArtistOnServer([hidden_track_id, _CATALOG_TRACK_ID], [], 2)
    original = rows_module.load_local_track_metadata

    async def without_hidden(connection: object, track_ids: list[UUID]):  # type: ignore[no-untyped-def]
        loaded = await original(connection, track_ids)  # type: ignore[arg-type]
        return {k: v for k, v in loaded.items() if k != hidden_track_id}

    monkeypatch.setattr(rows_module, "load_local_track_metadata", without_hidden)
    section = (await _artist_body(engine))["on_your_server"]
    assert [t["track_id"] for t in section["tracks"]] == [str(_CATALOG_TRACK_ID)]  # type: ignore[index]


async def test_artista_degradado_no_lleva_on_your_server(engine: _CountingEngine) -> None:
    provider = _ArtistProvider(engine, None)
    provider.error = UpstreamUnavailable("x")
    async with _client(engine, provider) as client:
        body = (await client.get(f"/api/v1/external/artists/{_ARTIST_ID}")).json()
    assert "on_your_server" not in body


async def test_artista_lleva_la_descripcion_del_proveedor_y_no_la_degradada(
    engine: _CountingEngine,
) -> None:
    page = replace(_page(), description="Australian rock band.")
    async with _client(engine, _ArtistProvider(engine, page)) as client:  # type: ignore[arg-type]
        body = (await client.get(f"/api/v1/external/artists/{_ARTIST_ID}")).json()
    assert body["artist"]["description"] == "Australian rock band."

    degraded = _ArtistProvider(engine, None)
    degraded.error = UpstreamUnavailable("x")
    async with _client(engine, degraded) as client:  # type: ignore[arg-type]
        assert (await client.get(f"/api/v1/external/artists/{_ARTIST_ID}")).json()["artist"] is None


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("", "en"),
        ("?language=en", "en"),
        ("?language=es", "en"),  # bien formado pero fuera de la lista blanca
        ("?language=pt-BR", "en"),
        ("?language=zz", "en"),
    ],
)
async def test_el_idioma_de_la_pagina_del_artista_se_resuelve_a_la_lista_blanca(
    engine: _CountingEngine, query: str, expected: str
) -> None:
    provider = _ArtistProvider(engine, _page())
    async with _client(engine, provider) as client:  # type: ignore[arg-type]
        response = await client.get(f"/api/v1/external/artists/{_ARTIST_ID}{query}")
    assert response.status_code == 200
    assert provider.languages == [expected]


@pytest.mark.parametrize(
    "query",
    ["?language=EN", "?language=eng", "?language=e", "?language=en-us", "?language=en_US", "?language="],
)
async def test_idioma_mal_formado_es_422_sin_llamar_al_proveedor(
    engine: _CountingEngine, query: str
) -> None:
    provider = _ArtistProvider(engine, _page())
    async with _client(engine, provider) as client:  # type: ignore[arg-type]
        response = await client.get(f"/api/v1/external/artists/{_ARTIST_ID}{query}")
    assert response.status_code == 422
    assert provider.calls == []


_SUMMARY_KEYS = {"total", "available", "downloading", "queued", "needs_pick", "failed", "cancelled"}


async def test_album_externo_lleva_track_list_active_bulk_y_resumen(
    engine: _CountingEngine, crossing: _StateProbe
) -> None:
    crossing.bulk_info = ListBulkInfo({"id": "b-1", "state": "in_progress"}, frozenset(), frozenset())
    provider = _Provider(engine, _album(_track("bbbbbbbbbbb"), _track("aaaaaaaaaaa")))
    async with _client(engine, provider) as client:
        body = (await client.get(f"/api/v1/albums/ytm:{_BROWSE_ID}")).json()

    assert body["track_list"] == {
        "kind": "external_album",
        "id": _BROWSE_ID,
        "supports_bulk_download": True,
        "revision": None,
    }
    assert body["active_bulk"] == {"id": "b-1", "state": "in_progress"}
    assert set(body["download_summary"]) == _SUMMARY_KEYS
    # Una fila del catálogo `available` y una externa sin item: total 2, available 1.
    assert body["download_summary"]["total"] == 2
    assert body["download_summary"]["available"] == 1
    assert crossing.bulk_sources == [
        (_SESSION.user_id, (BulkSourceKind.EXTERNAL_ALBUM, f"ytmusic:{_BROWSE_ID}"))
    ]


async def test_fila_externa_proyecta_el_item_propio_y_nunca_lleva_la_clave_track(
    engine: _CountingEngine, crossing: _StateProbe
) -> None:
    crossing.own_items_by_video = {
        "bbbbbbbbbbb": [("deferred", "daily_cap")],
        "ccccccccccc": [("deferred", "materialization")],
        "ddddddddddd": [("needs_pick", None)],
        "eeeeeeeeeee": [("failed", None)],
    }
    provider = _Provider(
        engine,
        _album(*(_track(v) for v in ("bbbbbbbbbbb", "ccccccccccc", "ddddddddddd", "eeeeeeeeeee", "fffffffffff"))),
    )
    async with _client(engine, provider) as client:
        body = (await client.get(f"/api/v1/albums/ytm:{_BROWSE_ID}")).json()

    states = {row["video_id"]: row["download_state"] for row in body["items"]}
    assert states == {
        "bbbbbbbbbbb": "queued",
        "ccccccccccc": "matching",
        "ddddddddddd": "needs_pick",
        "eeeeeeeeeee": "failed",
        "fffffffffff": "not_available",
    }
    assert all("track" not in row for row in body["items"])
    # `matching` cuenta como `queued` en el resumen (m14 §14 Q1).
    assert body["download_summary"] == {
        "total": 5,
        "available": 0,
        "downloading": 0,
        "queued": 2,
        "needs_pick": 1,
        "failed": 1,
        "cancelled": 0,
    }


async def test_resumen_del_album_externo_cuenta_cancelados_de_filas_externas_y_de_catalogo(
    engine: _CountingEngine, crossing: _StateProbe
) -> None:
    crossing.bulk_info = ListBulkInfo(
        None, frozenset({_CATALOG_TRACK_ID}), frozenset({"bbbbbbbbbbb", "zzzzzzzzzzz"})
    )
    provider = _Provider(engine, _album(_track("bbbbbbbbbbb"), _track("aaaaaaaaaaa"), _track("ccccccccccc")))
    async with _client(engine, provider) as client:
        body = (await client.get(f"/api/v1/albums/ytm:{_BROWSE_ID}")).json()

    assert body["active_bulk"] is None
    # La externa `bbb...`; `zzz...` no está en la lista. La del catálogo `aaa...` tiene el
    # item cancelado pero está `available`: cuenta en `available` y no otra vez aquí
    # (F5 R1c-M2; antes: 2).
    assert body["download_summary"]["cancelled"] == 1
    assert body["download_summary"]["available"] == 1


async def test_resumen_del_album_externo_cuenta_la_cancelada_del_catalogo_si_no_esta_disponible(
    engine: _CountingEngine, crossing: _StateProbe, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def not_available(connection: object, *, user_id: UUID, track_ids: list[UUID], progress_cache: object = None):  # type: ignore[no-untyped-def]
        return {t: TrackProjection(RowAvailability.NOT_AVAILABLE, None) for t in track_ids}

    monkeypatch.setattr(rows_module, "load_track_projections", not_available)
    crossing.bulk_info = ListBulkInfo(None, frozenset({_CATALOG_TRACK_ID}), frozenset())
    provider = _Provider(engine, _album(_track("aaaaaaaaaaa"), _track("ccccccccccc")))
    async with _client(engine, provider) as client:
        body = (await client.get(f"/api/v1/albums/ytm:{_BROWSE_ID}")).json()

    assert body["download_summary"]["cancelled"] == 1


# --- M19 S3a2: `version` en la raíz --------------------------------------------


async def test_album_externo_lleva_version_en_la_raiz_y_lee_todo_en_la_misma_conexion(
    engine: _CountingEngine, crossing: _StateProbe, monkeypatch: pytest.MonkeyPatch
) -> None:
    events: list[str] = []
    versioned_connections: list[object] = []

    @asynccontextmanager
    async def tracing_versioned_read(engine_, *, user_id):  # type: ignore[no-untyped-def]
        events.append("versioned-open")
        connection = object()
        versioned_connections.append(connection)
        yield connection, _VERSION
        events.append("versioned-close")

    original_get_album = _Provider.get_album

    async def tracing_get_album(self, browse_id):  # type: ignore[no-untyped-def]
        events.append("provider")
        return await original_get_album(self, browse_id)

    seen: dict[str, object] = {}

    async def spy_split(connection, *, user_id, candidates):  # type: ignore[no-untyped-def]
        seen["split"] = connection
        return SplitTracks(catalog=(), external=())

    async def spy_bulk(connection, *, user_id, source):  # type: ignore[no-untyped-def]
        seen["bulk_info"] = connection
        return NO_BULK

    monkeypatch.setattr(pages_module, "versioned_read", tracing_versioned_read)
    monkeypatch.setattr(_Provider, "get_album", tracing_get_album)
    monkeypatch.setattr(pages_module, "split_external_tracks", spy_split)
    monkeypatch.setattr(pages_module, "load_list_bulk_info", spy_bulk)

    async with _client(engine, _Provider(engine, _album(_track("bbbbbbbbbbb")))) as client:
        response = await client.get(f"/api/v1/albums/ytm:{_BROWSE_ID}")

    body = response.json()
    assert response.status_code == 200
    assert body["version"] == _VERSION
    assert events == ["provider", "versioned-open", "versioned-close"]
    assert seen == {
        "split": versioned_connections[0],
        "bulk_info": versioned_connections[0],
    }
    # Nada dentro de pistas ni filas cambia de forma (discriminan por clave).
    assert all("version" not in row for row in body["items"])


async def test_artista_externo_lleva_version_y_lee_top_tracks_tras_el_proveedor(
    engine: _CountingEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    events: list[str] = []
    versioned_connections: list[object] = []

    @asynccontextmanager
    async def tracing_versioned_read(engine_, *, user_id):  # type: ignore[no-untyped-def]
        events.append("versioned-open")
        connection = object()
        versioned_connections.append(connection)
        yield connection, _VERSION
        events.append("versioned-close")

    provider = _ArtistProvider(engine, _page(_track("bbbbbbbbbbb")))
    original_get_artist = _ArtistProvider.get_artist

    async def tracing_get_artist(self, browse_id, *, language):  # type: ignore[no-untyped-def]
        events.append("provider")
        return await original_get_artist(self, browse_id, language=language)

    seen: dict[str, object] = {}

    async def spy_split(connection, *, user_id, candidates):  # type: ignore[no-untyped-def]
        seen["split"] = connection
        return SplitTracks(catalog=(), external=())

    monkeypatch.setattr(pages_module, "versioned_read", tracing_versioned_read)
    monkeypatch.setattr(_ArtistProvider, "get_artist", tracing_get_artist)
    monkeypatch.setattr(pages_module, "split_external_tracks", spy_split)

    async with _client(engine, provider) as client:
        response = await client.get(f"/api/v1/external/artists/{_ARTIST_ID}")

    assert response.status_code == 200
    assert response.json()["version"] == _VERSION
    assert events[:3] == ["provider", "versioned-open", "versioned-close"]
    assert seen == {"split": versioned_connections[0]}


async def test_el_album_externo_pasa_la_cache_de_progreso_a_la_proyeccion(
    engine: _CountingEngine, crossing: _StateProbe, monkeypatch: pytest.MonkeyPatch
) -> None:
    """M19 S7a2: sin esto las filas del álbum externo no ven el progreso en memoria."""
    sentinel = object()
    received: list[object] = []

    async def recording_projections(connection, *, user_id, track_ids, progress_cache=None):  # type: ignore[no-untyped-def]
        received.append(progress_cache)
        return {t: TrackProjection(RowAvailability.AVAILABLE, None) for t in track_ids}

    monkeypatch.setattr(pages_module, "progress_cache_of", lambda request: sentinel)
    monkeypatch.setattr(rows_module, "load_track_projections", recording_projections)
    provider = _Provider(engine, _album(_track("aaaaaaaaaaa")))
    async with _client(engine, provider) as client:
        response = await client.get(f"/api/v1/albums/ytm:{_BROWSE_ID}")

    assert response.status_code == 200
    assert received == [sentinel]


# --- S4a (D-257): la página sirve la copia del catálogo -------------------------

_COPY_ALBUM_ID = uuid.uuid4()
_TRACK_1, _TRACK_2, _TRACK_3 = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
_MISSING_DATE = datetime(2026, 9, 9, 8, 7, 6, tzinfo=UTC)


class _CopyWorld:
    def __init__(self) -> None:
        self.copy: AlbumCopy | None = None
        self.saved_album_at: datetime | None = None
        self.reads: list[str] = []
        self.read_connections: list[object] = []


def _copy(
    *positions: CopyPosition, fetched_at: datetime | None = datetime(2026, 10, 1, tzinfo=UTC)
) -> AlbumCopy:
    return AlbumCopy(
        album_id=_COPY_ALBUM_ID,
        fetched_at=fetched_at,
        title="Copia",
        release_year=1980,
        artist_name="AC/DC",
        positions=positions if fetched_at is not None else (),
    )


@pytest.fixture(autouse=True)
def copy_world(monkeypatch: pytest.MonkeyPatch) -> _CopyWorld:
    """Por omisión no hay copia: las pruebas anteriores siguen sobre la página viva."""
    world = _CopyWorld()

    async def read_copy(engine_: object, browse_id: str) -> AlbumCopy | None:
        world.reads.append(browse_id)
        return world.copy

    async def saved_album_at(connection, user_id, album_id):  # type: ignore[no-untyped-def]
        assert album_id == _COPY_ALBUM_ID
        return world.saved_album_at

    monkeypatch.setattr(pages_module, "read_album_copy", read_copy)
    monkeypatch.setattr(pages_module, "saved_at_of_album", saved_album_at)
    return world


async def _get_album(engine: _CountingEngine, provider: _Provider, **client_args: object) -> dict:  # type: ignore[type-arg]
    async with _client(engine, provider, **client_args) as client:  # type: ignore[arg-type]
        response = await client.get(f"/api/v1/albums/ytm:{_BROWSE_ID}")
    assert response.status_code == 200
    return response.json()


async def test_con_copia_no_llama_al_proveedor_y_sirve_la_copia_en_orden(
    engine: _CountingEngine, copy_world: _CopyWorld
) -> None:
    copy_world.copy = _copy(
        CopyPosition(_TRACK_2, "bbbbbbbbbbb", False),
        CopyPosition(_TRACK_1, "aaaaaaaaaaa", False),
    )
    provider = _Provider(engine, _album(_track("ccccccccccc")))

    body = await _get_album(engine, provider)

    assert provider.calls == []
    assert body["external"] == {"status": "ok"}
    assert [row["track_id"] for row in body["items"]] == [str(_TRACK_2), str(_TRACK_1)]
    assert [row["video_id"] for row in body["items"]] == ["bbbbbbbbbbb", "aaaaaaaaaaa"]
    assert [row["position"] for row in body["items"]] == [1, 2]
    assert body["album"]["browse_id"] == _BROWSE_ID
    assert body["album"]["album_id"] == str(_COPY_ALBUM_ID)
    assert body["album"]["title"] == "Copia"
    assert [a["name"] for a in body["album"]["artists"]] == ["AC/DC"]
    assert body["album"]["year"] == 1980
    assert body["album"]["artwork"] is None
    assert body["track_list"]["kind"] == "external_album"
    assert body["track_list"]["id"] == _BROWSE_ID
    assert body["download_summary"]["total"] == 2


async def test_fila_marcada_lleva_solo_available_false_sin_fecha_ni_descarga(
    engine: _CountingEngine, copy_world: _CopyWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def not_available(connection: object, *, user_id: UUID, track_ids: list[UUID], progress_cache: object = None):  # type: ignore[no-untyped-def]
        return {t: TrackProjection(RowAvailability.NOT_AVAILABLE, None) for t in track_ids}

    monkeypatch.setattr(rows_module, "load_track_projections", not_available)
    copy_world.copy = _copy(
        CopyPosition(_TRACK_1, "aaaaaaaaaaa", False),
        CopyPosition(_TRACK_2, "bbbbbbbbbbb", True),
    )

    response_body = await _get_album(engine, _Provider(engine))

    normal, marked = response_body["items"]
    assert "upstream" not in normal
    assert "download" in normal["available_actions"]
    assert marked["upstream"] == {"available": False}
    assert "download" not in marked["available_actions"]
    assert "like" in marked["available_actions"]
    raw = str(response_body)
    assert "2026-09-09" not in raw and "missing" not in raw


def _project(
    monkeypatch: pytest.MonkeyPatch, availability: dict[UUID, RowAvailability]
) -> None:
    async def projections(connection: object, *, user_id: UUID, track_ids: list[UUID], progress_cache: object = None):  # type: ignore[no-untyped-def]
        return {t: TrackProjection(availability[t], None) for t in track_ids}

    monkeypatch.setattr(rows_module, "load_track_projections", projections)


async def test_resumen_de_la_copia_no_cuenta_la_marcada_sin_audio(
    engine: _CountingEngine, copy_world: _CopyWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    _project(
        monkeypatch,
        {
            _TRACK_1: RowAvailability.AVAILABLE,
            _TRACK_2: RowAvailability.AVAILABLE,
            _TRACK_3: RowAvailability.NOT_AVAILABLE,
        },
    )
    copy_world.copy = _copy(
        CopyPosition(_TRACK_1, "aaaaaaaaaaa", False),
        CopyPosition(_TRACK_2, "bbbbbbbbbbb", False),
        CopyPosition(_TRACK_3, "ccccccccccc", True),
    )

    body = await _get_album(engine, _Provider(engine))

    assert len(body["items"]) == 3
    summary = body["download_summary"]
    assert summary["total"] == 2
    assert summary["available"] == 2


async def test_resumen_de_la_copia_cuenta_la_marcada_con_audio_como_disponible(
    engine: _CountingEngine, copy_world: _CopyWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    _project(
        monkeypatch,
        {_TRACK_1: RowAvailability.AVAILABLE, _TRACK_2: RowAvailability.AVAILABLE},
    )
    copy_world.copy = _copy(
        CopyPosition(_TRACK_1, "aaaaaaaaaaa", False),
        CopyPosition(_TRACK_2, "bbbbbbbbbbb", True),
    )

    summary = (await _get_album(engine, _Provider(engine)))["download_summary"]

    assert summary["total"] == 2
    assert summary["available"] == 2


async def test_resumen_de_la_copia_sigue_contando_la_no_marcada_que_falta(
    engine: _CountingEngine, copy_world: _CopyWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    _project(
        monkeypatch,
        {_TRACK_1: RowAvailability.AVAILABLE, _TRACK_2: RowAvailability.NOT_AVAILABLE},
    )
    copy_world.copy = _copy(
        CopyPosition(_TRACK_1, "aaaaaaaaaaa", False),
        CopyPosition(_TRACK_2, "bbbbbbbbbbb", False),
    )

    summary = (await _get_album(engine, _Provider(engine)))["download_summary"]

    assert summary["total"] == 2
    assert summary["available"] == 1


async def test_sin_copia_se_usa_el_proveedor(engine: _CountingEngine) -> None:
    provider = _Provider(engine, _album(_track("bbbbbbbbbbb")))
    body = await _get_album(engine, provider)
    assert provider.calls == [_BROWSE_ID]
    assert body["album"]["album_id"] is None
    assert all("upstream" not in row for row in body["items"])


async def test_copia_sin_lista_fetched_at_nulo_se_usa_el_proveedor(
    engine: _CountingEngine, copy_world: _CopyWorld
) -> None:
    copy_world.copy = _copy(fetched_at=None)
    provider = _Provider(engine, _album(_track("bbbbbbbbbbb")))

    body = await _get_album(engine, provider)

    assert provider.calls == [_BROWSE_ID]
    assert body["album"]["title"] == "Back in Black"


async def test_is_saved_con_copia_por_saved_album_y_gana_su_fecha(
    engine: _CountingEngine, copy_world: _CopyWorld, saved: dict[str, datetime | None]
) -> None:
    copy_world.copy = _copy(CopyPosition(_TRACK_1, "aaaaaaaaaaa", False))
    copy_world.saved_album_at = _SAVED_AT
    saved["saved_at"] = datetime(2026, 1, 1, tzinfo=UTC)

    body = await _get_album(engine, _Provider(engine))

    assert body["user_state"] == {"is_saved": True, "saved_at": "2026-04-01T00:00:00.000000Z"}


async def test_is_saved_con_copia_por_fila_heredada(
    engine: _CountingEngine, copy_world: _CopyWorld, saved: dict[str, datetime | None]
) -> None:
    copy_world.copy = _copy(CopyPosition(_TRACK_1, "aaaaaaaaaaa", False))
    saved["saved_at"] = datetime(2026, 1, 1, tzinfo=UTC)

    body = await _get_album(engine, _Provider(engine))

    assert body["user_state"] == {"is_saved": True, "saved_at": "2026-01-01T00:00:00.000000Z"}


async def test_is_saved_falso_con_copia_sin_ninguna_fila(
    engine: _CountingEngine, copy_world: _CopyWorld
) -> None:
    copy_world.copy = _copy(CopyPosition(_TRACK_1, "aaaaaaaaaaa", False))
    body = await _get_album(engine, _Provider(engine))
    assert body["user_state"] == {"is_saved": False, "saved_at": None}


async def test_sin_copia_is_saved_es_el_chequeo_heredado(
    engine: _CountingEngine, saved: dict[str, datetime | None]
) -> None:
    saved["saved_at"] = _SAVED_AT
    body = await _get_album(engine, _Provider(engine, _album()))
    assert body["user_state"]["is_saved"] is True  # type: ignore[index]


@pytest.mark.parametrize(
    ("permissions", "with_copy", "expected"),
    [
        ({Permission.LIBRARY_MANAGE_OWN}, True, ["save_album"]),
        ({Permission.LIBRARY_MANAGE_OWN}, False, []),
        ({Permission.LIBRARY_MANAGE_OWN, Permission.DOWNLOADS_REQUEST}, False, ["save_album"]),
        ({Permission.LIBRARY_MANAGE_OWN, Permission.DOWNLOADS_REQUEST}, True, ["save_album"]),
        ({Permission.DOWNLOADS_REQUEST}, True, []),
    ],
)
async def test_acciones_segun_copia_y_permisos(
    engine: _CountingEngine,
    copy_world: _CopyWorld,
    permissions: set[Permission],
    with_copy: bool,
    expected: list[str],
) -> None:
    if with_copy:
        copy_world.copy = _copy(CopyPosition(_TRACK_1, "aaaaaaaaaaa", False))
    store = _PermissionStore()
    store.permissions = frozenset(permissions)

    body = await _get_album(engine, _Provider(engine, _album()), permission_store=store)

    assert body["available_actions"] == expected


# --- S5c (D-257): el refresco de la copia en segundo plano -----------------------


class _RecordingRefresher:
    def __init__(self) -> None:
        self.calls: list[str] = []

    async def refresh(self, browse_id: str) -> None:
        self.calls.append(browse_id)


@pytest.fixture
def touches(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """`touch_task_of` sustituido por una tarea que anota que corrió."""
    ran: list[str] = []

    async def touch() -> None:
        ran.append("touch")

    monkeypatch.setattr(pages_module, "touch_task_of", lambda serving, artwork: BackgroundTask(touch))
    return ran


_FRESH = datetime.now(UTC) - timedelta(days=1)
_STALE = datetime.now(UTC) - timedelta(days=31)


async def test_copia_vieja_se_sirve_y_se_refresca_una_vez_al_fondo(
    engine: _CountingEngine, copy_world: _CopyWorld
) -> None:
    copy_world.copy = _copy(CopyPosition(_TRACK_1, "aaaaaaaaaaa", False), fetched_at=_STALE)
    provider = _Provider(engine, _album())
    refresher = _RecordingRefresher()

    body = await _get_album(engine, provider, album_refresher=refresher)

    assert provider.calls == []
    assert body["album"]["title"] == "Copia"
    assert refresher.calls == [_BROWSE_ID]


async def test_copia_reciente_no_se_refresca(
    engine: _CountingEngine, copy_world: _CopyWorld
) -> None:
    copy_world.copy = _copy(CopyPosition(_TRACK_1, "aaaaaaaaaaa", False), fetched_at=_FRESH)
    refresher = _RecordingRefresher()

    await _get_album(engine, _Provider(engine), album_refresher=refresher)

    assert refresher.calls == []


async def test_copia_sin_lista_sirve_la_pagina_viva_y_refresca(
    engine: _CountingEngine, copy_world: _CopyWorld
) -> None:
    copy_world.copy = _copy(fetched_at=None)
    provider = _Provider(engine, _album(_track("bbbbbbbbbbb")))
    refresher = _RecordingRefresher()

    body = await _get_album(engine, provider, album_refresher=refresher)

    assert provider.calls == [_BROWSE_ID]
    assert body["album"]["title"] == "Back in Black"
    assert refresher.calls == [_BROWSE_ID]


async def test_sin_copia_nunca_se_refresca(engine: _CountingEngine) -> None:
    refresher = _RecordingRefresher()

    await _get_album(engine, _Provider(engine, _album(_track("bbbbbbbbbbb"))), album_refresher=refresher)

    assert refresher.calls == []


@pytest.mark.parametrize("fetched_at", [_STALE, None], ids=["vieja", "sin_lista"])
async def test_sin_refrescador_no_se_refresca_y_no_falla(
    engine: _CountingEngine, copy_world: _CopyWorld, fetched_at: datetime | None
) -> None:
    copy_world.copy = _copy(CopyPosition(_TRACK_1, "aaaaaaaaaaa", False), fetched_at=fetched_at)

    body = await _get_album(engine, _Provider(engine, _album(_track("bbbbbbbbbbb"))))

    assert "album" in body


@pytest.mark.parametrize("fetched_at", [_STALE, None], ids=["vieja", "sin_lista"])
async def test_la_tarea_de_caratulas_corre_junto_al_refresco(
    engine: _CountingEngine,
    copy_world: _CopyWorld,
    touches: list[str],
    fetched_at: datetime | None,
) -> None:
    copy_world.copy = _copy(CopyPosition(_TRACK_1, "aaaaaaaaaaa", False), fetched_at=fetched_at)
    refresher = _RecordingRefresher()

    await _get_album(engine, _Provider(engine, _album(_track("bbbbbbbbbbb"))), album_refresher=refresher)

    assert touches == ["touch"]
    assert refresher.calls == [_BROWSE_ID]


async def test_la_tarea_de_caratulas_corre_sin_refresco(
    engine: _CountingEngine, copy_world: _CopyWorld, touches: list[str]
) -> None:
    copy_world.copy = _copy(CopyPosition(_TRACK_1, "aaaaaaaaaaa", False), fetched_at=_FRESH)
    refresher = _RecordingRefresher()

    await _get_album(engine, _Provider(engine), album_refresher=refresher)

    assert touches == ["touch"]
    assert refresher.calls == []
