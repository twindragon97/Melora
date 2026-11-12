"""M24b S1: `GET /api/v1/server/stats` a nivel de ruta (sin base)."""

from __future__ import annotations

import importlib.metadata
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.exc import OperationalError

from melora.catalog.library_counts import LibraryCounts
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.response_headers import ResponseHeadersMiddleware
from melora.interfaces.http.routes import server_stats as module

NOW = datetime(2026, 11, 12, 9, 30, 0, tzinfo=timezone.utc)
PATH = "/api/v1/server/stats"
MEDIA_ROOT = Path("/ruta/de/medios/configurada")
SESSION = AuthenticatedSession(
    user_id=uuid.uuid4(), session_id=uuid.uuid4(), role="listener", remember_device=False
)


class _Engine:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail

    @asynccontextmanager
    async def connect(self):  # type: ignore[no-untyped-def]
        if self.fail:
            raise OperationalError("x", {}, Exception("down"))
        yield object()


@pytest.fixture(autouse=True)
def counts(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_counts(connection):  # type: ignore[no-untyped-def]
        return LibraryCounts(track_count=12480, album_count=186)

    monkeypatch.setattr(module, "read_library_counts", fake_counts)


def _client(
    *, engine: _Engine | None = None, disk_usage=lambda path: (1000, 400, 600), authenticated: bool = True
) -> httpx.AsyncClient:
    app = FastAPI()
    app.include_router(
        module.build_server_stats_router(
            engine or _Engine(),  # type: ignore[arg-type]
            MEDIA_ROOT,
            disk_usage=disk_usage,
            now=lambda: NOW,
        )
    )
    if authenticated:
        app.dependency_overrides[require_session] = lambda: SESSION
    install_error_handlers(app)
    app.add_middleware(ResponseHeadersMiddleware)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


async def test_un_oyente_recibe_200_con_la_forma_exacta() -> None:
    async with _client() as client:
        response = await client.get(PATH)

    assert response.status_code == 200
    body = response.json()
    assert list(body) == ["server_version", "track_count", "album_count", "disk"]
    assert body["track_count"] == 12480 and body["album_count"] == 186
    assert list(body["disk"]) == ["free_bytes", "total_bytes", "measured_at"]
    assert body["disk"]["free_bytes"] == 600 and body["disk"]["total_bytes"] == 1000
    assert datetime.fromisoformat(body["disk"]["measured_at"].replace("Z", "+00:00")) == NOW


async def test_server_version_es_la_de_los_metadatos_del_paquete(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: list[str] = []

    def fake_version(name: str) -> str:
        asked.append(name)
        return "9.8.7"

    monkeypatch.setattr(importlib.metadata, "version", fake_version)
    async with _client() as client:
        response = await client.get(PATH)

    assert asked == ["melora-server"]
    assert response.json()["server_version"] == "9.8.7"


def test_el_nombre_del_paquete_es_el_de_pyproject() -> None:
    pyproject = Path(__file__).resolve().parents[2] / "pyproject.toml"
    assert f'name = "{module.PACKAGE_NAME}"' in pyproject.read_text(encoding="utf-8")


async def test_si_falla_el_disco_responde_200_con_disk_null() -> None:
    def failing(path: Path) -> tuple[int, int, int]:
        raise FileNotFoundError(str(path))

    async with _client(disk_usage=failing) as client:
        response = await client.get(PATH)

    assert response.status_code == 200
    body = response.json()
    assert body["disk"] is None
    assert body["track_count"] == 12480


async def test_sin_sesion_responde_401() -> None:
    async with _client(authenticated=False) as client:
        response = await client.get(PATH)

    assert response.status_code == 401


async def test_el_200_y_el_401_van_no_store() -> None:
    async with _client() as client:
        ok = await client.get(PATH)
    async with _client(authenticated=False) as client:
        unauthenticated = await client.get(PATH)

    assert (ok.status_code, unauthenticated.status_code) == (200, 401)
    assert ok.headers["cache-control"] == "no-store"
    assert unauthenticated.headers["cache-control"] == "no-store"


async def test_con_la_base_caida_responde_503() -> None:
    async with _client(engine=_Engine(fail=True)) as client:
        response = await client.get(PATH)

    assert response.status_code == 503
    assert response.json()["code"] == "unavailable"
    assert "track_count" not in response.json()
