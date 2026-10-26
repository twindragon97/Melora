"""`routes/search.py` (M7 S14), sin base ni red.

Se sustituyen las tres búsquedas locales, el cargador de metadatos y el servicio
externo por dobles: lo que se comprueba es la **composición HTTP** -- validación
de `q` y `type`, qué se llama con cada chip, la forma del cuerpo, que un fallo
externo no cambia el 200 y que `q` no se escribe en los registros. Las consultas
SQL contra PostgreSQL real son la integración (T2).
"""

from __future__ import annotations

import logging
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime
from uuid import UUID

import httpx
import pytest
from fastapi import FastAPI

from urllib.parse import parse_qs, urlsplit

from melora.catalog.availability import PlayableAsset, TrackAvailability
from melora.media.artwork_refs import TrackArtworkRefs
from melora.media.ticket import MediaResource, verify_media_ticket
from tests.unit.test_artwork_route_wiring import _KEYRING, _NOW, _FakeRefs, _ref, _serving
from melora.identity.permission_store import EffectivePermissions
from melora.identity.permissions import Permission
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http import external_search as external_search_module
from melora.interfaces.http.external_search import (
    ExternalSearchResult,
    ExternalSearchService,
    FetchedExternal,
    ExternalStatus,
    SearchType,
)
from melora.interfaces.http.external_track_filter import ExternalTrackRow, SplitTracks
from melora.interfaces.http.local_catalog_search import LocalAlbumHit, LocalArtistHit
from melora.interfaces.http.local_track_metadata import LocalTrackMetadata
from melora.interfaces.http.local_track_search import LocalTrackHit, TrackProjection
from melora.interfaces.http.routes import search as search_module
from melora.interfaces.http.routes.search import build_search_router
from melora.interfaces.http.track_row import RowAvailability
from melora.library.models import TrackUserState
from melora.providers.catalog import AlbumRef, CandidateTrack, ExternalArtistRef

_USER_ID = uuid.uuid4()
_SESSION = AuthenticatedSession(
    user_id=_USER_ID, session_id=uuid.uuid4(), role="listener", remember_device=False
)
_TRACK_ID = uuid.uuid4()
_SECRET_QUERY = "consulta-que-no-debe-salir-en-logs"
_VERSION = 44
_ARTWORK_KEYRING = _KEYRING
_ARTWORK_NOW = _NOW


class _FakeEngine:
    @asynccontextmanager
    async def connect(self):  # type: ignore[no-untyped-def]
        yield object()


class _FakePermissionStore:
    async def load(self, user_id: UUID, role: object) -> EffectivePermissions:
        return EffectivePermissions(
            permissions=frozenset({Permission.DOWNLOADS_REQUEST, Permission.PLAYBACK_USE}),
            version=1,
        )


@dataclass
class _FakeExternalSearch:
    result: ExternalSearchResult = field(
        default_factory=lambda: ExternalSearchResult(status=ExternalStatus.OK)
    )
    calls: list[SearchType] = field(default_factory=list)
    # Los dobles no cruzan nada: solo importa si hay algo que cruzar (segunda conexión).
    candidates: tuple[CandidateTrack, ...] = (CandidateTrack("aaaaaaaaaaa", "t"),)

    async def fetch(
        self, *, user_id: UUID, query: str, search_type: SearchType
    ) -> FetchedExternal:
        self.calls.append(search_type)
        return FetchedExternal(
            status=self.result.status,
            candidates=self.candidates,
            artists=self.result.artists,
            albums=self.result.albums,
        )

    async def cross(
        self, connection: object, *, user_id: UUID, fetched: FetchedExternal
    ) -> ExternalSearchResult:
        return self.result


