"""M24a-1a S6: alarma de salud del diario (sin base: el engine es un doble)."""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI

from melora.identity.permission_store import EffectivePermissions
from melora.identity.permissions import ROLE_PACKAGES, Role
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.routes import health
from melora.interfaces.http.routes.admin_status import build_admin_status_router
from melora.platform.security_journal import health as journal_health
from melora.platform.security_journal.health import JournalHealth, read_journal_health

NOW = datetime(2026, 11, 6, 12, 0, 0, tzinfo=timezone.utc)
PATH = "/api/v1/admin/status/security-journal"


class FakeEngine:
    def __init__(self, pending_lines: int, oldest_at: datetime | None) -> None:
        self._row = SimpleNamespace(pending_lines=pending_lines, oldest_at=oldest_at)

    @asynccontextmanager
    async def connect(self):
        row = self._row

        class Connection:
            async def execute(self, _statement):
                return SimpleNamespace(one=lambda: row)

            async def rollback(self) -> None:
                pass

        yield Connection()


def _preflight(monkeypatch: pytest.MonkeyPatch, failure: Exception | None) -> None:
    monkeypatch.setattr(journal_health, "preflight", lambda _klass, **_kw: failure)


async def _read(pending: int, age_seconds: int | None, **kw) -> JournalHealth:
    oldest = None if age_seconds is None else NOW - timedelta(seconds=age_seconds)
    return await read_journal_health(FakeEngine(pending, oldest), Path("j"), object(), now=NOW, **kw)


async def test_sin_pendientes_y_escribible_no_hay_alarma(monkeypatch: pytest.MonkeyPatch) -> None:
    _preflight(monkeypatch, None)
    result = await _read(0, None)
    assert not result.is_alarm_active
    assert result.oldest_pending_age_seconds is None


async def test_con_pendientes_antiguas_la_alarma_esta_activa(monkeypatch: pytest.MonkeyPatch) -> None:
    _preflight(monkeypatch, None)
    result = await _read(3, 600)
    assert result.is_alarm_active
    assert result.pending_lines == 3
    assert result.oldest_pending_age_seconds == 600


async def test_una_pendiente_recien_confirmada_no_alarma(monkeypatch: pytest.MonkeyPatch) -> None:
    _preflight(monkeypatch, None)
    assert not (await _read(1, 2)).is_alarm_active


async def test_con_preflight_fallido_la_alarma_esta_activa(monkeypatch: pytest.MonkeyPatch) -> None:
    _preflight(monkeypatch, RuntimeError("diario no escribible"))
    result = await _read(0, None)
    assert result.is_alarm_active
    assert not result.is_writable


def _app(read_health) -> FastAPI:
    app = FastAPI()
    app.include_router(build_admin_status_router(Path("/m"), read_journal_health=read_health))
    app.include_router(health.router)
    app.state.permission_store = SimpleNamespace(
        load=lambda *_a: _permissions()
    )
    session = AuthenticatedSession(
        user_id=uuid.UUID(int=1),
        session_id=uuid.UUID(int=7),
        role=Role.ADMIN.value,
        remember_device=False,
        access_token_expires_at=NOW + timedelta(hours=1),
    )
    app.dependency_overrides[require_session] = lambda: session
    install_error_handlers(app)
    return app


async def _permissions() -> EffectivePermissions:
    return EffectivePermissions(permissions=ROLE_PACKAGES[Role.ADMIN], version=1)


async def _get(app: FastAPI, path: str) -> httpx.Response:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        return await client.get(path)


async def test_el_estado_de_admin_expone_solo_cuentas_y_booleanos() -> None:
    async def read_health() -> JournalHealth:
        return JournalHealth(2, 400, False, True)

    response = await _get(_app(read_health), PATH)

    assert response.status_code == 200
    assert response.json() == {
        "alarm": True,
        "pending_lines": 2,
        "oldest_pending_age_seconds": 400,
        "is_writable": False,
    }


async def test_un_fallo_al_leer_responde_503_sin_el_mensaje() -> None:
    async def read_health() -> JournalHealth:
        raise OSError("/data/instance/secreto")

    response = await _get(_app(read_health), PATH)

    assert response.status_code == 503
    assert "secreto" not in response.text


async def test_healthz_publico_no_lleva_detalles_ni_cambia_con_la_alarma() -> None:
    async def read_health() -> JournalHealth:
        return JournalHealth(9, 9999, False, True)

    response = await _get(_app(read_health), "/healthz")

    assert response.status_code == 200
    assert response.content == b""
