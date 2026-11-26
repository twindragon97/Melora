"""El tombstone, `pseudonymize_audit` y `melora delete-user` (M5b pasos 4 y 5).

Contra PostgreSQL real: lo que se prueba aquí es lo que la base de datos
impone (la clave foránea `RESTRICT`, el disparador de la migración 0007, la
unicidad del tombstone) y no se puede fingir con un doble.

Cada una de las tres propiedades de ADR-0006 §13.3 tiene una prueba que
fallaría sin su garantía:

- idempotente: una segunda aplicación no cambia ni una fila (se compara la
  tabla entera, no solo un contador);
- estable: el mismo usuario recibe el mismo seudónimo tras ser eliminado,
  restaurado y eliminado otra vez;
- no derivable: el seudónimo no es función ni del `user_id` ni de la clave.
"""

from __future__ import annotations

import asyncio
import json
import os
import uuid
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.pool import NullPool

from melora.audit.entry import (
    AuditAction,
    AuditActor,
    AuditEntry,
    AuditOutcome,
    AuditTargetUser,
    ChangeSummary,
)
from melora.audit.store import record
from melora.audit.tombstone import (
    compute_subject_digest,
    obtain_tombstone,
    pseudonymize_audit,
    read_tombstone_key_versions,
)
from melora.data.migrate import apply_migrations
from melora.entrypoints import cli
from melora.identity.permissions import Role
from melora.identity.account_events_notify import ACCOUNT_EVENTS_CHANNEL, EVENT_SESSION_REVOKED
from melora.identity.user_deletion import LastOwnerDeletionError, UserDeletionError, delete_user
from melora.platform.config import SECRET_KEY_ENV, SECRET_KEY_FILE_ENV, Settings
from melora.platform.keyring import Keyring
from tests.support.subject_digest import SQL_SUBJECT_DIGEST_FROM_ID_PARAM

_FOREIGN_KEY_VIOLATION = "23503"
_INSUFFICIENT_PRIVILEGE = "42501"
_USERNAME_PREFIX = "deltest-"

_INSERT_USER_SQL = text(
    "INSERT INTO app_user "
    "(id, username, email, display_name, password_hash, role, status, created_at, updated_at, "
    "subject_digest, digest_key_version) "
    "VALUES (:id, :username, :email, :display_name, "
    "'$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo', "
    f":role, 'active', now(), now(), {SQL_SUBJECT_DIGEST_FROM_ID_PARAM}, 1)"
)

_INSERT_SESSION_SQL = text(
    "INSERT INTO session "
    "(id, user_id, access_token_hash, access_token_expires_at, device_name, "
    "platform, remember_device, created_at, last_seen_at, expires_at, absolute_expires_at) "
    "VALUES (:id, :user_id, :access_token_hash, now() + interval '15 minutes', "
    "'Test device', 'unknown', false, now(), now(), now() + interval '1 day', "
    "'2999-01-01T00:00:00Z')"
)

_INSERT_REFRESH_TOKEN_SQL = text(
    "INSERT INTO refresh_token "
    "(id, session_id, token_hash, status, created_at, expires_at) "
    "VALUES (:id, :session_id, :token_hash, 'active', now(), now() + interval '90 days')"
)

_INSERT_GRANT_SQL = text(
    "INSERT INTO user_permission_grant (user_id, permission, granted, created_at) "
    "VALUES (:user_id, 'library.read', true, now())"
)

_SELECT_AUDIT_SQL = text("SELECT * FROM audit_event ORDER BY occurred_at, id")

# Las columnas que §13.3 dice que se conservan, enumeradas a mano a propósito:
# si alguien añadiera una a la lista de lo que la operación puede tocar, esta
# prueba seguiría exigiendo lo que el ADR promete.
_KEPT_COLUMNS = (
    "id",
    "action",
    "resource_type",
    "resource_id",
    "occurred_at",
    "outcome",
    "actor_kind",
    "actor_role_at_time",
    "target_role_at_time",
    "change_summary",
    "retention_days_at_insert",
)


def _new_keyring() -> Keyring:
    return Keyring(active_version=1, keys_by_version={1: os.urandom(32)})


async def _run(url: str, sql: str, params: dict[str, Any] | None = None) -> None:
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                await connection.execute(text(sql), params or {})
    finally:
        await engine.dispose()


