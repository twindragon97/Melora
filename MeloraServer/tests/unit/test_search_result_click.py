"""`SearchResultClick` (M7 S18, 2/2): el orden de los pasos 4 a 8, con dobles y sin red."""

from __future__ import annotations

import json
import uuid
from uuid import UUID

import pytest
from fastapi.responses import JSONResponse

from melora.acquisition.models import JobState, RequesterState
from melora.acquisition.service import (
    OnFailedPolicy,
    ActiveRequestQuotaExceededError,
    EnsuredAvailability,
    EnsureOutcome,
)
from melora.acquisition.store import OwnDownloadSnapshot
from melora.audit.search_result_audit import SearchResultDailyCapReachedError
from melora.catalog.search_result_materialization import MaterializationResult
from melora.interfaces.http.routes.search_result_click import (
    SearchResultClick,
    build_materializer,
)
from melora.platform.errors import DatabaseUnavailableError
from melora.providers.catalog import SongDetails
from melora.providers.errors import RateLimited, UpstreamUnavailable

_USER = uuid.uuid4()
_SESSION = uuid.uuid4()
_TRACK = uuid.uuid4()
_JOB = uuid.uuid4()
_VIDEO_ID = "dQw4w9WgXcQ"
_VARIANT_KEY = "original|unknown||"


def _details(**overrides: object) -> SongDetails:
    values: dict[str, object] = {
        "video_id": _VIDEO_ID,
        "title": "Song",
        "author": "Artist",
        "duration_s": 200,
        "video_type": "MUSIC_VIDEO_TYPE_ATV",
        "playability_status": "OK",
    }
    values.update(overrides)
    return SongDetails(**values)  # type: ignore[arg-type]


class _Rig:
    """Hace de adquisición, de proveedor y de materializador; `log` guarda el orden."""

    def __init__(self) -> None:
        self.log: list[str] = []
        self.cap_error: Exception | None = None
        self.quota_error: Exception | None = None
        self.provider_error: Exception | None = None
        self.details = _details()
        self.materialize_error: Exception | None = None
        self.kind = "created"
        self.ensure_result = EnsuredAvailability(
            outcome=EnsureOutcome.ACCEPTED,
            track_id=_TRACK,
            job_id=_JOB,
            job_state=JobState.QUEUED,
            created=True,
        )
        self.ensure_calls: list[dict[str, object]] = []
        self.snapshot_state = JobState.QUEUED
        self.snapshot_bytes_done = 0
        self.handler = SearchResultClick(
            acquisition=self,  # type: ignore[arg-type]
            provider=self,  # type: ignore[arg-type]
            read_cap=self._read_cap,
            materialize=self._materialize,
        )

    async def _read_cap(self, user_id: UUID) -> None:
        self.log.append("cap")
        if self.cap_error:
            raise self.cap_error

    async def ensure_quota_available(self, *, user_id: UUID) -> None:
        self.log.append("quota")
        if self.quota_error:
            raise self.quota_error

    async def get_song_details(self, video_id: str) -> SongDetails:
        self.log.append("provider")
        if self.provider_error:
            raise self.provider_error
        return self.details

    async def _materialize(
        self, user_id: UUID, session_id: UUID, details: SongDetails
    ) -> MaterializationResult:
        self.log.append("materialize")
        if self.materialize_error:
            raise self.materialize_error
        return MaterializationResult(track_id=_TRACK, kind=self.kind)  # type: ignore[arg-type]

    async def track_variant_key(self, track_id: UUID) -> str | None:
        return _VARIANT_KEY

    async def ensure_playable(self, **kwargs: object) -> EnsuredAvailability:
        self.log.append("ensure_playable")
        self.ensure_calls.append(kwargs)
        return self.ensure_result

    async def read_download_version(self, *, user_id: UUID) -> int:
        return 17

    async def read_own_download(self, *, job_id: UUID, user_id: UUID) -> OwnDownloadSnapshot:
        return OwnDownloadSnapshot(
            job_id=job_id,
            track_id=_TRACK,
            variant_key=_VARIANT_KEY,
            state=self.snapshot_state,
            phase=None,
            bytes_done=self.snapshot_bytes_done,
            bytes_total=1000 if self.snapshot_bytes_done else None,
            failure_reason=None,
            requester_state=RequesterState.ACTIVE,
        )

    async def click(self, on_failed: OnFailedPolicy | None = None) -> JSONResponse:
        if on_failed is not None:
            return await self.handler(_USER, _SESSION, _VIDEO_ID, "req-1", on_failed)
        return await self.handler(_USER, _SESSION, _VIDEO_ID, "req-1")