@dataclass
class _Calls:
    tracks: list[str] = field(default_factory=list)
    artists: list[str] = field(default_factory=list)
    albums: list[str] = field(default_factory=list)
    # Quién tiene likeada `_TRACK_ID` y las llamadas al cargador de `user_state`.
    likers: set[UUID] = field(default_factory=set)
    states: list[tuple[UUID, list[UUID]]] = field(default_factory=list)
    # Identidad de artistas (S2/S3): vacío por defecto = ningún artista tiene canal.
    browse_ids: dict[UUID, str] = field(default_factory=dict)
    resolved: dict[str, UUID] = field(default_factory=dict)
    artist_hits: list[LocalArtistHit] | None = None


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> _Calls:
    recorded = _Calls()
    asset = PlayableAsset(asset_id=uuid.uuid4(), duration_ms_measured=180_000)

    async def fake_tracks(connection: object, *, user_id: UUID, query: str, limit: int, progress_cache: object = None):  # type: ignore[no-untyped-def]
        recorded.tracks.append(query)
        return [
            LocalTrackHit(
                track_id=_TRACK_ID,
                similarity=0.9,
                availability=RowAvailability.AVAILABLE,
                audio=asset,
            )
        ]

    async def fake_artists(connection: object, *, query: str, limit: int):  # type: ignore[no-untyped-def]
        recorded.artists.append(query)
        if recorded.artist_hits is not None:
            return recorded.artist_hits
        return [LocalArtistHit(id=uuid.uuid4(), name="AC/DC", disambiguation=None, similarity=0.8)]

    async def fake_albums(connection: object, *, query: str, limit: int):  # type: ignore[no-untyped-def]
        recorded.albums.append(query)
        return [
            LocalAlbumHit(
                id=uuid.uuid4(),
                title="Back in Black",
                primary_artist_id=uuid.uuid4(),
                primary_artist_name="AC/DC",
                release_date=date(1980, 7, 25),
                release_type="album",
                edition="standard",
                total_tracks=10,
                similarity=0.7,
            )
        ]

    async def fake_metadata(connection: object, track_ids: list[UUID]):  # type: ignore[no-untyped-def]
        return {
            _TRACK_ID: LocalTrackMetadata(
                track_id=_TRACK_ID,
                title="Thunderstruck",
                duration_ms=292_000,
                variant={
                    "version_type": "original",
                    "explicitness": "unknown",
                    "version_label": "",
                    "remaster_year": None,
                    "is_official_audio": True,
                },
                variant_key="vk",
                album_id=uuid.uuid4(),
                album_title="The Razors Edge",
                artists=(
                    {"artist_id": str(uuid.uuid4()), "name": "AC/DC", "role": "primary", "position": 0},
                ),
                shared_availability=TrackAvailability.AVAILABLE,
            )
        }

    async def fake_user_states(connection: object, user_id: UUID, track_ids: list[UUID]):  # type: ignore[no-untyped-def]
        recorded.states.append((user_id, list(track_ids)))
        liked = user_id in recorded.likers
        return {
            track_id: TrackUserState(
                is_liked=liked, added_at=datetime(2026, 10, 3, tzinfo=UTC) if liked else None,
                in_library=liked,
            )
            for track_id in track_ids
        }

    async def fake_browse_ids(connection: object, artist_ids: list[UUID]):  # type: ignore[no-untyped-def]
        return {a: b for a, b in recorded.browse_ids.items() if a in artist_ids}

    async def fake_resolve(connection: object, browse_ids: list[str]):  # type: ignore[no-untyped-def]
        return {b: a for b, a in recorded.resolved.items() if b in browse_ids}

    monkeypatch.setattr(search_module, "browse_ids_of_artists", fake_browse_ids)
    monkeypatch.setattr(search_module, "resolve_catalog_artists", fake_resolve)
    monkeypatch.setattr(search_module, "load_user_states", fake_user_states)
    monkeypatch.setattr(search_module, "search_local_tracks", fake_tracks)
    monkeypatch.setattr(search_module, "search_local_artists", fake_artists)
    monkeypatch.setattr(search_module, "search_local_albums", fake_albums)
    monkeypatch.setattr(search_module, "load_local_track_metadata", fake_metadata)
    @asynccontextmanager
    async def fake_versioned_read(engine, *, user_id):  # type: ignore[no-untyped-def]
        async with engine.connect() as connection:
            yield connection, _VERSION

    monkeypatch.setattr(search_module, "versioned_read", fake_versioned_read)
    return recorded


def _client(external: _FakeExternalSearch) -> httpx.AsyncClient:
    app = FastAPI()
    app.include_router(
        build_search_router(_FakeEngine(), _FakePermissionStore(), external)  # type: ignore[arg-type]
    )
    app.dependency_overrides[require_session] = lambda: _SESSION
    install_error_handlers(app)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")


