"""Paso 4, fase A de la reconciliacion (ADR-0004 §8.4, D-89, D-385): contencion por digest.

`melora_ci` es compartida: cada prueba trabaja dentro de una transaccion del dueno que se deshace siempre.
Como la base puede tener otras filas, los recuentos se comparan contra lo que habia antes de sembrar.
"""

from __future__ import annotations

import logging
import secrets
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.pool import NullPool

from melora.audit.tombstone import compute_subject_digest, generate_pseudonym
from melora.data.migrate import apply_migrations
from melora.platform.config import Settings
from melora.platform.keyring import Keyring
from melora.platform.security_journal.reconcile import (
    REVOKE_REASON_RESTORE_CONTAINMENT,
    EffectiveRecord,
    JournalReconciliationError,
    contain_resurrected_identities,
)

pytestmark = pytest.mark.asyncio

_OLD_KEY = bytes(range(32))
_NEW_KEY = bytes(range(32, 64))
# La version 1 ya no es la activa: es la situacion de un tombstone anterior a una rotacion del llavero.
_ROTATED_KEYRING = Keyring(active_version=2, keys_by_version={1: _OLD_KEY, 2: _NEW_KEY})


@pytest.fixture(autouse=True)
async def _migrated(test_db_env: Settings):
    await apply_migrations()


@pytest.fixture
async def connection(test_db_env: Settings):
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    async with engine.connect() as conn:
        assert (await conn.execute(text("SELECT current_database()"))).scalar_one() == test_db_env.db_name
        try:
            yield conn
        finally:
            await conn.rollback()
    await engine.dispose()


def _record(user_id: uuid.UUID, version: int, pseudonym: str | None = None) -> EffectiveRecord:
    digest = compute_subject_digest(_ROTATED_KEYRING, user_id, key_version=version)
    return EffectiveRecord(
        generation=2,
        subject_digest=digest,
        digest_key_version=version,
        at="2026-11-01T10:20:30.123456Z",
        payload={
            "tombstone": {
                "id": str(uuid.uuid4()),
                "subject_digest": digest.hex(),
                "digest_key_version": version,
                "pseudonym": pseudonym or generate_pseudonym(),
                "deleted_at": "2026-11-01T10:20:30+00:00",
            }
        },
    )


async def _insert_user(connection: AsyncConnection) -> uuid.UUID:
    user_id = uuid.uuid4()
    suffix = user_id.hex[:12]
    await connection.execute(
        text(
            "INSERT INTO app_user (id, username, email, display_name, password_hash, "
            "role, status, created_at, updated_at, subject_digest, digest_key_version) "
            "VALUES (:id, :username, :email, 'Contencion', "
            "'$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo', "
            "'listener', 'active', now(), now(), sha256(convert_to(CAST(CAST(:id AS uuid) AS text), 'UTF8')), 1)"
        ),
        {"id": user_id, "username": f"contencion-{suffix}", "email": f"contencion-{suffix}@example.test"},
    )
    return user_id


async def _insert_session_with_token(connection: AsyncConnection, user_id: uuid.UUID) -> uuid.UUID:
    session_id = uuid.uuid4()
    await connection.execute(
        text(
            "INSERT INTO session (id, user_id, access_token_hash, access_token_expires_at, device_name, "
            "platform, device_id, remember_device, created_at, last_seen_at, expires_at, absolute_expires_at) "
            "VALUES (:id, :user_id, :access_hash, now() + interval '1 hour', 'dispositivo', 'test', :device_id, "
            "false, now(), now(), now() + interval '1 day', now() + interval '1 day')"
        ),
        {"id": session_id, "user_id": user_id, "access_hash": secrets.token_bytes(32), "device_id": str(uuid.uuid4())},
    )
    await connection.execute(
        text(
            "INSERT INTO refresh_token (id, session_id, token_hash, status, created_at, expires_at) "
            "VALUES (:id, :session_id, :token_hash, 'active', now(), now() + interval '1 day')"
        ),
        {"id": uuid.uuid4(), "session_id": session_id, "token_hash": secrets.token_bytes(32)},
    )
    return session_id


