"""`POST /api/v1/admin/providers/{id}/test` con adaptadores falsos (sin red ni base)."""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi import FastAPI

from melora.identity.permission_store import EffectivePermissions
from melora.identity.permissions import ROLE_PACKAGES, Permission, Role
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.provider_probes import (
    SPOTIFY_TEST_PLAYLIST_ID,
    YOUTUBE_TEST_QUERY,
    ProbeOutcome,
    probe_spotify_import,
    probe_youtube_music,
)
from melora.interfaces.http.provider_status_reader import (
    BrakeReading,
    LastfmGateReading,
    ProviderStatusReading,
    read_provider_status,
)
from melora.interfaces.http.response_headers import ResponseHeadersMiddleware
from melora.interfaces.http.routes.admin_provider_test import build_admin_provider_test_router
from melora.providers.errors import RateLimited, UpstreamChanged, UpstreamUnavailable
from melora.providers.playlist_import import ImportErrorCode, PlaylistImportError, RetrievalPath

NOW = datetime(2026, 11, 12, 9, 30, 0, tzinfo=timezone.utc)
SECRET_URL = "https://secret.example/embed?token=SUPERSECRET"


def _path(provider: str) -> str:
    return f"/api/v1/admin/providers/{provider}/test"


class FakePermissionStore:
    def __init__(self, permissions: frozenset[Permission]) -> None:
        self._permissions = permissions

    async def load(self, user_id: uuid.UUID, role: object) -> EffectivePermissions:
        return EffectivePermissions(permissions=self._permissions, version=1)


class Clock:
    def __init__(self) -> None:
        self.value = 1000.0

    def __call__(self) -> float:
        return self.value


def _reading(brake: BrakeReading | None = None) -> ProviderStatusReading:
    return ProviderStatusReading(None, None, brake, None, None, LastfmGateReading(None, None, None), 0)


