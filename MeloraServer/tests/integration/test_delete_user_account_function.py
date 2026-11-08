"""Comportamiento de `public.delete_user_account` (migración 0064, M24a-5 S1b, ADR-0039 §1).

Contra PostgreSQL real: lo que se prueba es lo que la función impone desde dentro de la base.

Cada prueba trabaja en una transacción que se revierte al final; solo se confirman los
usuarios sembrados (se borran en la fixture) y las filas de auditoría de la prueba de
«otra transacción», que la fixture trunca.
"""

from __future__ import annotations

import importlib
import uuid
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations
from melora.platform.config import Settings

_migration = importlib.import_module("melora.migrations.versions.0064_delete_user_account")
ME_USER_NOT_FOUND = _migration.SQLSTATE_USER_NOT_FOUND
ME_LAST_OWNER = _migration.SQLSTATE_LAST_OWNER
ME_AUDIT_ENTRY_MISSING = _migration.SQLSTATE_AUDIT_ENTRY_MISSING
ME_DIGEST_MISSING = _migration.SQLSTATE_DIGEST_MISSING
ME_TOMBSTONE_EXISTS = _migration.SQLSTATE_TOMBSTONE_EXISTS

_INSUFFICIENT_PRIVILEGE = "42501"
_PREFIX = "fndel-"
_PSEUDONYM = "deleted-user:01ARZ3NDEKTSV4RRFFQ69G5FAV"

_INSERT_USER = text(
    "INSERT INTO app_user (id, username, email, display_name, password_hash, role, status, created_at, "
    "updated_at, subject_digest, digest_key_version) VALUES (:id, :username, :username || '@x.test', 'S', "
    "'$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo', :role, 'active', now(), now(), "
    "sha256(convert_to(:digest_seed, 'UTF8')), 1)"
)
_INSERT_AUDIT = text(
    "INSERT INTO audit_event (id, action, outcome, actor_kind, actor_user_id, actor_session_id, target_user_id, "
    "change_summary) VALUES (gen_random_uuid(), 'users.delete', :outcome, :kind, :actor, :session, :target, "
    "'{}'::jsonb)"
)
_CALL = text("SELECT * FROM public.delete_user_account(:target, :pseudonym)")


@pytest.fixture(autouse=True)
async def _clean(test_db_env: Settings):
    await apply_migrations()
    await _cleanup(test_db_env)
    yield
    await _cleanup(test_db_env)


async def _cleanup(settings: Settings) -> None:
    async with _owner_engine(settings) as connection:
        await connection.execute(text("TRUNCATE audit_event, user_tombstone, security_journal_entry"))
        await connection.execute(text("DELETE FROM playlist WHERE name = 'fndel'"))
        await connection.execute(text("DELETE FROM app_user WHERE username LIKE :p"), {"p": _PREFIX + "%"})
        await connection.commit()


@asynccontextmanager
async def _engine_connection(url: str) -> AsyncIterator[AsyncConnection]:
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            yield connection
    finally:
        await engine.dispose()


def _owner_engine(settings: Settings):
    return _engine_connection(settings.owner_database_url)


@asynccontextmanager
async def _transaction(url: str, *, expected_user: str) -> AsyncIterator[AsyncConnection]:
    """Conexión con una transacción abierta que SIEMPRE se revierte al salir."""
    async with _engine_connection(url) as connection:
        assert (await connection.execute(text("SELECT session_user"))).scalar_one() == expected_user
        await connection.rollback()
        transaction = await connection.begin()
        try:
            yield connection
        finally:
            await transaction.rollback()


def _app_tx(settings: Settings):
    return _transaction(settings.app_database_url, expected_user=settings.db_app.user)


def _owner_tx(settings: Settings):
    return _transaction(settings.owner_database_url, expected_user=settings.db_owner.user)


async def _seed_user(settings: Settings, *, role: str = "listener") -> uuid.UUID:
    user_id = uuid.uuid4()
    async with _owner_engine(settings) as connection:
        await connection.execute(
            _INSERT_USER,
            {
                "id": user_id,
                "username": _PREFIX + user_id.hex[:12],
                "role": role,
                "digest_seed": str(user_id),
            },
        )
        await connection.commit()
    return user_id


