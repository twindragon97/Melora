"""El escritor de auditoría y los escritores conectados (M5b pasos 3 y 6).

Contra PostgreSQL real, con los roles reales: la restricción que da forma a
todo el módulo (el worker no puede leer `audit_event`) y el sellado de
`occurred_at` por la base de datos no se pueden fingir con un doble.

Los escritores conectados se ejercitan por su camino de producción (HTTP para
las sesiones, `create_user` para el alta), no llamando al almacén a mano: lo
que se prueba es que **el hecho auditable produce su entrada**, no que
`record` inserte.
"""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.pool import NullPool

from melora.audit import store
from melora.audit.entry import (
    AuditAction,
    AuditActor,
    AuditEntry,
    AuditOutcome,
    AuditResource,
    AuditResourceType,
    ChangeSummary,
)
import importlib

from melora.data.migrate import apply_migrations
from melora.identity.login import generate_access_token, hash_access_token
from melora.identity.permissions import Role
from melora.identity.tokens import (
    build_refresh_token,
    generate_refresh_secret,
    hash_refresh_token,
)
from melora.identity.user_provisioning import NewUser, create_user
from melora.interfaces.http.app import create_app
from melora.platform.config import Settings
from tests.support.subject_digest import TEST_KEYRING

_INSUFFICIENT_PRIVILEGE = "42501"

_PASSWORD = "correcaminos-azul-42"

_INSERT_USER_SQL = text(
    "INSERT INTO app_user "
    "(id, username, email, display_name, password_hash, role, status, created_at, updated_at, "
    "subject_digest, digest_key_version) "
    "VALUES (:id, :username, :email, :display_name, "
    "'$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo', "
    "'listener', 'active', now(), now(), "
    "sha256(convert_to(CAST(CAST(:id AS uuid) AS text), 'UTF8')), 1)"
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
    "(id, session_id, token_hash, status, created_at, used_at, expires_at) "
    "VALUES (:id, :session_id, :token_hash, :status, now(), :used_at, now() + interval '90 days')"
)


#: El valor que siembra la migración `0007`, tomado **de la migración**. El
#: fixture tiene que devolverlo: una prueba lo mueve a un valor insólito para
#: demostrar que el sellado lo lee de la tabla, y `melora_ci` la comparten todas
#: las pruebas. Repetir el número aquí sería el mismo error que dejó ciega a
#: `test_audit_schema.py::test_retencion_inicial_es_730_dias`.
_SEEDED_RETENTION_DAYS = importlib.import_module(
    "melora.migrations.versions.0007_audit"
)._DEFAULT_RETENTION_DAYS


@pytest.fixture(autouse=True)
async def _clean_audit(test_db_env: Settings):
    await apply_migrations()
    await _restore_audit_state(test_db_env)
    yield
    await _restore_audit_state(test_db_env)


async def _restore_audit_state(settings: Settings) -> None:
    await _owner_execute(settings, "TRUNCATE audit_event")
    await _owner_execute(
        settings,
        "UPDATE audit_retention_setting SET retention_days = :days",
        {"days": _SEEDED_RETENTION_DAYS},
    )


def _client(app: object) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")


async def _owner_execute(settings: Settings, sql: str, params: dict[str, Any] | None = None) -> None:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                await connection.execute(text(sql), params or {})
    finally:
        await engine.dispose()


async def _audit_rows(settings: Settings, action: str | None = None) -> list[dict[str, Any]]:
    sql = "SELECT * FROM audit_event"
    params: dict[str, Any] = {}
    if action is not None:
        sql += " WHERE action = :action"
        params["action"] = action
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            result = await connection.execute(text(sql + " ORDER BY occurred_at, id"), params)
            return [dict(row) for row in result.mappings()]
    finally:
        await engine.dispose()


async def _insert_user_with_session(settings: Settings) -> tuple[uuid.UUID, uuid.UUID, str]:
    user_id = uuid.uuid4()
    username = f"audit-writer-{user_id.hex[:12]}"
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                await connection.execute(
                    _INSERT_USER_SQL,
                    {
                        "id": user_id,
                        "username": username,
                        "email": f"{username}@example.test",
                        "display_name": username,
                    },
                )
    finally:
        await engine.dispose()
    session_id, access_token = await _insert_session(settings, user_id)
    return user_id, session_id, access_token


