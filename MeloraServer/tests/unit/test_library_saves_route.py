"""`routes/library.py` (M10 S9) sin base: álbumes guardados y artistas seguidos."""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta

import httpx
import pytest
from fastapi import FastAPI

from melora.catalog.queries import AlbumSummary, AlbumWithPrimaryArtist, ArtistSummary
from melora.identity.permission_store import EffectivePermissions
from melora.identity.permissions import Permission
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
from melora.interfaces.http.request_body_limit import RequestBodyLimitMiddleware
from melora.interfaces.http.routes import library as module
from melora.library.followed_artist_store import FollowedArtist
from melora.library.saved_album_store import SavedAlbum
from melora.platform.live_artist import ArtistsBusyError
from melora.platform.pagination import decode_cursor

_USER_ID = uuid.uuid4()
_SESSION = AuthenticatedSession(
    user_id=_USER_ID, session_id=uuid.uuid4(), role="listener", remember_device=False
)
_ALBUMS = "/api/v1/me/library/albums"
_ARTISTS = "/api/v1/me/library/artists"
_NOW = datetime(2026, 10, 16, 12, 0, 0, tzinfo=UTC)
_NOW_TEXT = "2026-10-16T12:00:00.000000Z"
_ALBUM_ID = uuid.uuid4()
_ARTIST_ID = uuid.uuid4()


class _Engine:
    def __init__(self) -> None:
        self.transactions = 0

    @asynccontextmanager
    async def begin(self):  # type: ignore[no-untyped-def]
        self.transactions += 1
        yield object()

    @asynccontextmanager
    async def connect(self):  # type: ignore[no-untyped-def]
        yield object()


class _PermissionStore:
    def __init__(self, permissions: frozenset[Permission]) -> None:
        self._permissions = permissions

    async def load(self, user_id, role):  # type: ignore[no-untyped-def]
        return EffectivePermissions(permissions=self._permissions, version=1)


def _card(album_id: uuid.UUID, title: str = "Disco") -> AlbumWithPrimaryArtist:
    return AlbumWithPrimaryArtist(
        album=AlbumSummary(
            id=album_id,
            title=title,
            release_date=date(2021, 6, 1),
            release_type="album",
            edition="standard",
            total_tracks=9,
        ),
        artist_id=_ARTIST_ID,
        artist_name="Artista",
    )


