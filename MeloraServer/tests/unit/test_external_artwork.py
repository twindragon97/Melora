"""Carátulas de lo externo: búsqueda y páginas de álbum y artista (M27 S9a).

Sin base ni red. El almacén y la resolución son dobles que apuntan en una lista común
cuándo se abre y cierra la transacción de lectura y cuándo se llama a `upsert_sources`:
el orden es lo que importa (el `upsert` abre su propia transacción de escritura).
"""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi import FastAPI

from melora.interfaces.http.artwork_serving import ArtworkServing
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.external_search import (
    ExternalSearchResult,
    ExternalSearchService,
    ExternalSearchSettings,
    ExternalStatus,
)
from melora.interfaces.http.external_track_filter import ExternalTrackRow
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
from melora.interfaces.http.routes import external_pages as pages_module
from melora.interfaces.http.routes import search as search_module
from melora.interfaces.http.routes.albums import build_albums_router
from melora.interfaces.http.routes.external_pages import build_external_pages_router
from melora.interfaces.http.routes.search import build_search_router
from melora.media.artwork_refs import ArtworkRef
from melora.media.artwork_store import SourceRef
from melora.media.ticket import MediaResource, verify_media_ticket
from melora.providers.artwork_url import canonical_source_url
from melora.providers.catalog import (
    AlbumDetail,
    AlbumRef,
    ArtistPage,
    ArtistRef,
    CandidateTrack,
    ExternalArtistRef,
    ImageRef,
)
from tests.unit.test_artwork_route_wiring import _KEYRING, _NOW, _FakeRefs
from tests.unit.test_external_album_route import (  # noqa: F401  (fixtures autouse)
    _ARTIST_ID,
    _ATV,
    copy_world,
    _BROWSE_ID,
    _SESSION,
    _ArtistProvider,
    _CountingEngine,
    _PermissionStore,
    _Provider,
    crossing,
    engine,
    follows,
    saved,
)
from tests.unit.test_search_route import (  # noqa: F401  (fixture)
    _FakeEngine,
    _FakeExternalSearch,
    _FakePermissionStore,
    calls,
)

_HOST = "https://lh3.googleusercontent.com"
_ARTWORK_KEYS = {"artwork_id", "state", "blurhash", "inherited", "url", "expires_at"}


def _image(name: str, size: int = 544) -> ImageRef:
    return ImageRef(f"{_HOST}/{name}=w{size}-h{size}-l90-rj", size, size)


# --- dobles --------------------------------------------------------------------


@dataclass
class _FakeStore:
    events: list[str]
    calls: list[list[SourceRef]] = field(default_factory=list)
    ids: dict[str, uuid.UUID] = field(default_factory=dict)

    async def upsert_sources(self, refs):  # type: ignore[no-untyped-def]
        self.events.append("upsert")
        self.calls.append(list(refs))
        result: dict[str, uuid.UUID] = {}
        for ref in refs:
            canonical = canonical_source_url(ref.url, ref.kind)
            if canonical is not None:
                result[canonical] = self.ids.setdefault(canonical, uuid.uuid4())
        return result


@dataclass
class _ExternalRefs(_FakeRefs):
    async def resolve_for_artwork_ids(self, artwork_ids):  # type: ignore[no-untyped-def]
        return {i: ArtworkRef(i, "pending", None, "none") for i in artwork_ids}


@dataclass
class _World:
    events: list[str] = field(default_factory=list)
    store: _FakeStore = field(init=False)
    refs: _ExternalRefs = field(default_factory=_ExternalRefs)

    def __post_init__(self) -> None:
        self.store = _FakeStore(self.events)

    def serving(self) -> ArtworkServing:
        return ArtworkServing(
            self.refs, lambda: _KEYRING, clock=lambda: _NOW, store=self.store  # type: ignore[arg-type]
        )

    def recording_read(self):  # type: ignore[no-untyped-def]
        events = self.events

        @asynccontextmanager
        async def versioned_read(engine, *, user_id):  # type: ignore[no-untyped-def]
            events.append("read_start")
            async with engine.connect() as connection:
                yield connection, 44
            events.append("read_end")

        return versioned_read


@pytest.fixture
def world() -> _World:
    return _World()


def _assert_pending_signed(body: dict[str, object]) -> None:
    assert set(body) == _ARTWORK_KEYS
    assert body["state"] == "pending" and body["inherited"] == "none"
    assert "{profile}" in str(body["url"])
    ticket = parse_qs(urlsplit(str(body["url"])).query)["ticket"][0]
    claims = verify_media_ticket(
        _KEYRING,
        ticket,
        expected_resource=MediaResource.ARTWORK,
        expected_resource_id=str(body["artwork_id"]),
        expected_profile="original",
        now=_NOW,
    )
    assert (claims.user_id, claims.session_id) == (_SESSION.user_id, _SESSION.session_id)


