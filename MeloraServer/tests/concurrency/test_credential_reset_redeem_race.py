"""I2 (M24a-4): carreras del canje del reset de credencial contra `melora_ci`, con el servicio real.

`CredentialResetRedeemService` y `UserStatusService` reales, el motor de `melora_app` y PostgreSQL de verdad; el
único añadido es un contador alrededor del hasher real. Misma forma que `test_invitation_register_race.py`.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from melora.audit.entry import CredentialResetRevokeCause
from melora.data.engine import create_app_engine
from melora.identity.credential_reset_redeem import (
    CredentialResetRedeemed,
    CredentialResetRedeemService,
    ResetInvalid,
)
from melora.identity.passwords import Argon2PasswordHasher, PasswordHashingSettings
from melora.identity.permission_store import PermissionStore
from melora.identity.redeem_code import code_hash, generate_code, normalize_code
from melora.identity.user_status_change import StatusChanged, UserStatusService
from melora.platform.config import Settings
from tests.concurrency.conftest import USER_PREFIX, query_rows, run_sql

import pytest

ROUND_DEADLINE_SECONDS = 90.0
_PASSWORD = "Violet-Harbor-Lantern-4821"
_OTHER_PASSWORD = "Copper-Meadow-Lantern-9137"
_WEAK_PASSWORD = "abc"
_INSTANCE_NAME = "Casa"
_HASHING = PasswordHashingSettings(memory_kib=19456, time_cost=2, parallelism=1, max_concurrency=4)
_SEEDED_HASH = "$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo"
_DELAYED_DISABLE_ROUNDS = 12
_DELAY_STEP_SECONDS = 0.02
_BURST_SIZE = 20
_BURST_MAX_FAILED_ATTEMPTS = 3


class CountingHasher:
    """Hasher real de Argon2 con un contador de llamadas a `hash`."""

    def __init__(self) -> None:
        self.real = Argon2PasswordHasher(_HASHING)
        self.calls = 0

    async def hash(self, password: str) -> str:
        self.calls += 1
        return await self.real.hash(password)


@pytest.fixture(autouse=True)
def _clean_resets(concurrency_settings: Settings):
    def clean() -> None:
        run_sql(
            concurrency_settings,
            [
                # `audit_event` es inmutable por disparador de fila: sólo el dueño la vacía con TRUNCATE.
                ("TRUNCATE audit_event", None),
                (
                    "DELETE FROM credential_reset WHERE user_id IN "
                    f"(SELECT id FROM app_user WHERE username LIKE '{USER_PREFIX}%')",
                    None,
                ),
                (f"DELETE FROM app_user WHERE username LIKE '{USER_PREFIX}%'", None),
            ],
        )

    clean()
    yield
    clean()


def _seed_user(settings: Settings, username: str, role: str, status: str = "active") -> uuid.UUID:
    user_id = uuid.uuid4()
    run_sql(
        settings,
        [
            (
                "INSERT INTO app_user (id, username, email, display_name, password_hash, "
                "role, status, created_at, updated_at, subject_digest, digest_key_version) "
                "VALUES (:id, :username, NULL, :username, :password_hash, "
                ":role, :status, now(), now(), "
                "sha256(convert_to(CAST(CAST(:id AS uuid) AS text), 'UTF8')), 1)",
                {
                    "id": user_id,
                    "username": username,
                    "role": role,
                    "status": status,
                    "password_hash": _SEEDED_HASH,
                },
            )
        ],
    )
    return user_id


def _seed_reset(settings: Settings, target_id: uuid.UUID, issuer_id: uuid.UUID) -> tuple[str, uuid.UUID]:
    code = generate_code()
    normalized = normalize_code(code)
    assert normalized is not None
    reset_id = uuid.uuid4()
    now = datetime.now(timezone.utc)
    run_sql(
        settings,
        [
            (
                "INSERT INTO credential_reset (id, user_id, token_hash, created_by_user_id, created_at, "
                "expires_at, link_base_url) VALUES (:id, :user, :hash, :issuer, :created, :expires, "
                "'http://localhost:8080')",
                {
                    "id": reset_id,
                    "user": target_id,
                    "hash": code_hash(normalized),
                    "issuer": issuer_id,
                    "created": now,
                    "expires": now + timedelta(days=1),
                },
            )
        ],
    )
    return code, reset_id


def _service(engine: Any, hasher: CountingHasher, max_failed_attempts: int) -> CredentialResetRedeemService:
    return CredentialResetRedeemService(
        engine=engine,
        permission_store=PermissionStore(engine),
        hasher=hasher,  # type: ignore[arg-type]
        instance_name=_INSTANCE_NAME,
        journal_preflight=lambda: None,
        journal_flush=_no_flush,
        unredeemable_hit=lambda client_key: (True, 0),
        max_failed_attempts=max_failed_attempts,
    )


def _reset_row(settings: Settings, reset_id: uuid.UUID) -> dict:
    return query_rows(
        settings,
        "SELECT used_at, revoked_at, failed_attempts FROM credential_reset WHERE id = :id",
        {"id": reset_id},
    )[0]


def _password_hash(settings: Settings, user_id: uuid.UUID) -> str:
    return query_rows(settings, "SELECT password_hash FROM app_user WHERE id = :id", {"id": user_id})[0][
        "password_hash"
    ]


def _audits(settings: Settings, action: str, target_id: uuid.UUID) -> list[dict]:
    return query_rows(
        settings,
        "SELECT * FROM audit_event WHERE action = :action AND target_user_id = :id",
        {"action": action, "id": target_id},
    )


async def _within_deadline(coroutine: Any) -> Any:
    return await asyncio.wait_for(coroutine, ROUND_DEADLINE_SECONDS)


def test_two_parallel_redemptions_of_the_same_code_have_one_winner(concurrency_settings: Settings) -> None:
    owner_id = _seed_user(concurrency_settings, f"{USER_PREFIX}rown1", "owner")
    issuer_id = _seed_user(concurrency_settings, f"{USER_PREFIX}radm1", "admin")
    target_id = _seed_user(concurrency_settings, f"{USER_PREFIX}rtgt1", "listener")
    assert owner_id != issuer_id
    code, reset_id = _seed_reset(concurrency_settings, target_id, issuer_id)
    hasher = CountingHasher()
    passwords = [_PASSWORD, _OTHER_PASSWORD]

    async def run() -> list[Any]:
        engine = create_app_engine(concurrency_settings)
        try:
            service = _service(engine, hasher, max_failed_attempts=10)
            return await _within_deadline(
                asyncio.gather(
                    *(
                        service.redeem(raw_code=code, new_password=password, client_key="ip")
                        for password in passwords
                    )
                )
            )
        finally:
            await engine.dispose()

    results = asyncio.run(run())

    winners = [index for index, result in enumerate(results) if isinstance(result, CredentialResetRedeemed)]
    losers = [result for result in results if isinstance(result, ResetInvalid)]
    assert len(winners) == 1, results
    assert len(losers) == 1, results
    stored = _password_hash(concurrency_settings, target_id)
    assert asyncio.run(hasher.real.verify(passwords[winners[0]], stored))
    assert not asyncio.run(hasher.real.verify(passwords[1 - winners[0]], stored))
    row = _reset_row(concurrency_settings, reset_id)
    assert row["used_at"] is not None
    assert row["revoked_at"] is None
    assert len(_audits(concurrency_settings, "users.credential_reset.redeemed", target_id)) == 1
    assert _audits(concurrency_settings, "users.credential_reset.revoked", target_id) == []
    # Cada reserva suma 1 y el canje del ganador devuelve 1: sobra una por cada perdedora que hasheó.
    assert row["failed_attempts"] == hasher.calls - 1


def test_burst_is_bounded_to_the_cap_of_hashes_and_revokes_once(concurrency_settings: Settings) -> None:
    _seed_user(concurrency_settings, f"{USER_PREFIX}rown2", "owner")
    issuer_id = _seed_user(concurrency_settings, f"{USER_PREFIX}radm2", "admin")
    # Objetivo desactivado: la fase 1 pasa, se reserva y se hashea, y la revalidación bajo bloqueo rechaza;
    # así ninguna petición canjea y el único freno es el tope de reservas.
    target_id = _seed_user(concurrency_settings, f"{USER_PREFIX}rtgt2", "listener", status="disabled")
    code, reset_id = _seed_reset(concurrency_settings, target_id, issuer_id)
    hasher = CountingHasher()
    passwords = [_WEAK_PASSWORD if index % 5 == 0 else _PASSWORD for index in range(_BURST_SIZE)]

    async def run() -> list[Any]:
        engine = create_app_engine(concurrency_settings)
        try:
            service = _service(engine, hasher, max_failed_attempts=_BURST_MAX_FAILED_ATTEMPTS)
            return await _within_deadline(
                asyncio.gather(
                    *(
                        service.redeem(raw_code=code, new_password=password, client_key="ip")
                        for password in passwords
                    )
                )
            )
        finally:
            await engine.dispose()

    results = asyncio.run(run())

    assert all(isinstance(result, ResetInvalid) for result in results), results
    assert hasher.calls <= _BURST_MAX_FAILED_ATTEMPTS, hasher.calls
    row = _reset_row(concurrency_settings, reset_id)
    assert row["used_at"] is None
    assert row["revoked_at"] is not None
    revokes = _audits(concurrency_settings, "users.credential_reset.revoked", target_id)
    assert len(revokes) == 1, revokes
    assert "system" in str(revokes[0])
    assert CredentialResetRevokeCause.FAILED_ATTEMPTS.value in str(revokes[0])
    assert _audits(concurrency_settings, "users.credential_reset.redeemed", target_id) == []
    assert _password_hash(concurrency_settings, target_id) == _SEEDED_HASH


@pytest.mark.parametrize("round_index", range(_DELAYED_DISABLE_ROUNDS))
def test_redeem_against_disabling_the_target(concurrency_settings: Settings, round_index: int) -> None:
    owner_id = _seed_user(concurrency_settings, f"{USER_PREFIX}rown3", "owner")
    issuer_id = _seed_user(concurrency_settings, f"{USER_PREFIX}radm3", "admin")
    target_id = _seed_user(concurrency_settings, f"{USER_PREFIX}rtgt3", "listener")
    code, reset_id = _seed_reset(concurrency_settings, target_id, issuer_id)
    hasher = CountingHasher()
    delay = round_index * _DELAY_STEP_SECONDS

    async def run() -> tuple[Any, Any]:
        engine = create_app_engine(concurrency_settings)
        try:
            redeem_service = _service(engine, hasher, max_failed_attempts=10)
            status_service = UserStatusService(
                engine=engine,
                permission_store=PermissionStore(engine),
                journal_preflight=lambda klass: None,
                journal_flush=_no_flush,
            )

            async def disable() -> Any:
                await asyncio.sleep(delay)
                return await status_service.disable(
                    actor_id=owner_id, session_id=uuid.uuid4(), target_id=target_id
                )

            return tuple(  # type: ignore[return-value]
                await _within_deadline(
                    asyncio.gather(
                        redeem_service.redeem(raw_code=code, new_password=_PASSWORD, client_key="ip"),
                        disable(),
                    )
                )
            )
        finally:
            await engine.dispose()

    redeem_result, disable_result = asyncio.run(run())

    assert isinstance(disable_result, StatusChanged), disable_result
    status = query_rows(
        concurrency_settings, "SELECT status FROM app_user WHERE id = :id", {"id": target_id}
    )[0]["status"]
    assert status == "disabled"
    row = _reset_row(concurrency_settings, reset_id)
    changed = _password_hash(concurrency_settings, target_id) != _SEEDED_HASH
    redeemed = _audits(concurrency_settings, "users.credential_reset.redeemed", target_id)
    if isinstance(redeem_result, CredentialResetRedeemed):
        assert changed
        assert row["used_at"] is not None
        assert len(redeemed) == 1
    else:
        assert isinstance(redeem_result, ResetInvalid), redeem_result
        assert not changed, "la contraseña cambió pero el canje respondió genérico"
        assert row["used_at"] is None
        assert row["revoked_at"] is not None, "la desactivación no revocó el reset pendiente"
        assert redeemed == []
    # El invariante pedido: contraseña cambiada + desactivado + reset sin consumir ni revocar no existe.
    assert not (changed and row["used_at"] is None and row["revoked_at"] is None)
    print(f"ROUND {round_index} delay={delay:.2f}: {type(redeem_result).__name__}")


async def _no_flush() -> None:
    return None