class _Saves:
    """Imita `saved_album_store` y `followed_artist_store` y las comprobaciones de catalogo."""

    def __init__(self) -> None:
        self.albums_in_catalog: dict[uuid.UUID, AlbumWithPrimaryArtist] = {
            _ALBUM_ID: _card(_ALBUM_ID)
        }
        self.visible_artists: set[uuid.UUID] = {_ARTIST_ID}
        self.all_artists: dict[uuid.UUID, ArtistSummary] = {}
        self.saved: dict[tuple[uuid.UUID, uuid.UUID], datetime] = {}
        self.followed: dict[tuple[uuid.UUID, uuid.UUID], datetime] = {}
        self.locked_artists: list[uuid.UUID] = []
        self.unfollow_ids: list[uuid.UUID] = []
        self.merged_into: dict[uuid.UUID, uuid.UUID] = {}
        self.clock = _NOW
        self.list_calls: list[dict] = []
        self.browse_id_of_album: dict[uuid.UUID, str] = {}  # álbumes con copia: album_id -> browse_id
        self.browse_id_queries: list[list[uuid.UUID]] = []

    async def load_albums(self, connection, album_ids):  # type: ignore[no-untyped-def]
        return {i: self.albums_in_catalog[i] for i in album_ids if i in self.albums_in_catalog}

    async def browse_ids(self, connection, album_ids):  # type: ignore[no-untyped-def]
        self.browse_id_queries.append(list(album_ids))
        return {i: self.browse_id_of_album[i] for i in album_ids if i in self.browse_id_of_album}

    async def load_visible(self, connection, artist_ids):  # type: ignore[no-untyped-def]
        return {
            i: ArtistSummary(id=i, name="Artista", disambiguation=None)
            for i in artist_ids
            if i in self.visible_artists
        }

    async def load_all(self, connection, artist_ids):  # type: ignore[no-untyped-def]
        return {i: self.all_artists[i] for i in artist_ids if i in self.all_artists}

    async def put_album(self, connection, user_id, album_id):  # type: ignore[no-untyped-def]
        return self.saved.setdefault((user_id, album_id), self.clock)

    async def delete_album(self, connection, user_id, album_id):  # type: ignore[no-untyped-def]
        self.saved.pop((user_id, album_id), None)

    async def put_follow(self, connection, user_id, artist_id):  # type: ignore[no-untyped-def]
        return self.followed.setdefault((user_id, artist_id), self.clock)

    async def followed_at(self, connection, user_id, artist_id):  # type: ignore[no-untyped-def]
        return self.followed.get((user_id, artist_id))

    async def delete_follow(self, connection, user_id, artist_id):  # type: ignore[no-untyped-def]
        self.unfollow_ids.append(artist_id)
        self.followed.pop((user_id, artist_id), None)

    async def list_albums(self, connection, user_id, *, cursor, limit):  # type: ignore[no-untyped-def]
        self.list_calls.append({"user_id": user_id, "cursor": cursor, "limit": limit})
        rows = sorted(
            ((a, d) for (u, a), d in self.saved.items() if u == user_id),
            key=lambda row: (row[1], row[0]),
            reverse=True,
        )
        if cursor is not None:
            cursor_at, cursor_id = decode_cursor(cursor)
            rows = [r for r in rows if (r[1], r[0]) < (cursor_at, cursor_id)]
        return [SavedAlbum(album_id=a, saved_at=d) for a, d in rows[:limit]]

    async def list_artists(self, connection, user_id, *, cursor, limit):  # type: ignore[no-untyped-def]
        rows = sorted(
            ((a, d) for (u, a), d in self.followed.items() if u == user_id),
            key=lambda row: (row[1], row[0]),
            reverse=True,
        )
        if cursor is not None:
            cursor_at, cursor_id = decode_cursor(cursor)
            rows = [r for r in rows if (r[1], r[0]) < (cursor_at, cursor_id)]
        return [FollowedArtist(artist_id=a, followed_at=d, album_count=3) for a, d in rows[:limit]]


@pytest.fixture
def saves(monkeypatch: pytest.MonkeyPatch) -> _Saves:
    fake = _Saves()
    monkeypatch.setattr(module, "load_albums_with_primary_artist", fake.load_albums)
    monkeypatch.setattr(module, "load_visible_artist_summaries", fake.load_visible)
    monkeypatch.setattr(module, "load_artist_summaries", fake.load_all)
    monkeypatch.setattr(module, "put_saved_album", fake.put_album)
    monkeypatch.setattr(module, "delete_saved_album", fake.delete_album)
    monkeypatch.setattr(module, "put_follow", fake.put_follow)
    monkeypatch.setattr(module, "unfollow_catalog_identity", fake.delete_follow)
    monkeypatch.setattr(module, "followed_at_of_artist", fake.followed_at)

    async def lock_resolver(connection: object, artist_id: uuid.UUID) -> uuid.UUID:
        fake.locked_artists.append(artist_id)
        return fake.merged_into.get(artist_id, artist_id)

    # La ruta escribe: tiene que usar el resolvedor que bloquea (S10b-2b), no el de lectura.
    monkeypatch.setattr(module, "lock_live_artist_id", lock_resolver)
    monkeypatch.setattr(module, "list_saved_albums", fake.list_albums)
    monkeypatch.setattr(module, "browse_ids_by_album_id", fake.browse_ids)
    monkeypatch.setattr(module, "list_followed_artists", fake.list_artists)
    return fake


