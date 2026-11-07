"""I-c (M24a-3): carreras del registro por invitación contra `melora_ci`, con el servicio real.

`InvitationRegisterService` y `UserStatusService` reales, el motor de `melora_app` y PostgreSQL de verdad; el
único añadido es un contador alrededor del hasher real. Las carreras son las de la base, no las de un doble.
Sin selectores ni procesos hijos: todo corre en un bucle de eventos dentro de `asyncio.run`, con plazo.
"""

from __future__ import annotations

import asyncio
import dataclasses
import hashlib
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from melora.audit.entry import InvitationRevokeCause
from melora.data.engine import create_app_engine
from melora.identity.invitation_register import (
    InvitationInvalid,
    InvitationRegisterService,
    Registered,
    UsernameTaken,
)
from melora.identity.passwords import Argon2PasswordHasher, PasswordHashingSettings
from melora.identity.permission_store import PermissionStore
from melora.identity.redeem_code import code_hash, generate_code, normalize_code
from melora.identity.user_status_change import StatusChanged, UserStatusService
from melora.platform.config import Settings
from melora.platform.keyring import Keyring
from tests.concurrency.conftest import USER_PREFIX, query_rows, run_sql

import pytest
from sqlalchemy import text

ROUND_DEADLINE_SECONDS = 90.0
_PASSWORD = "Violet-Harbor-Lantern-4821"
_INSTANCE_NAME = "Casa"
_KEYRING = Keyring(active_version=1, keys_by_version={1: bytes(range(32))})
_HASHING = PasswordHashingSettings(memory_kib=19456, time_cost=2, parallelism=1, max_concurrency=4)
_DELAYED_DISABLE_ROUNDS = 12
_DELAY_STEP_SECONDS = 0.02


class CountingHasher:
    """Hasher real de Argon2 con un contador de llamadas a `hash`."""

    def __init__(self) -> None:
        self._real = Argon2PasswordHasher(_HASHING)
        self.calls = 0

    async def hash(self, password: str) -> str:
        self.calls += 1
        return await self._real.hash(password)


@pytest.fixture(autouse=True)
def _clean_invitations(concurrency_settings: Settings):
    def clean() -> None:
        run_sql(
            concurrency_settings,
            [
                # `audit_event` es inmutable por disparador de fila y referencia `app_user` con RESTRICT:
                # sólo el dueño puede vaciarla (TRUNCATE no dispara disparadores de fila), igual que
                # `test_owner_bootstrap.py`. `melora_ci` es de pruebas y la usa una batería a la vez.
                ("TRUNCATE audit_event", None),
                (
                    "DELETE FROM invitation WHERE created_by_user_id IN "
                    f"(SELECT id FROM app_user WHERE username LIKE '{USER_PREFIX}%')",
                    None,
                ),
                (f"DELETE FROM app_user WHERE username LIKE '{USER_PREFIX}%'", None),
            ],
        )

    clean()
    yield
    clean()


def _seed_user(settings: Settings, username: str, role: str) -> uuid.UUID:
    user_id = uuid.uuid4()
    run_sql(
        settings,
        [
            (
                "INSERT INTO app_user (id, username, email, display_name, password_hash, "
                "role, status, created_at, updated_at, subject_digest, digest_key_version) "
                "VALUES (:id, :username, NULL, :username, "
                "'$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo', "
                ":role, 'active', now(), now(), "
                "sha256(convert_to(CAST(CAST(:id AS uuid) AS text), 'UTF8')), 1)",
                {"id": user_id, "username": username, "role": role},
            )
        ],
    )
    return user_id


def _seed_invitation(settings: Settings, issuer_id: uuid.UUID) -> tuple[str, uuid.UUID]:
    code = generate_code()
    normalized = normalize_code(code)
    assert normalized is not None
    invitation_id = uuid.uuid4()
    now = datetime.now(timezone.utc)
    run_sql(
        settings,
        [
            (
                "INSERT INTO invitation (id, code_hash, offered_role, created_by_user_id, created_at, "
                "expires_at, max_uses, uses, link_base_url) VALUES (:id, :hash, 'listener', :issuer, "
                ":created, :expires, 1, 0, 'http://localhost:8080')",
                {
                    "id": invitation_id,
                    "hash": code_hash(normalized),
                    "issuer": issuer_id,
                    "created": now,
                    "expires": now + timedelta(days=7),
                },
            )
        ],
    )
    return code, invitation_id