async def _audit(
    connection: AsyncConnection,
    target: uuid.UUID,
    *,
    kind: str = "user",
    actor: uuid.UUID | None = None,
    has_session: bool = True,
    outcome: str = "succeeded",
) -> None:
    """Una entrada `users.delete`. Una entrada `user` completa lleva actor Y sesión del actor (C1): la función
    lo exige. `actor_session_id` no es FK (0007), así que basta un uuid; los casos de rechazo quitan uno de los dos."""
    is_user = kind == "user"
    await connection.execute(
        _INSERT_AUDIT,
        {
            "kind": kind,
            "actor": actor if is_user else None,
            "session": uuid.uuid4() if is_user and has_session else None,
            "target": target,
            "outcome": outcome,
        },
    )


def _sqlstate(error: DBAPIError) -> str | None:
    original = error.orig
    for candidate in (original, getattr(original, "__cause__", None)):
        state = getattr(candidate, "sqlstate", None)
        if state:
            return str(state)
    return None


async def _call(connection: AsyncConnection, target: uuid.UUID) -> Any:
    return (await connection.execute(_CALL, {"target": target, "pseudonym": _PSEUDONYM})).one()


async def _call_fails(connection: AsyncConnection, target: uuid.UUID) -> str | None:
    """Llama dentro de un SAVEPOINT (la transacción sigue usable) y devuelve el SQLSTATE."""
    with pytest.raises(DBAPIError) as excinfo:
        async with connection.begin_nested():
            await _call(connection, target)
    return _sqlstate(excinfo.value)


async def _scalar(connection: AsyncConnection, sql: str, **params: Any) -> Any:
    return (await connection.execute(text(sql), params)).scalar_one()


async def _assert_untouched(connection: AsyncConnection, user_id: uuid.UUID) -> None:
    assert await _scalar(connection, "SELECT count(*) FROM app_user WHERE id = :u", u=user_id) == 1
    assert await _scalar(connection, "SELECT count(*) FROM user_tombstone") == 0
    assert (
        await _scalar(
            connection,
            "SELECT count(*) FROM audit_event WHERE actor_pseudonym IS NOT NULL OR target_pseudonym IS NOT NULL",
        )
        == 0
    )
    assert await _scalar(connection, "SELECT count(*) FROM security_journal_entry WHERE kind = 'user_deleted'") == 0


# ---------------------------------------------------------------------------
# 1. Camino feliz
# ---------------------------------------------------------------------------


async def test_happy_path_from_app_role(test_db_env: Settings) -> None:
    user_id = await _seed_user(test_db_env)
    async with _app_tx(test_db_env) as connection:
        digest = await _scalar(connection, "SELECT subject_digest FROM app_user WHERE id = :u", u=user_id)
        await _audit(connection, user_id, actor=user_id)

        row = await _call(connection, user_id)

        assert row.result_pseudonym == _PSEUDONYM
        assert row.result_actor_rows == 1
        assert row.result_target_rows == 1
        assert await _scalar(connection, "SELECT count(*) FROM app_user WHERE id = :u", u=user_id) == 0

        tombstone = (
            await connection.execute(text("SELECT id, subject_digest, pseudonym FROM user_tombstone"))
        ).one()
        assert bytes(tombstone.subject_digest) == bytes(digest)
        assert tombstone.pseudonym == _PSEUDONYM

        audit = (
            await connection.execute(
                text("SELECT actor_user_id, target_user_id, actor_pseudonym, target_pseudonym FROM audit_event")
            )
        ).one()
        assert audit.actor_user_id is None and audit.target_user_id is None
        assert audit.actor_pseudonym == _PSEUDONYM and audit.target_pseudonym == _PSEUDONYM

        entry = (
            await connection.execute(
                text(
                    "SELECT generation, tombstone_id, payload FROM security_journal_entry WHERE kind = 'user_deleted'"
                )
            )
        ).one()
        assert entry.generation == row.result_generation
        assert entry.tombstone_id == tombstone.id
        assert set(entry.payload) == {"tombstone"}
        mirrored = entry.payload["tombstone"]
        assert mirrored["id"] == str(tombstone.id)
        assert mirrored["pseudonym"] == _PSEUDONYM
        assert mirrored["subject_digest"] == bytes(digest).hex()
        assert mirrored["digest_key_version"] == 1


