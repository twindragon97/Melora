"""M15 S3-IT: el worker real contra el planificador nuevo (ADR-0028), de punta a punta.

**Qué mide esto.** El cableado entre `AcquisitionWorker` (S3a-S3c) y las funciones
`melora_claim_jobs`, `melora_renew_lease` y `melora_scheduler_report` en `melora_ci`:
reparto justo entre usuarios, el cierre atado al intento con su `scheduler_outcome`,
el reaper que no se queda atascado (D3-B2), el `55P03` tratado como «vacío» y el
freno que impide reclamar hasta `brake_until`.

**Qué NO mide.** La descarga real de yt-dlp ni `ffprobe` (dobles inyectados, como en
`test_acquisition_worker_chain.py`); las funciones SQL por separado (eso es
`S2-IT*`); la concurrencia entre procesos (eso es el arnés `tests/concurrency/`).

Todas las pruebas piden `unpaced_scheduler` (ritmo cero); la del freno fija además los
tiempos del freno a segundos y los restaura al terminar.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import uuid
from collections.abc import Sequence
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from melora.acquisition import worker as worker_module
from melora.acquisition.models import FailureClass, SchedulerOutcome
from melora.acquisition.settings import WorkerSettings
from melora.acquisition.worker import AcquiredAudio, AcquisitionWorker
from melora.data.migrate import apply_migrations
from melora.platform.config import Settings
from tests.support.subject_digest import SQL_SUBJECT_DIGEST_FROM_ID_PARAM
from melora.providers.audio_source import AudioSourceError

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("unpaced_scheduler")]

_TRUNCATE = (
    "TRUNCATE lastfm_loved_item, lastfm_loved_sync, mix_item, mix_candidate_resolution, recommendation_item, playlist_item, playlist_import, lastfm_love_sent, lastfm_love_queue, scrobble_outbox, lastfm_link_pending, lastfm_link, playlist, track_like, saved_album, followed_artist, "
    "followed_external_artist, bulk_download_item, "
    "bulk_download_request, listen, job_event, job_attempt, job_requester, "
    "acquisition_job, match_candidate, match_resolution, demo_catalog_row, "
    "track_recording, track_asset, audio_asset, "
    "track_artist, artist_provider_ref, album_provider_ref, album_track, track, album, artist"
)
_USER_PREFIX = "sit-"

_FFPROBE_METADATA_JSON = json.dumps(
    {
        "streams": [{"codec_name": "opus", "sample_rate": "48000", "channels": 2}],
        "format": {
            "format_name": "matroska,webm",
            "duration": "149.181000",
            "size": "2332762",
            "bit_rate": "125097",
        },
    }
)
_TRACK_DURATION_MS = 149_181

#: Plazo propio de las esperas que podrían colgarse si alguien rompe una atadura
#: (el reaper): que el fallo sea de la prueba y no un proceso eterno.
_HANG_GUARD_SECONDS = 20.0


async def _fake_ffprobe_runner(argv: Sequence[str]) -> tuple[int, bytes, bytes]:
    if "json" in argv:
        return 0, _FFPROBE_METADATA_JSON.encode("utf-8"), b""
    if "v" in argv:
        return 0, b"", b""
    if "a" in argv:
        return 0, b"0\n", b""
    raise AssertionError(f"ffprobe invocado con un argv inesperado: {argv}")


class _ScriptedAudioSource:
    """Doble de `AudioSource`: escribe un fichero distinto por llamada, salvo los
    `video_id` de `failing`, que fallan con la clase indicada.
    """

    def __init__(self, *, failing: dict[str, FailureClass] | None = None) -> None:
        self._failing = failing or {}
        self.acquired_video_ids: list[str] = []

    async def probe(self, video_id: str) -> Any:  # pragma: no cover
        raise NotImplementedError

    async def acquire(self, request: Any, on_progress: Any = None) -> AcquiredAudio:
        self.acquired_video_ids.append(request.video_id)
        failure_class = self._failing.get(request.video_id)
        if failure_class is not None:
            outcome = (
                SchedulerOutcome.RATE_LIMITED
                if failure_class is FailureClass.RATE_LIMITED
                else SchedulerOutcome.NEUTRAL
            )
            raise AudioSourceError(
                "fallo guionizado", failure_class=failure_class, scheduler_outcome=outcome
            )
        request.destination_dir.mkdir(parents=True, exist_ok=True)
        file_path = request.destination_dir / f"{request.video_id}.webm"
        file_path.write_bytes(os.urandom(256))
        return AcquiredAudio(file_path=file_path)


class _NeverCalledAudioSource:
    async def probe(self, video_id: str) -> Any:  # pragma: no cover
        raise AssertionError("el reaper no hace probe")

    async def acquire(self, request: Any, on_progress: Any = None) -> AcquiredAudio:
        raise AssertionError("el reaper no descarga nada")


async def _owner_execute(settings: Settings, sql: str, params: dict | None = None) -> None:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(text(sql), params or {})
    finally:
        await engine.dispose()


async def _owner_rows(settings: Settings, sql: str, params: dict | None = None):
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            result = await connection.execute(text(sql), params or {})
            return [dict(row) for row in result.mappings()]
    finally:
        await engine.dispose()


@pytest.fixture(autouse=True)
async def _migrated(test_db_env: Settings):
    await apply_migrations()
    await _owner_execute(test_db_env, _TRUNCATE)
    await _owner_execute(
        test_db_env, f"DELETE FROM app_user WHERE username LIKE '{_USER_PREFIX}%'"
    )
    yield
    await _owner_execute(test_db_env, _TRUNCATE)
    await _owner_execute(
        test_db_env, f"DELETE FROM app_user WHERE username LIKE '{_USER_PREFIX}%'"
    )


@pytest.fixture
async def worker_engine(test_db_env: Settings):
    engine = create_async_engine(test_db_env.worker_database_url, poolclass=NullPool)
    yield engine
    await engine.dispose()


def _make_worker(
    engine: AsyncEngine,
    tmp_path: Path,
    audio_source: Any,
    *,
    settings: WorkerSettings | None = None,
) -> AcquisitionWorker:
    return AcquisitionWorker(
        engine=engine,
        audio_source=audio_source,
        settings=settings or WorkerSettings(),
        tmp_jobs_root=tmp_path / "jobs",
        run_ffprobe=_fake_ffprobe_runner,
        media_root=tmp_path / "media",
        random_unit=lambda: 0.5,
    )


async def _insert_user(settings: Settings, name: str) -> uuid.UUID:
    user_id = uuid.uuid4()
    await _owner_execute(
        settings,
        "INSERT INTO app_user (id, username, email, display_name, password_hash, "
        "role, status, created_at, updated_at, subject_digest, digest_key_version) "
        "VALUES (:id, :username, :email, 'Scheduler IT', "
        "'$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo', "
        f"'listener', 'active', now(), now(), {SQL_SUBJECT_DIGEST_FROM_ID_PARAM}, 1)",
        {
            "id": user_id,
            "username": f"{_USER_PREFIX}{name}",
            "email": f"{_USER_PREFIX}{name}@example.test",
        },
    )
    return user_id


async def _insert_artist(settings: Settings) -> uuid.UUID:
    artist_id = uuid.uuid4()
    await _owner_execute(
        settings,
        "INSERT INTO artist (id, name, name_normalized, normalizer_version, created_at) "
        "VALUES (:id, 'Artist', 'artist', 1, now())",
        {"id": artist_id},
    )
    return artist_id


async def _insert_queued_job(
    settings: Settings,
    *,
    artist_id: uuid.UUID,
    user_id: uuid.UUID,
    video_id: str,
    requested_ago_seconds: int,
) -> uuid.UUID:
    """Pista confirmada + job `queued` + solicitante `active` del usuario, con
    `requested_at` en el pasado para fijar el orden de llegada.
    """
    track_id = uuid.uuid4()
    job_id = uuid.uuid4()
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO track "
                    "(id, title, title_normalized, primary_artist_id, duration_ms_canonical, "
                    " version_type, explicitness, version_label, is_official_audio, "
                    " variant_key, normalizer_version, created_at) "
                    "VALUES (:id, 'T', 't', :artist_id, :duration_ms, 'original', 'explicit', "
                    " '', true, :variant_key, 1, now())"
                ),
                {
                    "id": track_id,
                    "artist_id": artist_id,
                    "duration_ms": _TRACK_DURATION_MS,
                    "variant_key": video_id,
                },
            )
            await connection.execute(
                text(
                    "INSERT INTO track_recording (id, track_id, video_id, confidence) "
                    "VALUES (:id, :track_id, :video_id, 'asserted')"
                ),
                {"id": uuid.uuid4(), "track_id": track_id, "video_id": video_id},
            )
            await connection.execute(
                text(
                    "INSERT INTO acquisition_job (id, track_id, variant_key, state) "
                    "VALUES (:id, :track_id, :variant_key, 'queued')"
                ),
                {"id": job_id, "track_id": track_id, "variant_key": video_id},
            )
            await connection.execute(
                text(
                    "INSERT INTO job_requester (id, job_id, user_id, origin, state, requested_at) "
                    "VALUES (:id, :job_id, :user_id, 'explicit_download', 'active', "
                    " now() - make_interval(secs => :ago))"
                ),
                {
                    "id": uuid.uuid4(),
                    "job_id": job_id,
                    "user_id": user_id,
                    "ago": requested_ago_seconds,
                },
            )
    finally:
        await engine.dispose()
    return job_id


async def _run_once_guarded(worker: AcquisitionWorker) -> bool:
    return await asyncio.wait_for(worker.run_once(), timeout=60)


# ---------------------------------------------------------------------------
# 1) Punta a punta: reparto justo, intentos cerrados, claims_charged.
# ---------------------------------------------------------------------------


async def test_dos_usuarios_se_reclaman_alternando_y_cada_job_acaba_limpio(
    test_db_env: Settings, worker_engine: AsyncEngine, tmp_path: Path
) -> None:
    """A llegó antes y tiene dos jobs; B llegó después y tiene otros dos. Un orden
    FIFO daría A, A, B, B; el reparto justo tiene que dar un usuario distinto en
    cada vuelta. Cada job acaba `available`, con su único intento cerrado y
    `scheduler_outcome = 'clean'`, y cada usuario queda cobrado por dos reclamaciones.
    """
    artist_id = await _insert_artist(test_db_env)
    user_a = await _insert_user(test_db_env, "alice")
    user_b = await _insert_user(test_db_env, "bob")
    owner_of: dict[uuid.UUID, uuid.UUID] = {}
    for index, (user_id, ago) in enumerate(
        [(user_a, 400), (user_a, 300), (user_b, 200), (user_b, 100)]
    ):
        job_id = await _insert_queued_job(
            test_db_env,
            artist_id=artist_id,
            user_id=user_id,
            video_id=f"sit-e2e-{index}",
            requested_ago_seconds=ago,
        )
        owner_of[job_id] = user_id

    worker = _make_worker(worker_engine, tmp_path, _ScriptedAudioSource())

    claimed_users: list[uuid.UUID] = []
    for _ in range(4):
        assert await _run_once_guarded(worker) is True
        ultimo = await _owner_rows(
            test_db_env,
            "SELECT job_id FROM job_attempt ORDER BY started_at DESC LIMIT 1",
        )
        claimed_users.append(owner_of[ultimo[0]["job_id"]])
    assert await _run_once_guarded(worker) is False, "ya no queda nada que reclamar"

    for previous, current in zip(claimed_users, claimed_users[1:]):
        assert previous != current, f"dos reclamaciones seguidas del mismo usuario: {claimed_users}"
    assert claimed_users.count(user_a) == 2 and claimed_users.count(user_b) == 2

    jobs = await _owner_rows(
        test_db_env, "SELECT id, state, locked_by, lease_expires_at FROM acquisition_job"
    )
    assert len(jobs) == 4
    for job in jobs:
        assert job["state"] == "available"
        assert job["locked_by"] is None and job["lease_expires_at"] is None

    attempts = await _owner_rows(
        test_db_env, "SELECT job_id, attempt_no, ended_at, scheduler_outcome FROM job_attempt"
    )
    assert len(attempts) == 4, "un intento por job"
    for attempt in attempts:
        assert attempt["attempt_no"] == 1
        assert attempt["ended_at"] is not None
        assert attempt["scheduler_outcome"] == "clean"

    charged = {
        row["user_id"]: row["claims_charged"]
        for row in await _owner_rows(
            test_db_env, "SELECT user_id, claims_charged FROM user_scheduler_state"
        )
    }
    assert charged[user_a] == 2
    assert charged[user_b] == 2


# ---------------------------------------------------------------------------
# 2) Reaper: la lease vencida sale de `downloading` (D3-B2) sin colgarse.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("max_lease_recoveries", "expected_state", "expected_error_class"),
    [(3, "queued", "transient"), (0, "failed", "poison")],
    ids=["reencola", "envenena"],
)
async def test_el_reaper_saca_el_job_de_downloading_y_cierra_el_intento(
    test_db_env: Settings,
    worker_engine: AsyncEngine,
    tmp_path: Path,
    max_lease_recoveries: int,
    expected_state: str,
    expected_error_class: str,
) -> None:
    """Un job reclamado de verdad (con su intento abierto) cuya lease vence: el
    reaper lo reencola o lo envenena y **sale de `downloading`**. La espera lleva un
    plazo propio: si alguien reintroduce `EXISTS ... ended_at IS NULL` en las
    sentencias del reaper (que cierra el intento antes), el `UPDATE` afecta a 0
    filas, el job sigue en `downloading` y `while await _reap_one...` no termina;
    aquí eso es un fallo por plazo y no un cuelgue.
    """
    artist_id = await _insert_artist(test_db_env)
    user_id = await _insert_user(test_db_env, "reaper")
    job_id = await _insert_queued_job(
        test_db_env,
        artist_id=artist_id,
        user_id=user_id,
        video_id="sit-reaper",
        requested_ago_seconds=10,
    )
    claim = await worker_module._claim_next_job(
        worker_engine, worker_id="sit-reaper", lease_ttl=timedelta(seconds=120)
    )
    assert isinstance(claim, worker_module.ClaimedJob) and claim.id == job_id
    await _owner_execute(
        test_db_env,
        "UPDATE acquisition_job SET lease_expires_at = now() - interval '1 second' "
        "WHERE id = :id",
        {"id": job_id},
    )

    reaper = _make_worker(
        worker_engine,
        tmp_path,
        _NeverCalledAudioSource(),
        settings=WorkerSettings(max_lease_recoveries=max_lease_recoveries),
    )
    try:
        recovered = await asyncio.wait_for(
            reaper.reap_expired_leases(), timeout=_HANG_GUARD_SECONDS
        )
    except TimeoutError:
        pytest.fail(
            f"el reaper no terminó en {_HANG_GUARD_SECONDS}s: el job se quedó atascado "
            "en 'downloading' (D3-B2, atadura del reaper rota)"
        )
    assert recovered == 1

    job = (
        await _owner_rows(
            test_db_env,
            "SELECT state, locked_by, lease_expires_at FROM acquisition_job WHERE id = :id",
            {"id": job_id},
        )
    )[0]
    assert job["state"] == expected_state
    assert job["locked_by"] is None and job["lease_expires_at"] is None

    attempt = (
        await _owner_rows(
            test_db_env,
            "SELECT ended_at, error_class FROM job_attempt WHERE job_id = :id",
            {"id": job_id},
        )
    )[0]
    assert attempt["ended_at"] is not None
    assert attempt["error_class"] == expected_error_class


# ---------------------------------------------------------------------------
# 3) 55P03: la clave 4 retenida es «vacío», no un error.
# ---------------------------------------------------------------------------


async def test_clave_retenida_mas_alla_del_lock_timeout_es_vacio_y_al_soltarla_reclama(
    test_db_env: Settings,
    worker_engine: AsyncEngine,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Otra conexión retiene `pg_advisory_xact_lock(4, 0)` más allá del
    `lock_timeout` de 5 s de la función: el `55P03` resultante no sale del worker,
    no deja ninguna línea de aviso o error, el job sigue `queued` sin intento y la
    espera devuelta es el sondeo normal. Al soltar la clave, reclama y descarga.
    """
    artist_id = await _insert_artist(test_db_env)
    user_id = await _insert_user(test_db_env, "lock")
    job_id = await _insert_queued_job(
        test_db_env,
        artist_id=artist_id,
        user_id=user_id,
        video_id="sit-lock",
        requested_ago_seconds=10,
    )
    poll_seconds = WorkerSettings().job_poll_interval_seconds
    worker = _make_worker(worker_engine, tmp_path, _ScriptedAudioSource())

    holder_engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        holder: AsyncConnection
        async with holder_engine.connect() as holder:
            await holder.execute(text("SELECT pg_advisory_xact_lock(4, 0)"))
            with caplog.at_level(logging.DEBUG, logger="melora"):
                wait_seconds = await asyncio.wait_for(worker._claim_and_process(), timeout=60)
            await holder.rollback()
    finally:
        await holder_engine.dispose()

    assert wait_seconds == poll_seconds, "55P03 es 'vacío': vuelve a intentarlo tras el sondeo"
    ruidosos = [record for record in caplog.records if record.levelno >= logging.WARNING]
    assert ruidosos == [], f"el 55P03 no se registra: {[r.getMessage() for r in ruidosos]}"
    estado = (
        await _owner_rows(
            test_db_env, "SELECT state FROM acquisition_job WHERE id = :id", {"id": job_id}
        )
    )[0]
    assert estado["state"] == "queued"
    sin_intentos = await _owner_rows(test_db_env, "SELECT 1 FROM job_attempt")
    assert sin_intentos == []

    assert await _run_once_guarded(worker) is True, "soltada la clave, reclama"
    final = (
        await _owner_rows(
            test_db_env, "SELECT state FROM acquisition_job WHERE id = :id", {"id": job_id}
        )
    )[0]
    assert final["state"] == "available"