def _service(engine: Any, hasher: CountingHasher, max_failed_attempts: int) -> InvitationRegisterService:
    return InvitationRegisterService(
        engine=engine,
        permission_store=PermissionStore(engine),
        journal_preflight=lambda klass: None,
        keyring_provider=lambda: _KEYRING,
        hasher=hasher,  # type: ignore[arg-type]
        instance_name=_INSTANCE_NAME,
        unredeemable_hit=lambda client_key: (True, 0),
        max_failed_attempts=max_failed_attempts,
    )


def _invitation(settings: Settings, invitation_id: uuid.UUID) -> dict:
    return query_rows(
        settings,
        "SELECT uses, failed_attempts, revoked_at FROM invitation WHERE id = :id",
        {"id": invitation_id},
    )[0]


def _audits(settings: Settings, action: str, invitation_id: uuid.UUID) -> list[dict]:
    return query_rows(
        settings,
        "SELECT * FROM audit_event WHERE action = :action AND resource_id = :id",
        {"action": action, "id": str(invitation_id)},
    )


def _users_named(settings: Settings, prefix: str) -> list[dict]:
    return query_rows(
        settings, "SELECT id, username FROM app_user WHERE username LIKE :p", {"p": f"{prefix}%"}
    )


async def _within_deadline(coroutine: Any) -> Any:
    return await asyncio.wait_for(coroutine, ROUND_DEADLINE_SECONDS)


def test_same_code_five_parallel_registrations_create_one_account(concurrency_settings: Settings) -> None:
    owner_id = _seed_user(concurrency_settings, f"{USER_PREFIX}own1", "owner")
    code, invitation_id = _seed_invitation(concurrency_settings, owner_id)
    hasher = CountingHasher()
    names = [f"{USER_PREFIX}same{n}" for n in range(5)]

    async def run() -> list[Any]:
        engine = create_app_engine(concurrency_settings)
        try:
            service = _service(engine, hasher, max_failed_attempts=10)
            return await _within_deadline(
                asyncio.gather(
                    *(
                        service.register(
                            raw_code=code, username=name, password=_PASSWORD, client_key="ip"
                        )
                        for name in names
                    )
                )
            )
        finally:
            await engine.dispose()

    results = asyncio.run(run())

    registered = [r for r in results if isinstance(r, Registered)]
    invalid = [r for r in results if isinstance(r, InvitationInvalid)]
    assert len(registered) == 1, results
    assert len(invalid) == 4, results
    created = [row for row in _users_named(concurrency_settings, f"{USER_PREFIX}same")]
    assert [row["id"] for row in created] == [registered[0].user_id]
    row = _invitation(concurrency_settings, invitation_id)
    assert row["uses"] == 1
    assert row["revoked_at"] is None
    assert len(_audits(concurrency_settings, "invitations.redeem", invitation_id)) == 1
    assert _audits(concurrency_settings, "invitations.revoke", invitation_id) == []
    # failed_attempts: cada petición que reservó (y por tanto hasheó) suma 1; el ganador lo devuelve al
    # canjear y las perdedoras que reservaron antes del commit no lo devuelven (la revalidación bajo bloqueo
    # las rechaza sin tocar el contador). Las que leyeron tras el commit no reservaron ni hashearon.
    assert 1 <= hasher.calls <= 5
    assert row["failed_attempts"] == hasher.calls - 1