def _assert_upsert_after_read(events: list[str]) -> None:
    assert events.count("upsert") == 1
    assert "read_end" in events and events.index("upsert") > events.index("read_end")


# --- búsqueda ------------------------------------------------------------------


def _search_client(world: _World, result: ExternalSearchResult) -> httpx.AsyncClient:
    app = FastAPI()
    app.include_router(
        build_search_router(
            _FakeEngine(),  # type: ignore[arg-type]
            _FakePermissionStore(),  # type: ignore[arg-type]
            _FakeExternalSearch(result=result),  # type: ignore[arg-type]
            artwork=world.serving(),
        )
    )
    app.dependency_overrides[require_session] = lambda: _SESSION
    install_error_handlers(app)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")


def _external_track(video_id: str, images: tuple[ImageRef, ...]) -> ExternalTrackRow:
    return ExternalTrackRow(
        video_id=video_id, title="T", artists=("X",), album_title=None, duration_ms=None,
        explicit=False, images=images,
    )


async def test_search_external_rows_carry_artwork_or_null(
    calls, world: _World, monkeypatch: pytest.MonkeyPatch  # type: ignore[no-untyped-def]
) -> None:
    monkeypatch.setattr(search_module, "versioned_read", world.recording_read())
    result = ExternalSearchResult(
        status=ExternalStatus.OK,
        tracks=(
            _external_track("aaaaaaaaaaa", (_image("song", 60), _image("song", 544))),
            _external_track("bbbbbbbbbbb", ()),
        ),
        artists=(
            ExternalArtistRef("UC1", "Y", images=(_image("artist"),)),
            ExternalArtistRef("UC2", "Z"),
        ),
        albums=(
            AlbumRef("MPREb_1", "Z", ("W",), None, images=(_image("album"),)),
            AlbumRef("MPREb_2", "Z2", ("W",), None),
        ),
    )
    async with _search_client(world, result) as client:
        body = (await client.get("/api/v1/search", params={"q": "x"})).json()

    tracks = body["tracks"]["not_on_your_server_yet"]
    artists = body["artists"]["not_on_your_server_yet"]
    albums = body["albums"]["not_on_your_server_yet"]
    _assert_pending_signed(tracks[0]["artwork"])
    _assert_pending_signed(artists[0]["artwork"])
    _assert_pending_signed(albums[0]["artwork"])
    assert tracks[1]["artwork"] is None
    assert artists[1]["artwork"] is None
    assert albums[1]["artwork"] is None
    # La más grande de las dos imágenes de la canción, y los artistas con `-p` (tipo `artist`).
    sent = {(ref.kind, ref.url) for ref in world.store.calls[0]}
    assert ("cover", _image("song", 544).url) in sent
    assert ("cover", _image("song", 60).url) not in sent
    assert ("artist", _image("artist").url) in sent
    # Un solo `upsert` por respuesta, después de la transacción de lectura.
    _assert_upsert_after_read(world.events)
    # Lo servido se anota para `last_accessed_at`.
    assert len(world.refs.touched) == 1
    # Ningún discriminador nuevo: una fila externa sigue sin `track`.
    assert all("track" not in row for row in (*tracks, *artists, *albums))


async def test_search_image_from_disallowed_host_gives_null(
    calls, world: _World  # type: ignore[no-untyped-def]
) -> None:
    bad = ImageRef("https://evil.example.com/x=w544-h544", 544, 544)
    result = ExternalSearchResult(
        status=ExternalStatus.OK, albums=(AlbumRef("MPREb_1", "Z", (), None, images=(bad,)),)
    )
    async with _search_client(world, result) as client:
        body = (await client.get("/api/v1/search", params={"q": "x"})).json()

    assert body["albums"]["not_on_your_server_yet"][0]["artwork"] is None


async def test_search_without_provider_images_does_not_call_upsert(
    calls, world: _World  # type: ignore[no-untyped-def]
) -> None:
    result = ExternalSearchResult(status=ExternalStatus.OK, albums=(AlbumRef("MPREb_1", "Z"),))
    async with _search_client(world, result) as client:
        body = (await client.get("/api/v1/search", params={"q": "x"})).json()

    assert body["albums"]["not_on_your_server_yet"][0]["artwork"] is None
    assert world.store.calls == []


# --- páginas externas ----------------------------------------------------------