@pytest.mark.parametrize(
    "params",
    [
        {},
        {"q": ""},
        {"q": "   "},
        {"q": "a" * 201},
        {"q": "ok", "type": "podcasts"},
    ],
)
async def test_parametros_invalidos_son_422_y_no_buscan_nada(
    calls: _Calls, params: dict[str, str]
) -> None:
    external = _FakeExternalSearch()
    async with _client(external) as client:
        response = await client.get("/api/v1/search", params=params)

    assert response.status_code == 422
    assert response.headers["content-type"].startswith("application/problem+json")
    assert calls.tracks == calls.artists == calls.albums == []
    assert external.calls == []


async def test_q_de_exactamente_200_tras_recortar_es_valida(calls: _Calls) -> None:
    async with _client(_FakeExternalSearch()) as client:
        response = await client.get("/api/v1/search", params={"q": "  " + "a" * 200 + "  "})

    assert response.status_code == 200
    assert response.json()["query"] == "a" * 200
    assert calls.tracks == ["a" * 200]


async def test_la_fila_local_lleva_el_estado_del_solicitante_y_no_el_de_otro(
    calls: _Calls,
) -> None:
    calls.likers = {_USER_ID}
    async with _client(_FakeExternalSearch()) as client:
        mine = await client.get("/api/v1/search", params={"q": "thunderstruck"})
    calls.likers = {uuid.uuid4()}
    async with _client(_FakeExternalSearch()) as client:
        theirs = await client.get("/api/v1/search", params={"q": "thunderstruck"})

    mine_state = mine.json()["tracks"]["on_your_server"][0]["user_state"]
    assert mine_state["is_liked"] is True
    assert mine_state["in_library"] is True
    assert mine_state["added_at"].endswith("Z")
    assert theirs.json()["tracks"]["on_your_server"][0]["user_state"] == {
        "is_liked": False,
        "in_library": False,
        "added_at": None,
    }


async def test_el_estado_se_carga_una_vez_por_pagina_con_todas_las_pistas(
    calls: _Calls,
) -> None:
    async with _client(_FakeExternalSearch()) as client:
        response = await client.get("/api/v1/search", params={"q": "thunderstruck"})

    assert response.status_code == 200
    assert calls.states == [(_USER_ID, [_TRACK_ID])]


async def test_sin_cruce_externo_el_estado_tambien_se_carga_una_vez(calls: _Calls) -> None:
    calls.likers = {_USER_ID}
    async with _client(_FakeExternalSearch(candidates=())) as client:
        response = await client.get("/api/v1/search", params={"q": "thunderstruck"})

    row = response.json()["tracks"]["on_your_server"][0]
    assert row["user_state"]["is_liked"] is True
    assert calls.states == [(_USER_ID, [_TRACK_ID])]


async def test_type_all_por_defecto_forma_del_cuerpo_y_top_result_null(calls: _Calls) -> None:
    external = _FakeExternalSearch(
        result=ExternalSearchResult(
            status=ExternalStatus.OK,
            tracks=(
                ExternalTrackRow(
                    video_id="abc",
                    title="T",
                    artists=("X",),
                    album_title=None,
                    duration_ms=None,
                    explicit=False,
                ),
            ),
            artists=(ExternalArtistRef(browse_id="UC1", name="Y"),),
            albums=(AlbumRef(browse_id="MPREb_1", title="Z", artists=("W",), year=None),),
        )
    )
    async with _client(external) as client:
        response = await client.get("/api/v1/search", params={"q": " thunderstruck "})

    body = response.json()
    assert response.status_code == 200
    assert body["query"] == "thunderstruck"
    assert body["type"] == "all"
    assert body["top_result"] is None
    assert body["external"] == {"status": "ok"}
    row = body["tracks"]["on_your_server"][0]
    assert row["track_id"] == str(_TRACK_ID)
    assert row["track"]["id"] == str(_TRACK_ID)
    assert row["track"]["album"]["title"] == "The Razors Edge"
    assert row["availability"] == "available"
    assert row["audio"]["duration_ms"] == 180_000
    assert row["item_id"] != str(_TRACK_ID)
    assert body["tracks"]["not_on_your_server_yet"][0]["video_id"] == "abc"
    assert "track_id" not in body["tracks"]["not_on_your_server_yet"][0]
    assert body["artists"]["on_your_server"][0]["name"] == "AC/DC"
    assert body["artists"]["not_on_your_server_yet"] == [
        {"browse_id": "UC1", "name": "Y", "artwork": None}
    ]
    assert body["albums"]["on_your_server"][0]["release_date"] == "1980-07-25"
    assert body["albums"]["not_on_your_server_yet"][0]["browse_id"] == "MPREb_1"
    assert external.calls == [SearchType.ALL]