# ---------------------------------------------------------------------------
# 2. A2: la entrada users.delete es de ESTA transacción
# ---------------------------------------------------------------------------


async def test_a2_without_entry_is_rejected(test_db_env: Settings) -> None:
    user_id = await _seed_user(test_db_env)
    async with _app_tx(test_db_env) as connection:
        assert await _call_fails(connection, user_id) == ME_AUDIT_ENTRY_MISSING
        await _assert_untouched(connection, user_id)


async def test_a2_entry_from_other_committed_transaction_is_rejected(test_db_env: Settings) -> None:
    user_id = await _seed_user(test_db_env)
    async with _owner_engine(test_db_env) as other:
        await _audit(other, user_id, actor=user_id)
        await other.commit()
    async with _app_tx(test_db_env) as connection:
        assert await _scalar(connection, "SELECT count(*) FROM audit_event WHERE target_user_id = :u", u=user_id) == 1
        assert await _call_fails(connection, user_id) == ME_AUDIT_ENTRY_MISSING
        await _assert_untouched(connection, user_id)


async def test_a2_entry_from_newer_committed_transaction_is_rejected(test_db_env: Settings) -> None:
    """La otra transaccion recibe su xid DESPUES que la nuestra y confirma antes de la llamada: su fila es visible
    en READ COMMITTED y tiene distancia `delta >= 0`; solo `pg_xact_status = 'in progress'` la rechaza."""
    user_id = await _seed_user(test_db_env)
    async with _app_tx(test_db_env) as connection:
        own_xid = int(await _scalar(connection, "SELECT pg_current_xact_id()::text"))
        async with _owner_engine(test_db_env) as other:
            await _audit(other, user_id, actor=user_id)
            await other.commit()
        other_xmin = await _scalar(
            connection, "SELECT xmin::text::bigint FROM audit_event WHERE target_user_id = :u", u=user_id
        )
        assert other_xmin > own_xid, f"el caso no se dio: xid de B {other_xmin} <= xid de A {own_xid}"

        assert await _call_fails(connection, user_id) == ME_AUDIT_ENTRY_MISSING
        await _assert_untouched(connection, user_id)


async def test_a2_entry_for_other_target_is_rejected(test_db_env: Settings) -> None:
    user_id = await _seed_user(test_db_env)
    other_user = await _seed_user(test_db_env)
    async with _app_tx(test_db_env) as connection:
        await _audit(connection, other_user, actor=other_user)
        assert await _call_fails(connection, user_id) == ME_AUDIT_ENTRY_MISSING
        await _assert_untouched(connection, user_id)


@pytest.mark.parametrize("release", [True, False], ids=["released_savepoint", "open_savepoint"])
async def test_a2_entry_inside_savepoint_works(test_db_env: Settings, release: bool) -> None:
    user_id = await _seed_user(test_db_env)
    async with _app_tx(test_db_env) as connection:
        savepoint = await connection.begin_nested()
        await _audit(connection, user_id, actor=user_id)
        if release:
            await savepoint.commit()

        row = await _call(connection, user_id)

        assert row.result_target_rows == 1
        assert await _scalar(connection, "SELECT count(*) FROM app_user WHERE id = :u", u=user_id) == 0


# ---------------------------------------------------------------------------
# 3. N1: actor system
# ---------------------------------------------------------------------------


async def test_n1_system_actor_from_app_role_is_rejected(test_db_env: Settings) -> None:
    user_id = await _seed_user(test_db_env)
    async with _app_tx(test_db_env) as connection:
        await _audit(connection, user_id, kind="system")
        assert await _call_fails(connection, user_id) == ME_AUDIT_ENTRY_MISSING
        await _assert_untouched(connection, user_id)


async def test_n1_system_actor_from_owner_role_works(test_db_env: Settings) -> None:
    user_id = await _seed_user(test_db_env)
    async with _owner_tx(test_db_env) as connection:
        await _audit(connection, user_id, kind="system")
        row = await _call(connection, user_id)
        assert row.result_target_rows == 1
        assert await _scalar(connection, "SELECT count(*) FROM app_user WHERE id = :u", u=user_id) == 0