class Env:
    def __init__(self, role: Role = Role.ADMIN, reading=None, configured: bool = False, timeout: float = 10.0):
        self.calls: list[str] = []
        self.clock = Clock()
        self.outcome = ProbeOutcome("ok", None)
        self.reading = reading or _reading()
        self.hang = False

        async def read_status() -> ProviderStatusReading:
            if isinstance(self.reading, Exception):
                raise self.reading
            return self.reading

        def probe(name: str):
            async def run() -> ProbeOutcome:
                self.calls.append(name)
                if self.hang:
                    await asyncio.sleep(3600)
                return self.outcome

            return run

        app = FastAPI()
        app.include_router(
            build_admin_provider_test_router(
                read_status,
                {"youtube_music": probe("youtube_music"), "spotify_import": probe("spotify_import")},
                lambda: configured,
                now=lambda: NOW,
                monotonic=self.clock,
                timeout_seconds=timeout,
            )
        )
        app.state.permission_store = FakePermissionStore(ROLE_PACKAGES[role])
        authenticated = AuthenticatedSession(
            user_id=uuid.UUID(int=1),
            session_id=uuid.UUID(int=7),
            role=role.value,
            remember_device=False,
            access_token_expires_at=NOW + timedelta(hours=1),
        )
        app.dependency_overrides[require_session] = lambda: authenticated
        install_error_handlers(app)
        app.add_middleware(ResponseHeadersMiddleware)
        self.app = app

    def replace_router(self, router) -> None:
        self.app.router.routes.clear()
        self.app.include_router(router)

    async def post(self, provider: str) -> httpx.Response:
        transport = httpx.ASGITransport(app=self.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            return await client.post(_path(provider))


async def test_ok_response_shape_and_no_store() -> None:
    env = Env()
    env.clock.value = 5.0

    response = await env.post("youtube_music")

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {
        "provider": "youtube_music",
        "result": "ok",
        "reason": None,
        "latency_ms": 0,
        "checked_at": "2026-11-12T09:30:00Z",
    }
    assert env.calls == ["youtube_music"]


async def test_active_brake_is_not_run_without_calling_the_provider() -> None:
    env = Env(reading=_reading(BrakeReading(1, NOW + timedelta(minutes=5), "rate_limited")))

    response = await env.post("youtube_music")

    assert response.status_code == 200
    body = response.json()
    assert (body["result"], body["reason"], body["latency_ms"]) == ("not_run", "brake_active", None)
    assert env.calls == []


async def test_expired_brake_does_not_block_the_test() -> None:
    env = Env(reading=_reading(BrakeReading(1, NOW - timedelta(minutes=5), "rate_limited")))

    response = await env.post("youtube_music")

    assert response.json()["result"] == "ok"
    assert env.calls == ["youtube_music"]


async def test_second_test_within_60_seconds_is_429_even_for_another_caller() -> None:
    env = Env()
    assert (await env.post("spotify_import")).status_code == 200
    env.clock.value += 20.4

    response = await env.post("spotify_import")

    assert response.status_code == 429
    body = response.json()
    assert body["code"] == "provider_test.rate_limited"
    assert body["retry_after_s"] == 40
    assert response.headers["retry-after"] == "40"
    assert env.calls == ["spotify_import"]


async def test_window_is_per_provider_and_reopens_after_60_seconds() -> None:
    env = Env()
    assert (await env.post("spotify_import")).status_code == 200
    assert (await env.post("youtube_music")).status_code == 200
    env.clock.value += 60.0

    assert (await env.post("spotify_import")).status_code == 200
    assert env.calls == ["spotify_import", "youtube_music", "spotify_import"]


async def test_timeout_is_failed_timeout() -> None:
    env = Env(timeout=0.05)
    env.hang = True

    response = await env.post("spotify_import")

    assert response.status_code == 200
    body = response.json()
    assert (body["result"], body["reason"]) == ("failed", "timeout")


async def test_provider_down_is_200_failed_not_5xx() -> None:
    env = Env()
    env.outcome = ProbeOutcome("failed", "unreachable")

    response = await env.post("spotify_import")

    assert response.status_code == 200
    assert response.json()["reason"] == "unreachable"


async def test_unknown_provider_is_404_and_does_not_consume_a_window() -> None:
    env = Env()

    response = await env.post("deezer")

    assert response.status_code == 404
    assert response.json()["code"] == "not_found"
    assert env.calls == []


async def test_unreadable_state_fails_closed_with_503_and_no_call() -> None:
    env = Env(reading=OSError("down"))

    response = await env.post("youtube_music")

    assert response.status_code == 503
    assert env.calls == []


@pytest.mark.parametrize("role", [Role.LISTENER, Role.ADMIN])
async def test_permission_is_server_maintenance_run(role: Role) -> None:
    expected = Permission.SERVER_MAINTENANCE_RUN in ROLE_PACKAGES[role]
    env = Env(role=role)

    response = await env.post("spotify_import")

    assert (response.status_code == 200) is expected
    assert (response.status_code == 403) is not expected


async def test_unexpected_exception_in_a_probe_is_failed_without_leaking() -> None:
    env = Env()

    async def broken() -> ProbeOutcome:
        raise RuntimeError(SECRET_URL)

    env.replace_router(build_admin_provider_test_router(
        lambda: _async_value(_reading()), {"spotify_import": broken}, lambda: False, now=lambda: NOW
    ))

    response = await env.post("spotify_import")

    assert response.status_code == 200
    assert response.json()["reason"] == "unexpected_response"
    assert "SUPERSECRET" not in response.text


async def _async_value(value):
    return value


# --- sondas ---------------------------------------------------------------------------------------


class FakeYouTube:
    def __init__(self, result=(object(),), error: Exception | None = None) -> None:
        self.result, self.error, self.queries = result, error, []

    async def search_tracks(self, query: str, *, limit: int, kind) -> tuple:
        self.queries.append(query)
        if self.error:
            raise self.error
        return tuple(self.result)


@pytest.mark.parametrize(
    ("adapter", "expected"),
    [
        (FakeYouTube(), ("ok", None)),
        (FakeYouTube(result=()), ("failed", "unexpected_response")),
        (FakeYouTube(error=RateLimited(SECRET_URL)), ("failed", "rate_limited")),
        (FakeYouTube(error=UpstreamChanged(SECRET_URL)), ("failed", "provider_changed")),
        (FakeYouTube(error=UpstreamUnavailable(SECRET_URL)), ("failed", "unreachable")),
    ],
)
async def test_youtube_probe_maps_the_adapter_outcome(adapter: FakeYouTube, expected) -> None:
    outcome = await probe_youtube_music(lambda: adapter)

    assert (outcome.result, outcome.reason) == expected
    assert adapter.queries == [YOUTUBE_TEST_QUERY]


class _Head:
    def __init__(self, sample: tuple, retrieval_path: RetrievalPath = RetrievalPath.GRAPHQL) -> None:
        self.sample = sample
        self.retrieval_path = retrieval_path


@pytest.mark.parametrize(
    ("code", "reason"),
    [
        (ImportErrorCode.EMBED_SHAPE_CHANGED, "provider_changed"),
        (ImportErrorCode.RATE_LIMITED, "rate_limited"),
        (ImportErrorCode.UPSTREAM_UNAVAILABLE, "unreachable"),
        (ImportErrorCode.TOO_LARGE, "unexpected_response"),
    ],
)
async def test_spotify_probe_maps_import_errors(code: ImportErrorCode, reason: str) -> None:
    asked: list[str] = []

    async def read_head(source_id: str):
        asked.append(source_id)
        raise PlaylistImportError(code)

    outcome = await probe_spotify_import(read_head)

    assert (outcome.result, outcome.reason) == ("failed", reason)
    assert asked == [SPOTIFY_TEST_PLAYLIST_ID]


async def test_spotify_probe_needs_at_least_one_track() -> None:
    async def with_track(_id: str):
        return _Head((object(),))

    async def empty(_id: str):
        return _Head(())

    assert (await probe_spotify_import(with_track)).result == "ok"
    assert (await probe_spotify_import(empty)).reason == "unexpected_response"


async def test_spotify_probe_fails_when_the_adapter_fell_back_to_the_embed() -> None:
    async def fell_back(_id: str):
        return _Head((object(),), RetrievalPath.EMBED_FALLBACK)

    outcome = await probe_spotify_import(fell_back)

    assert (outcome.result, outcome.reason) == ("failed", "provider_changed")


# --- nada se escribe ------------------------------------------------------------------------------


class _Rows:
    def first(self):
        return None

    def all(self):
        return []

    def scalar(self):
        return 0


class _RecordingConnection:
    def __init__(self, statements: list[str]) -> None:
        self._statements = statements

    async def execute(self, query, params=None):
        self._statements.append(str(query))
        return _Rows()


class _RecordingEngine:
    def __init__(self) -> None:
        self.statements: list[str] = []

    def connect(self):
        engine = self

        class _Context:
            async def __aenter__(self):
                return _RecordingConnection(engine.statements)

            async def __aexit__(self, *exc):
                return False

        return _Context()


class _RecordingEngineWithBegin(_RecordingEngine):
    """Como `_RecordingEngine`, también para `engine.begin()` (escrituras de la puerta)."""

    def begin(self):
        return self.connect()


async def test_the_status_reader_behind_the_route_only_issues_select_statements() -> None:
    engine = _RecordingEngine()
    env = Env()
    env.replace_router(
        build_admin_provider_test_router(
            lambda: read_provider_status(engine),  # type: ignore[arg-type]
            {"youtube_music": lambda: _async_value(ProbeOutcome("ok", None))},
            lambda: False,
            now=lambda: NOW,
        )
    )

    response = await env.post("youtube_music")

    assert response.status_code == 200
    assert engine.statements
    assert all(statement.lstrip().upper().startswith("SELECT") for statement in engine.statements)


async def test_response_never_carries_url_body_or_secret() -> None:
    env = Env()
    env.outcome = ProbeOutcome("failed", "provider_changed")

    text = (await env.post("spotify_import")).text

    assert set(json.loads(text)) == {"provider", "result", "reason", "latency_ms", "checked_at"}
    for forbidden in ("http", "token", "SUPERSECRET", "spotify.com"):
        assert forbidden not in text
