"""Carátulas de la biblioteca externa: seguir, guardar y leer (M27 S9b).

Sin base ni red. Al escribir, el `artwork_id` sale de las imágenes que el proveedor dio a la
ruta; la petición no lleva cuerpo, así que un id del cliente no tiene por dónde entrar. Al
leer, el objeto sale de `resolve_for_artwork_ids` (una consulta por respuesta, alias
resuelto) y se firma con la sesión de la petición.
"""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI

from melora.identity.permission_store import EffectivePermissions
from melora.identity.permissions import Permission
from melora.interfaces.http.artwork_serving import ArtworkServing
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.external_search import ExternalStatus, FetchedAlbum, FetchedArtist
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
from melora.interfaces.http.routes import external_library as module
from melora.library.followed_external_artist_store import FollowedExternalArtist
from melora.library.external_album_save import SaveResult
from melora.library.saved_external_album_store import SavedExternalAlbum
from melora.media.artwork_refs import ArtworkRef
from melora.providers.artwork_url import canonical_source_url
from melora.providers.catalog import ArtistRef, ImageRef
from tests.unit.test_artwork_route_wiring import _KEYRING, _NOW
from tests.unit.test_external_album_route import _SESSION
from tests.unit.test_external_artwork import _assert_pending_signed

_ALBUMS = "/api/v1/me/library/external-albums"
_ARTISTS = "/api/v1/me/library/external-artists"
_ALBUM_ID = "MPREb_" + "a" * 11
_ARTIST_ID = "UC" + "a" * 22
_HOST = "https://lh3.googleusercontent.com"
_SAVED_AT = datetime(2026, 10, 16, 12, 0, 0, tzinfo=UTC)


def _image(name: str, size: int) -> ImageRef:
    return ImageRef(f"{_HOST}/{name}=w{size}-h{size}-l90-rj", size, size)


class _Engine:
    @asynccontextmanager
    async def begin(self):  # type: ignore[no-untyped-def]
        yield object()

    @asynccontextmanager
    async def connect(self):  # type: ignore[no-untyped-def]
        yield object()


class _PermissionStore:
    async def load(self, user_id, role):  # type: ignore[no-untyped-def]
        return EffectivePermissions(
            permissions=frozenset({Permission.LIBRARY_MANAGE_OWN, Permission.DOWNLOADS_REQUEST}),
            version=1,
        )


@dataclass
class _Store:
    """Doble de `ArtworkStore`: una URL canónica, un id."""

    calls: list[list[tuple[str, str]]] = field(default_factory=list)
    ids: dict[str, uuid.UUID] = field(default_factory=dict)

    async def upsert_sources(self, refs):  # type: ignore[no-untyped-def]
        self.calls.append([(ref.url, ref.kind) for ref in refs])
        result: dict[str, uuid.UUID] = {}
        for ref in refs:
            canonical = canonical_source_url(ref.url, ref.kind)
            if canonical is not None:
                result[canonical] = self.ids.setdefault(canonical, uuid.uuid4())
        return result


@dataclass
class _Refs:
    """`aliases` lleva un id pedido a su superviviente, como la consulta real."""

    aliases: dict[uuid.UUID, uuid.UUID] = field(default_factory=dict)
    id_calls: list[list[uuid.UUID]] = field(default_factory=list)
    touched: list[list[uuid.UUID]] = field(default_factory=list)

    async def resolve_for_artwork_ids(self, artwork_ids):  # type: ignore[no-untyped-def]
        self.id_calls.append(list(artwork_ids))
        return {
            i: ArtworkRef(self.aliases.get(i, i), "pending", None, "none") for i in artwork_ids
        }

    def virtual_ref(self, kind, entity_id):  # type: ignore[no-untyped-def]
        return None  # esta instancia no acuña `V` (D-252, M2)

    async def touch(self, artwork_ids):  # type: ignore[no-untyped-def]
        self.touched.append(list(artwork_ids))