def test_burst_with_taken_username_is_bounded_to_three_hashes(concurrency_settings: Settings) -> None:
    owner_name = f"{USER_PREFIX}own2"
    owner_id = _seed_user(concurrency_settings, owner_name, "owner")
    code, invitation_id = _seed_invitation(concurrency_settings, owner_id)
    hasher = CountingHasher()

    async def run() -> list[Any]:
        engine = create_app_engine(concurrency_settings)
        try:
            service = _service(engine, hasher, max_failed_attempts=3)
            return await _within_deadline(
                asyncio.gather(
                    *(
                        service.register(
                            raw_code=code, username=owner_name, password=_PASSWORD, client_key="ip"
                        )
                        for _ in range(8)
                    )
                )
            )
        finally:
            await engine.dispose()

    results = asyncio.run(run())

    assert hasher.calls <= 3, hasher.calls
    assert hasher.calls >= 1
    assert all(isinstance(r, (InvitationInvalid, UsernameTaken)) for r in results), results
    # R5: un "reserva sin fila" con el contador en el tope revoca ya la invitación (B1), aunque haya reservas
    # en vuelo; a esas, la revalidación bajo bloqueo les da InvitationInvalid en vez de UsernameTaken. Por eso
    # ya no todo hash acaba en un nombre ocupado: sólo los que llegaron al bloqueo antes de la revocación.
    assert sum(isinstance(r, UsernameTaken) for r in results) <= hasher.calls
    row = _invitation(concurrency_settings, invitation_id)
    assert row["uses"] == 0
    assert row["revoked_at"] is not None
    assert row["failed_attempts"] == hasher.calls
    revokes = _audits(concurrency_settings, "invitations.revoke", invitation_id)
    assert len(revokes) == 1, revokes
    assert "system" in str(revokes[0])
    assert InvitationRevokeCause.FAILED_ATTEMPTS.value in str(revokes[0])
    assert _audits(concurrency_settings, "invitations.redeem", invitation_id) == []
    assert len(_users_named(concurrency_settings, owner_name)) == 1


@pytest.mark.parametrize("round_index", range(_DELAYED_DISABLE_ROUNDS))
def test_register_against_disabling_the_issuer(concurrency_settings: Settings, round_index: int) -> None:
    owner_id = _seed_user(concurrency_settings, f"{USER_PREFIX}own3", "owner")
    admin_id = _seed_user(concurrency_settings, f"{USER_PREFIX}adm3", "admin")
    code, invitation_id = _seed_invitation(concurrency_settings, admin_id)
    new_name = f"{USER_PREFIX}new3"
    hasher = CountingHasher()
    delay = round_index * _DELAY_STEP_SECONDS

    async def run() -> tuple[Any, Any]:
        engine = create_app_engine(concurrency_settings)
        try:
            register_service = _service(engine, hasher, max_failed_attempts=10)
            status_service = UserStatusService(
                engine=engine,
                permission_store=PermissionStore(engine),
                journal_preflight=lambda klass: None,
                journal_flush=_no_flush,
            )

            async def disable() -> Any:
                await asyncio.sleep(delay)
                return await status_service.disable(
                    actor_id=owner_id, session_id=uuid.uuid4(), target_id=admin_id
                )

            return tuple(  # type: ignore[return-value]
                await _within_deadline(
                    asyncio.gather(
                        register_service.register(
                            raw_code=code, username=new_name, password=_PASSWORD, client_key="ip"
                        ),
                        disable(),
                    )
                )
            )
        finally:
            await engine.dispose()

    register_result, disable_result = asyncio.run(run())

    assert isinstance(disable_result, StatusChanged), disable_result
    status = query_rows(
        concurrency_settings, "SELECT status FROM app_user WHERE id = :id", {"id": admin_id}
    )[0]["status"]
    assert status == "disabled"
    row = _invitation(concurrency_settings, invitation_id)
    revokes = _audits(concurrency_settings, "invitations.revoke", invitation_id)
    created = _users_named(concurrency_settings, new_name)
    if isinstance(register_result, Registered):
        assert len(created) == 1
        assert row["uses"] == 1
        assert row["revoked_at"] is None
        assert revokes == [], "la desactivación revocó una invitación ya usada"
        assert len(_audits(concurrency_settings, "invitations.redeem", invitation_id)) == 1
    else:
        assert isinstance(register_result, InvitationInvalid), register_result
        assert created == []
        assert row["uses"] == 0
        assert row["revoked_at"] is not None
        assert len(revokes) == 1, revokes
        assert "issuer_lost_authority" in str(revokes[0])
        assert _audits(concurrency_settings, "invitations.redeem", invitation_id) == []
    # Para el informe: qué orden salió en cada vuelta.
    print(f"ROUND {round_index} delay={delay:.2f}: {type(register_result).__name__}")


async def _no_flush() -> None:
    return None