async def _insert_pending_invitation(connection: AsyncConnection, creator_id: uuid.UUID) -> uuid.UUID:
    invitation_id = uuid.uuid4()
    await connection.execute(
        text(
            "INSERT INTO invitation (id, code_hash, offered_role, created_by_user_id, created_at, expires_at, "
            "max_uses, link_base_url) VALUES (:id, :code_hash, 'listener', :creator, now() - interval '1 minute', "
            "now() + interval '1 day', 1, 'https://example.test')"
        ),
        {"id": invitation_id, "code_hash": secrets.token_bytes(32), "creator": creator_id},
    )
    return invitation_id


async def _insert_credential_reset(
    connection: AsyncConnection, target_id: uuid.UUID, issuer_id: uuid.UUID, *, used: bool = False
) -> uuid.UUID:
    reset_id = uuid.uuid4()
    await connection.execute(
        text(
            "INSERT INTO credential_reset (id, user_id, token_hash, created_by_user_id, created_at, expires_at, "
            "used_at, link_base_url) VALUES (:id, :user, :hash, :issuer, now() - interval '1 minute', "
            "now() + interval '1 day', CASE WHEN :used THEN now() ELSE NULL END, 'https://example.test')"
        ),
        {"id": reset_id, "user": target_id, "hash": secrets.token_bytes(32), "issuer": issuer_id, "used": used},
    )
    return reset_id


async def _status(connection: AsyncConnection, user_id: uuid.UUID) -> str:
    return (await connection.execute(text("SELECT status FROM app_user WHERE id = :id"), {"id": user_id})).scalar_one()


async def test_el_usuario_cuyo_digest_esta_en_el_diario_queda_disabled(connection: AsyncConnection) -> None:
    resurrected = await _insert_user(connection)
    result = await contain_resurrected_identities(connection, _ROTATED_KEYRING, [_record(resurrected, 2)])
    assert result.resurrected_user_ids == frozenset({resurrected})
    assert result.users_disabled == 1
    assert await _status(connection, resurrected) == "disabled"


async def test_el_usuario_cuyo_digest_no_esta_sigue_active(connection: AsyncConnection) -> None:
    resurrected = await _insert_user(connection)
    bystander = await _insert_user(connection)
    result = await contain_resurrected_identities(connection, _ROTATED_KEYRING, [_record(resurrected, 2)])
    assert bystander not in result.resurrected_user_ids
    assert await _status(connection, bystander) == "active"


async def test_encuentra_al_de_la_version_no_activa(connection: AsyncConnection) -> None:
    old_version_user = await _insert_user(connection)
    active_version_user = await _insert_user(connection)
    bystander = await _insert_user(connection)
    records = [_record(old_version_user, 1), _record(active_version_user, 2)]
    result = await contain_resurrected_identities(connection, _ROTATED_KEYRING, records)
    assert result.resurrected_user_ids == frozenset({old_version_user, active_version_user})
    assert await _status(connection, old_version_user) == "disabled"
    assert await _status(connection, bystander) == "active"


async def test_devuelve_el_seudonimo_del_registro_que_casó_con_cada_usuario(connection: AsyncConnection) -> None:
    user_a = await _insert_user(connection)
    user_b = await _insert_user(connection)
    pseudonym_a, pseudonym_b = generate_pseudonym(), generate_pseudonym()
    records = [_record(user_a, 1, pseudonym_a), _record(user_b, 2, pseudonym_b)]
    result = await contain_resurrected_identities(connection, _ROTATED_KEYRING, records)
    assert dict(result.pseudonyms_by_user_id) == {user_a: pseudonym_a, user_b: pseudonym_b}