def _client(
    engine: _Engine | None = None,
    *,
    permissions: frozenset[Permission] = frozenset({Permission.LIBRARY_MANAGE_OWN}),
    limit_per_minute: int = 120,
    with_body_limit: bool = False,
) -> httpx.AsyncClient:
    app = FastAPI()
    app.include_router(
        module.build_library_router(
            engine or _Engine(),  # type: ignore[arg-type]
            RefreshSessionRateLimiter(limit_per_minute=limit_per_minute),
            _PermissionStore(permissions),  # type: ignore[arg-type]
        )
    )

    app.state.permission_store = _PermissionStore(permissions)
    app.dependency_overrides[require_session] = lambda: _SESSION
    install_error_handlers(app)
    asgi = app
    if with_body_limit:
        asgi = RequestBodyLimitMiddleware(  # type: ignore[assignment]
            app,
            max_body_bytes=64 * 1024,
            route_limits={module.LIBRARY_PATH: module.LIBRARY_WRITE_BODY_LIMIT_BYTES},
        )
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi), base_url="http://t")


# --- escrituras --------------------------------------------------------------


async def test_put_guarda_el_album_y_devuelve_la_fecha(saves: _Saves) -> None:
    async with _client() as client:
        response = await client.put(_ALBUMS, params={"id": str(_ALBUM_ID)})
    assert response.status_code == 200
    assert response.json() == {"saved_at": _NOW_TEXT}
    assert saves.saved == {(_USER_ID, _ALBUM_ID): _NOW}


async def test_put_sigue_al_artista_y_devuelve_la_fecha(saves: _Saves) -> None:
    async with _client() as client:
        response = await client.put(_ARTISTS, params={"id": str(_ARTIST_ID)})
    assert response.status_code == 200
    assert response.json() == {"followed_at": _NOW_TEXT}
    assert saves.followed == {(_USER_ID, _ARTIST_ID): _NOW}


async def test_seguir_bloquea_y_escribe_con_el_id_vivo(saves: _Saves) -> None:
    absorbed = uuid.uuid4()
    saves.merged_into[absorbed] = _ARTIST_ID
    async with _client() as client:
        response = await client.put(_ARTISTS, params={"id": str(absorbed)})
    assert response.status_code == 200
    assert saves.locked_artists == [absorbed]
    assert saves.followed == {(_USER_ID, _ARTIST_ID): _NOW}


async def test_dejar_de_seguir_pasa_el_id_en_bruto_y_no_bloquea_en_la_ruta(saves: _Saves) -> None:
    # El bloqueo lo toma `unfollow_catalog_identity`; si la ruta tomara otro, la transaccion
    # tendria dos bloqueos en llamadas separadas.
    absorbed = uuid.uuid4()
    async with _client() as client:
        response = await client.delete(_ARTISTS, params={"id": str(absorbed)})
    assert response.status_code == 204
    assert saves.unfollow_ids == [absorbed]
    assert saves.locked_artists == []


