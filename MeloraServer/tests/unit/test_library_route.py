"""`routes/library.py` (M10 S5) sin base: composición HTTP de `PUT`/`DELETE` de likes."""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime

import httpx
import pytest
from fastapi import FastAPI

from melora.identity.permission_store import EffectivePermissions
from melora.identity.permissions import Permission
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
from melora.interfaces.http.request_body_limit import RequestBodyLimitMiddleware
from melora.interfaces.http.routes import library as module

_USER_ID = uuid.uuid4()
_SESSION = AuthenticatedSession(
    user_id=_USER_ID, session_id=uuid.uuid4(), role="listener", remember_device=False
)
_PATH = "/api/v1/me/library/tracks"
_TRACK_ID = uuid.uuid4()
_LIKED_AT = datetime(2026, 10, 16, 12, 0, 0, tzinfo=UTC)
_LIKED_AT_TEXT = "2026-10-16T12:00:00.000000Z"


class _Engine:
    def __init__(self) -> None:
        self.transactions = 0

    @asynccontextmanager
    async def begin(self):  # type: ignore[no-untyped-def]
        self.transactions += 1
        yield object()


class _PermissionStore:
    def __init__(self, permissions: frozenset[Permission]) -> None:
        self._permissions = permissions

    async def load(self, user_id, role):  # type: ignore[no-untyped-def]
        return EffectivePermissions(permissions=self._permissions, version=1)


class _Likes:
    """Imita el contrato de `like_store`: la fecha original se conserva al repetir."""

    def __init__(self) -> None:
        self.liked: dict[tuple[uuid.UUID, uuid.UUID], datetime] = {}
        self.addable: set[uuid.UUID] = {_TRACK_ID}
        self.addable_checks: list[tuple[uuid.UUID, uuid.UUID]] = []
        self.clock = _LIKED_AT
        self.loves: list[tuple[uuid.UUID, uuid.UUID]] = []
        self.unloves: list[tuple[uuid.UUID, uuid.UUID]] = []

    async def enqueue_love(self, connection, user_id, track_id):  # type: ignore[no-untyped-def]
        self.loves.append((user_id, track_id))
        return True

    async def enqueue_unlove(self, connection, user_id, track_id):  # type: ignore[no-untyped-def]
        self.unloves.append((user_id, track_id))
        return True

    async def is_addable(self, connection, user_id, track_id):  # type: ignore[no-untyped-def]
        self.addable_checks.append((user_id, track_id))
        return track_id in self.addable or (user_id, track_id) in self.liked

    async def put(self, connection, user_id, track_id):  # type: ignore[no-untyped-def]
        changed = (user_id, track_id) not in self.liked
        return self.liked.setdefault((user_id, track_id), self.clock), changed

    async def delete(self, connection, user_id, track_id):  # type: ignore[no-untyped-def]
        return self.liked.pop((user_id, track_id), None) is not None


@pytest.fixture
def likes(monkeypatch: pytest.MonkeyPatch) -> _Likes:
    fake = _Likes()
    monkeypatch.setattr(module, "is_track_addable_by_user", fake.is_addable)
    monkeypatch.setattr(module, "put_like", fake.put)
    monkeypatch.setattr(module, "delete_like", fake.delete)
    monkeypatch.setattr(module, "enqueue_love", fake.enqueue_love)
    monkeypatch.setattr(module, "enqueue_unlove", fake.enqueue_unlove)

    async def no_merge(connection, track_id):  # type: ignore[no-untyped-def]
        return track_id

    # La resolución del salto va contra la base: la cubre `test_merged_track_library_routes.py`.
    monkeypatch.setattr(module, "resolve_live_track_id", no_merge)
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


async def test_put_da_like_y_devuelve_la_fecha(likes: _Likes) -> None:
    engine = _Engine()
    async with _client(engine) as client:
        response = await client.put(_PATH, params={"id": str(_TRACK_ID)})
    assert response.status_code == 200
    assert response.json() == {"liked_at": _LIKED_AT_TEXT}
    assert likes.liked == {(_USER_ID, _TRACK_ID): _LIKED_AT}
    assert engine.transactions == 1


async def test_put_repetido_devuelve_la_misma_fecha_original(likes: _Likes) -> None:
    async with _client() as client:
        first = await client.put(_PATH, params={"id": str(_TRACK_ID)})
        likes.clock = datetime(2027, 1, 1, tzinfo=UTC)
        second = await client.put(_PATH, params={"id": str(_TRACK_ID)})
    assert second.status_code == 200
    assert second.json() == first.json() == {"liked_at": _LIKED_AT_TEXT}