@dataclass
class _World:
    store: _Store = field(default_factory=_Store)
    refs: _Refs = field(default_factory=_Refs)
    written: dict[str, uuid.UUID | None] = field(default_factory=dict)
    albums: list[SavedExternalAlbum] = field(default_factory=list)
    artists: list[FollowedExternalArtist] = field(default_factory=list)
    album_images: tuple[ImageRef, ...] = ()
    artist_images: tuple[ImageRef, ...] = ()

    def serving(self) -> ArtworkServing:
        return ArtworkServing(
            self.refs, lambda: _KEYRING, clock=lambda: _NOW, store=self.store  # type: ignore[arg-type]
        )

    async def fetch_album(self, *, user_id, browse_id):  # type: ignore[no-untyped-def]
        album = SimpleNamespace(title="Disco", artists=(ArtistRef("Ana"),), images=self.album_images)
        return FetchedAlbum(status=ExternalStatus.OK, album=album)  # type: ignore[arg-type]

    async def fetch_artist(self, *, user_id, browse_id):  # type: ignore[no-untyped-def]
        artist = SimpleNamespace(name="Nombre", images=self.artist_images)
        return FetchedArtist(status=ExternalStatus.OK, artist=artist)  # type: ignore[arg-type]


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> _World:
    state = _World()

    async def none_found(connection, user_id, browse_id):  # type: ignore[no-untyped-def]
        return None

    async def no_copy(connection, browse_id):  # type: ignore[no-untyped-def]
        return None

    def plan(album, *, audio_versions_resolved):  # type: ignore[no-untyped-def]
        return object()

    async def import_save(engine, *, artwork_id, **kwargs):  # type: ignore[no-untyped-def]
        state.written[_ALBUM_ID] = artwork_id
        return SaveResult(album_id=uuid.uuid4(), saved_at=_SAVED_AT)

    async def put_follow(connection, user_id, browse_id, name, artwork_id=None):  # type: ignore[no-untyped-def]
        state.written[browse_id] = artwork_id
        return _SAVED_AT

    async def list_albums(connection, user_id, *, cursor, limit):  # type: ignore[no-untyped-def]
        return state.albums[:limit]

    async def list_artists(connection, user_id, *, cursor, limit):  # type: ignore[no-untyped-def]
        return state.artists[:limit]

    async def no_catalog_artists(connection, browse_ids):  # type: ignore[no-untyped-def]
        return {}

    monkeypatch.setattr(module, "followed_at_of_external_artist", none_found)
    monkeypatch.setattr(module, "find_imported_album", no_copy)

    async def under_cap(connection, user_id):  # type: ignore[no-untyped-def]
        return 0

    monkeypatch.setattr(module, "count_recent_imports", under_cap)
    monkeypatch.setattr(module, "plan_album_import", plan)
    monkeypatch.setattr(module, "import_and_save", import_save)
    monkeypatch.setattr(module, "put_external_follow", put_follow)
    monkeypatch.setattr(module, "list_saved_external_albums", list_albums)
    monkeypatch.setattr(module, "list_followed_external_artists", list_artists)
    monkeypatch.setattr(module, "resolve_catalog_artists", no_catalog_artists)
    return state


def _client(state: _World, *, with_serving: bool = True) -> httpx.AsyncClient:
    app = FastAPI()
    app.include_router(
        module.build_external_library_router(
            _Engine(),  # type: ignore[arg-type]
            RefreshSessionRateLimiter(limit_per_minute=120),
            state,  # type: ignore[arg-type]
            artwork=state.serving() if with_serving else None,
        )
    )
    app.state.permission_store = _PermissionStore()
    app.dependency_overrides[require_session] = lambda: _SESSION
    install_error_handlers(app)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


# --- escribir ------------------------------------------------------------------


async def test_guardar_fija_artwork_id_con_la_mayor_imagen_del_proveedor(world: _World) -> None:
    small, large = _image("peque", 60), _image("grande", 544)
    world.album_images = (small, large)
    async with _client(world) as client:
        response = await client.put(_ALBUMS, params={"browse_id": _ALBUM_ID})
    assert response.status_code == 200
    assert world.store.calls == [[(large.url, "cover")]]
    expected = world.store.ids[canonical_source_url(large.url, "cover")]  # type: ignore[index]
    assert world.written == {_ALBUM_ID: expected}


async def test_guardar_sin_imagenes_deja_artwork_id_null_sin_registrar_nada(
    world: _World,
) -> None:
    async with _client(world) as client:
        response = await client.put(_ALBUMS, params={"browse_id": _ALBUM_ID})
    assert response.status_code == 200
    assert world.written == {_ALBUM_ID: None}
    assert world.store.calls == []


async def test_seguir_fija_artwork_id_de_tipo_artist(world: _World) -> None:
    image = _image("retrato", 544)
    world.artist_images = (image,)
    async with _client(world) as client:
        response = await client.put(_ARTISTS, params={"browse_id": _ARTIST_ID})
    assert response.status_code == 200
    assert world.store.calls == [[(image.url, "artist")]]
    expected = world.store.ids[canonical_source_url(image.url, "artist")]  # type: ignore[index]
    assert world.written == {_ARTIST_ID: expected}


