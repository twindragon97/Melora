"""`GET /me/library/summary` (M10 S11) sin base: seis contadores, una conexión."""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.exc import OperationalError

from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
from melora.interfaces.http.routes import library as module

_USER_ID = uuid.uuid4()
_SESSION = AuthenticatedSession(
    user_id=_USER_ID, session_id=uuid.uuid4(), role="listener", remember_device=False
)
_SUMMARY = "/api/v1/me/library/summary"


class _Engine:
    def __init__(self) -> None:
        self.connections = 0

    @asynccontextmanager
    async def connect(self):  # type: ignore[no-untyped-def]
        self.connections += 1
        yield object()


class _PermissionStore:
    async def load(self, user_id, role):  # type: ignore[no-untyped-def]
        raise AssertionError("el resumen es solo de sesión: no consulta permisos")


def _counter(value: int, asked_for: list[uuid.UUID]):  # type: ignore[no-untyped-def]
    async def count(connection, user_id):  # type: ignore[no-untyped-def]
        asked_for.append(user_id)
        return value

    return count


@pytest.fixture
def asked_for(monkeypatch: pytest.MonkeyPatch) -> list[uuid.UUID]:
    asked: list[uuid.UUID] = []
    monkeypatch.setattr(module, "count_liked_tracks", _counter(12, asked))
    monkeypatch.setattr(module, "count_live_playlists", _counter(3, asked))
    monkeypatch.setattr(module, "count_saved_albums", _counter(5, asked))
    monkeypatch.setattr(module, "count_followed_artists", _counter(2, asked))
    monkeypatch.setattr(module, "count_external_follow_identities", _counter(4, asked))
    monkeypatch.setattr(module, "count_saved_external_albums", _counter(6, asked))
    return asked


def _client(engine: _Engine) -> httpx.AsyncClient:
    app = FastAPI()
    app.include_router(
        module.build_library_router(
            engine,  # type: ignore[arg-type]
            RefreshSessionRateLimiter(limit_per_minute=120),
            _PermissionStore(),  # type: ignore[arg-type]
        )
    )
    app.dependency_overrides[require_session] = lambda: _SESSION
    install_error_handlers(app)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


async def test_el_resumen_trae_los_cuatro_contadores_del_solicitante(
    asked_for: list[uuid.UUID],
) -> None:
    async with _client(_Engine()) as client:
        response = await client.get(_SUMMARY)
    assert response.status_code == 200
    assert response.json() == {
        "liked_tracks": 12,
        "playlists": 3,
        "saved_albums": 5,
        "followed_artists": 2,
        "followed_external_artists": 4,
        "saved_external_albums": 6,
    }
    assert asked_for == [_USER_ID] * 6


async def test_el_resumen_usa_una_sola_conexion(asked_for: list[uuid.UUID]) -> None:
    engine = _Engine()
    async with _client(engine) as client:
        await client.get(_SUMMARY)
    assert engine.connections == 1


async def test_base_caida_da_503(monkeypatch: pytest.MonkeyPatch) -> None:
    async def failing(connection, user_id):  # type: ignore[no-untyped-def]
        raise OperationalError("SELECT", {}, OSError("caída"))

    monkeypatch.setattr(module, "count_liked_tracks", failing)
    async with _client(_Engine()) as client:
        response = await client.get(_SUMMARY)
    assert response.status_code == 503

