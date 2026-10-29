"""`routes/external_library.py` (M10 S19 prima, D-257 S3b) sin base: albumes externos guardados."""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI

from melora.catalog.album_import import AlbumNotImportableError, AlbumProviderUnavailableError
from melora.identity.permission_store import EffectivePermissions
from melora.identity.permissions import Permission
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.external_search import ExternalStatus, FetchedAlbum
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
from melora.interfaces.http.request_body_limit import RequestBodyLimitMiddleware
from melora.interfaces.http import external_album_saver as saver_module
from melora.interfaces.http.routes import external_library as module
from melora.interfaces.http.routes import library as library_module
from melora.library.external_album_save import AlbumImportDailyCapReachedError, SaveResult
from melora.platform.errors import DatabaseUnavailableError

_USER_ID = uuid.uuid4()
_SESSION = AuthenticatedSession(
    user_id=_USER_ID, session_id=uuid.uuid4(), role="listener", remember_device=False
)
_PATH = "/api/v1/me/library/external-albums"
_BROWSE_ID = "MPREb_" + "a" * 11
_ALBUM_ID = uuid.uuid4()
_NOW = datetime(2026, 10, 16, 12, 0, 0, tzinfo=UTC)
_NOW_TEXT = "2026-10-16T12:00:00.000000Z"
_CAN_CREATE = frozenset({Permission.LIBRARY_MANAGE_OWN, Permission.DOWNLOADS_REQUEST})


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


class _Provider:
    def __init__(self) -> None:
        self.response = FetchedAlbum(
            status=ExternalStatus.OK,
            album=SimpleNamespace(title="Disco", artists=(), images=()),  # type: ignore[arg-type]
        )
        self.calls: list[str] = []

    async def fetch_album(self, *, user_id, browse_id):  # type: ignore[no-untyped-def]
        self.calls.append(browse_id)
        return self.response


class _Store:
    """Dobles de las funciones de almacenamiento que importa la ruta."""

    def __init__(self) -> None:
        self.copies: dict[str, uuid.UUID] = {}
        self.saved_albums: set[tuple[uuid.UUID, uuid.UUID]] = set()
        self.clock = _NOW
        self.plan_error: Exception | None = None
        self.import_error: Exception | None = None
        self.import_calls: list[dict[str, object]] = []
        self.plan_calls: list[bool] = []
        self.recent_imports = 0

    async def count_recent(self, connection, user_id):  # type: ignore[no-untyped-def]
        assert user_id == _USER_ID
        return self.recent_imports

    async def find(self, connection, browse_id):  # type: ignore[no-untyped-def]
        return self.copies.get(browse_id)

    async def save_existing(self, engine, *, user_id, album_id):  # type: ignore[no-untyped-def]
        self.saved_albums.add((user_id, album_id))
        return SaveResult(album_id=album_id, saved_at=self.clock)

    def plan(self, album, *, audio_versions_resolved):  # type: ignore[no-untyped-def]
        self.plan_calls.append(audio_versions_resolved)
        if self.plan_error is not None:
            raise self.plan_error
        return SimpleNamespace(browse_id=_BROWSE_ID)

    async def import_and_save(self, engine, **kwargs):  # type: ignore[no-untyped-def]
        self.import_calls.append(kwargs)
        if self.import_error is not None:
            raise self.import_error
        self.copies[_BROWSE_ID] = _ALBUM_ID
        self.saved_albums.add((kwargs["user_id"], _ALBUM_ID))
        return SaveResult(album_id=_ALBUM_ID, saved_at=self.clock)

    async def delete_saved_album(self, connection, user_id, album_id):  # type: ignore[no-untyped-def]
        self.saved_albums.discard((user_id, album_id))


@pytest.fixture
def provider() -> _Provider:
    return _Provider()


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch) -> _Store:
    fake = _Store()
    monkeypatch.setattr(module, "find_imported_album", fake.find)
    monkeypatch.setattr(saver_module, "find_imported_album", fake.find)
    monkeypatch.setattr(saver_module, "count_recent_imports", fake.count_recent)
    monkeypatch.setattr(saver_module, "save_existing", fake.save_existing)
    monkeypatch.setattr(saver_module, "plan_album_import", fake.plan)
    monkeypatch.setattr(saver_module, "import_and_save", fake.import_and_save)
    monkeypatch.setattr(module, "delete_saved_album", fake.delete_saved_album)
    return fake