async def test_el_vencimiento_del_bloqueo_de_artista_en_put_es_503(
    saves: _Saves, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def busy(connection: object, artist_id: uuid.UUID) -> uuid.UUID:
        raise ArtistsBusyError("busy")

    monkeypatch.setattr(module, "lock_live_artist_id", busy)
    async with _client() as client:
        response = await client.put(_ARTISTS, params={"id": str(_ARTIST_ID)})
    assert response.status_code == 503
    assert saves.followed == {}


async def test_el_vencimiento_del_bloqueo_de_artista_en_delete_es_503(
    saves: _Saves, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def busy(connection: object, user_id: uuid.UUID, artist_id: uuid.UUID) -> None:
        raise ArtistsBusyError("busy")

    monkeypatch.setattr(module, "unfollow_catalog_identity", busy)
    saves.followed[(_USER_ID, _ARTIST_ID)] = _NOW
    async with _client() as client:
        response = await client.delete(_ARTISTS, params={"id": str(_ARTIST_ID)})
    assert response.status_code == 503
    assert saves.followed == {(_USER_ID, _ARTIST_ID): _NOW}


@pytest.mark.parametrize(
    ("path", "entity_id", "key"),
    [(_ALBUMS, _ALBUM_ID, "saved_at"), (_ARTISTS, _ARTIST_ID, "followed_at")],
)
async def test_put_repetido_devuelve_la_misma_fecha_original(
    saves: _Saves, path: str, entity_id: uuid.UUID, key: str
) -> None:
    async with _client() as client:
        first = await client.put(path, params={"id": str(entity_id)})
        saves.clock = datetime(2027, 1, 1, tzinfo=UTC)
        second = await client.put(path, params={"id": str(entity_id)})
    assert second.status_code == 200
    assert second.json() == first.json() == {key: _NOW_TEXT}


async def test_album_inexistente_da_404_y_no_escribe(saves: _Saves) -> None:
    async with _client() as client:
        first = await client.put(_ALBUMS, params={"id": str(uuid.uuid4())})
        second = await client.put(_ALBUMS, params={"id": str(uuid.uuid4())})
    assert first.status_code == second.status_code == 404
    assert first.json()["code"] == "library.album_not_found"
    assert first.json() == second.json()
    assert saves.saved == {}


async def test_volver_a_seguir_a_un_artista_que_dejo_de_verse_da_200_con_la_fecha_original(
    saves: _Saves,
) -> None:
    async with _client() as client:
        first = await client.put(_ARTISTS, params={"id": str(_ARTIST_ID)})
        saves.visible_artists.clear()
        saves.clock = datetime(2027, 1, 1, tzinfo=UTC)
        second = await client.put(_ARTISTS, params={"id": str(_ARTIST_ID)})
    assert second.status_code == 200
    assert second.json() == first.json() == {"followed_at": _NOW_TEXT}


async def test_artista_oculto_e_inexistente_dan_el_mismo_404(saves: _Saves) -> None:
    hidden = uuid.uuid4()  # existe en el catalogo pero `artist_visible_sql` lo descarta
    saves.all_artists[hidden] = ArtistSummary(id=hidden, name="Oculto", disambiguation=None)
    async with _client() as client:
        oculto = await client.put(_ARTISTS, params={"id": str(hidden)})
        inexistente = await client.put(_ARTISTS, params={"id": str(uuid.uuid4())})
    assert oculto.status_code == inexistente.status_code == 404
    assert oculto.json()["code"] == "library.artist_not_found"
    assert oculto.json() == inexistente.json()
    assert saves.followed == {}


@pytest.mark.parametrize("path", [_ALBUMS, _ARTISTS])
@pytest.mark.parametrize("params", [{}, {"id": "no-es-un-uuid"}])
@pytest.mark.parametrize("method", ["PUT", "DELETE"])
async def test_id_ausente_o_mal_formado_es_validation_error(
    saves: _Saves, method: str, params: dict[str, str], path: str
) -> None:
    async with _client() as client:
        response = await client.request(method, path, params=params)
    assert response.status_code == 422
    assert response.json()["code"] == "validation_error"


@pytest.mark.parametrize("path", [_ALBUMS, _ARTISTS])
@pytest.mark.parametrize("method", ["PUT", "DELETE"])
async def test_sin_permiso_403_y_no_toca_nada(saves: _Saves, method: str, path: str) -> None:
    saves.saved[(_USER_ID, _ALBUM_ID)] = _NOW
    saves.followed[(_USER_ID, _ARTIST_ID)] = _NOW
    async with _client(permissions=frozenset()) as client:
        response = await client.request(
            method, path, params={"id": str(_ALBUM_ID if path == _ALBUMS else _ARTIST_ID)}
        )
    assert response.status_code == 403
    assert response.json()["code"] == "auth.permission_denied"
    assert len(saves.saved) == len(saves.followed) == 1


async def test_delete_quita_y_es_204_idempotente(saves: _Saves) -> None:
    saves.saved[(_USER_ID, _ALBUM_ID)] = _NOW
    saves.followed[(_USER_ID, _ARTIST_ID)] = _NOW
    async with _client() as client:
        first_album = await client.delete(_ALBUMS, params={"id": str(_ALBUM_ID)})
        again_album = await client.delete(_ALBUMS, params={"id": str(_ALBUM_ID)})
        first_artist = await client.delete(_ARTISTS, params={"id": str(_ARTIST_ID)})
        again_artist = await client.delete(_ARTISTS, params={"id": str(uuid.uuid4())})
    for response in (first_album, again_album, first_artist, again_artist):
        assert response.status_code == 204
        assert response.content == b""
    assert saves.saved == {} and saves.followed == {}


async def test_delete_no_comprueba_existencia_ni_visibilidad(saves: _Saves) -> None:
    hidden = uuid.uuid4()
    saves.followed[(_USER_ID, hidden)] = _NOW
    async with _client() as client:
        response = await client.delete(_ARTISTS, params={"id": str(hidden)})
    assert response.status_code == 204
    assert saves.followed == {}


@pytest.mark.parametrize("path", [_ALBUMS, _ARTISTS])
@pytest.mark.parametrize("method", ["PUT", "DELETE"])
async def test_limitador_de_escritura_429_con_retry_after(
    saves: _Saves, method: str, path: str
) -> None:
    params = {"id": str(_ALBUM_ID if path == _ALBUMS else _ARTIST_ID)}
    async with _client(limit_per_minute=1) as client:
        ok = await client.request(method, path, params=params)
        limited = await client.request(method, path, params=params)
    assert ok.status_code in (200, 204)
    assert limited.status_code == 429
    assert limited.json()["code"] == "rate_limited"
    assert int(limited.headers["retry-after"]) >= 1


async def test_un_cuerpo_no_vacio_se_rechaza_con_413_sin_escribir(saves: _Saves) -> None:
    async with _client(with_body_limit=True) as client:
        response = await client.put(_ALBUMS, params={"id": str(_ALBUM_ID)}, content=b"{}")
    assert response.status_code == 413
    assert saves.saved == {}


# --- listados ----------------------------------------------------------------


async def test_listado_de_albumes_tiene_la_forma_de_la_spec(saves: _Saves) -> None:
    saves.saved[(_USER_ID, _ALBUM_ID)] = _NOW
    async with _client(permissions=frozenset()) as client:  # solo sesion
        response = await client.get(_ALBUMS)
    assert response.status_code == 200
    assert response.json() == {
        "items": [
            {
                "saved_at": _NOW_TEXT,
                "album": {
                    "id": str(_ALBUM_ID),
                    "title": "Disco",
                    "release_date": "2021-06-01",
                    "release_type": "album",
                    "total_tracks": 9,
                    "artwork": None,
                    "primary_artist": {"id": str(_ARTIST_ID), "name": "Artista"},
                },
            }
        ],
        "next_cursor": None,
    }


async def test_listado_de_artistas_tiene_la_forma_de_la_spec_y_muestra_ocultos(
    saves: _Saves,
) -> None:
    hidden = uuid.uuid4()  # ya no visible, pero es suyo: sigue en la lista
    saves.all_artists[hidden] = ArtistSummary(id=hidden, name="Oculto", disambiguation=None)
    saves.followed[(_USER_ID, hidden)] = _NOW
    async with _client(permissions=frozenset()) as client:
        response = await client.get(_ARTISTS)
    assert response.status_code == 200
    assert response.json() == {
        "items": [
            {
                "followed_at": _NOW_TEXT,
                "artist": {"id": str(hidden), "name": "Oculto", "artwork": None},
                "album_count": 3,
            }
        ],
        "next_cursor": None,
    }


async def test_los_listados_son_solo_del_usuario(saves: _Saves) -> None:
    saves.saved[(uuid.uuid4(), _ALBUM_ID)] = _NOW
    saves.followed[(uuid.uuid4(), _ARTIST_ID)] = _NOW
    async with _client() as client:
        albums = await client.get(_ALBUMS)
        artists = await client.get(_ARTISTS)
    assert albums.json()["items"] == []
    assert artists.json()["items"] == []


async def test_paginacion_por_cursor_de_albumes_lo_ultimo_primero(saves: _Saves) -> None:
    ids = [uuid.uuid4() for _ in range(3)]
    for index, album_id in enumerate(ids):
        saves.albums_in_catalog[album_id] = _card(album_id, title=f"Disco {index}")
        saves.saved[(_USER_ID, album_id)] = _NOW + timedelta(minutes=index)
    async with _client() as client:
        first = await client.get(_ALBUMS, params={"limit": 2})
        cursor = first.json()["next_cursor"]
        second = await client.get(_ALBUMS, params={"limit": 2, "cursor": cursor})
    assert [i["album"]["title"] for i in first.json()["items"]] == ["Disco 2", "Disco 1"]
    assert cursor is not None
    assert [i["album"]["title"] for i in second.json()["items"]] == ["Disco 0"]
    assert second.json()["next_cursor"] is None
    # Pide `limit + 1` para saber si hay otra pagina sin una segunda consulta.
    assert saves.list_calls[0]["limit"] == 3


async def test_paginacion_por_cursor_de_artistas(saves: _Saves) -> None:
    ids = [uuid.uuid4() for _ in range(2)]
    for index, artist_id in enumerate(ids):
        saves.all_artists[artist_id] = ArtistSummary(
            id=artist_id, name=f"Artista {index}", disambiguation=None
        )
        saves.followed[(_USER_ID, artist_id)] = _NOW + timedelta(minutes=index)
    async with _client() as client:
        first = await client.get(_ARTISTS, params={"limit": 1})
        second = await client.get(
            _ARTISTS, params={"limit": 1, "cursor": first.json()["next_cursor"]}
        )
    assert [i["artist"]["name"] for i in first.json()["items"]] == ["Artista 1"]
    assert [i["artist"]["name"] for i in second.json()["items"]] == ["Artista 0"]
    assert second.json()["next_cursor"] is None


@pytest.mark.parametrize("path", [_ALBUMS, _ARTISTS])
async def test_cursor_ilegible_es_validation_error(saves: _Saves, path: str) -> None:
    async with _client() as client:
        response = await client.get(path, params={"cursor": "no-es-un-cursor!!"})
    assert response.status_code == 422
    assert response.json()["code"] == "validation_error"


@pytest.mark.parametrize("path", [_ALBUMS, _ARTISTS])
@pytest.mark.parametrize("limit", [0, 201])
async def test_limit_fuera_de_rango_es_validation_error(
    saves: _Saves, path: str, limit: int
) -> None:
    async with _client() as client:
        response = await client.get(path, params={"limit": limit})
    assert response.status_code == 422
    assert response.json()["code"] == "validation_error"


async def test_album_guardado_con_copia_lleva_browse_id_y_sin_copia_no_emite_la_clave(
    saves: _Saves,
) -> None:
    with_copy, without_copy = uuid.uuid4(), uuid.uuid4()
    for index, album_id in enumerate((with_copy, without_copy)):
        saves.albums_in_catalog[album_id] = _card(album_id, title=f"Disco {index}")
        saves.saved[(_USER_ID, album_id)] = _NOW + timedelta(minutes=index)
    saves.browse_id_of_album[with_copy] = "MPREb_copia"
    async with _client() as client:
        response = await client.get(_ALBUMS)
    by_id = {item["album"]["id"]: item["album"] for item in response.json()["items"]}
    assert by_id[str(with_copy)]["browse_id"] == "MPREb_copia"
    assert "browse_id" not in by_id[str(without_copy)]
    # El resto del cuerpo no cambia: las mismas siete claves de siempre mas `browse_id`.
    assert set(by_id[str(without_copy)]) == {
        "id", "title", "release_date", "release_type", "total_tracks", "artwork", "primary_artist"
    }


async def test_los_browse_id_se_piden_en_una_sola_consulta_por_pagina(saves: _Saves) -> None:
    ids = [uuid.uuid4() for _ in range(3)]
    for index, album_id in enumerate(ids):
        saves.albums_in_catalog[album_id] = _card(album_id)
        saves.saved[(_USER_ID, album_id)] = _NOW + timedelta(minutes=index)
    async with _client() as client:
        await client.get(_ALBUMS, params={"limit": 2})
    assert len(saves.browse_id_queries) == 1
    assert len(saves.browse_id_queries[0]) == 2  # los de la pagina, no el `limit + 1`
