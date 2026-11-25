"""Arnés del Scheduler Concurrency Gate (ADR-0028 §8, spec m15-queue.md §4), pieza G-a.

Selectores = procesos del sistema operativo (`multiprocessing`, `spawn`) que ejecutan el
bucle real del worker contra `melora_ci`. Estas pruebas:

- llevan el marcador `concurrency` y **no corren** salvo que se pida con `-m concurrency`,
  así que `pytest tests` y `pytest tests/integration` no las arrastran;
- no pueden correr a la vez que otra batería del servidor: comparten la base `melora_ci`
  y el estado global de `acquisition_scheduler`;
- no aceptan `pytest-xdist` (`-n`).

**Ningún proceso huérfano, como mecanismo** (`.claude/rules/background-tasks.md`):
1. los selectores son `daemon=True`;
2. cada hijo se asigna a un Job Object de Windows con `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`
   (vía `ctypes`; el venv no tiene `pywin32` ni `psutil`): si el proceso de pytest muere,
   Windows mata a los hijos;
3. cada repetición tiene un plazo global; al vencer, falla y mata;
4. un registro de procesos lanzados y un barrido final que mata lo que quede;
5. el propio hijo sale solo pasado un tiempo máximo.

Para la muerte a mitad (G-b): en Windows no hay `kill -9`; `SelectorHandle.kill()` es
`Process.kill()`, o sea `TerminateProcess`.
"""

from __future__ import annotations

import asyncio
import ctypes
import dataclasses
import multiprocessing
import os
import sys
import time
import uuid
from collections.abc import Iterator
from ctypes import wintypes
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations
from melora.platform.config import BACKUP_DIR, Settings, load_dotenv_into_environ, load_settings
from tests.concurrency.selector_process import SelectorConfig, selector_main, trap_main

REPETITIONS = 20
USER_PREFIX = "cc-"
#: Plazo global de una repetición, de la siembra al cierre. Vencido, falla y mata.
REPETITION_DEADLINE_SECONDS = 60.0
#: Vida máxima de un hijo aunque nadie se lo pida: por encima del plazo anterior.
CHILD_MAX_LIFETIME_SECONDS = REPETITION_DEADLINE_SECONDS + 30.0
CHILD_JOIN_SECONDS = 5.0
_TRACK_DURATION_MS = 149_181
#: Límites de las conexiones del propio proceso de pytest (siembra, reinicio, consultas de las
#: afirmaciones), en ms. El plazo de `REPETITION_DEADLINE_SECONDS` sólo vigila a los selectores:
#: sin esto, una espera de bloqueo en una de estas conexiones cuelga la batería (medido: una
#: pasada de `test_caps.py` se quedó más de 25 min). Con ellos un bloqueo falla.
PYTEST_LOCK_TIMEOUT_MS = 15_000
PYTEST_STATEMENT_TIMEOUT_MS = 60_000

_TRUNCATE = (
    "TRUNCATE lastfm_loved_item, lastfm_loved_sync, mix_item, mix_candidate_resolution, recommendation_item, playlist_item, playlist_import, lastfm_love_sent, lastfm_love_queue, scrobble_outbox, lastfm_link_pending, lastfm_link, playlist, track_like, saved_album, followed_artist, "
    "followed_external_artist, bulk_download_item, "
    "bulk_download_request, listen, job_event, job_attempt, job_requester, "
    "acquisition_job, match_candidate, match_resolution, demo_catalog_row, "
    "track_recording, track_asset, audio_asset, "
    "track_artist, artist_provider_ref, album_provider_ref, album_track, track, album, artist"
)

# Lista del ADR §8: columnas de ejecución de acquisition_scheduler que se reinician.
_RESET_EXECUTION_STATE = (
    "UPDATE acquisition_scheduler SET next_start_not_before = NULL, brake_level = 0, "
    "brake_until = NULL, brake_reason = NULL, clean_since_brake = 0, last_signal_at = NULL, "
    "brake_signal_jobs = '{}', unavailable_streak_jobs = '{}', admin_paused_at = NULL "
    "WHERE id = 1"
)
_CASE_CONFIGURATION = {
    "max_parallel_jobs": 4,
    "per_user_slot_share": 0.5,
    "start_interval_ms": 0,
    "start_jitter": 0,
    "admin_priority_max_share": 0.5,
    "max_queue_wait_s": 3600,
    "claim_scan_limit": 16,
}

#: Valores del freno a segundos (I17, G-c1); `SchedulerRepetition.configure_brake` los fija y la
#: fixture de sesión los restaura con el resto de la configuración.
BRAKE_CONFIGURATION = {
    "brake_base_s": 2,
    "brake_bot_base_s": 3,
    "brake_max_s": 8,
    "brake_clean_to_recover": 3,
    "brake_decay_s": 3600,
}
_RESTORED_COLUMNS = [*_CASE_CONFIGURATION, *BRAKE_CONFIGURATION]