async def test_n1_system_actor_from_other_role_with_execute_is_rejected(test_db_env: Settings) -> None:
    """Lista de permitidos: un rol nuevo con EXECUTE no hereda la excepción de `melora_owner`."""
    # `melora_owner` no tiene CREATEROLE, así que no se puede crear un rol nuevo: se usa el rol de worker
    # (que ya puede escribir en `audit_event`) y se le concede EXECUTE solo durante la prueba.
    user_id = await _seed_user(test_db_env)
    role = test_db_env.db_worker.user
    signature = "public.delete_user_account(uuid, text)"
    async with _owner_engine(test_db_env) as admin:
        await admin.execute(text(f'GRANT EXECUTE ON FUNCTION {signature} TO "{role}"'))
        await admin.commit()
    try:
        async with _transaction(test_db_env.worker_database_url, expected_user=role) as connection:
            await _audit(connection, user_id, kind="system")
            # El worker no puede leer user_tombstone, así que no hay _assert_untouched; el rechazo ocurre
            # antes de cualquier escritura y la prueba del rol de app ya comprueba que no queda nada.
            assert await _call_fails(connection, user_id) == ME_AUDIT_ENTRY_MISSING
    finally:
        async with _owner_engine(test_db_env) as admin:
            await admin.execute(text(f'REVOKE EXECUTE ON FUNCTION {signature} FROM "{role}"'))
            await admin.commit()


@pytest.mark.parametrize(
    "entry",
    [
        {"actor": None, "has_session": True},
        {"actor": "target", "has_session": False},
        {"actor": "target", "has_session": True, "outcome": "denied"},
        {"actor": "target", "has_session": True, "outcome": "failed"},
    ],
    ids=["c1_no_actor", "c1_no_session", "c4_denied", "c4_failed"],
)
async def test_incomplete_or_unsuccessful_entry_is_rejected(test_db_env: Settings, entry: dict[str, Any]) -> None:
    """C1: una entrada `user` sin actor o sin sesión no vale. C4: tampoco una que no es `succeeded`."""
    user_id = await _seed_user(test_db_env)
    fields = dict(entry)
    if fields["actor"] == "target":
        fields["actor"] = user_id
    async with _app_tx(test_db_env) as connection:
        await _audit(connection, user_id, **fields)
        assert await _call_fails(connection, user_id) == ME_AUDIT_ENTRY_MISSING
        await _assert_untouched(connection, user_id)


# ---------------------------------------------------------------------------
# 4. Rechazos previos a escribir nada
# ---------------------------------------------------------------------------


async def test_last_owner_is_rejected(test_db_env: Settings) -> None:
    async with _owner_engine(test_db_env) as connection:
        owners = await _scalar(connection, "SELECT count(*) FROM app_user WHERE role = 'owner'")
    if owners:
        pytest.skip("la base de pruebas ya tiene un Owner; el caso exige que el objetivo sea el único")
    owner_id = await _seed_user(test_db_env, role="owner")
    async with _app_tx(test_db_env) as connection:
        await _audit(connection, owner_id, actor=owner_id)
        assert await _call_fails(connection, owner_id) == ME_LAST_OWNER
        await _assert_untouched(connection, owner_id)


async def test_missing_digest_is_rejected(test_db_env: Settings) -> None:
    user_id = await _seed_user(test_db_env)
    async with _owner_tx(test_db_env) as connection:
        # Los disparadores de M24a N3 impiden insertar sin digest y volver a NULL uno escrito; el caso solo es
        # alcanzable por una vía que los evite. DDL transaccional: todo se revierte al salir.
        await connection.execute(text("ALTER TABLE app_user DISABLE TRIGGER USER"))
        await connection.execute(
            text("UPDATE app_user SET subject_digest = NULL, digest_key_version = NULL WHERE id = :u"),
            {"u": user_id},
        )
        await connection.execute(text("ALTER TABLE app_user ENABLE TRIGGER USER"))
        await _audit(connection, user_id, actor=user_id)
        assert await _call_fails(connection, user_id) == ME_DIGEST_MISSING
        assert await _scalar(connection, "SELECT count(*) FROM user_tombstone") == 0
        assert (
            await _scalar(connection, "SELECT count(*) FROM audit_event WHERE target_pseudonym IS NOT NULL") == 0
        )