@pytest.mark.parametrize(
    ("search_type", "expected_block"),
    [("songs", "tracks"), ("artists", "artists"), ("albums", "albums")],
)
async def test_con_chip_solo_se_consulta_y_devuelve_el_tipo_pedido(
    calls: _Calls, search_type: str, expected_block: str
) -> None:
    external = _FakeExternalSearch()
    async with _client(external) as client:
        response = await client.get("/api/v1/search", params={"q": "ac", "type": search_type})

    body = response.json()
    assert response.status_code == 200
    assert body["type"] == search_type
    assert body["top_result"] is None
    for block in ("tracks", "artists", "albums"):
        if block == expected_block:
            assert body[block]["on_your_server"] != []
        else:
            assert body[block] == {"on_your_server": [], "not_on_your_server_yet": []}
    assert (len(calls.tracks), len(calls.artists), len(calls.albums)) == tuple(
        1 if block == expected_block else 0 for block in ("tracks", "artists", "albums")
    )
    assert external.calls == [SearchType(search_type)]


@pytest.mark.parametrize("status", [ExternalStatus.UNAVAILABLE, ExternalStatus.RATE_LIMITED])
async def test_fallo_externo_es_200_con_lo_local_y_el_estado(
    calls: _Calls, status: ExternalStatus
) -> None:
    async with _client(_FakeExternalSearch(ExternalSearchResult(status=status))) as client:
        response = await client.get("/api/v1/search", params={"q": "ac"})

    body = response.json()
    assert response.status_code == 200
    assert body["external"] == {"status": status.value}
    assert len(body["tracks"]["on_your_server"]) == 1
    assert body["tracks"]["not_on_your_server_yet"] == []
    assert body["artists"]["not_on_your_server_yet"] == []
    assert body["albums"]["not_on_your_server_yet"] == []