async def test_dos_registros_del_mismo_usuario_con_seudonimos_distintos_fallan_cerrado(
    connection: AsyncConnection,
) -> None:
    user = await _insert_user(connection)
    records = [_record(user, 1), _record(user, 2)]
    with pytest.raises(JournalReconciliationError) as excinfo:
        await contain_resurrected_identities(connection, _ROTATED_KEYRING, records)
    assert str(user) not in str(excinfo.value) and user.hex not in str(excinfo.value)


async def test_dos_registros_del_mismo_usuario_con_el_mismo_seudonimo_no_fallan(
    connection: AsyncConnection,
) -> None:
    user = await _insert_user(connection)
    pseudonym = generate_pseudonym()
    result = await contain_resurrected_identities(
        connection, _ROTATED_KEYRING, [_record(user, 1, pseudonym), _record(user, 2, pseudonym)]
    )
    assert dict(result.pseudonyms_by_user_id) == {user: pseudonym}


async def test_revoca_todas_las_sesiones_tokens_e_invitaciones_de_todos(connection: AsyncConnection) -> None:
    resurrected = await _insert_user(connection)
    bystander = await _insert_user(connection)
    sessions = [await _insert_session_with_token(connection, user) for user in (resurrected, bystander)]
    invitation = await _insert_pending_invitation(connection, bystander)

    result = await contain_resurrected_identities(connection, _ROTATED_KEYRING, [_record(resurrected, 2)])

    assert result.sessions_revoked >= 2
    assert result.refresh_tokens_revoked >= 2
    assert result.invitations_revoked >= 1
    live_sessions = (await connection.execute(text("SELECT count(*) FROM session WHERE revoked_at IS NULL"))).scalar_one()
    live_tokens = (
        await connection.execute(text("SELECT count(*) FROM refresh_token WHERE status != 'revoked'"))
    ).scalar_one()
    pending = (
        await connection.execute(
            text("SELECT count(*) FROM invitation WHERE revoked_at IS NULL AND uses < max_uses AND expires_at > now()")
        )
    ).scalar_one()
    assert (live_sessions, live_tokens, pending) == (0, 0, 0)
    reasons = (
        await connection.execute(
            text("SELECT DISTINCT revoke_reason FROM session WHERE id = ANY(:ids)"), {"ids": sessions}
        )
    ).scalars().all()
    assert reasons == [REVOKE_REASON_RESTORE_CONTAINMENT]
    assert await _status(connection, bystander) == "active"
    assert invitation


async def test_revoca_los_vales_de_restablecimiento_pendientes_y_no_toca_los_ya_consumidos(
    connection: AsyncConnection,
) -> None:
    """Capa de defensa para el volcado propio y completo del operador (con una copia de Melora la tabla viene vacia)."""
    resurrected = await _insert_user(connection)
    bystander = await _insert_user(connection)
    pending_on_resurrected = await _insert_credential_reset(connection, resurrected, bystander)
    pending_on_bystander = await _insert_credential_reset(connection, bystander, bystander)
    already_used = await _insert_credential_reset(connection, bystander, bystander, used=True)

    result = await contain_resurrected_identities(connection, _ROTATED_KEYRING, [_record(resurrected, 2)])

    assert result.credential_resets_revoked >= 2
    rows = (
        await connection.execute(
            text("SELECT id, revoked_at IS NOT NULL AS revoked FROM credential_reset WHERE id = ANY(:ids)"),
            {"ids": [pending_on_resurrected, pending_on_bystander, already_used]},
        )
    ).all()
    assert {row.id: row.revoked for row in rows} == {
        pending_on_resurrected: True,
        pending_on_bystander: True,
        already_used: False,
    }
    live = (
        await connection.execute(
            text("SELECT count(*) FROM credential_reset WHERE revoked_at IS NULL AND used_at IS NULL AND expires_at > now()")
        )
    ).scalar_one()
    assert live == 0