async def test_seguir_sin_imagenes_deja_artwork_id_null(world: _World) -> None:
    async with _client(world) as client:
        response = await client.put(_ARTISTS, params={"browse_id": _ARTIST_ID})
    assert response.status_code == 200
    assert world.written == {_ARTIST_ID: None}
    assert world.store.calls == []


async def test_sin_servicio_de_caratulas_se_escribe_null(world: _World) -> None:
    world.album_images = (_image("grande", 544),)
    async with _client(world, with_serving=False) as client:
        response = await client.put(_ALBUMS, params={"browse_id": _ALBUM_ID})
    assert response.status_code == 200
    assert world.written == {_ALBUM_ID: None}


async def test_un_artwork_id_enviado_por_el_cliente_se_ignora(world: _World) -> None:
    foreign = uuid.uuid4()
    async with _client(world) as client:
        albums = await client.put(
            _ALBUMS, params={"browse_id": _ALBUM_ID, "artwork_id": str(foreign)}
        )
        artists = await client.put(
            _ARTISTS, params={"browse_id": _ARTIST_ID, "artwork_id": str(foreign)}
        )
    assert albums.status_code == artists.status_code == 200
    assert world.written == {_ALBUM_ID: None, _ARTIST_ID: None}


# --- leer ----------------------------------------------------------------------


def _saved(artwork_id: uuid.UUID | None, browse_id: str = _ALBUM_ID) -> SavedExternalAlbum:
    return SavedExternalAlbum(
        uuid.uuid4(), "youtube_music", browse_id, "Disco", None, _SAVED_AT, artwork_id
    )


def _followed(artwork_id: uuid.UUID | None, browse_id: str = _ARTIST_ID) -> FollowedExternalArtist:
    return FollowedExternalArtist(
        uuid.uuid4(), "youtube_music", browse_id, "Nombre", _SAVED_AT, artwork_id
    )


async def test_leer_albumes_emite_el_objeto_firmado_y_null_sin_id(world: _World) -> None:
    with_art, without = uuid.uuid4(), None
    world.albums = [_saved(with_art, "MPREb_" + "b" * 11), _saved(without)]
    async with _client(world) as client:
        response = await client.get(_ALBUMS)
    assert response.status_code == 200
    first, second = (item["album"] for item in response.json()["items"])
    _assert_pending_signed(first["artwork"])
    assert first["artwork"]["artwork_id"] == str(with_art)
    assert second["artwork"] is None
    for album in (first, second):
        assert not {"track", "video_id"} & set(album)


async def test_leer_artistas_emite_el_objeto_firmado_y_null_sin_id(world: _World) -> None:
    with_art = uuid.uuid4()
    world.artists = [_followed(with_art, "UC" + "b" * 22), _followed(None)]
    async with _client(world) as client:
        response = await client.get(_ARTISTS)
    assert response.status_code == 200
    first, second = (item["artist"] for item in response.json()["items"])
    _assert_pending_signed(first["artwork"])
    assert first["artwork"]["artwork_id"] == str(with_art)
    assert second["artwork"] is None


async def test_un_alias_se_lee_como_la_superviviente(world: _World) -> None:
    alias, survivor = uuid.uuid4(), uuid.uuid4()
    world.refs.aliases[alias] = survivor
    world.albums = [_saved(alias)]
    async with _client(world) as client:
        response = await client.get(_ALBUMS)
    assert response.json()["items"][0]["album"]["artwork"]["artwork_id"] == str(survivor)
    assert world.refs.touched == [[survivor]]


async def test_una_carga_por_respuesta_y_touch_tras_responder(world: _World) -> None:
    ids = [uuid.uuid4() for _ in range(3)]
    world.albums = [_saved(i, f"MPREb_{n:011d}") for n, i in enumerate(ids)]
    world.artists = [_followed(i, f"UC{n:022d}") for n, i in enumerate(ids)]
    async with _client(world) as client:
        await client.get(_ALBUMS)
        await client.get(_ARTISTS)
    assert world.refs.id_calls == [ids, ids]
    assert world.refs.touched == [ids, ids]


async def test_lista_vacia_no_consulta_caratulas(world: _World) -> None:
    async with _client(world) as client:
        response = await client.get(_ALBUMS)
    assert response.json()["items"] == []
    assert world.refs.id_calls == []
    assert world.refs.touched == []
