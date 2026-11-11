"""`GET /api/v1/admin/downloads/queue` contra `melora_ci` (M24c-1a I1, spec m24c-downloads §1).

El SQL de `AdminQueueReader` se ejecuta aqui por primera vez contra Postgres: sintaxis (`FILTER`,
`bool_or`, `make_interval`, `greatest` con nulos), permisos de `melora_app` y reglas de conteo.
`acquisition_scheduler` es una fila unica que usa el resto de la bateria: se guarda y se restaura.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import httpx
import pytest
from sqlalchemy import text

from tests.integration.test_acquisition_failed_policy_before_convergence import (
    _TRUNCATE as _TRUNCATE_ACQUISITION,
    _insert_artist,
    _insert_track,
)
from tests.integration.test_me_password_end_to_end import (  # noqa: F401  (fixtures: pytest las resuelve por nombre)
    _Account,
    _Env,
    _account,
    client,
    env,
)

_PATH = "/api/v1/admin/downloads/queue"
_SCHEDULER_COLUMNS = (
    "max_parallel_jobs, admin_paused_at, brake_level, brake_until, brake_reason, last_signal_at, brake_decay_s"
)
_SCHEDULER_COLUMN_NAMES = tuple(name.strip() for name in _SCHEDULER_COLUMNS.split(","))


@pytest.fixture(autouse=True)
async def _clean_queue(env: _Env):
    """Vacia jobs antes y despues, y restaura la fila unica del planificador."""
    async with env.owner_engine.begin() as connection:
        await connection.execute(text(_TRUNCATE_ACQUISITION))
        original = (
            await connection.execute(text(f"SELECT {_SCHEDULER_COLUMNS} FROM acquisition_scheduler WHERE id = 1"))
        ).mappings().one()
        await connection.execute(
            text(
                "UPDATE acquisition_scheduler SET admin_paused_at = NULL, admin_paused_by = NULL, "
                "brake_level = 0, brake_until = NULL, "
                "brake_reason = NULL, last_signal_at = NULL WHERE id = 1"
            )
        )
    try:
        yield
    finally:
        assignments = ", ".join(f"{name} = :{name}" for name in _SCHEDULER_COLUMN_NAMES)
        async with env.owner_engine.begin() as connection:
            await connection.execute(text(_TRUNCATE_ACQUISITION))
            await connection.execute(
                text(f"UPDATE acquisition_scheduler SET {assignments} WHERE id = 1"), dict(original)
            )


class _Seeder:
    def __init__(self, env: _Env) -> None:
        self._env = env
        self._counter = 0

    async def job(
        self,
        state: str,
        requesters: list[tuple[_Account, str]],
        *,
        failure_class: str | None = None,
        has_available_asset: bool = False,
    ) -> uuid.UUID:
        """Un job con una pista propia y sus solicitantes `(cuenta, estado del solicitante)`."""
        self._counter += 1
        job_id = uuid.uuid4()
        now = datetime.now(timezone.utc)
        is_terminal = state in ("failed", "completed", "cancelled")
        async with self._env.owner_engine.begin() as connection:
            artist_id = await _insert_artist(connection)
            track_id = await _insert_track(connection, artist_id, variant_key=f"v{self._counter}")
            await connection.execute(
                text(
                    "INSERT INTO acquisition_job "
                    "(id, track_id, variant_key, state, failure_class, terminal_at, created_at, first_eligible_at) "
                    "VALUES (:id, :track_id, :variant_key, :state, :failure_class, :terminal_at, :now, :now)"
                ),
                {
                    "id": job_id,
                    "track_id": track_id,
                    "variant_key": f"v{self._counter}",
                    "state": state,
                    "failure_class": failure_class,
                    "terminal_at": now if is_terminal else None,
                    "now": now,
                },
            )
            if has_available_asset:
                asset_id = uuid.uuid4()
                await connection.execute(
                    text(
                        "INSERT INTO audio_asset (id, content_sha256, storage_ref, byte_size, "
                        "container, codec, bitrate_bps, sample_rate_hz, channels, "
                        "duration_ms_measured, source_kind, source_ref, acquired_at, "
                        "acquired_by_source_id, state) "
                        "VALUES (:id, :sha256, 'ref', 1000, 'm4a', 'aac', 128000, 44100, 2, "
                        "200000, 'youtube_music', 'video-id', :now, NULL, 'available')"
                    ),
                    {"id": asset_id, "sha256": uuid.uuid4().hex, "now": now},
                )
                await connection.execute(
                    text(
                        "INSERT INTO track_asset (track_id, asset_id, is_primary, bound_by, bound_at) "
                        "VALUES (:track_id, :asset_id, true, 'auto', :now)"
                    ),
                    {"track_id": track_id, "asset_id": asset_id, "now": now},
                )
            for account, requester_state in requesters:
                await connection.execute(
                    text(
                        "INSERT INTO job_requester (id, job_id, user_id, origin, state) "
                        "VALUES (:id, :job_id, :user_id, 'explicit_download', :state)"
                    ),
                    {"id": uuid.uuid4(), "job_id": job_id, "user_id": account.user_id, "state": requester_state},
                )
        return job_id


async def _set_scheduler(env: _Env, sql_assignments: str) -> None:
    async with env.owner_engine.begin() as connection:
        await connection.execute(text(f"UPDATE acquisition_scheduler SET {sql_assignments} WHERE id = 1"))


async def test_shared_running_job_counts_once_and_shows_in_both_accounts(env: _Env, client: httpx.AsyncClient) -> None:
    owner = await _account(env, "owner")
    first = await _account(env, "listener")
    second = await _account(env, "listener")
    seeder = _Seeder(env)
    await seeder.job("downloading", [(first, "active"), (second, "active")])
    await seeder.job("queued", [(first, "active")])

    response = await client.get(_PATH, headers=owner.headers)

    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["stats"] == {"downloading": 1, "queued": 1, "failed": 0, "retryable_failed": 0}
    accounts = {account["user_id"]: account for account in body["accounts"]}
    assert set(accounts) == {str(first.user_id), str(second.user_id)}
    assert accounts[str(first.user_id)]["jobs"] == 2
    assert accounts[str(first.user_id)]["tag"] == "active"
    assert accounts[str(second.user_id)]["jobs"] == 1
    assert accounts[str(second.user_id)]["tag"] == "active"
    assert body["accounts"][0]["user_id"] == str(first.user_id)
    assert body["pause"] == {"paused": False, "paused_at": None, "paused_by": None}
    assert body["brake"] == {"state": "none", "reason": None, "until": None}
    assert body["max_parallel_jobs_limit"] == 4


async def test_stats_counting_rules(env: _Env, client: httpx.AsyncClient) -> None:
    owner = await _account(env, "owner")
    first = await _account(env, "listener")
    second = await _account(env, "listener")
    seeder = _Seeder(env)
    await seeder.job("queued", [(first, "active"), (second, "active")])  # compartido: 1
    await seeder.job("paused", [(second, "paused")])  # queued: 1
    await seeder.job("awaiting_pick", [(first, "active")])  # fuera de queued y de las cuentas
    await seeder.job("queued", [(first, "cancelled")])  # sin solicitante vivo: no cuenta
    await seeder.job("failed", [(first, "cancelled"), (second, "cancelled")], failure_class="transient")  # no cuenta
    await seeder.job("failed", [(first, "active"), (second, "cancelled")], failure_class="transient")  # failed + reintentable
    await seeder.job("failed", [(second, "active")], failure_class="not_found")  # failed, no reintentable
    await seeder.job("failed", [(second, "active")], failure_class="poison")  # failed, no reintentable

    response = await client.get(_PATH, headers=owner.headers)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["stats"] == {"downloading": 0, "queued": 2, "failed": 3, "retryable_failed": 1}
    accounts = {account["user_id"]: account for account in body["accounts"]}
    assert accounts[str(first.user_id)]["jobs"] == 1
    assert accounts[str(second.user_id)]["jobs"] == 2
    assert {account["tag"] for account in accounts.values()} == {"queued"}


async def test_failed_job_with_available_track_does_not_count(env: _Env, client: httpx.AsyncClient) -> None:
    owner = await _account(env, "owner")
    requester = await _account(env, "listener")
    seeder = _Seeder(env)
    # Reintentable y con solicitante vivo, pero la pista ya suena: no cuenta (M24c-6 §6.3.1).
    await seeder.job("failed", [(requester, "active")], failure_class="transient", has_available_asset=True)
    # Control sin asset: cuenta en las dos cifras.
    await seeder.job("failed", [(requester, "active")], failure_class="transient")

    response = await client.get(_PATH, headers=owner.headers)

    assert response.status_code == 200, response.text
    assert response.json()["stats"] == {"downloading": 0, "queued": 0, "failed": 1, "retryable_failed": 1}


@pytest.mark.parametrize(
    ("assignments", "expected_state"),
    [
        # `brake_until` ya paso y `brake_decay_s` tambien: el olvido perezoso lo borra.
        ("brake_level = 2, brake_reason = 'rate_limited', brake_until = now() - interval '2 hours', "
         "last_signal_at = now() - interval '2 hours', brake_decay_s = 3600", "none"),
        # Paso `brake_until`, pero no `brake_decay_s`: recuperandose.
        ("brake_level = 2, brake_reason = 'rate_limited', brake_until = now() - interval '10 seconds', "
         "last_signal_at = now() - interval '10 seconds', brake_decay_s = 3600", "recovering"),
        # `brake_until` en el futuro: activo.
        ("brake_level = 1, brake_reason = 'rate_limited', brake_until = now() + interval '5 minutes', "
         "last_signal_at = now(), brake_decay_s = 3600", "active"),
        # Sin `last_signal_at`: `greatest` ignora el nulo y manda `brake_until`.
        ("brake_level = 1, brake_reason = 'rate_limited', brake_until = now() - interval '2 hours', "
         "last_signal_at = NULL, brake_decay_s = 3600", "none"),
    ],
    ids=["forgotten", "recovering", "active", "null_last_signal"],
)
async def test_brake_state(env: _Env, client: httpx.AsyncClient, assignments: str, expected_state: str) -> None:
    owner = await _account(env, "owner")
    await _set_scheduler(env, assignments)

    response = await client.get(_PATH, headers=owner.headers)

    assert response.status_code == 200, response.text
    brake = response.json()["brake"]
    assert brake["state"] == expected_state
    if expected_state == "none":
        assert brake == {"state": "none", "reason": None, "until": None}
    else:
        assert brake["reason"] == "rate_limited"
        assert brake["until"] is not None


async def test_listener_gets_403_with_no_store(env: _Env, client: httpx.AsyncClient) -> None:
    listener = await _account(env, "listener")

    response = await client.get(_PATH, headers=listener.headers)

    assert response.status_code == 403, response.text
    assert response.json()["code"] == "auth.permission_denied"
    assert response.headers["cache-control"] == "no-store"


async def test_admin_pause_shows_with_unknown_author(env: _Env, client: httpx.AsyncClient) -> None:
    owner = await _account(env, "owner")
    await _set_scheduler(env, "admin_paused_at = now()")

    response = await client.get(_PATH, headers=owner.headers)

    assert response.status_code == 200, response.text
    pause = response.json()["pause"]
    assert pause["paused"] is True
    assert pause["paused_at"] is not None
    assert pause["paused_by"] is None