async def _insert_session(settings: Settings, user_id: uuid.UUID) -> tuple[uuid.UUID, str]:
    session_id = uuid.uuid4()
    access_token = generate_access_token()
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                await connection.execute(
                    _INSERT_SESSION_SQL,
                    {
                        "id": session_id,
                        "user_id": user_id,
                        "access_token_hash": hash_access_token(access_token),
                    },
                )
    finally:
        await engine.dispose()
    return session_id, access_token


async def _insert_refresh_token(
    settings: Settings, session_id: uuid.UUID, *, status: str, used_at: datetime | None = None
) -> str:
    plain = build_refresh_token(session_id, generate_refresh_secret())
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                await connection.execute(
                    _INSERT_REFRESH_TOKEN_SQL,
                    {
                        "id": uuid.uuid4(),
                        "session_id": session_id,
                        "token_hash": hash_refresh_token(plain),
                        "status": status,
                        "used_at": used_at,
                    },
                )
    finally:
        await engine.dispose()
    return plain


async def _session_revoked_at(settings: Settings, session_id: uuid.UUID) -> datetime | None:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            return await connection.scalar(
                text("SELECT revoked_at FROM session WHERE id = :id"), {"id": session_id}
            )
    finally:
        await engine.dispose()


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def _fail_in_the_database(connection: AsyncConnection, entry: AuditEntry) -> None:
    """Un escritor de auditoría roto **de verdad**: un `INSERT` que la base de
    datos rechaza por `NOT NULL`. Aborta la transacción en curso, que es
    justamente lo que la política tolerante tiene que contener.
    """
    await connection.execute(text("INSERT INTO audit_event (id) VALUES (gen_random_uuid())"))


# ---------------------------------------------------------------------------
# security.refresh_reuse_detected
# ---------------------------------------------------------------------------


async def _reused_refresh_scenario(settings: Settings) -> tuple[uuid.UUID, uuid.UUID, str]:
    user_id, session_id, _ = await _insert_user_with_session(settings)
    stolen = await _insert_refresh_token(
        settings, session_id, status="rotated", used_at=datetime.now(timezone.utc) - timedelta(hours=1)
    )
    await _insert_refresh_token(settings, session_id, status="active")
    return user_id, session_id, stolen


async def test_refresh_reuse_writes_exactly_one_security_entry(test_db_env: Settings) -> None:
    user_id, session_id, stolen = await _reused_refresh_scenario(test_db_env)
    app = create_app(settings=test_db_env)

    async with _client(app) as client:
        first = await client.post("/api/v1/auth/refresh", json={"refresh_token": stolen})
        # El ladrón insiste: la familia ya está muerta, no hay nada que auditar.
        second = await client.post("/api/v1/auth/refresh", json={"refresh_token": stolen})

    assert (first.status_code, second.status_code) == (401, 401)
    rows = await _audit_rows(test_db_env, "security.refresh_reuse_detected")
    assert len(rows) == 1
    row = rows[0]
    assert row["outcome"] == "succeeded"
    assert row["actor_kind"] == "system"
    assert row["actor_user_id"] is None
    assert row["target_user_id"] == user_id
    assert row["target_role_at_time"] == "listener"
    assert (row["resource_type"], row["resource_id"]) == ("session", str(session_id))
    assert row["change_summary"] == {}