async def test_solo_encola_si_el_like_o_el_unlike_cambio(likes: _Likes) -> None:
    async with _client() as client:
        await client.put(_PATH, params={"id": str(_TRACK_ID)})
        await client.put(_PATH, params={"id": str(_TRACK_ID)})
        await client.delete(_PATH, params={"id": str(_TRACK_ID)})
        await client.delete(_PATH, params={"id": str(_TRACK_ID)})
    assert likes.loves == [(_USER_ID, _TRACK_ID)]
    assert likes.unloves == [(_USER_ID, _TRACK_ID)]


async def test_el_id_y_el_usuario_salen_de_la_query_y_la_sesion(likes: _Likes) -> None:
    async with _client() as client:
        await client.put(_PATH, params={"id": str(_TRACK_ID), "user_id": str(uuid.uuid4())})
    assert likes.addable_checks == [(_USER_ID, _TRACK_ID)]


async def test_el_id_en_la_ruta_no_es_una_forma_valida(likes: _Likes) -> None:
    async with _client() as client:
        response = await client.put(f"{_PATH}/{_TRACK_ID}")
    assert response.status_code in (404, 405)
    assert likes.liked == {}


@pytest.mark.parametrize("params", [{}, {"id": "no-es-un-uuid"}])
@pytest.mark.parametrize("method", ["PUT", "DELETE"])
async def test_id_ausente_o_mal_formado_es_validation_error(
    likes: _Likes, method: str, params: dict[str, str]
) -> None:
    async with _client() as client:
        response = await client.request(method, _PATH, params=params)
    assert response.status_code == 422
    assert response.json()["code"] == "validation_error"
    assert likes.addable_checks == []


@pytest.mark.parametrize("method", ["PUT", "DELETE"])
async def test_sin_permiso_403_y_no_toca_nada(likes: _Likes, method: str) -> None:
    async with _client(permissions=frozenset()) as client:
        response = await client.request(method, _PATH, params={"id": str(_TRACK_ID)})
    assert response.status_code == 403
    assert response.json()["code"] == "auth.permission_denied"
    assert likes.addable_checks == []
    assert likes.liked == {}


async def test_pista_inexistente_y_no_anadible_dan_el_mismo_404(likes: _Likes) -> None:
    # Para el doble ambas son «no añadible»; lo que importa es que la ruta no
    # las distingue ni en código ni en cuerpo.
    async with _client() as client:
        first = await client.put(_PATH, params={"id": str(uuid.uuid4())})
        second = await client.put(_PATH, params={"id": str(uuid.uuid4())})
    assert first.status_code == second.status_code == 404
    assert first.json()["code"] == "library.track_not_found"
    assert first.json() == second.json()
    assert likes.liked == {}


async def test_put_de_un_like_existente_que_dejo_de_verse_sigue_siendo_200(likes: _Likes) -> None:
    hidden = uuid.uuid4()
    likes.liked[(_USER_ID, hidden)] = _LIKED_AT
    async with _client() as client:
        response = await client.put(_PATH, params={"id": str(hidden)})
    assert response.status_code == 200
    assert response.json() == {"liked_at": _LIKED_AT_TEXT}


async def test_delete_quita_el_like_y_es_204(likes: _Likes) -> None:
    likes.liked[(_USER_ID, _TRACK_ID)] = _LIKED_AT
    async with _client() as client:
        response = await client.delete(_PATH, params={"id": str(_TRACK_ID)})
    assert response.status_code == 204
    assert response.content == b""
    assert likes.liked == {}


async def test_delete_de_algo_ausente_es_204_sin_comprobar_visibilidad(likes: _Likes) -> None:
    async with _client() as client:
        response = await client.delete(_PATH, params={"id": str(uuid.uuid4())})
    assert response.status_code == 204
    assert likes.addable_checks == []


@pytest.mark.parametrize("method", ["PUT", "DELETE"])
async def test_limitador_de_escritura_429_con_retry_after(likes: _Likes, method: str) -> None:
    async with _client(limit_per_minute=1) as client:
        ok = await client.request(method, _PATH, params={"id": str(_TRACK_ID)})
        limited = await client.request(method, _PATH, params={"id": str(_TRACK_ID)})
    assert ok.status_code in (200, 204)
    assert limited.status_code == 429
    assert limited.json()["code"] == "rate_limited"
    assert int(limited.headers["retry-after"]) >= 1


async def test_un_cuerpo_no_vacio_se_rechaza_con_413_sin_escribir(likes: _Likes) -> None:
    async with _client(with_body_limit=True) as client:
        response = await client.put(_PATH, params={"id": str(_TRACK_ID)}, content=b"{}")
    assert response.status_code == 413
    assert likes.liked == {}


async def test_put_sin_cuerpo_pasa_el_limite_de_cuerpo(likes: _Likes) -> None:
    async with _client(with_body_limit=True) as client:
        response = await client.put(_PATH, params={"id": str(_TRACK_ID)})
    assert response.status_code == 200
