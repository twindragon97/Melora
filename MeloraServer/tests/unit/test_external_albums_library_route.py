"""`routes/external_library.py` (M10 S19 prima) sin base: albumes externos guardados."""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI

from melora.identity.permission_store import EffectivePermissions
from melora.identity.permissions import Permission
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.external_search import ExternalStatus, FetchedAlbum
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
from melora.interfaces.http.request_body_limit import RequestBodyLimitMiddleware
from melora.interfaces.http.routes import external_library as module
from melora.interfaces.http.routes import library as library_module
from melora.library.saved_external_album_store import SavedExternalAlbum
from melora.platform.pagination import decode_cursor
from melora.providers.catalog import ArtistRef

_USER_ID = uuid.uuid4()
_SESSION = AuthenticatedSession(
    user_id=_USER_ID, session_id=uuid.uuid4(), role="listener", remember_device=False
)
_PATH = "/api/v1/me/library/external-albums"
_BROWSE_ID = "MPREb_" + "a" * 11
_NOW = datetime(2026, 10, 16, 12, 0, 0, tzinfo=UTC)
_NOW_TEXT = "2026-10-16T12:00:00.000000Z"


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


def _album(title: str = "  Disco  ", artists: tuple[ArtistRef, ...] = (ArtistRef(" Ana "),)):
    return SimpleNamespace(title=title, artists=artists, images=())


class _Provider:
    def __init__(self) -> None:
        self.response = FetchedAlbum(status=ExternalStatus.OK, album=_album())  # type: ignore[arg-type]
        self.calls: list[str] = []

    async def fetch_album(self, *, user_id, browse_id):  # type: ignore[no-untyped-def]
        self.calls.append(browse_id)
        return self.response


class _Store:
    def __init__(self) -> None:
        self.saved: dict[tuple[uuid.UUID, str], tuple[str, str | None, datetime]] = {}
        self.clock = _NOW

    async def saved_at(self, connection, user_id, browse_id):  # type: ignore[no-untyped-def]
        row = self.saved.get((user_id, browse_id))
        return row[2] if row else None

    async def put(self, connection, user_id, browse_id, title, artist_name, artwork_id=None):  # type: ignore[no-untyped-def]
        return self.saved.setdefault((user_id, browse_id), (title, artist_name, self.clock))[2]

    async def delete(self, connection, user_id, browse_id):  # type: ignore[no-untyped-def]
        self.saved.pop((user_id, browse_id), None)

    async def list(self, connection, user_id, *, cursor, limit):  # type: ignore[no-untyped-def]
        rows = sorted(
            ((b, t, a, d) for (u, b), (t, a, d) in self.saved.items() if u == user_id),
            key=lambda row: row[3],
            reverse=True,
        )
        if cursor is not None:
            cursor_at, _cursor_id = decode_cursor(cursor)
            rows = [r for r in rows if r[3] < cursor_at]
        return [
            SavedExternalAlbum(uuid.uuid4(), "youtube_music", b, t, a, d)
            for b, t, a, d in rows[:limit]
        ]


@pytest.fixture
def provider() -> _Provider:
    return _Provider()


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch) -> _Store:
    fake = _Store()
    monkeypatch.setattr(module, "saved_at_of_external_album", fake.saved_at)
    monkeypatch.setattr(module, "put_external_save", fake.put)
    monkeypatch.setattr(module, "delete_external_save", fake.delete)
    monkeypatch.setattr(module, "list_saved_external_albums", fake.list)
    return fake


def _client(
    provider: _Provider,
    engine: _Engine | None = None,
    *,
    permissions: frozenset[Permission] = frozenset({Permission.LIBRARY_MANAGE_OWN}),
    limit_per_minute: int = 120,
    with_body_limit: bool = False,
) -> httpx.AsyncClient:
    app = FastAPI()
    app.include_router(
        module.build_external_library_router(
            engine or _Engine(),  # type: ignore[arg-type]
            RefreshSessionRateLimiter(limit_per_minute=limit_per_minute),
            provider,  # type: ignore[arg-type]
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
            route_limits={
                library_module.LIBRARY_PATH: library_module.LIBRARY_WRITE_BODY_LIMIT_BYTES
            },
        )
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi), base_url="http://t")


async def test_guardar_nuevo_lee_titulo_y_primer_artista_del_proveedor(
    store: _Store, provider: _Provider
) -> None:
    async with _client(provider) as client:
        response = await client.put(_PATH, params={"browse_id": _BROWSE_ID})
    assert response.status_code == 200
    assert response.json() == {"saved_at": _NOW_TEXT}
    assert provider.calls == [_BROWSE_ID]
    assert store.saved == {(_USER_ID, _BROWSE_ID): ("Disco", "Ana", _NOW)}


async def test_guardar_lo_ya_guardado_devuelve_la_fecha_original_sin_proveedor(
    store: _Store, provider: _Provider
) -> None:
    store.saved[(_USER_ID, _BROWSE_ID)] = ("Antiguo", None, _NOW)
    store.clock = datetime(2027, 1, 1, tzinfo=UTC)
    engine = _Engine()
    async with _client(provider, engine) as client:
        response = await client.put(_PATH, params={"browse_id": _BROWSE_ID})
    assert response.status_code == 200
    assert response.json() == {"saved_at": _NOW_TEXT}
    assert provider.calls == []
    assert engine.transactions == 0