async def test_refresh_reuse_still_revokes_the_family_when_the_audit_write_fails(
    test_db_env: Settings, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Un fallo de auditoría no puede ser una forma de mantener viva una sesión robada."""
    user_id, session_id, stolen = await _reused_refresh_scenario(test_db_env)
    monkeypatch.setattr("melora.identity.refresh.record", _fail_in_the_database)
    app = create_app(settings=test_db_env)

    with caplog.at_level(logging.ERROR):
        async with _client(app) as client:
            response = await client.post("/api/v1/auth/refresh", json={"refresh_token": stolen})

    assert response.status_code == 401
    assert response.json()["code"] == "auth.session_revoked"
    assert await _session_revoked_at(test_db_env, session_id) is not None
    assert await _audit_rows(test_db_env, "security.refresh_reuse_detected") == []
    assert "audit.write_failed action=security.refresh_reuse_detected" in caplog.text


# ---------------------------------------------------------------------------
# auth.session.revoked
# ---------------------------------------------------------------------------


async def test_revoking_one_session_writes_one_entry_attributed_to_the_requester(
    test_db_env: Settings,
) -> None:
    user_id, requester_session_id, token = await _insert_user_with_session(test_db_env)
    other_session_id, _ = await _insert_session(test_db_env, user_id)
    app = create_app(settings=test_db_env)

    async with _client(app) as client:
        first = await client.delete(f"/api/v1/me/sessions/{other_session_id}", headers=_bearer(token))
        # Idempotente: revocar otra vez lo ya revocado no es un hecho nuevo.
        second = await client.delete(f"/api/v1/me/sessions/{other_session_id}", headers=_bearer(token))

    assert (first.status_code, second.status_code) == (204, 204)
    rows = await _audit_rows(test_db_env, "auth.session.revoked")
    assert len(rows) == 1
    row = rows[0]
    assert row["outcome"] == "succeeded"
    assert row["actor_kind"] == "user"
    assert row["actor_user_id"] == user_id
    assert row["actor_session_id"] == requester_session_id
    assert row["actor_role_at_time"] == "listener"
    # Regla 3: el usuario aparece una sola vez, como actor.
    assert row["target_user_id"] is None
    assert (row["resource_type"], row["resource_id"]) == ("session", str(other_session_id))
    assert row["change_summary"] == {"scope": "one", "revoked_count": 1}


async def test_revoking_a_session_that_is_not_yours_writes_nothing(test_db_env: Settings) -> None:
    _, _, token = await _insert_user_with_session(test_db_env)
    other_user_id, other_users_session, _ = await _insert_user_with_session(test_db_env)
    app = create_app(settings=test_db_env)

    async with _client(app) as client:
        response = await client.delete(
            f"/api/v1/me/sessions/{other_users_session}", headers=_bearer(token)
        )

    assert response.status_code == 404
    assert await _session_revoked_at(test_db_env, other_users_session) is None
    assert await _audit_rows(test_db_env, "auth.session.revoked") == []


async def test_revoking_other_sessions_records_how_many_not_which(test_db_env: Settings) -> None:
    user_id, requester_session_id, token = await _insert_user_with_session(test_db_env)
    others = [(await _insert_session(test_db_env, user_id))[0] for _ in range(2)]
    app = create_app(settings=test_db_env)

    async with _client(app) as client:
        first = await client.post(
            "/api/v1/me/sessions/revoke", json={"scope": "others"}, headers=_bearer(token)
        )
        # Ya no quedan otras: nada que registrar.
        second = await client.post(
            "/api/v1/me/sessions/revoke", json={"scope": "others"}, headers=_bearer(token)
        )

    assert first.json() == {"revoked_count": 2}
    assert second.json() == {"revoked_count": 0}
    rows = await _audit_rows(test_db_env, "auth.session.revoked")
    assert len(rows) == 1
    row = rows[0]
    assert row["actor_user_id"] == user_id
    assert row["actor_session_id"] == requester_session_id
    assert row["resource_type"] == "session"
    assert row["resource_id"] is None
    assert row["change_summary"] == {"scope": "others", "revoked_count": 2}
    # Ni los identificadores de las sesiones revocadas ni de nadie más en el resumen.
    summary_text = json.dumps(row["change_summary"])
    assert not any(str(session_id) in summary_text for session_id in others)


async def test_a_session_revocation_succeeds_when_the_audit_write_fails(
    test_db_env: Settings, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """La política elegida: el rastro roto no deshace la acción, y no es silencioso."""
    user_id, _, token = await _insert_user_with_session(test_db_env)
    other_session_id, _ = await _insert_session(test_db_env, user_id)
    monkeypatch.setattr("melora.identity.sessions.record", _fail_in_the_database)
    app = create_app(settings=test_db_env)

    with caplog.at_level(logging.ERROR):
        async with _client(app) as client:
            response = await client.delete(
                f"/api/v1/me/sessions/{other_session_id}", headers=_bearer(token)
            )

    assert response.status_code == 204
    assert await _session_revoked_at(test_db_env, other_session_id) is not None
    assert await _audit_rows(test_db_env, "auth.session.revoked") == []
    assert "audit.write_failed action=auth.session.revoked error=" in caplog.text
    # El registro nombra la acción y la clase del error; nunca los parámetros del SQL.
    assert "audit-writer-" not in caplog.text


# ---------------------------------------------------------------------------
# users.create
# ---------------------------------------------------------------------------


def _new_user() -> NewUser:
    username = f"audit-writer-{uuid.uuid4().hex[:12]}"
    return NewUser(
        username=username, email=f"{username}@example.test", password=_PASSWORD, role=Role.ADMIN
    )


async def test_create_user_writes_one_entry_without_personal_values(test_db_env: Settings) -> None:
    new_user = _new_user()

    user_id = await create_user(test_db_env, new_user, TEST_KEYRING)

    rows = await _audit_rows(test_db_env, "users.create")
    assert len(rows) == 1
    row = rows[0]
    assert row["outcome"] == "succeeded"
    assert row["actor_kind"] == "system"
    assert row["actor_user_id"] is None
    assert row["target_user_id"] == user_id
    assert row["target_role_at_time"] == "admin"
    assert row["change_summary"] == {"origin": "console"}
    # Reglas 1 y 2: ni el email ni la contraseña en ningún sitio de la fila.
    assert new_user.email not in json.dumps(row, default=str)
    assert _PASSWORD not in json.dumps(row, default=str)


async def test_create_user_still_creates_the_account_when_the_audit_write_fails(
    test_db_env: Settings, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr("melora.identity.user_provisioning.record", _fail_in_the_database)
    new_user = _new_user()

    with caplog.at_level(logging.ERROR):
        user_id = await create_user(test_db_env, new_user, TEST_KEYRING)

    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            exists = await connection.scalar(
                text("SELECT count(*) FROM app_user WHERE id = :id"), {"id": user_id}
            )
    finally:
        await engine.dispose()
    assert exists == 1
    assert await _audit_rows(test_db_env, "users.create") == []
    assert "audit.write_failed action=users.create" in caplog.text


# ---------------------------------------------------------------------------
# El escritor: lo que la base sella, y las reglas que llegan hasta ella
# ---------------------------------------------------------------------------


async def _record_as(url: str, entry: AuditEntry) -> None:
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                await store.record(connection, entry)
    finally:
        await engine.dispose()


def _system_entry(summary: ChangeSummary | None = None) -> AuditEntry:
    return AuditEntry(
        action=AuditAction.AUTH_SESSION_REVOKED,
        outcome=AuditOutcome.SUCCEEDED,
        actor=AuditActor.system(),
        resource=AuditResource(AuditResourceType.SESSION),
        change_summary=summary or ChangeSummary.empty(),
    )


@pytest.mark.parametrize("role_url", ["app_database_url", "worker_database_url", "owner_database_url"])
async def test_every_role_that_writes_gets_the_timestamp_and_retention_from_the_database(
    test_db_env: Settings, role_url: str
) -> None:
    """La base sella los dos valores, y la retencion sale del **ajuste vigente**.

    Afirmaba `== 730`, que es tambien el valor por defecto del ajuste: pasaba
    igual con una constante en el codigo, o con el disparador de sellado
    borrado (desde `0008` las columnas tienen `DEFAULT`). Ahora el ajuste se
    mueve a un valor que no es el de nadie, asi que solo pasa si de verdad se
    lee de la tabla.
    """
    valor_insolito = 611
    await _owner_execute(
        test_db_env,
        "UPDATE audit_retention_setting SET retention_days = :days",
        {"days": valor_insolito},
    )
    before = datetime.now(timezone.utc) - timedelta(seconds=5)

    await _record_as(getattr(test_db_env, role_url), _system_entry())

    row = (await _audit_rows(test_db_env, "auth.session.revoked"))[0]
    assert before <= row["occurred_at"] <= datetime.now(timezone.utc) + timedelta(seconds=5)
    assert row["retention_days_at_insert"] == valor_insolito


async def test_an_action_on_many_users_stores_a_count_and_no_identity(test_db_env: Settings) -> None:
    await _record_as(
        test_db_env.app_database_url, _system_entry(ChangeSummary.affected_users(3))
    )

    row = (await _audit_rows(test_db_env, "auth.session.revoked"))[0]
    assert row["change_summary"] == {"affected_user_count": 3}
    for column in ("actor_user_id", "target_user_id", "actor_pseudonym", "target_pseudonym"):
        assert row[column] is None


async def test_the_worker_writes_audit_without_being_able_to_read_it(test_db_env: Settings) -> None:
    """La restricción que da forma al módulo: `INSERT` sí, `SELECT` no."""
    await _record_as(test_db_env.worker_database_url, _system_entry())

    engine = create_async_engine(test_db_env.worker_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            with pytest.raises(DBAPIError) as excinfo:
                await connection.execute(text("SELECT count(*) FROM audit_event"))
    finally:
        await engine.dispose()
    assert excinfo.value.orig.sqlstate == _INSUFFICIENT_PRIVILEGE


# ---------------------------------------------------------------------------
# audit.started: una vez, y solo una
# ---------------------------------------------------------------------------


async def test_started_is_written_before_the_first_entry_and_never_again(
    test_db_env: Settings,
) -> None:
    for _ in range(3):
        await _record_as(test_db_env.app_database_url, _system_entry())

    started = await _audit_rows(test_db_env, "audit.started")
    assert len(started) == 1
    assert started[0]["actor_kind"] == "system"
    assert started[0]["outcome"] == "succeeded"
    assert started[0]["change_summary"] == {}
    everything = await _audit_rows(test_db_env)
    assert [row["action"] for row in everything][0] == "audit.started"
    assert len(everything) == 4


async def test_two_starts_that_race_write_a_single_started_entry(test_db_env: Settings) -> None:
    """Deterministico: el segundo arranque empieza mientras el primero aun no
    ha confirmado, se queda esperando en el indice unico y, al confirmar el
    primero, no escribe nada.
    """
    first_engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    second_engine = create_async_engine(test_db_env.worker_database_url, poolclass=NullPool)
    try:
        async with first_engine.connect() as first, second_engine.connect() as second:
            first_transaction = await first.begin()
            await store.ensure_started(first)

            async def second_start() -> None:
                async with second.begin():
                    await store.ensure_started(second)

            second_task = asyncio.create_task(second_start())
            await asyncio.sleep(0.5)
            assert not second_task.done(), "el segundo arranque debia esperar al primero"

            await first_transaction.commit()
            await asyncio.wait_for(second_task, timeout=10)
    finally:
        await first_engine.dispose()
        await second_engine.dispose()

    assert len(await _audit_rows(test_db_env, "audit.started")) == 1


async def test_many_concurrent_first_uses_leave_one_started_and_every_entry(
    test_db_env: Settings,
) -> None:
    await asyncio.gather(
        *(_record_as(test_db_env.app_database_url, _system_entry()) for _ in range(8))
    )

    assert len(await _audit_rows(test_db_env, "audit.started")) == 1
    assert len(await _audit_rows(test_db_env, "auth.session.revoked")) == 8


async def test_a_first_use_that_rolls_back_does_not_consume_the_started_entry(
    test_db_env: Settings,
) -> None:
    engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            transaction = await connection.begin()
            await store.ensure_started(connection)
            await transaction.rollback()
    finally:
        await engine.dispose()
    assert await _audit_rows(test_db_env, "audit.started") == []

    await _record_as(test_db_env.app_database_url, _system_entry())

    assert len(await _audit_rows(test_db_env, "audit.started")) == 1


async def test_the_best_effort_policy_leaves_the_transaction_usable_after_a_database_error(
    test_db_env: Settings,
) -> None:
    """Sin el `SAVEPOINT`, un `INSERT` rechazado deja la transaccion abortada y
    la accion que se queria proteger falla igual.
    """
    engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                async with store.best_effort_audit(connection, AuditAction.USERS_CREATE):
                    await _fail_in_the_database(connection, _system_entry())
                # La transaccion sigue viva: la accion puede continuar y confirmarse.
                assert await connection.scalar(text("SELECT 42")) == 42
    finally:
        await engine.dispose()