def _pages_client(engine: _CountingEngine, provider: _Provider, world: _World) -> httpx.AsyncClient:
    service = ExternalSearchService(provider, ExternalSearchSettings(rate_limit_per_minute=100))  # type: ignore[arg-type]
    app = FastAPI()
    app.include_router(
        build_external_pages_router(  # type: ignore[arg-type]
            engine,
            _PermissionStore(),
            service,
            RefreshSessionRateLimiter(limit_per_minute=1000),
            artwork=world.serving(),
        )
    )
    app.include_router(
        build_albums_router(  # type: ignore[arg-type]
            None, _PermissionStore(), engine, service, artwork=world.serving()
        )
    )
    app.dependency_overrides[require_session] = lambda: _SESSION
    install_error_handlers(app)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")


def _candidate(video_id: str, images: tuple[ImageRef, ...] = ()) -> CandidateTrack:
    return replace(CandidateTrack(video_id, f"t-{video_id}", video_type=_ATV), images=images)


async def test_external_album_page_header_and_rows_carry_artwork(
    engine: _CountingEngine, world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(pages_module, "versioned_read", world.recording_read())
    album = AlbumDetail(
        browse_id=_BROWSE_ID,
        title="Back in Black",
        artists=(ArtistRef("AC/DC"),),
        year=1980,
        tracks=(
            _candidate("bbbbbbbbbbb", (_image("row-b"),)),
            # `aaaaaaaaaaa` es del catálogo en estas pruebas: su fila no es externa.
            _candidate("aaaaaaaaaaa", (_image("row-a"),)),
            _candidate("ccccccccccc"),
        ),
        images=(_image("album-cover"),),
    )
    async with _pages_client(engine, _Provider(engine, album), world) as client:
        body = (await client.get(f"/api/v1/albums/ytm:{_BROWSE_ID}")).json()

    _assert_pending_signed(body["album"]["artwork"])
    rows = {row["video_id"]: row for row in body["items"]}
    _assert_pending_signed(rows["bbbbbbbbbbb"]["artwork"])
    # F23: sin miniatura propia, hereda la del álbum.
    assert rows["ccccccccccc"]["artwork"]["artwork_id"] == body["album"]["artwork"]["artwork_id"]
    assert rows["ccccccccccc"]["artwork"]["inherited"] == "album"
    # La fila del catálogo no gana ninguna clave nueva en la raíz y no se registra su imagen.
    assert "artwork" not in rows["aaaaaaaaaaa"]
    sent = {ref.url for ref in world.store.calls[0]}
    assert sent == {_image("album-cover").url, _image("row-b").url}
    _assert_upsert_after_read(world.events)
    assert len(world.refs.touched) == 1
    assert all("track" not in row for row in body["items"] if "track_id" not in row)


async def test_external_artist_page_header_and_sections_carry_artwork(
    engine: _CountingEngine, world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(pages_module, "versioned_read", world.recording_read())
    page = ArtistPage(
        browse_id=_ARTIST_ID,
        name="AC/DC",
        top_tracks=(_candidate("bbbbbbbbbbb", (_image("top"),)),),
        albums=(AlbumRef("MPREb_a", "Back in Black", ("AC/DC",), 1980, images=(_image("alb"),)),),
        singles=(AlbumRef("MPREb_s", "Single", ("AC/DC",), None, images=(_image("single"),)),),
        related=(
            ExternalArtistRef("UC" + "b" * 22, "Kiss", images=(_image("kiss"),)),
            ExternalArtistRef("UC" + "c" * 22, "Sin imagen"),
        ),
        images=(_image("header"),),
    )
    async with _pages_client(engine, _ArtistProvider(engine, page), world) as client:
        body = (await client.get(f"/api/v1/external/artists/{_ARTIST_ID}")).json()

    _assert_pending_signed(body["artist"]["artwork"])
    _assert_pending_signed(body["top_tracks"][0]["artwork"])
    _assert_pending_signed(body["albums"][0]["artwork"])
    _assert_pending_signed(body["singles"][0]["artwork"])
    _assert_pending_signed(body["related"][0]["artwork"])
    assert body["related"][1]["artwork"] is None
    kinds = {ref.url: ref.kind for ref in world.store.calls[0]}
    assert kinds[_image("header").url] == "artist"
    assert kinds[_image("kiss").url] == "artist"
    assert kinds[_image("alb").url] == "cover"
    _assert_upsert_after_read(world.events)
    assert len(world.refs.touched) == 1
    assert "track" not in body["top_tracks"][0]


async def test_external_page_image_from_disallowed_host_gives_null(
    engine: _CountingEngine, world: _World
) -> None:
    bad = ImageRef("https://evil.example.com/x=w544-h544", 544, 544)
    album = AlbumDetail(browse_id=_BROWSE_ID, title="T", images=(bad,))
    async with _pages_client(engine, _Provider(engine, album), world) as client:
        body = (await client.get(f"/api/v1/albums/ytm:{_BROWSE_ID}")).json()

    assert body["album"]["artwork"] is None
