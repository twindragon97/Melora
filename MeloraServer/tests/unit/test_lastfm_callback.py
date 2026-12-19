"""El callback público de Last.fm.

El SQL de `find_live_pending_user` no se ejerce aquí (lo cubre la integración contra `melora_ci`).
"""

from __future__ import annotations

import hashlib
import io
import logging
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from uvicorn.logging import AccessFormatter

from melora.entrypoints.api_entrypoint import (
    _TICKET_REDACTION_FILTER,
    _access_log_config_without_tickets,
)
from melora.interfaces.http.public_endpoints import PUBLIC_ENDPOINTS
from melora.interfaces.http.rate_limit import RateLimitMiddleware, RateLimitRule
from melora.interfaces.http.routes.lastfm_callback import (
    CALLBACK_PATH,
    CALLBACK_RATE_LIMIT_PER_MINUTE,
    build_lastfm_callback_router,
)
from melora.interfaces.http.session_enforcement import find_routes_without_session_guard
from melora.lastfm.link_service import LastFmLinkService
from melora.lastfm.link_store import AttendStatus, LinkSnapshot, PendingRow
from melora.platform.config import LastFmCredentials
from melora.platform.keyring import Keyring
from melora.providers.lastfm_client import LastFmError, LastFmErrorKind, LastFmSession

_TOKEN = "AbCdEf0123456789AbCdEf0123456789"
_SK = "SESSIONKEY-do-not-leak-0123456789"
_USER = uuid.uuid4()
_KEYRING = Keyring(active_version=1, keys_by_version={1: bytes([5]) * 32})
_NOW = datetime(2026, 10, 29, 12, 0, tzinfo=UTC)


class _Gateway:
    def __init__(self) -> None:
        self.session_calls = 0

    def get_token(self) -> str:
        return _TOKEN

    def get_session(self, token: str) -> LastFmSession:
        self.session_calls += 1
        return LastFmSession(session_key=_SK, username="Someone")

    def authorize_url(self, token: str) -> str:
        return f"https://www.last.fm/api/auth/?token={token}"


class _Turn:
    def __init__(self, store: "_Store", status, ct=None, ver=None) -> None:
        self._store = store
        self.status = status
        self.token_ciphertext = ct
        self.token_key_version = ver

    async def take_user_locks(self) -> bool:
        return True

    async def complete(self, username, ciphertext, key_version) -> bool:
        self._store.linked = True
        self._store.pending = None
        return True

    async def fail(self, outcome) -> None:
        self._store.pending = None

    async def postpone(self, seconds) -> None:
        pass


class _Store:
    def __init__(self) -> None:
        self.pending: dict | None = None
        self.token_hash: bytes | None = None
        self.linked = False
        self.lookups: list[bytes] = []
        self.explode = False

    async def load_snapshot(self, user_id, *, pro_required: bool = False) -> LinkSnapshot:
        pending = self.pending
        return LinkSnapshot(
            link=None,
            pending=None
            if pending is None
            else PendingRow(None, _NOW + timedelta(minutes=60), True, pending["ct"], pending["ver"]),
        )

    async def replace_pending(self, user_id, token_hash, ciphertext, key_version) -> bool:
        self.token_hash = token_hash
        self.pending = {"ct": ciphertext, "ver": key_version}
        return True

    async def find_live_pending_user(self, token_hash: bytes):
        self.lookups.append(token_hash)
        if self.explode:
            raise RuntimeError(f"boom {_TOKEN}")
        if self.pending is not None and token_hash == self.token_hash:
            return _USER
        return None

    @asynccontextmanager
    async def attend_pending(self, user_id, session_id):
        if self.pending is None:
            yield _Turn(self, AttendStatus.NO_PENDING)
        else:
            yield _Turn(self, AttendStatus.LOCKED, self.pending["ct"], self.pending["ver"])


class _World:
    def __init__(self, *, configured: bool = True) -> None:
        self.store = _Store()
        self.gateway = _Gateway()
        self.changes: list[tuple[uuid.UUID, str]] = []

        async def on_changed(user_id, hint) -> None:
            self.changes.append((user_id, hint))

        self.service = LastFmLinkService(
            self.store,  # type: ignore[arg-type]
            lambda: _KEYRING,
            lambda: LastFmCredentials(api_key="K", shared_secret="S") if configured else None,
            lambda: "http://x",
            lambda credentials, public_url: self.gateway,
            on_changed,
        )
        app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
        app.include_router(build_lastfm_callback_router(self.service))
        app.add_middleware(
            RateLimitMiddleware,
            rules=(
                RateLimitRule("GET", CALLBACK_PATH, CALLBACK_RATE_LIMIT_PER_MINUTE),
            ),
        )
        self.app = app
        self.client = TestClient(app, raise_server_exceptions=False)

    async def start(self) -> None:
        await self.service.start(_USER, include_missing_settings=False)
        self.changes.clear()

    def get(self, query: str):
        return self.client.get(CALLBACK_PATH + query)


def _signature(response) -> tuple:
    names = ("content-type", "cache-control", "referrer-policy", "content-security-policy")
    return (response.status_code, response.text, *(response.headers.get(name) for name in names))