# ---------------------------------------------------------------------------
# 4) Freno de verdad.
# ---------------------------------------------------------------------------

_BRAKE_COLUMNS = ("brake_base_s", "brake_bot_base_s", "brake_max_s", "brake_decay_s")


@pytest.fixture
async def seconds_scale_brake(test_db_env: Settings, unpaced_scheduler: None):
    """Fija los tiempos del freno a segundos y los restaura al terminar. Se
    desmonta antes que `unpaced_scheduler`, que además limpia el estado del freno.
    """
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            original = (
                await connection.execute(
                    text(
                        "SELECT " + ", ".join(_BRAKE_COLUMNS)
                        + " FROM acquisition_scheduler WHERE id = 1"
                    )
                )
            ).one()
            await connection.execute(
                text(
                    "UPDATE acquisition_scheduler SET brake_base_s = 3, brake_bot_base_s = 3, "
                    "brake_max_s = 4, brake_decay_s = 3600 WHERE id = 1"
                )
            )
        yield
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    "UPDATE acquisition_scheduler SET "
                    + ", ".join(f"{name} = :{name}" for name in _BRAKE_COLUMNS)
                    + " WHERE id = 1"
                ),
                dict(zip(_BRAKE_COLUMNS, original, strict=True)),
            )
    finally:
        await engine.dispose()