def _body(response: JSONResponse) -> dict[str, object]:
    return json.loads(bytes(response.body))


@pytest.mark.asyncio
async def test_happy_path_order_and_ensure_playable_gets_materialized_track() -> None:
    rig = _Rig()
    response = await rig.click()
    assert response.status_code == 202
    assert _body(response)["result"] == "accepted"
    assert _body(response)["version"] == 17
    assert rig.log == ["cap", "quota", "provider", "materialize", "ensure_playable"]
    assert rig.ensure_calls[0]["track_id"] == _TRACK
    assert rig.ensure_calls[0]["variant_key"] == _VARIANT_KEY
    assert rig.ensure_calls[0]["user_id"] == _USER


@pytest.mark.asyncio
async def test_daily_cap_reached_stops_before_quota_and_provider() -> None:
    rig = _Rig()
    rig.cap_error = SearchResultDailyCapReachedError(limit=100)
    response = await rig.click()
    assert response.status_code == 429
    assert _body(response)["code"] == "search_result_daily_cap_reached"
    assert rig.log == ["cap"]


@pytest.mark.asyncio
async def test_full_quota_stops_before_provider_and_writes_nothing() -> None:
    rig = _Rig()
    rig.quota_error = ActiveRequestQuotaExceededError(limit=2, active=2)
    response = await rig.click()
    assert response.status_code == 429
    assert _body(response)["code"] == "too_many_active_requests"
    assert rig.log == ["cap", "quota"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("overrides", "code"),
    [
        ({"video_type": "MUSIC_VIDEO_TYPE_UGC"}, "video_not_official"),
        ({"playability_status": "ERROR"}, "video_not_official"),
        ({"video_type": "MUSIC_VIDEO_TYPE_OMV"}, "video_not_audio"),
        (
            {"video_type": "MUSIC_VIDEO_TYPE_OMV", "playability_status": "ERROR"},
            "video_not_official",
        ),
        ({"duration_s": None}, "video_duration_missing"),
        ({"title": None}, "video_details_incomplete"),
    ],
)
async def test_rejected_video_is_422_and_nothing_is_written(
    overrides: dict[str, object], code: str
) -> None:
    rig = _Rig()
    rig.details = _details(**overrides)
    response = await rig.click()
    assert response.status_code == 422
    assert _body(response)["code"] == code
    assert rig.log == ["cap", "quota", "provider"]


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [UpstreamUnavailable("x"), RateLimited("x")])
async def test_provider_down_is_503_with_stable_code_and_nothing_is_written(
    error: Exception,
) -> None:
    rig = _Rig()
    rig.provider_error = error
    response = await rig.click()
    assert response.status_code == 503
    assert _body(response)["code"] == "provider_unavailable"
    assert rig.log == ["cap", "quota", "provider"]


class _ChannelNotOwnedConnection:
    async def __aenter__(self) -> "_ChannelNotOwnedConnection":
        return self

    async def __aexit__(self, *_rest: object) -> None:
        return None

    async def scalar(self, *_args: object, **_kwargs: object) -> None:
        return None


class _ChannelNotOwnedEngine:
    """Canal nuevo: la consulta del dueño no encuentra nada, así que se pide el crédito."""

    def connect(self) -> _ChannelNotOwnedConnection:
        return _ChannelNotOwnedConnection()