@pytest.mark.parametrize(
    "artists", [(), (ArtistRef("   "),), (ArtistRef("x" * 501),)], ids=["sin", "vacio", "largo"]
)
async def test_artista_ausente_vacio_o_largo_se_guarda_como_null(
    store: _Store, provider: _Provider, artists: tuple[ArtistRef, ...]
) -> None:
    provider.response = FetchedAlbum(
        status=ExternalStatus.OK, album=_album(artists=artists)  # type: ignore[arg-type]
    )
    async with _client(provider) as client:
        response = await client.put(_PATH, params={"browse_id": _BROWSE_ID})
    assert response.status_code == 200
    assert store.saved[(_USER_ID, _BROWSE_ID)][:2] == ("Disco", None)


@pytest.mark.parametrize("method", ["PUT", "DELETE"])
@pytest.mark.parametrize("params", [{}, {"browse_id": "no valido!"}, {"browse_id": "UC" + "a" * 22}])
async def test_browse_id_ausente_o_invalido_es_422_sin_proveedor(
    store: _Store, provider: _Provider, method: str, params: dict[str, str]
) -> None:
    async with _client(provider) as client:
        response = await client.request(method, _PATH, params=params)
    assert response.status_code == 422
    assert response.json()["code"] == "validation_error"
    assert provider.calls == []


async def test_proveedor_limitado_es_429_con_retry_after_y_no_escribe(
    store: _Store, provider: _Provider
) -> None:
    provider.response = FetchedAlbum(status=ExternalStatus.RATE_LIMITED)
    async with _client(provider) as client:
        response = await client.put(_PATH, params={"browse_id": _BROWSE_ID})
    assert response.status_code == 429
    assert response.json()["code"] == "external.rate_limited"
    assert int(response.headers["Retry-After"]) > 0
    assert store.saved == {}


@pytest.mark.parametrize("album", [None, _album(title="   "), _album(title="x" * 501)])
async def test_proveedor_caido_o_titulo_roto_es_503_y_no_escribe(
    store: _Store, provider: _Provider, album: object
) -> None:
    provider.response = FetchedAlbum(
        status=ExternalStatus.UNAVAILABLE if album is None else ExternalStatus.OK,
        album=album,  # type: ignore[arg-type]
    )
    async with _client(provider) as client:
        response = await client.put(_PATH, params={"browse_id": _BROWSE_ID})
    assert response.status_code == 503
    assert response.json()["code"] == "provider_unavailable"
    assert response.json()["detail"] == "No se pudo leer el álbum en el proveedor."
    assert store.saved == {}


async def test_quitar_es_204_e_idempotente(store: _Store, provider: _Provider) -> None:
    store.saved[(_USER_ID, _BROWSE_ID)] = ("Disco", None, _NOW)
    async with _client(provider) as client:
        first = await client.delete(_PATH, params={"browse_id": _BROWSE_ID})
        second = await client.delete(_PATH, params={"browse_id": _BROWSE_ID})
    assert first.status_code == second.status_code == 204
    assert store.saved == {}


async def test_escribir_sin_permiso_es_403(store: _Store, provider: _Provider) -> None:
    async with _client(provider, permissions=frozenset()) as client:
        put = await client.put(_PATH, params={"browse_id": _BROWSE_ID})
        delete = await client.delete(_PATH, params={"browse_id": _BROWSE_ID})
    assert put.status_code == delete.status_code == 403
    assert provider.calls == []


async def test_el_limitador_de_escritura_da_429_rate_limited(
    store: _Store, provider: _Provider
) -> None:
    async with _client(provider, limit_per_minute=1) as client:
        await client.delete(_PATH, params={"browse_id": _BROWSE_ID})
        limited = await client.put(_PATH, params={"browse_id": _BROWSE_ID})
    assert limited.status_code == 429
    assert limited.json()["code"] == "rate_limited"
    assert provider.calls == []


async def test_put_con_cuerpo_es_413(store: _Store, provider: _Provider) -> None:
    async with _client(provider, with_body_limit=True) as client:
        response = await client.put(_PATH, params={"browse_id": _BROWSE_ID}, content=b"x")
    assert response.status_code == 413
    assert provider.calls == []


async def test_listado_forma_cursor_y_solo_lo_propio(store: _Store, provider: _Provider) -> None:
    store.saved[(_USER_ID, "MPREb_new")] = ("Nuevo", "Ana", datetime(2026, 10, 18, tzinfo=UTC))
    store.saved[(_USER_ID, "MPREb_old")] = ("Viejo", None, datetime(2026, 10, 17, tzinfo=UTC))
    store.saved[(uuid.uuid4(), "MPREb_ajeno")] = ("Ajeno", None, datetime(2026, 10, 19, tzinfo=UTC))
    async with _client(provider) as client:
        first = await client.get(_PATH, params={"limit": 1})
        second = await client.get(_PATH, params={"limit": 1, "cursor": first.json()["next_cursor"]})
    assert first.status_code == 200
    assert first.json()["items"] == [
        {
            "saved_at": "2026-10-18T00:00:00.000000Z",
            "album": {
                "provider": "youtube_music",
                "browse_id": "MPREb_new",
                "title": "Nuevo",
                "artist_name": "Ana",
                "artwork": None,
            },
        }
    ]
    assert first.json()["next_cursor"] is not None
    assert [i["album"]["browse_id"] for i in second.json()["items"]] == ["MPREb_old"]
    assert second.json()["items"][0]["album"]["artist_name"] is None
    assert second.json()["next_cursor"] is None


async def test_listado_con_cursor_ilegible_es_422(store: _Store, provider: _Provider) -> None:
    async with _client(provider) as client:
        response = await client.get(_PATH, params={"cursor": "no-es-un-cursor!!"})
    assert response.status_code == 422