@pytest.mark.usefixtures("seconds_scale_brake")
async def test_tras_un_rate_limited_el_worker_no_reclama_hasta_brake_until(
    test_db_env: Settings, worker_engine: AsyncEngine, tmp_path: Path
) -> None:
    """El job de A falla con `RATE_LIMITED`: el cierre informa y el planificador
    pone `brake_until`. La vuelta siguiente (con el job de B en cola y elegible) no
    reclama nada: devuelve `False`, no abre ningún intento y propone esperar como
    mucho hasta `brake_until`. Pasado `brake_until`, reclama el job de B.
    """
    artist_id = await _insert_artist(test_db_env)
    user_a = await _insert_user(test_db_env, "brake-a")
    user_b = await _insert_user(test_db_env, "brake-b")
    job_a = await _insert_queued_job(
        test_db_env,
        artist_id=artist_id,
        user_id=user_a,
        video_id="sit-brake-a",
        requested_ago_seconds=100,
    )
    job_b = await _insert_queued_job(
        test_db_env,
        artist_id=artist_id,
        user_id=user_b,
        video_id="sit-brake-b",
        requested_ago_seconds=50,
    )
    source = _ScriptedAudioSource(failing={"sit-brake-a": FailureClass.RATE_LIMITED})
    worker = _make_worker(worker_engine, tmp_path, source)

    assert await _run_once_guarded(worker) is True
    assert source.acquired_video_ids == ["sit-brake-a"]

    # El job de A, si volvió a la cola con espera, no debe reclamarse al acabar el
    # freno: así la reclamación posterior es sin ambigüedad la de B.
    await _owner_execute(
        test_db_env,
        "UPDATE acquisition_job SET next_attempt_at = now() + interval '1 hour' "
        "WHERE id = :id AND state = 'queued'",
        {"id": job_a},
    )
    scheduler = (
        await _owner_rows(
            test_db_env,
            "SELECT brake_level, brake_reason, brake_until, brake_until > now() AS is_braking "
            "FROM acquisition_scheduler WHERE id = 1",
        )
    )[0]
    assert scheduler["brake_level"] >= 1
    assert scheduler["brake_reason"] == "rate_limited"
    assert scheduler["is_braking"] is True
    brake_until: datetime = scheduler["brake_until"]
    attempts_before = await _owner_rows(test_db_env, "SELECT job_id FROM job_attempt")
    assert [row["job_id"] for row in attempts_before] == [job_a]

    wait_seconds = await asyncio.wait_for(worker._claim_and_process(), timeout=60)
    assert wait_seconds is not None and wait_seconds > 0
    assert wait_seconds <= WorkerSettings().job_poll_interval_seconds
    remaining = (brake_until - datetime.now(timezone.utc)).total_seconds()
    assert wait_seconds <= remaining + 1.0, "la espera sugerida no pasa de brake_until"
    during_brake = await _owner_rows(
        test_db_env, "SELECT id, state FROM acquisition_job WHERE id = :id", {"id": job_b}
    )
    assert during_brake[0]["state"] == "queued"
    assert [r["job_id"] for r in await _owner_rows(test_db_env, "SELECT job_id FROM job_attempt")] == [
        job_a
    ], "durante el freno no se abre ningún intento"

    await asyncio.sleep(max(0.0, (brake_until - datetime.now(timezone.utc)).total_seconds()) + 0.5)
    assert await _run_once_guarded(worker) is True, "pasado brake_until, reclama"
    assert source.acquired_video_ids == ["sit-brake-a", "sit-brake-b"]
    final_b = await _owner_rows(
        test_db_env, "SELECT state FROM acquisition_job WHERE id = :id", {"id": job_b}
    )
    assert final_b[0]["state"] == "available"