async def test_la_consulta_no_se_escribe_en_los_registros(
    calls: _Calls, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    async with _client(_FakeExternalSearch()) as client:
        await client.get("/api/v1/search", params={"q": _SECRET_QUERY})
        await client.get("/api/v1/search", params={"q": ""})

    melora_logs = " ".join(r.getMessage() for r in caplog.records if r.name.startswith("melora"))
    assert _SECRET_QUERY not in melora_logs


class _CountingEngine:
    """Cuenta las conexiones abiertas en cada instante y cuántas se abrieron."""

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


class _ProviderThatChecksThePool:
    """Al ser llamado anota cuántas conexiones hay prestadas (debe ser 0)."""

    def __init__(self, engine: _CountingEngine) -> None:
        self._engine = engine
        self.open_during_calls: list[int] = []

    async def search_tracks(self, query: str, *, limit: int, kind: object = None):  # type: ignore[no-untyped-def]
        self.open_during_calls.append(self._engine.open_now)
        return (CandidateTrack("aaaaaaaaaaa", "t", video_type="MUSIC_VIDEO_TYPE_ATV"),)

    async def search_artists(self, query: str, *, limit: int):  # type: ignore[no-untyped-def]
        self.open_during_calls.append(self._engine.open_now)
        return (ExternalArtistRef("UC1", "Artista"),)

    async def search_albums(self, query: str, *, limit: int):  # type: ignore[no-untyped-def]
        self.open_during_calls.append(self._engine.open_now)
        return ()


def _client_with_engine(engine: _CountingEngine, provider: object) -> httpx.AsyncClient:
    app = FastAPI()
    service = ExternalSearchService(provider)  # type: ignore[arg-type]
    app.include_router(build_search_router(engine, _FakePermissionStore(), service))  # type: ignore[arg-type]
    app.dependency_overrides[require_session] = lambda: _SESSION
    install_error_handlers(app)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")


@pytest.mark.parametrize("search_type", ["all", "songs", "artists", "albums"])
async def test_no_hay_conexion_abierta_mientras_se_espera_al_proveedor(
    calls: _Calls, monkeypatch: pytest.MonkeyPatch, search_type: str
) -> None:
    engine = _CountingEngine()
    provider = _ProviderThatChecksThePool(engine)
    open_during_cross: list[int] = []

    async def fake_split(connection: object, *, user_id: UUID, candidates: object):  # type: ignore[no-untyped-def]
        open_during_cross.append(engine.open_now)
        return SplitTracks(catalog=(), external=())

    monkeypatch.setattr(external_search_module, "split_external_tracks", fake_split)

    async with _client_with_engine(engine, provider) as client:
        response = await client.get("/api/v1/search", params={"q": "ac", "type": search_type})

    assert response.status_code == 200
    assert provider.open_during_calls, "el proveedor debía ser llamado"
    assert provider.open_during_calls == [0] * len(provider.open_during_calls)
    assert engine.open_now == 0
    needs_cross = search_type in ("all", "songs")
    # Una transacción de versión para lo local y el cruce; y otra conexión corta, fuera
    # de ella, para metadatos e identidad de artistas, solo si hay pistas o artistas.
    has_rows_or_artists = search_type != "albums"
    assert engine.opened == 1 + int(has_rows_or_artists)
    assert open_during_cross == ([1] if needs_cross else [])


async def test_pista_sin_album_sale_en_on_your_server_con_album_null(
    calls: _Calls, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = search_module.load_local_track_metadata

    async def sin_album(connection: object, track_ids: list[UUID]):  # type: ignore[no-untyped-def]
        loaded = await original(connection, track_ids)  # type: ignore[arg-type]
        return {
            key: replace(value, album_id=None, album_title=None)
            for key, value in loaded.items()
        }

    monkeypatch.setattr(search_module, "load_local_track_metadata", sin_album)
    async with _client(_FakeExternalSearch()) as client:
        response = await client.get("/api/v1/search", params={"q": "thunderstruck"})

    rows = response.json()["tracks"]["on_your_server"]
    assert len(rows) == 1
    assert rows[0]["track"]["album"] is None


async def test_pista_propia_que_da_el_proveedor_y_la_local_no_trajo_sale_al_final_una_vez(
    calls: _Calls, monkeypatch: pytest.MonkeyPatch
) -> None:
    """M7 revisión (a) M1: antes `cross` descartaba `split.catalog` y la pista se perdía."""
    missing_id = uuid.uuid4()
    template = (await search_module.load_local_track_metadata(object(), [_TRACK_ID]))[_TRACK_ID]  # type: ignore[arg-type]
    projected: list[list[UUID]] = []

    async def metadata_for(connection: object, track_ids: list[UUID]):  # type: ignore[no-untyped-def]
        return {tid: replace(template, track_id=tid) for tid in track_ids}

    async def projections(connection: object, *, user_id: UUID, track_ids: list[UUID], progress_cache: object = None):  # type: ignore[no-untyped-def]
        projected.append(list(track_ids))
        return {
            tid: TrackProjection(availability=RowAvailability.AVAILABLE, audio=None)
            for tid in track_ids
        }

    monkeypatch.setattr(search_module, "load_local_track_metadata", metadata_for)
    monkeypatch.setattr(search_module, "load_track_projections", projections)
    # `_TRACK_ID` ya está en los locales: no se repite. `missing_id` no estaba.
    external = _FakeExternalSearch(
        result=ExternalSearchResult(
            status=ExternalStatus.OK, catalog_track_ids=(missing_id, _TRACK_ID)
        )
    )
    async with _client(external) as client:
        response = await client.get("/api/v1/search", params={"q": "thunderstruck"})

    rows = response.json()["tracks"]["on_your_server"]
    assert [row["track_id"] for row in rows] == [str(_TRACK_ID), str(missing_id)]
    assert projected == [[missing_id]]
    assert [row["position"] for row in rows] == [1, 2]


async def test_sin_pistas_de_catalogo_extra_no_se_carga_ninguna_proyeccion(
    calls: _Calls, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def projections(connection: object, **kwargs: object):  # type: ignore[no-untyped-def]
        raise AssertionError("no debía cargar proyecciones")

    monkeypatch.setattr(search_module, "load_track_projections", projections)
    external = _FakeExternalSearch(
        result=ExternalSearchResult(status=ExternalStatus.OK, catalog_track_ids=(_TRACK_ID,))
    )
    async with _client(external) as client:
        response = await client.get("/api/v1/search", params={"q": "thunderstruck"})

    assert len(response.json()["tracks"]["on_your_server"]) == 1


@pytest.mark.parametrize("q", ["a\x00b", "a\x1bb", "a\nb", "a\tb"])
async def test_q_con_caracteres_de_control_es_422_sin_buscar_ni_citar_el_texto(
    calls: _Calls, q: str
) -> None:
    external = _FakeExternalSearch()
    async with _client(external) as client:
        response = await client.get("/api/v1/search", params={"q": q})

    assert response.status_code == 422
    assert response.json()["code"] == "validation_error"
    assert "a\x00b" not in response.text and "a\x1bb" not in response.text
    assert calls.tracks == calls.artists == calls.albums == []
    assert external.calls == []


async def test_q_cuya_clave_normalizada_crece_demasiado_es_422(calls: _Calls) -> None:
    external = _FakeExternalSearch()
    async with _client(external) as client:
        response = await client.get("/api/v1/search", params={"q": "ﷺ" * 200})

    assert response.status_code == 422
    assert calls.tracks == []


async def test_q_con_tildes_pasa(calls: _Calls) -> None:
    async with _client(_FakeExternalSearch()) as client:
        response = await client.get("/api/v1/search", params={"q": "Canción de Ñandú"})

    assert response.status_code == 200


# --- S3 (M10 v2 §8.3): un artista, una fila, contrato aditivo -----------------------

_LOCAL_WITH_CHANNEL = LocalArtistHit(id=uuid.uuid4(), name="AC/DC", disambiguation=None, similarity=0.9)
_LOCAL_NO_CHANNEL = LocalArtistHit(id=uuid.uuid4(), name="Sin Canal", disambiguation="x", similarity=0.8)


async def _search_artists(calls: _Calls, external_artists: tuple[ExternalArtistRef, ...]) -> dict:  # type: ignore[type-arg]
    external = _FakeExternalSearch(
        result=ExternalSearchResult(status=ExternalStatus.OK, artists=external_artists)
    )
    async with _client(external) as client:
        response = await client.get("/api/v1/search", params={"q": "ac", "type": "artists"})
    assert response.status_code == 200
    return response.json()["artists"]


async def test_artista_local_y_externo_del_mismo_canal_se_funden_en_el_externo(calls: _Calls) -> None:
    calls.artist_hits = [_LOCAL_WITH_CHANNEL]
    calls.browse_ids = {_LOCAL_WITH_CHANNEL.id: "UCacdc"}
    calls.resolved = {"UCacdc": _LOCAL_WITH_CHANNEL.id}

    artists = await _search_artists(calls, (ExternalArtistRef("UCacdc", "AC/DC"),))

    assert artists["on_your_server"] == []
    assert artists["not_on_your_server_yet"] == [
        {
            "browse_id": "UCacdc",
            "name": "AC/DC",
            "artwork": None,
            "catalog_artist_id": str(_LOCAL_WITH_CHANNEL.id),
        }
    ]


async def test_local_con_canal_que_el_proveedor_no_devolvio_se_inserta_el_primero(
    calls: _Calls,
) -> None:
    calls.artist_hits = [_LOCAL_WITH_CHANNEL]
    calls.browse_ids = {_LOCAL_WITH_CHANNEL.id: "UCacdc"}

    artists = await _search_artists(calls, (ExternalArtistRef("UCotro", "Otro"),))

    assert artists["on_your_server"] == []
    assert artists["not_on_your_server_yet"] == [
        {
            "browse_id": "UCacdc",
            "name": "AC/DC",
            "catalog_artist_id": str(_LOCAL_WITH_CHANNEL.id),
            "artwork": None,
        },
        {"browse_id": "UCotro", "name": "Otro", "artwork": None},
    ]


async def test_externo_resuelto_por_identidad_mbid_lleva_catalog_artist_id(calls: _Calls) -> None:
    other = uuid.uuid4()
    calls.artist_hits = []
    calls.resolved = {"UCmbid": other}

    artists = await _search_artists(
        calls, (ExternalArtistRef("UCmbid", "Via MBID"), ExternalArtistRef("UClibre", "Libre"))
    )

    assert artists["not_on_your_server_yet"] == [
        {
            "browse_id": "UCmbid",
            "name": "Via MBID",
            "artwork": None,
            "catalog_artist_id": str(other),
        },
        {"browse_id": "UClibre", "name": "Libre", "artwork": None},
    ]


async def test_local_sin_canal_se_queda_en_on_your_server_sin_cambios(calls: _Calls) -> None:
    calls.artist_hits = [_LOCAL_NO_CHANNEL]

    artists = await _search_artists(calls, (ExternalArtistRef("UCotro", "Otro"),))

    assert artists["on_your_server"] == [
        {
            "id": str(_LOCAL_NO_CHANNEL.id),
            "name": "Sin Canal",
            "disambiguation": "x",
            "artwork": None,
        }
    ]
    assert artists["not_on_your_server_yet"] == [
        {"browse_id": "UCotro", "name": "Otro", "artwork": None}
    ]


# --- M19 S3c: `version` en la raíz ----------------------------------------------


def _all_keys_below_root(node: object) -> list[str]:
    if isinstance(node, dict):
        return [*node, *(key for value in node.values() for key in _all_keys_below_root(value))]
    if isinstance(node, list):
        return [key for value in node for key in _all_keys_below_root(value)]
    return []


async def test_la_busqueda_lleva_version_solo_en_la_raiz(calls: _Calls) -> None:
    external = _FakeExternalSearch(
        result=ExternalSearchResult(
            status=ExternalStatus.OK,
            artists=(ExternalArtistRef(browse_id="UC1", name="Y"),),
            albums=(AlbumRef(browse_id="MPREb_1", title="Z", artists=("W",), year=None),),
        )
    )
    async with _client(external) as client:
        body = (await client.get("/api/v1/search", params={"q": "ac"})).json()

    assert body["version"] == _VERSION
    # El cliente instalado discrimina por presencia de clave dentro de cada elemento.
    below_root = {key: value for key, value in body.items() if key != "version"}
    assert "version" not in _all_keys_below_root(below_root)


async def test_orden_proveedor_antes_de_la_version_y_todo_el_estado_en_su_conexion(
    calls: _Calls, monkeypatch: pytest.MonkeyPatch
) -> None:
    events: list[str] = []
    versioned_connection = object()
    seen: dict[str, object] = {}

    @asynccontextmanager
    async def tracing_versioned_read(engine, *, user_id):  # type: ignore[no-untyped-def]
        events.append("versioned-open")
        yield versioned_connection, _VERSION
        events.append("versioned-close")

    original_tracks = search_module.search_local_tracks
    original_states = search_module.load_user_states
    original_metadata = search_module.load_local_track_metadata

    async def spy_tracks(connection, **kwargs):  # type: ignore[no-untyped-def]
        seen["tracks"] = connection
        return await original_tracks(connection, **kwargs)

    async def spy_states(connection, user_id, track_ids):  # type: ignore[no-untyped-def]
        seen["states"] = connection
        return await original_states(connection, user_id, track_ids)

    async def spy_metadata(connection, track_ids):  # type: ignore[no-untyped-def]
        events.append("metadata")
        seen["metadata"] = connection
        return await original_metadata(connection, track_ids)

    class _TracingExternal(_FakeExternalSearch):
        async def fetch(self, **kwargs):  # type: ignore[no-untyped-def]
            events.append("provider")
            return await super().fetch(**kwargs)

        async def cross(self, connection, **kwargs):  # type: ignore[no-untyped-def]
            seen["cross"] = connection
            return await super().cross(connection, **kwargs)

    monkeypatch.setattr(search_module, "versioned_read", tracing_versioned_read)
    monkeypatch.setattr(search_module, "search_local_tracks", spy_tracks)
    monkeypatch.setattr(search_module, "load_user_states", spy_states)
    monkeypatch.setattr(search_module, "load_local_track_metadata", spy_metadata)

    async with _client(_TracingExternal()) as client:
        response = await client.get("/api/v1/search", params={"q": "ac"})

    assert response.status_code == 200
    assert response.json()["version"] == _VERSION
    assert events == ["provider", "versioned-open", "versioned-close", "metadata"]
    assert {key: seen[key] is versioned_connection for key in ("tracks", "cross", "states")} == {
        "tracks": True,
        "cross": True,
        "states": True,
    }
    assert seen["metadata"] is not versioned_connection


async def test_la_busqueda_pasa_la_cache_de_progreso_a_las_pistas_locales(
    calls: _Calls, monkeypatch: pytest.MonkeyPatch
) -> None:
    """M19 S7a2: sin esto las filas de búsqueda sólo llevan el progreso persistido."""
    sentinel = object()
    received: list[object] = []

    async def recording_tracks(connection, *, user_id, query, limit, progress_cache=None):  # type: ignore[no-untyped-def]
        received.append(progress_cache)
        return []

    monkeypatch.setattr(search_module, "progress_cache_of", lambda request: sentinel)
    monkeypatch.setattr(search_module, "search_local_tracks", recording_tracks)
    async with _client(_FakeExternalSearch()) as client:
        response = await client.get("/api/v1/search", params={"q": "thunderstruck"})

    assert response.status_code == 200
    assert received == [sentinel]


# --- M27 S8b: carátulas de lo local -------------------------------------------


@dataclass
class _EveryIdHasArtwork(_FakeRefs):
    """Da carátula a todo id pedido: el doble de búsqueda genera los ids al vuelo."""

    async def resolve_for_tracks(self, track_ids, *, pinned_album_id=None):  # type: ignore[no-untyped-def]
        self.track_calls.append((list(track_ids), pinned_album_id))
        return {i: TrackArtworkRefs(track=_ref(), album=_ref()) for i in track_ids}

    async def resolve_for_albums(self, album_ids):  # type: ignore[no-untyped-def]
        self.album_calls.append(list(album_ids))
        return {i: _ref() for i in album_ids}

    async def resolve_for_artists(self, artist_ids):  # type: ignore[no-untyped-def]
        self.artist_calls.append(list(artist_ids))
        return {i: _ref() for i in artist_ids}


def _artwork_client(refs: _FakeRefs) -> httpx.AsyncClient:
    app = FastAPI()
    app.include_router(
        build_search_router(
            _FakeEngine(),  # type: ignore[arg-type]
            _FakePermissionStore(),  # type: ignore[arg-type]
            _FakeExternalSearch(),  # type: ignore[arg-type]
            artwork=_serving(refs),
        )
    )
    app.dependency_overrides[require_session] = lambda: _SESSION
    install_error_handlers(app)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")


async def test_busqueda_local_lleva_caratula_en_pista_album_y_artista(calls: _Calls) -> None:
    refs = _EveryIdHasArtwork()
    async with _artwork_client(refs) as client:
        body = (await client.get("/api/v1/search", params={"q": "thunderstruck"})).json()

    track = body["tracks"]["on_your_server"][0]
    for artwork in (
        track["track"]["artwork"],
        track["track"]["album"]["artwork"],
        body["albums"]["on_your_server"][0]["artwork"],
        body["artists"]["on_your_server"][0]["artwork"],
    ):
        assert set(artwork) == {"artwork_id", "state", "blurhash", "inherited", "url", "expires_at"}
        ticket = parse_qs(urlsplit(artwork["url"]).query)["ticket"][0]
        claims = verify_media_ticket(
            _ARTWORK_KEYRING,
            ticket,
            expected_resource=MediaResource.ARTWORK,
            expected_resource_id=artwork["artwork_id"],
            expected_profile="original",
            now=_ARTWORK_NOW,
        )
        assert (claims.user_id, claims.session_id) == (_USER_ID, _SESSION.session_id)
    # Una consulta por tipo, y un solo touch con lo servido.
    assert (len(refs.track_calls), len(refs.album_calls), len(refs.artist_calls)) == (1, 1, 1)
    assert len(refs.touched) == 1 and len(refs.touched[0]) == 4


async def test_busqueda_local_sin_caratula_da_null_y_sin_touch(calls: _Calls) -> None:
    refs = _FakeRefs()
    async with _artwork_client(refs) as client:
        body = (await client.get("/api/v1/search", params={"q": "thunderstruck"})).json()

    track = body["tracks"]["on_your_server"][0]["track"]
    assert track["artwork"] is None and track["album"]["artwork"] is None
    assert body["albums"]["on_your_server"][0]["artwork"] is None
    assert body["artists"]["on_your_server"][0]["artwork"] is None
    assert refs.touched == []