async def test_existing_tombstone_with_same_digest_is_rejected(test_db_env: Settings) -> None:
    user_id = await _seed_user(test_db_env)
    async with _owner_tx(test_db_env) as connection:
        await connection.execute(
            text(
                "INSERT INTO user_tombstone (id, subject_digest, digest_key_version, pseudonym, deleted_at) "
                "SELECT gen_random_uuid(), subject_digest, digest_key_version, 'deleted-user:01ARZ3NDEKTSV4RRFFQ69G5FAA', now() "
                "FROM app_user WHERE id = :u"
            ),
            {"u": user_id},
        )
        await _audit(connection, user_id, actor=user_id)
        assert await _call_fails(connection, user_id) == ME_TOMBSTONE_EXISTS
        assert await _scalar(connection, "SELECT count(*) FROM app_user WHERE id = :u", u=user_id) == 1
        assert await _scalar(connection, "SELECT count(*) FROM user_tombstone") == 1
        assert (
            await _scalar(connection, "SELECT pseudonym FROM user_tombstone")
            == "deleted-user:01ARZ3NDEKTSV4RRFFQ69G5FAA"
        )
        assert (
            await _scalar(connection, "SELECT count(*) FROM audit_event WHERE target_pseudonym IS NOT NULL") == 0
        )


async def test_unknown_user_is_rejected(test_db_env: Settings) -> None:
    async with _app_tx(test_db_env) as connection:
        assert await _call_fails(connection, uuid.uuid4()) == ME_USER_NOT_FOUND


# ---------------------------------------------------------------------------
# 5. Estado privado restante: todo o nada
# ---------------------------------------------------------------------------


async def test_failing_delete_rolls_back_pseudonymization(test_db_env: Settings) -> None:
    """Hallazgo: ninguna FK hacia `app_user` es RESTRICT salvo las de `audit_event` (que el paso 6 anula),
    así que el estado privado (p. ej. una playlist) NO hace fallar el DELETE: se borra en cascada. Para probar
    el todo-o-nada se provoca el fallo del DELETE con un disparador temporal (DDL transaccional, se revierte)."""
    user_id = await _seed_user(test_db_env)
    async with _owner_tx(test_db_env) as connection:
        await connection.execute(
            text(
                "CREATE FUNCTION public.fndel_block_delete() RETURNS trigger LANGUAGE plpgsql AS "
                "$$ BEGIN RAISE EXCEPTION 'fndel: delete blocked'; END $$"
            )
        )
        await connection.execute(
            text(
                "CREATE TRIGGER fndel_block_delete BEFORE DELETE ON app_user "
                "FOR EACH ROW EXECUTE FUNCTION public.fndel_block_delete()"
            )
        )
        await _audit(connection, user_id, actor=user_id)

        assert await _call_fails(connection, user_id) == "P0001"

        await _assert_untouched(connection, user_id)
        assert (
            await _scalar(connection, "SELECT count(*) FROM audit_event WHERE actor_user_id = :u", u=user_id) == 1
        )


async def test_private_state_is_removed_by_cascade(test_db_env: Settings) -> None:
    user_id = await _seed_user(test_db_env)
    async with _owner_engine(test_db_env) as seed:
        await seed.execute(
            text("INSERT INTO playlist (id, user_id, name) VALUES (:id, :u, 'fndel')"),
            {"id": uuid.uuid4(), "u": user_id},
        )
        await seed.commit()
    async with _app_tx(test_db_env) as connection:
        await _audit(connection, user_id, actor=user_id)
        await _call(connection, user_id)
        assert await _scalar(connection, "SELECT count(*) FROM playlist WHERE user_id = :u", u=user_id) == 0


# ---------------------------------------------------------------------------
# 6. A1: la tabla temporal sombra
# ---------------------------------------------------------------------------