_UNFINISHED_JOB_STATES ="('queued', 'downloading', 'validating')"


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers",
        "concurrency: Scheduler Concurrency Gate; lanza procesos reales contra melora_ci y "
        "no puede correr con otra batería (se pide con -m concurrency)",
    )


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    here = Path(__file__).parent
    selected = "concurrency" in (config.getoption("-m") or "")
    for item in items:
        if here not in Path(str(item.fspath)).parents:
            continue
        item.add_marker(pytest.mark.concurrency)
        if not selected:
            item.add_marker(pytest.mark.skip(reason="arnés de concurrencia: use -m concurrency"))
    if selected and any(here not in Path(str(i.fspath)).parents for i in items):
        raise pytest.UsageError(
            "el arnés de concurrencia no corre junto a otra batería: "
            "ejecute solo tests/concurrency con -m concurrency"
        )


def pytest_sessionstart(session: pytest.Session) -> None:
    if getattr(session.config.option, "numprocesses", None):
        raise pytest.UsageError("el arnés de concurrencia no admite pytest-xdist")


# ---------------------------------------------------------------------------
# Job Object de Windows (ctypes): KILL_ON_JOB_CLOSE
# ---------------------------------------------------------------------------

_JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
_JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS = 9
_PROCESS_SET_QUOTA = 0x0100
_PROCESS_TERMINATE = 0x0001


class _BasicLimitInformation(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64),
        ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", wintypes.DWORD),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", wintypes.DWORD),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", wintypes.DWORD),
        ("SchedulingClass", wintypes.DWORD),
    ]


class _IoCounters(ctypes.Structure):
    _fields_ = [
        ("ReadOperationCount", ctypes.c_uint64),
        ("WriteOperationCount", ctypes.c_uint64),
        ("OtherOperationCount", ctypes.c_uint64),
        ("ReadTransferCount", ctypes.c_uint64),
        ("WriteTransferCount", ctypes.c_uint64),
        ("OtherTransferCount", ctypes.c_uint64),
    ]