@pytest.mark.asyncio
async def test_rate_limited_on_the_artist_credit_call_is_503_provider_unavailable() -> None:
    # Pasa por el materializador real: un `RateLimited` tragado en
    # `_plan_with_artist_credit` seguiría adelante y llegaría a `engine.begin()`.
    rig = _Rig()
    rig.details = _details(channel_id="UC" + "g" * 22)
    credit_calls: list[str] = []

    async def get_first_artist_credit(video_id: str) -> None:
        credit_calls.append(video_id)
        raise RateLimited("x")

    rig.get_first_artist_credit = get_first_artist_credit  # type: ignore[attr-defined]
    rig.handler = SearchResultClick(
        acquisition=rig,  # type: ignore[arg-type]
        provider=rig,  # type: ignore[arg-type]
        read_cap=rig._read_cap,
        materialize=build_materializer(
            _ChannelNotOwnedEngine(),  # type: ignore[arg-type]
            cap=100,
            provider=rig,  # type: ignore[arg-type]
        ),
    )

    response = await rig.click()

    assert response.status_code == 503
    assert _body(response)["code"] == "provider_unavailable"
    assert response.headers["retry-after"]
    assert credit_calls == [_VIDEO_ID]
    assert rig.log == ["cap", "quota", "provider"]


@pytest.mark.asyncio
async def test_database_error_is_503_unavailable() -> None:
    rig = _Rig()
    rig.materialize_error = DatabaseUnavailableError("x")
    response = await rig.click()
    assert response.status_code == 503
    assert _body(response)["code"] == "unavailable"
    assert "ensure_playable" not in rig.log


@pytest.mark.asyncio
async def test_cap_reached_inside_materialization_is_the_same_429() -> None:
    rig = _Rig()
    rig.materialize_error = SearchResultDailyCapReachedError(limit=100)
    response = await rig.click()
    assert response.status_code == 429
    assert _body(response)["code"] == "search_result_daily_cap_reached"
    assert "ensure_playable" not in rig.log


@pytest.mark.asyncio
async def test_created_and_joined_have_the_same_code_and_result() -> None:
    # ADR-0020 §3.3: R0 y RS no se distinguen por la respuesta. Un `joined`
    # (200) delataria que otro usuario pidio la pista hace poco.
    created = _Rig()
    created.kind = "created"
    joined = _Rig()
    joined.kind = "reused"
    joined.ensure_result = EnsuredAvailability(
        outcome=EnsureOutcome.ACCEPTED,
        track_id=_TRACK,
        job_id=_JOB,
        job_state=JobState.QUEUED,
        created=False,
    )
    first = await created.click()
    second = await joined.click()
    assert (first.status_code, _body(first)["result"]) == (202, "accepted")
    assert (second.status_code, _body(second)["result"]) == (202, "accepted")
    assert _body(first) == _body(second)


@pytest.mark.asyncio
async def test_joining_a_running_job_looks_like_a_fresh_admission() -> None:
    # ADR-0020 §3.3: la respuesta inmediata es igual. El progreso de un job
    # ajeno ya en marcha delataria que alguien lo pidio antes.
    created = _Rig()
    joined = _Rig()
    joined.ensure_result = EnsuredAvailability(
        outcome=EnsureOutcome.ACCEPTED,
        track_id=_TRACK,
        job_id=_JOB,
        job_state=JobState.DOWNLOADING,
        created=False,
    )
    joined.snapshot_state = JobState.DOWNLOADING
    joined.snapshot_bytes_done = 500

    body = _body(await joined.click())

    assert body == _body(await created.click())
    download = body["download"]
    assert isinstance(download, dict)
    assert download["state"] == "queued"
    assert (download["phase"], download["bytes_done"], download["bytes_total"]) == (None, 0, None)
    assert download["percent"] is None
    assert download["failure_reason"] is None
    assert download["variant_key"] == _VARIANT_KEY


@pytest.mark.asyncio
async def test_ensure_playable_gets_skip_when_click_does_not_say() -> None:
    rig = _Rig()
    await rig.click()
    assert rig.ensure_calls[0]["on_failed"] == OnFailedPolicy.SKIP


@pytest.mark.asyncio
async def test_ensure_playable_gets_retry_when_click_asks_for_it() -> None:
    rig = _Rig()
    await rig.click(OnFailedPolicy.RETRY)
    assert rig.ensure_calls[0]["on_failed"] == OnFailedPolicy.RETRY