async def _set_temporary(settings: Settings, verb: str) -> None:
    app_role = settings.db_app.user
    preposition = "TO" if verb == "GRANT" else "FROM"
    async with _owner_engine(settings) as admin:
        await admin.execute(
            text(
                "DO $$ BEGIN EXECUTE format('"
                f"{verb} TEMPORARY ON DATABASE %I {preposition} %I', current_database(), '{app_role}'); END $$"
            )
        )
        await admin.commit()


async def test_a1_temp_table_cannot_shadow_app_user(test_db_env: Settings) -> None:
    """Sin TEMPORARY, `melora_app` no puede ni intentarlo; se le concede aquí para ejercitar de verdad la defensa."""
    user_id = await _seed_user(test_db_env)
    await _set_temporary(test_db_env, "GRANT")
    try:
        async with _app_tx(test_db_env) as connection:
            real_digest = bytes(
                await _scalar(connection, "SELECT subject_digest FROM app_user WHERE id = :u", u=user_id)
            )
            await _audit(connection, user_id, actor=user_id)
            # Un usuario falso con el mismo id y OTRO digest: si la función lo leyera, el tombstone llevaría
            # el digest falso y el usuario vivo seguiría ahí.
            await connection.execute(
                text(
                    "CREATE TEMP TABLE app_user AS SELECT id, role, sha256('fake'::bytea) AS subject_digest, "
                    "digest_key_version FROM public.app_user WHERE id = :u"
                ),
                {"u": user_id},
            )
            # El atacante es dueño de la tabla temporal y puede darle permisos al definidor; sin esto la
            # función ya fallaría por «permission denied» y la prueba no distinguiría la defensa del search_path.
            await connection.execute(
                text(f'GRANT ALL ON pg_temp.app_user TO "{test_db_env.db_owner.user}"')
            )
            assert await _scalar(connection, "SELECT count(*) FROM pg_temp.app_user") == 1

            try:
                async with connection.begin_nested():
                    await _call(connection, user_id)
            except DBAPIError:
                # Fallar es aceptable, siempre que no deje nada seudonimizado.
                await _assert_untouched(connection, user_id)
                return

            # Si funcionó, tiene que haber actuado sobre la tabla REAL.
            assert await _scalar(connection, "SELECT count(*) FROM public.app_user WHERE id = :u", u=user_id) == 0
            tombstone_digest = bytes(await _scalar(connection, "SELECT subject_digest FROM user_tombstone"))
            assert tombstone_digest == real_digest
    finally:
        await _set_temporary(test_db_env, "REVOKE")


async def test_app_role_has_no_temporary_privilege(test_db_env: Settings) -> None:
    async with _app_tx(test_db_env) as connection:
        with pytest.raises(DBAPIError) as excinfo:
            async with connection.begin_nested():
                await connection.execute(text("CREATE TEMP TABLE shadow_probe (x int)"))
        assert _sqlstate(excinfo.value) == _INSUFFICIENT_PRIVILEGE


# ---------------------------------------------------------------------------
# 7. La vía directa sigue cerrada
# ---------------------------------------------------------------------------


async def test_direct_tombstone_insert_and_pseudonymization_stay_denied(test_db_env: Settings) -> None:
    user_id = await _seed_user(test_db_env)
    async with _app_tx(test_db_env) as connection:
        await _audit(connection, user_id, actor=user_id)

        with pytest.raises(DBAPIError) as insert_error:
            async with connection.begin_nested():
                await connection.execute(
                    text(
                        "INSERT INTO user_tombstone (id, subject_digest, digest_key_version, pseudonym, deleted_at) "
                        "VALUES (gen_random_uuid(), sha256('x'::bytea), 1, 'deleted-user:X', now())"
                    )
                )
        assert _sqlstate(insert_error.value) == _INSUFFICIENT_PRIVILEGE

        with pytest.raises(DBAPIError) as update_error:
            async with connection.begin_nested():
                await connection.execute(
                    text(
                        "UPDATE audit_event SET actor_user_id = NULL, actor_pseudonym = 'deleted-user:X' "
                        "WHERE actor_user_id = :u"
                    ),
                    {"u": user_id},
                )
        assert _sqlstate(update_error.value) == _INSUFFICIENT_PRIVILEGE