class _ExtendedLimitInformation(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", _BasicLimitInformation),
        ("IoInfo", _IoCounters),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


class KillOnCloseJob:
    """Job Object cuyo cierre mata a todos los procesos asignados."""

    def __init__(self) -> None:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateJobObjectW.restype = wintypes.HANDLE
        kernel32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
        kernel32.SetInformationJobObject.restype = wintypes.BOOL
        kernel32.SetInformationJobObject.argtypes = [
            wintypes.HANDLE,
            ctypes.c_int,
            wintypes.LPVOID,
            wintypes.DWORD,
        ]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
        kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        self._kernel32 = kernel32
        handle = kernel32.CreateJobObjectW(None, None)
        if not handle:
            raise ctypes.WinError(ctypes.get_last_error())
        information = _ExtendedLimitInformation()
        information.BasicLimitInformation.LimitFlags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not kernel32.SetInformationJobObject(
            handle,
            _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS,
            ctypes.byref(information),
            ctypes.sizeof(information),
        ):
            error = ctypes.WinError(ctypes.get_last_error())
            kernel32.CloseHandle(handle)
            raise error
        self._handle: Any = handle

    def assign(self, pid: int) -> None:
        process_handle = self._kernel32.OpenProcess(
            _PROCESS_SET_QUOTA | _PROCESS_TERMINATE, False, pid
        )
        if not process_handle:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            if not self._kernel32.AssignProcessToJobObject(self._handle, process_handle):
                raise ctypes.WinError(ctypes.get_last_error())
        finally:
            self._kernel32.CloseHandle(process_handle)

    def close(self) -> None:
        if self._handle:
            self._kernel32.CloseHandle(self._handle)
            self._handle = None


# ---------------------------------------------------------------------------
# Selectores
# ---------------------------------------------------------------------------


@dataclasses.dataclass
class SelectorHandle:
    index: int
    process: Any

    @property
    def pid(self) -> int:
        return self.process.pid

    def kill(self) -> None:
        """Muerte a mitad: `TerminateProcess` en Windows (no hay `kill -9`)."""
        self.process.kill()


class SelectorFleet:
    """Procesos lanzados por la sesión, con registro de PID y barrido final."""

    def __init__(self, job: KillOnCloseJob) -> None:
        self._job = job
        self._context = multiprocessing.get_context("spawn")
        self._launched: list[SelectorHandle] = []

    def start(
        self, count: int, work_dir: Path, config: SelectorConfig | None = None
    ) -> tuple[list[SelectorHandle], Any]:
        stop_event = self._context.Event()
        handles: list[SelectorHandle] = []
        for index in range(count):
            process = self._context.Process(
                target=selector_main,
                args=(
                    index,
                    stop_event,
                    work_dir / f"selector-{index}",
                    CHILD_MAX_LIFETIME_SECONDS,
                    config,
                ),
                daemon=True,
                name=f"cc-selector-{index}",
            )
            process.start()
            handle = SelectorHandle(index, process)
            self._launched.append(handle)
            handles.append(handle)
            self._job.assign(process.pid)
        return handles, stop_event

    def new_event(self) -> Any:
        return self._context.Event()

    def start_trap(self) -> tuple[SelectorHandle, Any, Any, Any]:
        """Lanza el selector trampa; devuelve `(handle, reclamadas, pid_backend, listo)`."""
        claimed_count = self._context.Value("i", -1)
        backend_pid = self._context.Value("i", 0)
        ready_event = self._context.Event()
        process = self._context.Process(
            target=trap_main,
            args=(claimed_count, backend_pid, ready_event, CHILD_MAX_LIFETIME_SECONDS),
            daemon=True,
            name="cc-trap",
        )
        process.start()
        handle = SelectorHandle(-1, process)
        self._launched.append(handle)
        self._job.assign(process.pid)
        return handle, claimed_count, backend_pid, ready_event

    def stop(self, handles: list[SelectorHandle], stop_event: Any) -> None:
        stop_event.set()
        for handle in handles:
            handle.process.join(CHILD_JOIN_SECONDS)
            if handle.process.is_alive():
                handle.kill()
                handle.process.join(CHILD_JOIN_SECONDS)

    def sweep(self) -> None:
        """Mata todo lo lanzado que siga vivo."""
        for handle in self._launched:
            if handle.process.is_alive():
                handle.kill()
                handle.process.join(CHILD_JOIN_SECONDS)
        self._launched.clear()


@pytest.fixture(scope="session")
def selector_fleet() -> Iterator[SelectorFleet]:
    if sys.platform != "win32":
        pytest.skip("el Job Object de este arnés es de Windows")
    job = KillOnCloseJob()
    fleet = SelectorFleet(job)
    try:
        yield fleet
    finally:
        fleet.sweep()
        job.close()


# ---------------------------------------------------------------------------
# Base de pruebas y repetición
# ---------------------------------------------------------------------------


@pytest.fixture(scope="session")
def concurrency_settings(tmp_path_factory: pytest.TempPathFactory) -> Settings:
    """Ajustes de la sesion contra la base de pruebas, sin ver ningun volumen real.

    Es una fixture de ambito de sesion: pytest la construye ANTES que las autouse de
    ambito de funcion de `tests/conftest.py` (las que redirigen `/backups` y
    `/data/instance`), asi que `load_settings()` aqui devolveria el directorio de copias
    REAL durante toda la sesion. Por eso `backup_dir` se redirige aqui mismo, igual que
    `test_settings` de integracion. `tests/architecture/test_session_fixtures_do_not_see_real_volumes.py`
    falla si una fixture de ambito mayor que funcion resuelve la configuracion sin hacerlo.

    El volumen de instancia (`_INSTANCE_ROOT`) no es un campo de `Settings`: se lee al llamar
    a `security_journal_directory()`, y alli si manda la guarda de funcion.
    """
    load_dotenv_into_environ()
    test_db_name = os.environ.get("MELORA_TEST_DB_NAME")
    if not test_db_name:
        pytest.skip("MELORA_TEST_DB_NAME no está definida")
    assert test_db_name != "melora", "el arnés de concurrencia nunca corre contra `melora`"
    # Los hijos `spawn` heredan el entorno: así resuelven la misma base.
    os.environ["MELORA_DB_NAME"] = test_db_name
    settings = dataclasses.replace(
        load_settings(),
        db_name=test_db_name,
        backup_dir=str(tmp_path_factory.mktemp("backups-volume")),
        nightly_backup_enabled=False,
    )
    real_backup_dir = Path(BACKUP_DIR)
    backup_path = Path(settings.backup_dir)
    assert backup_path != real_backup_dir and real_backup_dir not in backup_path.parents, (
        "los ajustes de concurrencia ven el volumen real de copias"
    )
    return settings


def bounded_owner_engine(settings: Settings) -> AsyncEngine:
    """Motor del dueño para el proceso de pytest, con `lock_timeout` y `statement_timeout`."""
    return create_async_engine(
        settings.owner_database_url,
        poolclass=NullPool,
        connect_args={
            "server_settings": {
                "lock_timeout": str(PYTEST_LOCK_TIMEOUT_MS),
                "statement_timeout": str(PYTEST_STATEMENT_TIMEOUT_MS),
            }
        },
    )


def bounded_worker_engine(settings: Settings) -> AsyncEngine:
    """Motor con el rol del worker para el proceso de pytest, con los mismos límites que
    `bounded_owner_engine`: un bloqueo falla en vez de colgar la batería."""
    return create_async_engine(
        settings.worker_database_url,
        poolclass=NullPool,
        connect_args={
            "server_settings": {
                "lock_timeout": str(PYTEST_LOCK_TIMEOUT_MS),
                "statement_timeout": str(PYTEST_STATEMENT_TIMEOUT_MS),
            }
        },
    )


def run_sql(settings: Settings, statements: list[tuple[str, dict | None]]) -> None:
    async def execute() -> None:
        engine = bounded_owner_engine(settings)
        try:
            async with engine.begin() as connection:
                for sql, params in statements:
                    await connection.execute(text(sql), params or {})
        finally:
            await engine.dispose()

    asyncio.run(execute())


def query_rows(settings: Settings, sql: str, params: dict | None = None) -> list[dict]:
    async def fetch() -> list[dict]:
        engine = bounded_owner_engine(settings)
        try:
            async with engine.connect() as connection:
                result = await connection.execute(text(sql), params or {})
                return [dict(row) for row in result.mappings()]
        finally:
            await engine.dispose()

    return asyncio.run(fetch())


@pytest.fixture(scope="session", autouse=True)
def _scheduler_configuration_restored(concurrency_settings: Settings) -> Iterator[None]:
    """Migra a la cabeza y devuelve el planificador de `melora_ci` a como estaba."""
    asyncio.run(apply_migrations())
    names = _RESTORED_COLUMNS
    original = query_rows(
        concurrency_settings,
        "SELECT " + ", ".join(names) + " FROM acquisition_scheduler WHERE id = 1",
    )[0]
    try:
        yield
    finally:
        run_sql(
            concurrency_settings,
            [
                (_TRUNCATE, None),
                (f"DELETE FROM app_user WHERE username LIKE '{USER_PREFIX}%'", None),
                (_RESET_EXECUTION_STATE, None),
                (
                    "UPDATE acquisition_scheduler SET "
                    + ", ".join(f"{name} = :{name}" for name in names)
                    + " WHERE id = 1",
                    original,
                ),
            ],
        )


@dataclasses.dataclass(frozen=True)
class Topology:
    """Cómo se reparten los 4 slots del Gate: B = 4 procesos × 1 slot, A = 1 proceso × 4."""

    name: str
    processes: int
    worker_slots: int


TOPOLOGY_B = Topology("B", processes=4, worker_slots=1)
TOPOLOGY_A = Topology("A", processes=1, worker_slots=4)


@pytest.fixture(params=[TOPOLOGY_B, TOPOLOGY_A], ids=lambda topology: topology.name)
def topology(request: pytest.FixtureRequest) -> Topology:
    return request.param


class SchedulerRepetition:
    """Una repetición: siembra, selectores, espera acotada, lectura de intentos y X4."""

    def __init__(
        self,
        settings: Settings,
        fleet: SelectorFleet,
        work_dir: Path,
        topology: Topology = TOPOLOGY_B,
    ) -> None:
        self.settings = settings
        self.topology = topology
        self._fleet = fleet
        self._work_dir = work_dir
        self._deadline = time.monotonic() + REPETITION_DEADLINE_SECONDS
        self.seeded_job_count = 0

    def configure(self, **overrides: int | float) -> None:
        """Reinicia la ejecución del planificador y fija la configuración del caso."""
        configuration = {**_CASE_CONFIGURATION, **overrides}
        run_sql(
            self.settings,
            [
                (_TRUNCATE, None),
                (f"DELETE FROM app_user WHERE username LIKE '{USER_PREFIX}%'", None),
                (_RESET_EXECUTION_STATE, None),
                (
                    "UPDATE acquisition_scheduler SET "
                    + ", ".join(f"{name} = :{name}" for name in configuration)
                    + " WHERE id = 1",
                    configuration,
                ),
            ],
        )

    def seed(self, *, users: int, jobs_per_user: int) -> None:
        """`users` usuarios, cada uno con `jobs_per_user` jobs `queued` propios."""
        self._seed_plan(
            users,
            [
                (user_index, f"cc-{user_index}-{job_index}")
                for user_index in range(users)
                for job_index in range(jobs_per_user)
            ],
        )

    def seed_videos(self, video_ids: list[str], *, users: int = 4) -> None:
        """Un job `queued` por vídeo, repartidos entre `users` usuarios en orden circular."""
        self._seed_plan(users, [(index % users, video) for index, video in enumerate(video_ids)])

    def _seed_plan(self, users: int, plan: list[tuple[int, str]]) -> None:
        artist_id = uuid.uuid4()
        statements: list[tuple[str, dict | None]] = [
            (
                "INSERT INTO artist (id, name, name_normalized, normalizer_version, created_at) "
                "VALUES (:id, 'Artist', 'artist', 1, now())",
                {"id": artist_id},
            )
        ]
        user_ids = [uuid.uuid4() for _ in range(users)]
        for user_index, user_id in enumerate(user_ids):
            statements.append(
                (
                    "INSERT INTO app_user (id, username, email, display_name, password_hash, "
                    "role, status, created_at, updated_at, subject_digest, digest_key_version) "
                    "VALUES (:id, :username, :email, 'Concurrency', "
                    "'$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo', "
                    "'listener', 'active', now(), now(), "
                    "sha256(convert_to(CAST(CAST(:id AS uuid) AS text), 'UTF8')), 1)",
                    {
                        "id": user_id,
                        "username": f"{USER_PREFIX}user-{user_index}",
                        "email": f"{USER_PREFIX}user-{user_index}@example.test",
                    },
                )
            )
        for user_index, video_id in plan:
            user_id = user_ids[user_index]
            track_id, job_id = uuid.uuid4(), uuid.uuid4()
            statements += [
                (
                    "INSERT INTO track (id, title, title_normalized, primary_artist_id, "
                    "duration_ms_canonical, version_type, explicitness, version_label, "
                    "is_official_audio, variant_key, normalizer_version, created_at) "
                    "VALUES (:id, 'T', 't', :artist_id, :duration_ms, 'original', "
                    "'explicit', '', true, :variant_key, 1, now())",
                    {
                        "id": track_id,
                        "artist_id": artist_id,
                        "duration_ms": _TRACK_DURATION_MS,
                        "variant_key": video_id,
                    },
                ),
                (
                    "INSERT INTO track_recording (id, track_id, video_id, confidence) "
                    "VALUES (:id, :track_id, :video_id, 'asserted')",
                    {"id": uuid.uuid4(), "track_id": track_id, "video_id": video_id},
                ),
                (
                    "INSERT INTO acquisition_job (id, track_id, variant_key, state) "
                    "VALUES (:id, :track_id, :variant_key, 'queued')",
                    {"id": job_id, "track_id": track_id, "variant_key": video_id},
                ),
                (
                    "INSERT INTO job_requester (id, job_id, user_id, origin, state, "
                    "requested_at) VALUES (:id, :job_id, :user_id, 'explicit_download', "
                    "'active', now())",
                    {"id": uuid.uuid4(), "job_id": job_id, "user_id": user_id},
                ),
            ]
        run_sql(self.settings, statements)
        self.seeded_job_count = len(plan)

    def seed_job_counts(self, counts: list[int]) -> None:
        """Un usuario por elemento de `counts`, con tantos jobs `queued` propios.

        Siembra con `INSERT ... SELECT generate_series` (una transacción): sembrar
        miles de jobs con un bucle de Python por job tardaría más que la prueba. Los
        vídeos se llaman `cc-{usuario}-{n}`, igual que `seed`.
        """
        artist_id = uuid.uuid4()
        statements: list[tuple[str, dict | None]] = [
            (
                "INSERT INTO artist (id, name, name_normalized, normalizer_version, created_at) "
                "VALUES (:id, 'Artist', 'artist', 1, now())",
                {"id": artist_id},
            )
        ]
        for user_index, job_count in enumerate(counts):
            statements += self._user_statements(user_index)
            statements += self._bulk_job_statements(artist_id, user_index, job_count)
        run_sql(self.settings, statements)
        self.seeded_job_count = sum(counts)

    def set_virtual_time(self, user_index: int, virtual_time: float) -> None:
        """Fija `V_u` de un usuario sembrado (historial de uso previo, estado persistente).

        Falla si la fila `user_scheduler_state` no existe: la creaba la siembra.
        """
        run_sql(
            self.settings,
            [
                (
                    "UPDATE user_scheduler_state SET virtual_time = :virtual_time "
                    "WHERE user_id = (SELECT id FROM app_user WHERE username = :username)",
                    {"virtual_time": virtual_time, "username": f"{USER_PREFIX}user-{user_index}"},
                )
            ],
        )
        stored = query_rows(
            self.settings,
            "SELECT virtual_time FROM user_scheduler_state WHERE user_id = "
            "(SELECT id FROM app_user WHERE username = :username)",
            {"username": f"{USER_PREFIX}user-{user_index}"},
        )
        assert [row["virtual_time"] for row in stored] == [virtual_time], "V_u no quedó fijado"

    def insert_job(self, user_index: int, video_id: str) -> None:
        """Un job `queued` más para un usuario ya sembrado (llegada tardía)."""
        artist_id = query_rows(self.settings, "SELECT id FROM artist WHERE name = 'Artist'")[0]["id"]
        user_id = query_rows(
            self.settings,
            "SELECT id FROM app_user WHERE username = :username",
            {"username": f"{USER_PREFIX}user-{user_index}"},
        )[0]["id"]
        self._seed_job_rows(artist_id, user_id, video_id)

    def _user_statements(self, user_index: int) -> list[tuple[str, dict | None]]:
        return [
            (
                "INSERT INTO app_user (id, username, email, display_name, password_hash, "
                "role, status, created_at, updated_at, subject_digest, digest_key_version) "
                "VALUES (gen_random_uuid(), :username, :email, 'Concurrency', "
                "'$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo', "
                "'listener', 'active', now(), now(), "
                "sha256(convert_to(gen_random_uuid()::text, 'UTF8')), 1)",
                {
                    "username": f"{USER_PREFIX}user-{user_index}",
                    "email": f"{USER_PREFIX}user-{user_index}@example.test",
                },
            )
        ]

    def _bulk_job_statements(
        self, artist_id: uuid.UUID, user_index: int, job_count: int
    ) -> list[tuple[str, dict | None]]:
        params = {
            "artist_id": artist_id,
            "duration_ms": _TRACK_DURATION_MS,
            "count": job_count,
            "prefix": f"cc-{user_index}-",
            "username": f"{USER_PREFIX}user-{user_index}",
        }
        return [
            (
                "CREATE TEMP TABLE seed_ids ON COMMIT DROP AS "
                "SELECT CAST(:prefix AS text) || n AS video_id, gen_random_uuid() AS track_id, "
                "gen_random_uuid() AS job_id FROM generate_series(0, CAST(:count AS integer) - 1) AS n",
                params,
            ),
            (
                "INSERT INTO track (id, title, title_normalized, primary_artist_id, "
                "duration_ms_canonical, version_type, explicitness, version_label, "
                "is_official_audio, variant_key, normalizer_version, created_at) "
                "SELECT track_id, 'T', 't', :artist_id, :duration_ms, 'original', 'explicit', "
                "'', true, video_id, 1, now() FROM seed_ids",
                params,
            ),
            (
                "INSERT INTO track_recording (id, track_id, video_id, confidence) "
                "SELECT gen_random_uuid(), track_id, video_id, 'asserted' FROM seed_ids",
                params,
            ),
            (
                "INSERT INTO acquisition_job (id, track_id, variant_key, state) "
                "SELECT job_id, track_id, video_id, 'queued' FROM seed_ids",
                params,
            ),
            (
                "INSERT INTO job_requester (id, job_id, user_id, origin, state, requested_at) "
                "SELECT gen_random_uuid(), job_id, "
                "(SELECT id FROM app_user WHERE username = :username), "
                "'explicit_download', 'active', now() FROM seed_ids",
                params,
            ),
            ("DROP TABLE seed_ids", None),
        ]

    def _seed_job_rows(self, artist_id: uuid.UUID, user_id: uuid.UUID, video_id: str) -> None:
        track_id, job_id = uuid.uuid4(), uuid.uuid4()
        run_sql(
            self.settings,
            [
                (
                    "INSERT INTO track (id, title, title_normalized, primary_artist_id, "
                    "duration_ms_canonical, version_type, explicitness, version_label, "
                    "is_official_audio, variant_key, normalizer_version, created_at) "
                    "VALUES (:id, 'T', 't', :artist_id, :duration_ms, 'original', "
                    "'explicit', '', true, :variant_key, 1, now())",
                    {
                        "id": track_id,
                        "artist_id": artist_id,
                        "duration_ms": _TRACK_DURATION_MS,
                        "variant_key": video_id,
                    },
                ),
                (
                    "INSERT INTO track_recording (id, track_id, video_id, confidence) "
                    "VALUES (:id, :track_id, :video_id, 'asserted')",
                    {"id": uuid.uuid4(), "track_id": track_id, "video_id": video_id},
                ),
                (
                    "INSERT INTO acquisition_job (id, track_id, variant_key, state) "
                    "VALUES (:id, :track_id, :variant_key, 'queued')",
                    {"id": job_id, "track_id": track_id, "variant_key": video_id},
                ),
                (
                    "INSERT INTO job_requester (id, job_id, user_id, origin, state, "
                    "requested_at) VALUES (:id, :job_id, :user_id, 'explicit_download', "
                    "'active', now())",
                    {"id": uuid.uuid4(), "job_id": job_id, "user_id": user_id},
                ),
            ],
        )
        self.seeded_job_count += 1

    def _topology_config(self, config: SelectorConfig | None) -> SelectorConfig:
        """`config` con `worker_slots` de la topología de la repetición."""
        base = config or SelectorConfig()
        return dataclasses.replace(
            base,
            settings_overrides={**base.settings_overrides, "worker_slots": self.topology.worker_slots},
        )

    def run_topology_until_drained(self, config: SelectorConfig | None = None) -> None:
        """`run_selectors_until_drained` con los procesos y slots de la topología."""
        self.run_selectors_until_drained(self.topology.processes, self._topology_config(config))

    def start_topology(self, config: SelectorConfig | None = None) -> tuple[list[SelectorHandle], Any]:
        """`start_selectors` con los procesos y slots de la topología."""
        return self.start_selectors(self.topology.processes, self._topology_config(config))

    def run_selectors_until_drained(
        self, selector_count: int, config: SelectorConfig | None = None
    ) -> None:
        """Lanza los selectores y espera a que no quede ningún job sin terminar."""
        handles, stop_event = self._fleet.start(selector_count, self._work_dir, config)
        try:
            while True:
                pending = query_rows(
                    self.settings,
                    "SELECT count(*) AS n FROM acquisition_job "
                    f"WHERE state IN {_UNFINISHED_JOB_STATES}",
                )[0]["n"]
                if pending == 0:
                    return
                dead = [h.pid for h in handles if not h.process.is_alive()]
                if dead:
                    pytest.fail(f"un selector murió solo (pid {dead}); quedaban {pending} jobs")
                if time.monotonic() > self._deadline:
                    pytest.fail(
                        f"plazo de repetición vencido ({REPETITION_DEADLINE_SECONDS:.0f} s) "
                        f"con {pending} jobs sin terminar"
                    )
                time.sleep(0.05)
        finally:
            self._fleet.stop(handles, stop_event)

    def configure_brake(self, **overrides: int | float) -> None:
        """`configure` más los valores del freno a segundos (`BRAKE_CONFIGURATION`)."""
        self.configure(**{**BRAKE_CONFIGURATION, **overrides})

    def hold_jobs(self, video_ids: list[str]) -> None:
        """Aparta jobs de la reclamación (`next_attempt_at` a una hora vista)."""
        self._set_next_attempt_at(video_ids, "now() + interval '1 hour'")

    def release_jobs(self, video_ids: list[str]) -> None:
        self._set_next_attempt_at(video_ids, "NULL")

    def _set_next_attempt_at(self, video_ids: list[str], value_sql: str) -> None:
        run_sql(
            self.settings,
            [
                (
                    f"UPDATE acquisition_job SET next_attempt_at = {value_sql} "
                    "WHERE variant_key = ANY(:video_ids)",
                    {"video_ids": video_ids},
                )
            ],
        )

    def job_id_of(self, video_id: str) -> uuid.UUID:
        return query_rows(
            self.settings,
            "SELECT id FROM acquisition_job WHERE variant_key = :video_id",
            {"video_id": video_id},
        )[0]["id"]

    def scheduler_row(self) -> dict:
        return query_rows(
            self.settings,
            "SELECT brake_level, brake_until, brake_reason, clean_since_brake, last_signal_at, "
            "brake_signal_jobs, unavailable_streak_jobs, "
            "extract(epoch FROM (brake_until - last_signal_at)) AS brake_span_s, "
            "clock_timestamp() AS db_now FROM acquisition_scheduler WHERE id = 1",
        )[0]

    def new_event(self) -> Any:
        return self._fleet.new_event()

    def start_selectors(
        self, selector_count: int, config: SelectorConfig
    ) -> tuple[list[SelectorHandle], Any]:
        return self._fleet.start(selector_count, self._work_dir, config)

    def stop_selectors(self, handles: list[SelectorHandle], stop_event: Any) -> None:
        self._fleet.stop(handles, stop_event)

    def wait_until(
        self,
        description: str,
        condition: Any,
        handles: list[SelectorHandle],
        timeout_seconds: float | None = None,
    ) -> Any:
        """Sondea `condition()` hasta que devuelve algo verdadero; falla al vencer
        `timeout_seconds` (o el plazo de la repetición) o si un selector muere solo.
        Devuelve lo que devolvió."""
        own_deadline = None if timeout_seconds is None else time.monotonic() + timeout_seconds
        while True:
            result = condition()
            if result:
                return result
            dead = [h.pid for h in handles if not h.process.is_alive()]
            if dead:
                pytest.fail(f"un selector murió solo (pid {dead}) esperando: {description}")
            if own_deadline is not None and time.monotonic() > own_deadline:
                pytest.fail(f"pasaron {timeout_seconds:.0f} s esperando: {description}")
            if time.monotonic() > self._deadline:
                pytest.fail(
                    f"plazo de repetición vencido ({REPETITION_DEADLINE_SECONDS:.0f} s) "
                    f"esperando: {description}"
                )
            time.sleep(0.02)

    def attempts(self) -> list[dict]:
        """Intentos por `started_at`, con ambos extremos del reloj de la base."""
        return query_rows(
            self.settings,
            "SELECT attempt.job_id, job.variant_key AS video_id, attempt.attempt_no, "
            "attempt.worker_id, attempt.started_at, attempt.ended_at, attempt.error_class, "
            "attempt.scheduler_outcome "
            "FROM job_attempt AS attempt JOIN acquisition_job AS job ON job.id = attempt.job_id "
            "ORDER BY attempt.started_at, attempt.job_id",
        )

    def assert_every_active_requester_has_scheduler_state(self) -> None:
        """X4: todo usuario con solicitudes `active` tiene fila `user_scheduler_state`."""
        missing = query_rows(
            self.settings,
            "SELECT DISTINCT requester.user_id FROM job_requester AS requester "
            "WHERE requester.state = 'active' AND NOT EXISTS ("
            "  SELECT 1 FROM user_scheduler_state AS state_row "
            "  WHERE state_row.user_id = requester.user_id)",
        )
        assert missing == [], f"X4: solicitudes active sin user_scheduler_state: {missing}"


@pytest.fixture
def scheduler_repetition(
    concurrency_settings: Settings,
    selector_fleet: SelectorFleet,
    tmp_path: Path,
    topology: Topology,
) -> Iterator[SchedulerRepetition]:
    repetition = SchedulerRepetition(concurrency_settings, selector_fleet, tmp_path, topology)
    try:
        yield repetition
    finally:
        selector_fleet.sweep()
        run_sql(
            concurrency_settings,
            [
                (_TRUNCATE, None),
                (f"DELETE FROM app_user WHERE username LIKE '{USER_PREFIX}%'", None),
                (_RESET_EXECUTION_STATE, None),
            ],
        )


def assert_effective_rank_is_the_derivation(run: SchedulerRepetition) -> None:
    """`eff_*` de toda solicitud viva = derivación de ADR-0028 §5.2, calculada aquí aparte:
    suelta => (-1, NULL, NULL); si no, el item vivo de menor `position` (a igualdad, el lote más
    reciente y luego el de menor id) en un lote activo del propio usuario."""
    requesters = query_rows(
        run.settings,
        "SELECT id, job_id, user_id, loose_requested_at, eff_local_rank, eff_bulk_created_at, "
        "eff_bulk_id FROM job_requester WHERE state IN ('active', 'paused')",
    )
    items = query_rows(
        run.settings,
        "SELECT item.job_id, item.position, bulk.user_id, bulk.created_at, bulk.id AS bulk_id "
        "FROM bulk_download_item AS item JOIN bulk_download_request AS bulk "
        "ON bulk.id = item.bulk_id WHERE bulk.state = 'active' "
        "AND item.state IN ('deferred', 'active', 'needs_pick') AND item.job_id IS NOT NULL",
    )
    for requester in requesters:
        candidates = [
            item
            for item in items
            if item["job_id"] == requester["job_id"] and item["user_id"] == requester["user_id"]
        ]
        if requester["loose_requested_at"] is not None or not candidates:
            expected = (-1, None, None)
        else:
            head = min(
                candidates,
                key=lambda item: (item["position"], -item["created_at"].timestamp(), item["bulk_id"]),
            )
            expected = (head["position"], head["created_at"], head["bulk_id"])
        actual = (
            requester["eff_local_rank"],
            requester["eff_bulk_created_at"],
            requester["eff_bulk_id"],
        )
        assert actual == expected, (
            f"eff_* de la solicitud {requester['id']} es {actual} y la derivación da {expected}"
        )


def peak_overlap(attempts: list[dict]) -> tuple[int, Any]:
    """Pico de intentos solapados por intervalos `[started_at, ended_at)`.

    Devuelve `(pico, instante en que se alcanzó por primera vez)`. En un empate de
    instantes, el fin va antes que el inicio (el intervalo es semiabierto). Un intento
    sin `ended_at` sigue abierto para siempre.
    """
    events: list[tuple[Any, int]] = []
    for attempt in attempts:
        events.append((attempt["started_at"], 1))
        if attempt["ended_at"] is not None:
            events.append((attempt["ended_at"], -1))
    events.sort(key=lambda event: (event[0], event[1]))
    running = peak = 0
    peak_at = None
    for instant, delta in events:
        running += delta
        if running > peak:
            peak, peak_at = running, instant
    return peak, peak_at