async def _fetch(url: str, sql: Any, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    statement = sql if not isinstance(sql, str) else text(sql)
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            result = await connection.execute(statement, params or {})
            return [dict(row) for row in result.mappings()]
    finally:
        await engine.dispose()


async def _reset(settings: Settings) -> None:
    url = settings.owner_database_url
    await _run(url, "TRUNCATE audit_event, user_tombstone, security_journal_entry")
    # Cada prueba usa un llavero de un solo uso (`_new_keyring`), asi que el
    # valor de comprobacion de la anterior no es el de esta (SEC-F4). En
    # produccion el llavero es estable y que esto chocara seria justo lo que la
    # comprobacion existe para detectar.
    await _run(url, "DELETE FROM keyring_check")
    await _run(url, "DELETE FROM app_user WHERE username LIKE :pattern", {"pattern": "deltest-%"})


@pytest.fixture(autouse=True)
async def _clean(test_db_env: Settings):
    await apply_migrations()
    await _reset(test_db_env)
    yield
    await _reset(test_db_env)


async def _insert_user(
    settings: Settings, *, role: Role = Role.LISTENER, user_id: uuid.UUID | None = None,
    username: str | None = None,
) -> tuple[uuid.UUID, str]:
    user_id = user_id or uuid.uuid4()
    username = username or f"{_USERNAME_PREFIX}{user_id.hex[:12]}"
    await _run(
        settings.owner_database_url,
        _INSERT_USER_SQL.text,
        {
            "id": user_id,
            "username": username,
            "email": f"{username}@example.test",
            "display_name": username,
            "role": role.value,
        },
    )
    return user_id, username


async def _insert_private_state(settings: Settings, user_id: uuid.UUID) -> uuid.UUID:
    """Una sesión con refresh token y una excepción de permisos. Devuelve el id de la sesión."""
    session_id = uuid.uuid4()
    url = settings.owner_database_url
    await _run(
        url,
        _INSERT_SESSION_SQL.text,
        {"id": session_id, "user_id": user_id, "access_token_hash": os.urandom(32)},
    )
    await _run(
        url,
        _INSERT_REFRESH_TOKEN_SQL.text,
        {"id": uuid.uuid4(), "session_id": session_id, "token_hash": os.urandom(32)},
    )
    await _run(url, _INSERT_GRANT_SQL.text, {"user_id": user_id})
    return session_id


async def _write_entry(settings: Settings, entry: AuditEntry) -> None:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                await record(connection, entry)
    finally:
        await engine.dispose()


def _actor(user_id: uuid.UUID, name: str, role: Role) -> AuditActor:
    return AuditActor.user(
        user_id=user_id, display_name=name, role=role, session_id=uuid.uuid4()
    )


def _target(user_id: uuid.UUID, name: str, role: Role) -> AuditTargetUser:
    return AuditTargetUser(user_id=user_id, display_name=name, role=role)


async def _write_admin_action(
    settings: Settings,
    *,
    actor: tuple[uuid.UUID, str, Role],
    target: tuple[uuid.UUID, str, Role] | None,
    reason: str | None,
) -> None:
    await _write_entry(
        settings,
        AuditEntry(
            action=AuditAction.USERS_CREATE,
            outcome=AuditOutcome.SUCCEEDED,
            actor=_actor(*actor),
            target_user=_target(*target) if target else None,
            change_summary=ChangeSummary.empty(),
            reason=reason,
        ),
    )


async def _audit_rows(settings: Settings) -> list[dict[str, Any]]:
    return await _fetch(settings.owner_database_url, _SELECT_AUDIT_SQL)


async def _user_exists(settings: Settings, user_id: uuid.UUID) -> bool:
    rows = await _fetch(
        settings.owner_database_url, "SELECT 1 FROM app_user WHERE id = :id", {"id": user_id}
    )
    return bool(rows)


async def _count(settings: Settings, table: str, column: str, value: uuid.UUID) -> int:
    rows = await _fetch(
        settings.owner_database_url,
        f'SELECT count(*) AS total FROM "{table}" WHERE "{column}" = :value',
        {"value": value},
    )
    return rows[0]["total"]


class _Scenario:
    """Un Admin, la persona que se eliminará (V) y cuatro filas de auditoría.

    - `V_as_target`: Admin actúa sobre V, con motivo.
    - `V_as_actor`: V actúa sobre el Admin, con motivo.
    - `V_both`: V actúa sobre V (cambio de su propia contraseña), con motivo.
    - `unrelated`: Admin actúa sobre otra persona, con motivo.
    """

    admin: tuple[uuid.UUID, str, Role]
    victim: tuple[uuid.UUID, str, Role]
    bystander: tuple[uuid.UUID, str, Role]

    @classmethod
    async def create(cls, settings: Settings) -> _Scenario:
        scenario = cls()
        scenario.admin = (*await _insert_user(settings), Role.ADMIN)
        scenario.victim = (*await _insert_user(settings), Role.LISTENER)
        scenario.bystander = (*await _insert_user(settings), Role.LISTENER)
        await _write_admin_action(
            settings, actor=scenario.admin, target=scenario.victim, reason="V_as_target"
        )
        await _write_admin_action(
            settings, actor=scenario.victim, target=scenario.admin, reason="V_as_actor"
        )
        await _write_admin_action(
            settings, actor=scenario.victim, target=scenario.victim, reason="V_both"
        )
        await _write_admin_action(
            settings, actor=scenario.admin, target=scenario.bystander, reason="unrelated"
        )
        return scenario


def _row_by_original_reason(rows: list[dict[str, Any]], reason: str) -> dict[str, Any]:
    return next(row for row in rows if row["reason"] == reason)


async def _rows_by_id(settings: Settings) -> dict[uuid.UUID, dict[str, Any]]:
    return {row["id"]: row for row in await _audit_rows(settings)}


async def _pseudonymize_as(
    settings: Settings, keyring: Keyring, user_id: uuid.UUID, *, url: str | None = None
) -> str:
    """Obtiene el tombstone y seudonimiza en una transacción. Devuelve el seudónimo."""
    engine = create_async_engine(url or settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                tombstone = await obtain_tombstone(connection, keyring, user_id)
                await pseudonymize_audit(connection, tombstone, user_id=user_id)
        return tombstone.pseudonym
    finally:
        await engine.dispose()


# --- Las tres propiedades de §13.3 -------------------------------------------


async def test_pseudonymizing_twice_changes_nothing(test_db_env: Settings) -> None:
    """Idempotente: la tabla entera es idéntica tras la segunda aplicación."""
    scenario = await _Scenario.create(test_db_env)
    keyring = _new_keyring()
    victim_id = scenario.victim[0]

    first_pseudonym = await _pseudonymize_as(test_db_env, keyring, victim_id)
    after_first = await _audit_rows(test_db_env)

    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                tombstone = await obtain_tombstone(connection, keyring, victim_id)
                second_result = await pseudonymize_audit(connection, tombstone, user_id=victim_id)
    finally:
        await engine.dispose()

    assert second_result.actor_rows == 0
    assert second_result.target_rows == 0
    assert tombstone.pseudonym == first_pseudonym
    assert await _audit_rows(test_db_env) == after_first


async def test_the_same_user_gets_the_same_pseudonym_after_a_restore_and_a_new_deletion(
    test_db_env: Settings,
) -> None:
    """Estable: incluso con filas nuevas del mismo `user_id` tras una restauración."""
    scenario = await _Scenario.create(test_db_env)
    keyring = _new_keyring()
    victim_id, victim_name, _ = scenario.victim

    first_pseudonym = await _pseudonymize_as(test_db_env, keyring, victim_id)
    # Restauración: la fila de usuario reaparece con el mismo id, y con ella
    # filas de auditoría con la identidad real.
    await _run(test_db_env.owner_database_url, "DELETE FROM app_user WHERE id = :id", {"id": victim_id})
    await _insert_user(test_db_env, user_id=victim_id, username=victim_name)
    await _write_admin_action(
        test_db_env, actor=scenario.admin, target=scenario.victim, reason="after_restore"
    )

    second_pseudonym = await _pseudonymize_as(test_db_env, keyring, victim_id)

    assert second_pseudonym == first_pseudonym
    pseudonyms = {
        row["target_pseudonym"] for row in await _audit_rows(test_db_env) if row["target_pseudonym"]
    } | {row["actor_pseudonym"] for row in await _audit_rows(test_db_env) if row["actor_pseudonym"]}
    assert pseudonyms == {first_pseudonym}
    tombstones = await _fetch(test_db_env.owner_database_url, "SELECT * FROM user_tombstone")
    assert len(tombstones) == 1


async def test_the_pseudonym_is_independent_of_the_user_id_and_of_the_key(
    test_db_env: Settings,
) -> None:
    """No derivable: ni una función del `user_id` ni del `user_id` más la clave.

    Con el mismo `user_id` y el mismo llavero, tras vaciar la tabla de
    tombstones (una instancia nueva), el seudónimo sale distinto: una
    derivación (hash del id, o HMAC con la clave) daría el mismo.
    """
    user_id, _ = await _insert_user(test_db_env)
    keyring = _new_keyring()
    url = test_db_env.owner_database_url

    pseudonyms = []
    for _ in range(3):
        pseudonyms.append(await _pseudonymize_as(test_db_env, keyring, user_id))
        await _run(url, "DELETE FROM user_tombstone")

    assert len(set(pseudonyms)) == 3
    for pseudonym in pseudonyms:
        assert user_id.hex not in pseudonym.replace("-", "").lower()
        assert compute_subject_digest(keyring, user_id).hex() not in pseudonym.lower()


async def test_the_digest_is_stored_and_never_the_user_id(test_db_env: Settings) -> None:
    user_id, _ = await _insert_user(test_db_env)
    keyring = _new_keyring()
    await _pseudonymize_as(test_db_env, keyring, user_id)

    (tombstone,) = await _fetch(test_db_env.owner_database_url, "SELECT * FROM user_tombstone")

    assert bytes(tombstone["subject_digest"]) == compute_subject_digest(keyring, user_id)
    assert tombstone["digest_key_version"] == keyring.active_version
    assert user_id not in tombstone.values()
    assert await read_tombstone_key_versions(test_db_env.owner_database_url) == frozenset({1})


# --- Qué se conserva y qué se anula -------------------------------------------


async def test_reason_is_kept_on_actor_rows_and_redacted_on_target_rows(
    test_db_env: Settings,
) -> None:
    scenario = await _Scenario.create(test_db_env)
    admin_id = scenario.admin[0]
    before = await _rows_by_id(test_db_env)

    pseudonym = await _pseudonymize_as(test_db_env, _new_keyring(), scenario.victim[0])

    after = await _rows_by_id(test_db_env)
    as_actor = _row_by_original_reason(list(before.values()), "V_as_actor")
    as_target = _row_by_original_reason(list(before.values()), "V_as_target")
    unrelated = _row_by_original_reason(list(before.values()), "unrelated")

    # V actuó sobre el Admin: la justificación de la acción se conserva.
    row = after[as_actor["id"]]
    assert row["reason"] == "V_as_actor"
    assert row["reason_redacted"] is False
    assert row["actor_user_id"] is None
    assert row["actor_display_name"] is None
    assert row["actor_session_id"] is None
    assert row["actor_pseudonym"] == pseudonym
    assert row["target_user_id"] == admin_id

    # El Admin actuó sobre V: el texto libre *sobre* V se redacta.
    row = after[as_target["id"]]
    assert row["reason"] is None
    assert row["reason_redacted"] is True
    assert row["target_user_id"] is None
    assert row["target_display_name"] is None
    assert row["target_pseudonym"] == pseudonym
    assert row["actor_user_id"] == admin_id
    assert row["actor_pseudonym"] is None

    # Una fila ajena no se toca.
    assert after[unrelated["id"]] == unrelated


async def test_a_row_with_the_same_user_as_actor_and_target_gets_both_treatments(
    test_db_env: Settings,
) -> None:
    scenario = await _Scenario.create(test_db_env)
    before = await _rows_by_id(test_db_env)
    both = _row_by_original_reason(list(before.values()), "V_both")

    pseudonym = await _pseudonymize_as(test_db_env, _new_keyring(), scenario.victim[0])

    row = (await _rows_by_id(test_db_env))[both["id"]]
    assert row["actor_user_id"] is None
    assert row["actor_display_name"] is None
    assert row["actor_session_id"] is None
    assert row["actor_pseudonym"] == pseudonym
    assert row["target_user_id"] is None
    assert row["target_display_name"] is None
    assert row["target_pseudonym"] == pseudonym
    assert row["reason"] is None
    assert row["reason_redacted"] is True


async def test_pseudonymizing_keeps_the_facts_and_never_adds_or_removes_rows(
    test_db_env: Settings,
) -> None:
    scenario = await _Scenario.create(test_db_env)
    before = await _rows_by_id(test_db_env)

    await _pseudonymize_as(test_db_env, _new_keyring(), scenario.victim[0])

    after = await _rows_by_id(test_db_env)
    assert after.keys() == before.keys()
    for row_id, original in before.items():
        for column in _KEPT_COLUMNS:
            assert after[row_id][column] == original[column], column


async def test_the_application_role_cannot_pseudonymize_at_all(
    test_db_env: Settings,
) -> None:
    """Esta prueba afirmaba lo contrario, y afirmarlo era el agujero.

    Mientras `melora_app` tuvo `UPDATE` sobre `audit_event` e `INSERT` sobre
    `user_tombstone`, una aplicacion comprometida podia fabricarse un tombstone
    con cualquier digest y aplicar su seudonimo a las filas de un usuario
    **vivo**: la fila se queda, el recuento no cambia, la atribucion
    desaparece. Y como el disparador obliga a poner `reason` a `NULL` al mover
    el bloque de objetivo, el unico efecto garantizado del ataque es destruir
    evidencia. Se confirmo ejecutandolo
    (`scripts/attack_audit_triggers.py`), no leyendo el disparador.

    La migracion `0009` le quito los dos privilegios. El unico camino de
    produccion que seudonimiza corre como propietario
    (`identity/user_deletion.py`), asi que no pierde nada.

    **Para M24a:** ADR-0004 8.4 pone la reconciliacion tras restaurar en manos
    de `melora_app`, y necesitara seudonimizar. La forma correcta es una
    funcion `SECURITY DEFINER` -- el patron de `audit_retention_days()` y de la
    purga de `0008` --, no devolverle el privilegio directo. Esta prueba esta
    aqui para que ese milestone no reabra el boquete sin darse cuenta.
    """
    scenario = await _Scenario.create(test_db_env)
    victim_id = scenario.victim[0]

    with pytest.raises(DBAPIError) as excinfo:
        await _pseudonymize_as(
            test_db_env, _new_keyring(), victim_id, url=test_db_env.app_database_url
        )

    assert excinfo.value.orig.sqlstate == _INSUFFICIENT_PRIVILEGE

    # Y la atribucion de la victima sigue en su sitio: el ataque no deja rastro
    # a medias.
    rows = await _audit_rows(test_db_env)
    assert any(
        row["actor_user_id"] == victim_id or row["target_user_id"] == victim_id
        for row in rows
    )


# --- El orden: lo impone el esquema, no el código ----------------------------


@pytest.mark.parametrize("role_url", ["owner_database_url", "app_database_url"])
async def test_deleting_a_user_without_pseudonymizing_fails_on_the_foreign_key(
    test_db_env: Settings, role_url: str
) -> None:
    scenario = await _Scenario.create(test_db_env)
    victim_id = scenario.victim[0]
    url = getattr(test_db_env, role_url)

    with pytest.raises(IntegrityError) as excinfo:
        await _run(url, "DELETE FROM app_user WHERE id = :id", {"id": victim_id})

    assert excinfo.value.orig.sqlstate == _FOREIGN_KEY_VIOLATION
    assert await _user_exists(test_db_env, victim_id)

    # La contraprueba: con el orden de §13.3, el mismo borrado sí procede.
    await _pseudonymize_as(test_db_env, _new_keyring(), victim_id)
    await _run(url, "DELETE FROM app_user WHERE id = :id", {"id": victim_id})
    assert not await _user_exists(test_db_env, victim_id)


async def test_the_trigger_refuses_a_pseudonym_that_is_not_in_a_tombstone(
    test_db_env: Settings,
) -> None:
    """El árbitro es la base de datos: un seudónimo inventado no pasa."""
    scenario = await _Scenario.create(test_db_env)

    with pytest.raises(DBAPIError):
        await _run(
            test_db_env.app_database_url,
            "UPDATE audit_event SET actor_user_id = NULL, actor_display_name = NULL, "
            "actor_session_id = NULL, actor_pseudonym = 'deleted-user:00000000000000000000000000' "
            "WHERE actor_user_id = :id",
            {"id": scenario.victim[0]},
        )


# --- La eliminación de extremo a extremo --------------------------------------


async def test_delete_user_removes_the_user_and_keeps_the_trail_pseudonymized(
    test_db_env: Settings,
) -> None:
    scenario = await _Scenario.create(test_db_env)
    victim_id, victim_name, _ = scenario.victim
    bystander_id = scenario.bystander[0]
    victim_session = await _insert_private_state(test_db_env, victim_id)
    bystander_session = await _insert_private_state(test_db_env, bystander_id)
    rows_before = await _rows_by_id(test_db_env)

    deleted = await delete_user(test_db_env, _new_keyring(), victim_name)

    # El usuario y todo su estado privado se han ido.
    assert not await _user_exists(test_db_env, victim_id)
    assert await _count(test_db_env, "session", "user_id", victim_id) == 0
    assert await _count(test_db_env, "refresh_token", "session_id", victim_session) == 0
    assert await _count(test_db_env, "user_permission_grant", "user_id", victim_id) == 0
    # El de otro usuario, intacto.
    assert await _user_exists(test_db_env, bystander_id)
    assert await _count(test_db_env, "session", "user_id", bystander_id) == 1
    assert await _count(test_db_env, "refresh_token", "session_id", bystander_session) == 1
    assert await _count(test_db_env, "user_permission_grant", "user_id", bystander_id) == 1

    # La auditoría sobrevive: las filas de antes, más la de `users.delete`.
    rows_after = await _rows_by_id(test_db_env)
    assert rows_before.keys() < rows_after.keys()
    (deletion_row,) = [row for row in rows_after.values() if row["action"] == "users.delete"]
    assert deletion_row["actor_kind"] == "system"
    assert deletion_row["outcome"] == "succeeded"
    assert deletion_row["target_user_id"] is None
    assert deletion_row["target_display_name"] is None
    assert deletion_row["target_role_at_time"] == "listener"
    assert deletion_row["target_pseudonym"] == deleted.pseudonym
    for row in rows_after.values():
        assert row["actor_user_id"] != victim_id
        assert row["target_user_id"] != victim_id
        assert victim_name not in str(row)
    assert deleted.audit_rows_as_actor == 2
    assert deleted.audit_rows_as_target == 3


async def test_delete_user_is_all_or_nothing_when_the_trail_cannot_be_written(
    test_db_env: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Auditoría estricta: sin rastro, no hay borrado."""
    scenario = await _Scenario.create(test_db_env)
    victim_id, victim_name, _ = scenario.victim
    await _insert_private_state(test_db_env, victim_id)
    rows_before = await _audit_rows(test_db_env)

    async def failing_record(connection: AsyncConnection, entry: AuditEntry) -> None:
        raise RuntimeError("fallo de auditoría simulado")

    monkeypatch.setattr("melora.identity.user_deletion.record", failing_record)

    # `match`, y no `pytest.raises(RuntimeError)` a secas: sin el, cualquier
    # RuntimeError de cualquier otro sitio dejaba pasar la prueba, y entonces lo
    # que afirma abajo seria cierto por el motivo equivocado.
    with pytest.raises(RuntimeError, match="fallo de auditoría simulado"):
        await delete_user(test_db_env, _new_keyring(), victim_name)

    assert await _user_exists(test_db_env, victim_id)
    assert await _count(test_db_env, "session", "user_id", victim_id) == 1
    assert await _audit_rows(test_db_env) == rows_before
    assert await _fetch(test_db_env.owner_database_url, "SELECT 1 FROM user_tombstone") == []


async def test_a_database_failure_does_not_print_the_user_id_or_the_display_name(
    test_db_env: Settings,
) -> None:
    """Hallazgo CR-F1 de M5b, confirmado leyendo; esto lo ejecuta.

    `cli._delete_user` promete que "nunca imprime el identificador de la cuenta:
    solo el seudonimo". No lo cumplia: `delete_user` no traducia
    `SQLAlchemyError`, y el `str()` de un `StatementError` pega
    `[SQL: ...] [parameters: ...]`. Los parametros del `INSERT` de auditoria son
    `target_user_id` y `target_display_name`.

    El fallo se provoca de verdad quitandole al propietario el `INSERT` sobre
    `audit_event` mientras dura la prueba, que es el primer paso de la
    transaccion de 13.3.
    """
    user_id, username = await _insert_user(test_db_env)
    owner_role = test_db_env.db_owner.user

    await _run(
        test_db_env.owner_database_url,
        f'REVOKE INSERT ON audit_event FROM "{owner_role}"',
    )
    try:
        with pytest.raises(UserDeletionError) as excinfo:
            await delete_user(test_db_env, _new_keyring(), username)
    finally:
        await _run(
            test_db_env.owner_database_url,
            f'GRANT INSERT ON audit_event TO "{owner_role}"',
        )

    message = str(excinfo.value)
    assert str(user_id) not in message, "el mensaje lleva el user_id"
    assert username not in message, "el mensaje lleva el display_name"
    assert "parameters" not in message.lower(), "el mensaje lleva los parametros"
    # Y sigue siendo util: nombra la clase del fallo y dice que no se borro nada.
    assert "no se ha borrado nada" in message
    assert await _user_exists(test_db_env, user_id)


async def test_console_deletion_notifies_the_live_sessions_it_deletes(
    test_db_env: Settings,
) -> None:
    """L1: sin el aviso, el `GET /events` del borrado vive hasta la revalidación de 30 s."""
    victim_id, victim_name = await _insert_user(test_db_env)
    victim_session = await _insert_private_state(test_db_env, victim_id)
    received: list[dict[str, Any]] = []
    arrived = asyncio.Event()

    def on_notify(_connection: Any, _pid: int, _channel: str, payload: str) -> None:
        received.append(json.loads(payload))
        arrived.set()

    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    listening = await engine.connect()
    try:
        driver_connection = (await listening.get_raw_connection()).driver_connection
        await driver_connection.add_listener(ACCOUNT_EVENTS_CHANNEL, on_notify)
        try:
            await delete_user(test_db_env, _new_keyring(), victim_name)
            async with asyncio.timeout(5):
                while not any(event.get("type") == EVENT_SESSION_REVOKED for event in received):
                    arrived.clear()
                    await arrived.wait()
        finally:
            await driver_connection.remove_listener(ACCOUNT_EVENTS_CHANNEL, on_notify)
    finally:
        await listening.close()
        await engine.dispose()

    (event,) = [event for event in received if event.get("type") == EVENT_SESSION_REVOKED]
    assert event["session_id"] == str(victim_session)
    assert event["user_id"] == str(victim_id)
    assert event["reason_code"] == "account_deleted"


async def test_deleting_an_unknown_user_is_refused(test_db_env: Settings) -> None:
    with pytest.raises(UserDeletionError):
        await delete_user(test_db_env, _new_keyring(), "deltest-no-existe")


async def test_the_last_active_owner_cannot_be_deleted(test_db_env: Settings) -> None:
    existing_owner = await _fetch(
        test_db_env.owner_database_url,
        "SELECT id, username FROM app_user WHERE role = 'owner'",
    )
    if existing_owner:
        owner_id, owner_username = existing_owner[0]["id"], existing_owner[0]["username"]
    else:
        owner_id, owner_username = await _insert_user(test_db_env, role=Role.OWNER)
    rows_before = await _audit_rows(test_db_env)

    # B-4: el tipo concreto, el mismo que lanza la función SQL (ME008).
    with pytest.raises(LastOwnerDeletionError) as excinfo:
        await delete_user(test_db_env, _new_keyring(), owner_username)

    assert "Owner" in str(excinfo.value)
    assert await _user_exists(test_db_env, owner_id)
    assert await _audit_rows(test_db_env) == rows_before
    assert await _fetch(test_db_env.owner_database_url, "SELECT 1 FROM user_tombstone") == []


async def test_the_last_owner_cannot_be_deleted_even_if_it_is_not_active(
    test_db_env: Settings,
) -> None:
    """Hallazgo F1 de la auditoria de M5b, y el mismo error que `bootstrap.py`
    ya habia corregido en M3.

    La guarda filtraba por `status = 'active'`, asi que un Owner `disabled` no
    era el ultimo Owner de nadie: `delete-user` lo borraba y la instancia se
    quedaba con **cero**. La invariante de D-24 es "como maximo un Owner", no
    "como maximo un Owner activo", y asi la escribe `ux_app_user_single_owner`
    (migracion `0003`).
    """
    existing_owner = await _fetch(
        test_db_env.owner_database_url,
        "SELECT id, username FROM app_user WHERE role = 'owner'",
    )
    if existing_owner:
        owner_id, owner_username = existing_owner[0]["id"], existing_owner[0]["username"]
    else:
        owner_id, owner_username = await _insert_user(test_db_env, role=Role.OWNER)
    await _run(
        test_db_env.owner_database_url,
        "UPDATE app_user SET status = 'disabled' WHERE id = :id",
        {"id": owner_id},
    )

    with pytest.raises(UserDeletionError) as excinfo:
        await delete_user(test_db_env, _new_keyring(), owner_username)

    assert "Owner" in str(excinfo.value)
    assert await _user_exists(test_db_env, owner_id), (
        "se borro al unico Owner por estar desactivado: la instancia queda con cero"
    )


async def test_a_deleted_user_id_cannot_be_inserted_again(test_db_env: Settings) -> None:
    # ADR-0039 (lineas 72-73): "usuario resucitado y borrado otra vez" no le toca
    # a `delete_user_account` sino a la reconciliacion de M25. Mientras tanto el
    # disparador N3 impide volver a insertar un id que ya tiene tombstone.
    keyring = _new_keyring()
    user_id, username = await _insert_user(test_db_env)
    admin = (*await _insert_user(test_db_env), Role.ADMIN)
    await _write_admin_action(
        test_db_env, actor=admin, target=(user_id, username, Role.LISTENER), reason=None
    )

    await delete_user(test_db_env, keyring, username)

    with pytest.raises(DBAPIError, match="tombstone"):
        await _insert_user(test_db_env, user_id=user_id, username=username)

    assert len(await _fetch(test_db_env.owner_database_url, "SELECT 1 FROM user_tombstone")) == 1
    assert not await _user_exists(test_db_env, user_id)


# --- La consola ---------------------------------------------------------------


@pytest.fixture
def console_keyring(monkeypatch: pytest.MonkeyPatch) -> None:
    import base64

    monkeypatch.delenv(SECRET_KEY_FILE_ENV, raising=False)
    monkeypatch.setenv(SECRET_KEY_ENV, base64.b64encode(os.urandom(32)).decode("ascii"))
    # D-404: bajo pytest la entrada no es un terminal y la orden la rechazaria antes de preguntar.
    monkeypatch.setattr(cli, "_stdin_is_terminal", lambda: True)


def test_the_command_deletes_only_after_the_account_name_is_typed_back(
    test_db_env: Settings,
    console_keyring: None,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import asyncio

    user_id, username = asyncio.run(_insert_user(test_db_env))

    # Confirmación equivocada: no se hace nada.
    monkeypatch.setattr("builtins.input", lambda _prompt: "otro-nombre")
    assert cli.main(["delete-user", "--username", username]) == 2
    assert asyncio.run(_user_exists(test_db_env, user_id))

    # Sin entrada estándar (EOF): tampoco.
    def end_of_input(_prompt: str) -> str:
        raise EOFError

    monkeypatch.setattr("builtins.input", end_of_input)
    assert cli.main(["delete-user", "--username", username]) == 2
    assert asyncio.run(_user_exists(test_db_env, user_id))

    # Confirmación correcta.
    monkeypatch.setattr("builtins.input", lambda _prompt: username)
    assert cli.main(["delete-user", "--username", username]) == 0

    assert not asyncio.run(_user_exists(test_db_env, user_id))
    output = capsys.readouterr()
    assert "deleted-user:" in output.out
    # Nunca el identificador de la cuenta, ni en la salida ni en los errores.
    assert str(user_id) not in output.out + output.err


def test_the_command_refuses_the_last_owner_with_a_clear_message(
    test_db_env: Settings,
    console_keyring: None,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import asyncio

    existing_owner = asyncio.run(
        _fetch(test_db_env.owner_database_url, "SELECT username FROM app_user WHERE role = 'owner'")
    )
    owner_username = (
        existing_owner[0]["username"]
        if existing_owner
        else asyncio.run(_insert_user(test_db_env, role=Role.OWNER))[1]
    )
    monkeypatch.setattr("builtins.input", lambda _prompt: owner_username)

    exit_code = cli.main(["delete-user", "--username", owner_username])

    assert exit_code == 2
    assert "último Owner" in capsys.readouterr().err
    assert asyncio.run(
        _fetch(test_db_env.owner_database_url, "SELECT 1 FROM app_user WHERE username = :name",
               {"name": owner_username})
    )