@pytest.mark.asyncio
async def test_los_cinco_casos_dan_la_misma_pagina_codigo_y_cabeceras() -> None:
    world = _World()
    await world.start()
    world.store.token_hash = hashlib.sha256(_TOKEN.encode()).digest()

    valid = world.get(f"?token={_TOKEN}")
    used = world.get(f"?token={_TOKEN}")
    unknown = world.get("?token=Unknown0123456789")
    absent = world.get("")
    malformed = world.get("?token=" + "no%20vale%22%27;" + "x" * 80)

    reference = _signature(valid)
    assert reference[0] == 200
    assert reference[3] == "no-store"
    assert reference[4] == "no-referrer"
    assert "default-src 'none'" in reference[5]
    assert reference[1].startswith("<!doctype html>")
    for other in (used, unknown, absent, malformed):
        assert _signature(other) == reference


@pytest.mark.asyncio
async def test_un_caducado_y_sin_credenciales_tambien_dan_la_misma_pagina() -> None:
    reference = _signature(_World().get("?token=x"))

    unconfigured = _World(configured=False)
    assert _signature(unconfigured.get(f"?token={_TOKEN}")) == reference

    expired = _World()  # el almacén real no devuelve pendientes caducados: aquí, ninguno
    assert _signature(expired.get(f"?token={_TOKEN}")) == reference


@pytest.mark.asyncio
async def test_el_pendiente_se_consume_una_sola_vez_y_el_dueno_sale_del_hash() -> None:
    world = _World()
    await world.start()

    world.get(f"?token={_TOKEN}")
    world.get(f"?token={_TOKEN}")

    assert world.gateway.session_calls == 1
    assert world.store.linked is True
    assert world.changes == [(_USER, "linked")]
    assert world.store.lookups[0] == hashlib.sha256(_TOKEN.encode()).digest()


@pytest.mark.asyncio
async def test_un_token_con_forma_invalida_no_llega_a_la_base() -> None:
    world = _World()
    await world.start()

    world.get("")
    world.get("?token=")
    world.get("?token=" + "a" * 65)
    world.get("?token=con%20espacio")

    assert world.store.lookups == []
    assert world.gateway.session_calls == 0


@pytest.mark.asyncio
async def test_un_fallo_interno_da_la_misma_pagina_y_el_log_no_lleva_el_token(
    caplog: pytest.LogCaptureFixture,
) -> None:
    world = _World()
    await world.start()
    reference = _signature(_World().get("?token=x"))
    world.store.explode = True

    with caplog.at_level(logging.DEBUG):
        response = world.get(f"?token={_TOKEN}")

    assert _signature(response) == reference
    assert _TOKEN not in _server_log(caplog)
    assert "RuntimeError" in caplog.text


@pytest.mark.asyncio
async def test_last_fm_no_disponible_no_cambia_la_respuesta_y_conserva_el_pendiente() -> None:
    world = _World()
    await world.start()

    def unavailable(token: str):
        raise LastFmError(LastFmErrorKind.UNAVAILABLE, None)

    world.gateway.get_session = unavailable  # type: ignore[method-assign]
    reference = _signature(_World().get("?token=x"))

    assert _signature(world.get(f"?token={_TOKEN}")) == reference
    assert world.store.pending is not None
    assert world.changes == []


@pytest.mark.asyncio
async def test_ni_el_servicio_ni_la_ruta_registran_el_token_ni_la_sk(
    caplog: pytest.LogCaptureFixture,
) -> None:
    world = _World()
    await world.start()

    with caplog.at_level(logging.DEBUG):
        world.get(f"?token={_TOKEN}")
        world.get(f"?token={_TOKEN}")

    assert _TOKEN not in _server_log(caplog)
    assert _SK not in _server_log(caplog)


def test_la_peticion_21_por_ip_se_limita() -> None:
    world = _World()

    statuses = [world.get("?token=x").status_code for _ in range(CALLBACK_RATE_LIMIT_PER_MINUTE + 1)]

    assert statuses[:-1] == [200] * CALLBACK_RATE_LIMIT_PER_MINUTE
    assert statuses[-1] == 429


def test_la_ruta_no_exige_sesion_y_es_publica_solo_ella() -> None:
    world = _World()

    assert world.get(f"?token={_TOKEN}").status_code == 200  # sin Authorization
    assert ("GET", CALLBACK_PATH) in PUBLIC_ENDPOINTS
    assert find_routes_without_session_guard(world.app) == []

    other = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
    router = build_lastfm_callback_router(world.service)
    other.include_router(router, prefix="/otro")
    assert [v.path for v in find_routes_without_session_guard(other)] == ["/otro" + CALLBACK_PATH]


def _access_log_output(request_path: str) -> str:
    """Pasa una línea por el manejador de acceso con la configuración y el formato reales de Uvicorn."""
    config = _access_log_config_without_tickets()
    assert config["handlers"]["access"]["filters"] == [_TICKET_REDACTION_FILTER]
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(AccessFormatter(fmt=config["formatters"]["access"]["fmt"], use_colors=False))
    handler.addFilter(config["filters"][_TICKET_REDACTION_FILTER]["()"]())
    logger = logging.Logger("uvicorn.access.test")
    logger.addHandler(handler)
    logger.info('%s - "%s %s HTTP/%s" %d', "10.0.0.7:51000", "GET", request_path, "1.1", 200)
    return stream.getvalue()


def test_el_access_log_de_uvicorn_no_escribe_la_query_del_callback() -> None:
    line = _access_log_output(f"{CALLBACK_PATH}?token={_TOKEN}")

    assert _TOKEN not in line
    assert "token" not in line
    assert f"GET {CALLBACK_PATH}?<redactado> HTTP/1.1" in line


def _server_log(caplog: pytest.LogCaptureFixture) -> str:
    # `httpx` es el cliente de la prueba (registra la URL que pide); lo que importa es lo del servidor.
    return "\n".join(r.getMessage() for r in caplog.records if r.name != "httpx")