async def test_ni_los_logs_ni_el_repr_llevan_user_id_ni_digest(
    connection: AsyncConnection, caplog: pytest.LogCaptureFixture
) -> None:
    resurrected = await _insert_user(connection)
    record = _record(resurrected, 2)
    with caplog.at_level(logging.DEBUG):
        result = await contain_resurrected_identities(connection, _ROTATED_KEYRING, [record])
    visible = caplog.text + repr(result)
    assert str(resurrected) not in visible
    assert resurrected.hex not in visible
    assert record.subject_digest.hex() not in visible


async def test_la_contencion_corre_con_el_rol_melora_app(test_db_env: Settings) -> None:
    """Conexion real de la aplicacion. El dueno no puede `SET ROLE melora_app`, y una siembra sin commit no la ve
    otra conexion: se siembra con el dueno CON commit, la contencion corre con la app y se deshace con rollback,
    y el `finally` borra lo sembrado (el borrado de `app_user` arrastra sesiones, tokens e invitaciones)."""
    owner_engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    app_engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    seeded: list[uuid.UUID] = []
    try:
        async with owner_engine.connect() as owner:
            assert (await owner.execute(text("SELECT current_database()"))).scalar_one() == test_db_env.db_name
            resurrected = await _insert_user(owner)
            seeded.append(resurrected)
            bystander = await _insert_user(owner)
            seeded.append(bystander)
            await _insert_session_with_token(owner, bystander)
            await _insert_pending_invitation(owner, bystander)
            await owner.commit()
        async with app_engine.connect() as app:
            assert (await app.execute(text("SELECT current_user"))).scalar_one() == test_db_env.db_app.user
            try:
                result = await contain_resurrected_identities(app, _ROTATED_KEYRING, [_record(resurrected, 2)])
                assert result.resurrected_user_ids == frozenset({resurrected})
                assert result.users_disabled == 1
                assert result.sessions_revoked >= 1
                assert result.refresh_tokens_revoked >= 1
                assert result.invitations_revoked >= 1
                assert await _status(app, resurrected) == "disabled"
            finally:
                await app.rollback()
    finally:
        async with owner_engine.begin() as owner:
            await owner.execute(text("DELETE FROM app_user WHERE id = ANY(:ids)"), {"ids": seeded})
        await owner_engine.dispose()
        await app_engine.dispose()


async def test_melora_app_conserva_las_escrituras_de_su_propio_servicio(
    connection: AsyncConnection, test_db_env: Settings
) -> None:
    """Las cinco escrituras que `melora_app` necesita **para sus propias funciones**, no para la contención.

    Esta prueba nació cuando la contención corría como `melora_app`, y la enmienda de ADR-0004 §8.4 (M25 P4,
    ronda dos) la movió a `melora_owner`: la contención ya **no** depende de estos privilegios. Se conserva con
    otro sentido, que es el que de verdad hace falta vigilar: que el endurecimiento de F1 —la 0082 revocando lo
    que `api` no debe tener— **no se haya llevado por delante** lo que `api` sí necesita en servicio (desactivar
    una cuenta, revocar sesiones y refresh tokens, retirar una invitación, revocar un vale de restablecimiento
    desde `identity/credential_reset_access_revocation.py`).

    O sea que es la contrapartida de `test_el_rol_configurado_no_conserva_los_privilegios_que_revoca_el_0082`:
    una dice lo que debe faltar, ésta lo que debe seguir estando. Las dos juntas son las que impiden que una
    revocación se quede corta o se pase.
    """
    app_role = test_db_env.db_app.user
    for table, privilege in (
        ("app_user", "UPDATE"),
        ("session", "UPDATE"),
        ("refresh_token", "UPDATE"),
        ("invitation", "UPDATE"),
        ("credential_reset", "UPDATE"),
        ("app_user", "SELECT"),
    ):
        granted = (
            await connection.execute(
                text("SELECT has_table_privilege(:role, :table, :privilege)"),
                {"role": app_role, "table": table, "privilege": privilege},
            )
        ).scalar_one()
        assert granted, f"{app_role} no tiene {privilege} sobre {table}"
