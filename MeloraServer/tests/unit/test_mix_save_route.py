"""`POST /api/v1/me/mixes/{id}/save` y `saved_from_mix` en el resumen de playlist (M23c S9, m23c §6)."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime

import pytest
from fastapi import FastAPI

from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
from melora.interfaces.http.routes import mixes as mixes_module
from melora.interfaces.http.routes.mixes import parse_idempotency_key, parse_local_date
from melora.interfaces.http.routes.playlists import playlist_summary_body
from melora.library.models import PlaylistSummary, SavedFromMix
from melora.personalization.mix_save import MixSaveOutcome, MixSaveStatus
from tests.unit.test_playlist_tiles_routes import _ManagePermissions, _WritableEngine
from tests.unit.test_artwork_route_wiring import _NOW, _http

_MIX_ID = uuid.uuid4()
_KEY = uuid.uuid4()
_TODAY = date(2026, 11, 5)
_BODY = {"generation": 7, "local_date": "2026-11-05"}
_PATH = f"/api/v1/me/mixes/{_MIX_ID}/save"
_SUMMARY = PlaylistSummary(
    id=uuid.uuid4(), name="Discovery Mix · Nov 5", description=None, track_count=2,
    created_at=_NOW, updated_at=_NOW, revision=1,
    saved_from_mix=SavedFromMix(kind="discovery", title="Discovery Mix"),
)


def _app(limiter: RefreshSessionRateLimiter | None = None) -> FastAPI:
    app = FastAPI()
    app.include_router(
        mixes_module.build_mixes_router(
            _WritableEngine(), _ManagePermissions(), limiter or RefreshSessionRateLimiter()  # type: ignore[arg-type]
        )
    )
    app.state.permission_store = _ManagePermissions()
    return app


@pytest.fixture(autouse=True)
def _fixed_today(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mixes_module, "server_today", lambda: _TODAY)


def _service_returns(monkeypatch: pytest.MonkeyPatch, outcome: MixSaveOutcome) -> list[tuple]:
    calls: list[tuple] = []

    async def save(connection, user_id, mix_id, generation, local_date, key, *, max_playlists):  # type: ignore[no-untyped-def]
        calls.append((mix_id, generation, local_date, key, max_playlists))
        return outcome

    monkeypatch.setattr(mixes_module, "save_mix_as_playlist", save)
    return calls


async def _post(app: FastAPI, *, headers: dict[str, str] | None = None, json: object = _BODY):
    async with _http(app) as client:
        return await client.post(
            _PATH, json=json, headers={"Idempotency-Key": str(_KEY)} if headers is None else headers
        )


async def test_missing_idempotency_key_is_400_and_does_not_save(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _service_returns(monkeypatch, MixSaveOutcome(MixSaveStatus.CREATED, _SUMMARY))
    response = await _post(_app(), headers={})
    assert response.status_code == 400
    assert response.json()["code"] == "validation.invalid_idempotency_key"
    assert calls == []


async def test_idempotency_key_that_is_not_a_uuid_is_400(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _service_returns(monkeypatch, MixSaveOutcome(MixSaveStatus.CREATED, _SUMMARY))
    response = await _post(_app(), headers={"Idempotency-Key": "no-es-uuid"})
    assert response.status_code == 400
    assert calls == []


@pytest.mark.parametrize("local_date", ["2026-11-07", "2026-11-03", "2026-02-30", "05/11/2026"])
async def test_local_date_out_of_range_or_invalid_is_422(
    monkeypatch: pytest.MonkeyPatch, local_date: str
) -> None:
    calls = _service_returns(monkeypatch, MixSaveOutcome(MixSaveStatus.CREATED, _SUMMARY))
    response = await _post(_app(), json={"generation": 7, "local_date": local_date})
    assert response.status_code == 422
    assert calls == []


def test_local_date_tolerates_one_day_either_side() -> None:
    assert parse_local_date("2026-11-04", _TODAY) == date(2026, 11, 4)
    assert parse_local_date("2026-11-06", _TODAY) == date(2026, 11, 6)
    assert parse_local_date("2026-11-07", _TODAY) is None
    assert parse_idempotency_key(" " + str(_KEY)) == _KEY


@pytest.mark.parametrize(
    ("status", "code", "error_code"),
    [
        (MixSaveStatus.NOT_FOUND, 404, "mix.not_found"),
        (MixSaveStatus.KEY_REUSED, 409, "conflict.idempotency_key_reused"),
        (MixSaveStatus.GENERATION_GONE, 409, "conflict.mix_generation_gone"),
        (MixSaveStatus.LIMIT_REACHED, 409, "playlist.limit_reached"),
    ],
)
async def test_each_failure_status_maps_to_its_code(
    monkeypatch: pytest.MonkeyPatch, status: MixSaveStatus, code: int, error_code: str
) -> None:
    _service_returns(monkeypatch, MixSaveOutcome(status))
    response = await _post(_app())
    assert response.status_code == code
    assert response.json()["code"] == error_code


@pytest.mark.parametrize(
    ("status", "code"), [(MixSaveStatus.CREATED, 201), (MixSaveStatus.REPLAYED, 200)]
)
async def test_success_wraps_the_summary_and_passes_the_request_through(
    monkeypatch: pytest.MonkeyPatch, status: MixSaveStatus, code: int
) -> None:
    calls = _service_returns(monkeypatch, MixSaveOutcome(status, _SUMMARY))
    response = await _post(_app())
    assert response.status_code == code
    assert response.json()["playlist"]["saved_from_mix"] == {"kind": "discovery", "title": "Discovery Mix"}
    assert response.json()["playlist"]["id"] == str(_SUMMARY.id)
    assert calls[0][:4] == (_MIX_ID, 7, date(2026, 11, 5), _KEY)


async def test_save_shares_the_playlist_write_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    _service_returns(monkeypatch, MixSaveOutcome(MixSaveStatus.CREATED, _SUMMARY))
    app = _app(RefreshSessionRateLimiter(limit_per_minute=1))
    assert (await _post(app)).status_code == 201
    second = await _post(app)
    assert second.status_code == 429
    assert "Retry-After" in second.headers


def test_summary_emits_saved_from_mix_as_its_own_key_and_null_by_default() -> None:
    plain = PlaylistSummary(
        id=uuid.uuid4(), name="Gym", description=None, track_count=0,
        created_at=datetime(2026, 10, 1, tzinfo=UTC), updated_at=datetime(2026, 10, 1, tzinfo=UTC), revision=1,
    )
    assert playlist_summary_body(plain, [])["saved_from_mix"] is None
    saved = playlist_summary_body(_SUMMARY, [])
    assert saved["saved_from_mix"] == {"kind": "discovery", "title": "Discovery Mix"}
    assert saved["origin"] is None