def _client(
    provider: _Provider,
    engine: _Engine | None = None,
    *,
    permissions: frozenset[Permission] = _CAN_CREATE,
    limit_per_minute: int = 120,
    with_body_limit: bool = False,
    daily_cap: int = 7,
) -> httpx.AsyncClient:
    app = FastAPI()
    app.include_router(
        module.build_external_library_router(
            engine or _Engine(),  # type: ignore[arg-type]
            RefreshSessionRateLimiter(limit_per_minute=limit_per_minute),
            provider,  # type: ignore[arg-type]
            album_import_daily_cap=daily_cap,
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


async def test_guardar_nuevo_importa_con_tope_y_bloqueo_y_devuelve_los_dos_campos(
    store: _Store, provider: _Provider
) -> None:
    async with _client(provider) as client:
        response = await client.put(_PATH, params={"browse_id": _BROWSE_ID})
    assert response.status_code == 200
    assert response.json() == {"saved_at": _NOW_TEXT, "album_id": str(_ALBUM_ID)}
    assert provider.calls == [_BROWSE_ID]
    assert store.plan_calls == [True]
    (call,) = store.import_calls
    assert call["user_id"] == _USER_ID
    assert call["session_id"] == _SESSION.session_id
    assert call["daily_cap"] == 7
    assert call["lock_timeout_ms"] == saver_module.ALBUM_IMPORT_LOCK_TIMEOUT_MS == 5000
    assert (_USER_ID, _ALBUM_ID) in store.saved_albums


async def test_copia_existente_no_llama_al_proveedor_ni_exige_downloads_request(
    store: _Store, provider: _Provider
) -> None:
    store.copies[_BROWSE_ID] = _ALBUM_ID
    async with _client(provider, permissions=frozenset({Permission.LIBRARY_MANAGE_OWN})) as client:
        response = await client.put(_PATH, params={"browse_id": _BROWSE_ID})
    assert response.status_code == 200
    assert response.json() == {"saved_at": _NOW_TEXT, "album_id": str(_ALBUM_ID)}
    assert provider.calls == []
    assert store.import_calls == []
    assert (_USER_ID, _ALBUM_ID) in store.saved_albums


async def test_crear_copia_sin_downloads_request_es_403_sin_proveedor(
    store: _Store, provider: _Provider
) -> None:
    async with _client(provider, permissions=frozenset({Permission.LIBRARY_MANAGE_OWN})) as client:
        response = await client.put(_PATH, params={"browse_id": _BROWSE_ID})
    assert response.status_code == 403
    assert response.json()["code"] == "auth.permission_denied"
    assert provider.calls == []
    assert store.import_calls == []


async def test_proveedor_limitado_es_429_con_retry_after_y_no_escribe(
    store: _Store, provider: _Provider
) -> None:
    provider.response = FetchedAlbum(status=ExternalStatus.RATE_LIMITED)
    async with _client(provider) as client:
        response = await client.put(_PATH, params={"browse_id": _BROWSE_ID})
    assert response.status_code == 429
    assert response.json()["code"] == "external.rate_limited"
    assert int(response.headers["Retry-After"]) > 0
    assert store.import_calls == []


async def test_proveedor_caido_es_503_y_no_escribe(store: _Store, provider: _Provider) -> None:
    provider.response = FetchedAlbum(status=ExternalStatus.UNAVAILABLE)
    async with _client(provider) as client:
        response = await client.put(_PATH, params={"browse_id": _BROWSE_ID})
    assert response.status_code == 503
    assert response.json()["code"] == "provider_unavailable"
    assert store.import_calls == []


async def test_album_inexistente_es_404_y_no_escribe(store: _Store, provider: _Provider) -> None:
    provider.response = FetchedAlbum(status=ExternalStatus.NOT_FOUND)
    async with _client(provider) as client:
        response = await client.put(_PATH, params={"browse_id": _BROWSE_ID})
    assert response.status_code == 404
    assert store.import_calls == []


async def test_album_no_importable_es_422_con_su_codigo(
    store: _Store, provider: _Provider
) -> None:
    store.plan_error = AlbumNotImportableError()
    async with _client(provider) as client:
        response = await client.put(_PATH, params={"browse_id": _BROWSE_ID})
    assert response.status_code == 422
    assert response.json()["code"] == "library.album_not_importable"
    assert store.import_calls == []


async def test_sustitucion_fallida_con_omv_es_503(store: _Store, provider: _Provider) -> None:
    provider.response = FetchedAlbum(
        status=ExternalStatus.OK,
        album=SimpleNamespace(title="Disco", artists=(), images=()),  # type: ignore[arg-type]
        audio_versions_resolved=False,
    )
    store.plan_error = AlbumProviderUnavailableError()
    async with _client(provider) as client:
        response = await client.put(_PATH, params={"browse_id": _BROWSE_ID})
    assert response.status_code == 503
    assert response.json()["code"] == "provider_unavailable"
    assert store.plan_calls == [False]
    assert store.import_calls == []


async def test_tope_diario_es_429_con_su_codigo_y_el_limite(
    store: _Store, provider: _Provider
) -> None:
    store.import_error = AlbumImportDailyCapReachedError(limit=7)
    async with _client(provider) as client:
        response = await client.put(_PATH, params={"browse_id": _BROWSE_ID})
    assert response.status_code == 429
    assert response.json()["code"] == "catalog.album_import_daily_cap"
    assert response.json()["limit"] == 7


async def test_precomprobacion_en_el_tope_da_429_sin_proveedor_ni_importar(
    store: _Store, provider: _Provider
) -> None:
    store.recent_imports = 7
    async with _client(provider) as client:
        response = await client.put(_PATH, params={"browse_id": _BROWSE_ID})
    assert response.status_code == 429
    assert response.json()["code"] == "catalog.album_import_daily_cap"
    assert response.json()["limit"] == 7
    assert provider.calls == []
    assert store.import_calls == []


async def test_precomprobacion_por_debajo_del_tope_continua(
    store: _Store, provider: _Provider
) -> None:
    store.recent_imports = 6
    async with _client(provider) as client:
        response = await client.put(_PATH, params={"browse_id": _BROWSE_ID})
    assert response.status_code == 200
    assert provider.calls == [_BROWSE_ID]
    assert len(store.import_calls) == 1


async def test_en_el_tope_pero_con_copia_existente_guarda_sin_precomprobar(
    store: _Store, provider: _Provider
) -> None:
    store.recent_imports = 7
    store.copies[_BROWSE_ID] = _ALBUM_ID
    async with _client(provider) as client:
        response = await client.put(_PATH, params={"browse_id": _BROWSE_ID})
    assert response.status_code == 200
    assert provider.calls == []


async def test_base_no_disponible_al_importar_es_503(store: _Store, provider: _Provider) -> None:
    store.import_error = DatabaseUnavailableError()
    async with _client(provider) as client:
        response = await client.put(_PATH, params={"browse_id": _BROWSE_ID})
    assert response.status_code == 503
    assert response.json()["code"] == "unavailable"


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


async def test_quitar_borra_el_guardado_pero_no_la_copia(
    store: _Store, provider: _Provider
) -> None:
    store.copies[_BROWSE_ID] = _ALBUM_ID
    store.saved_albums.add((_USER_ID, _ALBUM_ID))
    store.saved_albums.add((uuid.uuid4(), _ALBUM_ID))
    engine = _Engine()
    async with _client(provider, engine) as client:
        response = await client.delete(_PATH, params={"browse_id": _BROWSE_ID})
    assert response.status_code == 204
    assert engine.transactions == 1
    assert (_USER_ID, _ALBUM_ID) not in store.saved_albums
    assert len(store.saved_albums) == 1  # el de otro usuario sigue
    assert store.copies == {_BROWSE_ID: _ALBUM_ID}
    assert provider.calls == []


async def test_quitar_sin_nada_que_borrar_es_204_e_idempotente(
    store: _Store, provider: _Provider
) -> None:
    async with _client(provider) as client:
        first = await client.delete(_PATH, params={"browse_id": _BROWSE_ID})
        second = await client.delete(_PATH, params={"browse_id": _BROWSE_ID})
    assert first.status_code == second.status_code == 204


async def test_escribir_sin_library_manage_own_es_403(store: _Store, provider: _Provider) -> None:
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


async def test_ya_no_hay_listado_de_albumes_externos(store: _Store, provider: _Provider) -> None:
    """La Biblioteca lista los albumes guardados por la vista unica (L-S1): el GET se retiro."""
    async with _client(provider) as client:
        response = await client.get(_PATH)
    assert response.status_code == 405
