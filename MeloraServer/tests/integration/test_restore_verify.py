"""Paso 7 de la reconciliacion (ADR-0004 §8.4, M25 P4-8): verificacion en fallo cerrado.

Se siembra con el dueno y se verifica como `melora_app`, el rol con el que corre la reconciliacion. La fixture limpia
lo sembrado y deja `restore_reconciliation` en `idle`.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from melora.audit.tombstone import compute_subject_digest, generate_pseudonym
from melora.backup.reconciliation_purge import purge_resurrected_identities
from melora.backup.reconciliation_verify import verify_no_residue
from melora.data.migrate import apply_migrations
from melora.platform.config import Settings
from melora.platform.keyring import Keyring
from melora.platform.security_journal.reconcile import EffectiveRecord, JournalReconciliationError

pytestmark = pytest.mark.asyncio

_PREFIX = "verify-"
_KEYRING = Keyring(active_version=2, keys_by_version={1: bytes(range(32)), 2: bytes(range(32, 64))})
_SEEDED_PSEUDONYMS: list[str] = []

_INSERT_USER = text(
    "INSERT INTO app_user (id, username, email, display_name, password_hash, role, status, created_at, "
    "updated_at, subject_digest, digest_key_version) VALUES (:id, :username, :username || '@x.test', 'V', "
    "'$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo', 'listener', 'active', now(), now(), "
    "sha256(convert_to(:seed, 'UTF8')), 1)"
)
_INSERT_TOMBSTONE = text(
    "INSERT INTO user_tombstone (id, subject_digest, digest_key_version, pseudonym, deleted_at) "
    "VALUES (gen_random_uuid(), (SELECT subject_digest FROM app_user WHERE id = :id), 1, :pseudonym, now())"
)


@pytest.fixture
async def engines(test_db_env: Settings):
    await apply_migrations()
    owner = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    # Con el rol con que la reconciliacion corre en produccion (ADR-0004 §8.4); el nombre es historico.
    app = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    async with owner.connect() as conn:
        assert (await conn.execute(text("SELECT current_database()"))).scalar_one() == test_db_env.db_name
    await _cleanup(owner)
    try:
        yield owner, app
    finally:
        await _cleanup(owner)
        await owner.dispose()
        await app.dispose()


async def _cleanup(owner: AsyncEngine) -> None:
    async with owner.begin() as conn:
        await conn.execute(text("UPDATE restore_reconciliation SET state = 'idle', claimed_by = NULL, lease_expires_at = NULL WHERE id = 1"))
        await conn.execute(text("UPDATE acquisition_scheduler SET admin_paused_at = NULL, admin_paused_by = NULL WHERE id = 1"))
        await conn.execute(text("DELETE FROM playlist WHERE name = 'verify'"))
        # `audit_event` es de solo anexar: solo se puede vaciar, y hace falta antes de borrar usuarios (RESTRICT).
        await conn.execute(text("TRUNCATE audit_event"))
        await conn.execute(text("DELETE FROM app_user WHERE username LIKE :p"), {"p": _PREFIX + "%"})
        await conn.execute(text("DELETE FROM user_tombstone WHERE pseudonym = ANY(:p)"), {"p": _SEEDED_PSEUDONYMS})
        _SEEDED_PSEUDONYMS.clear()


async def _seed(owner: AsyncEngine, *, playlist: bool = False, actor: bool = False, target: bool = False) -> uuid.UUID:
    user_id = uuid.uuid4()
    pseudonym = generate_pseudonym()
    _SEEDED_PSEUDONYMS.append(pseudonym)
    async with owner.begin() as conn:
        await conn.execute(_INSERT_USER, {"id": user_id, "username": _PREFIX + user_id.hex[:12], "seed": str(user_id)})
        await conn.execute(_INSERT_TOMBSTONE, {"id": user_id, "pseudonym": pseudonym})
        if playlist:
            await conn.execute(
                text("INSERT INTO playlist (id, user_id, name) VALUES (:id, :u, 'verify')"), {"id": uuid.uuid4(), "u": user_id}
            )
        if actor or target:
            await conn.execute(
                text(
                    "INSERT INTO audit_event (id, action, outcome, actor_kind, actor_user_id, actor_session_id, "
                    "target_user_id, change_summary) VALUES (gen_random_uuid(), 'users.delete', 'succeeded', "
                    ":kind, :actor, :session, :target, '{}'::jsonb)"
                ),
                {
                    "kind": "user" if actor else "system",
                    "actor": user_id if actor else None,
                    "session": uuid.uuid4() if actor else None,
                    "target": user_id if target else None,
                },
            )
    return user_id


def _records(*user_ids: uuid.UUID, version: int = 1) -> list[EffectiveRecord]:
    return [
        EffectiveRecord(
            generation=2,
            subject_digest=compute_subject_digest(_KEYRING, user_id, key_version=version),
            digest_key_version=version,
            at="2026-11-01T10:20:30.123456Z",
            payload={},
        )
        for user_id in user_ids
    ]


async def _verify(app: AsyncEngine, records: list[EffectiveRecord]):
    async with app.connect() as connection:
        try:
            return await verify_no_residue(connection, _KEYRING, records)
        finally:
            await connection.rollback()


async def test_tras_una_purga_completa_la_verificacion_pasa(engines) -> None:
    owner, app = engines
    user_id = await _seed(owner, playlist=True, actor=True, target=True)
    async with owner.begin() as conn:
        await conn.execute(
            text("UPDATE restore_reconciliation SET state = 'running', claimed_by = 'test', lease_expires_at = now() + interval '1 hour' WHERE id = 1")
        )
    async with owner.connect() as conn:
        pseudonym = (
            await conn.execute(
                text(
                    "SELECT t.pseudonym FROM app_user u JOIN user_tombstone t ON t.subject_digest = u.subject_digest "
                    "WHERE u.id = :id"
                ),
                {"id": user_id},
            )
        ).scalar_one()
    await purge_resurrected_identities(app, {user_id: pseudonym})

    result = await _verify(app, _records(user_id))

    assert result.columns_checked > 0


async def test_un_residuo_en_una_tabla_del_registro_falla_con_tabla_y_recuento_sin_user_id(engines) -> None:
    owner, app = engines
    user_id = await _seed(owner, playlist=True)

    with pytest.raises(JournalReconciliationError) as excinfo:
        await _verify(app, _records(user_id))

    message = str(excinfo.value)
    assert "playlist.user_id=1" in message
    assert str(user_id) not in message and user_id.hex not in message
    assert compute_subject_digest(_KEYRING, user_id, key_version=1).hex() not in message


async def test_un_residuo_en_actor_user_id_falla(engines) -> None:
    owner, app = engines
    user_id = await _seed(owner, actor=True)
    with pytest.raises(JournalReconciliationError) as excinfo:
        await _verify(app, _records(user_id))
    assert "audit_event.actor_user_id=1" in str(excinfo.value)
    assert "audit_event.target_user_id" not in str(excinfo.value)


async def test_un_residuo_en_target_user_id_falla(engines) -> None:
    owner, app = engines
    user_id = await _seed(owner, target=True)
    with pytest.raises(JournalReconciliationError) as excinfo:
        await _verify(app, _records(user_id))
    assert "audit_event.target_user_id=1" in str(excinfo.value)
    assert "audit_event.actor_user_id" not in str(excinfo.value)


async def test_un_usuario_sin_tombstone_vigente_no_es_residuo(engines) -> None:
    owner, app = engines
    user_id = await _seed(owner, playlist=True, actor=True, target=True)
    other = uuid.uuid4()

    await _verify(app, _records(other))
    # Con el tombstone del propio usuario, en cualquiera de las dos versiones de clave, si hay residuo.
    for version in (1, 2):
        with pytest.raises(JournalReconciliationError):
            await _verify(app, _records(user_id, version=version))
