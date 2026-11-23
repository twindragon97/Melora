"""Migración `0002_identity` contra `melora_ci`: esquema, invariantes y `GRANT`.

M3 §5 y §7 paso 2: la migración aplica y es idempotente, sus índices imponen
las reglas de negocio que ADR-0006 exige como restricción de base de datos
(no solo como comprobación de código), y `melora_app` queda con el DML que
necesita y sin nada más.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations
from melora.platform.config import Settings
from tests.support.subject_digest import SQL_SUBJECT_DIGEST_FROM_ID_PARAM, TEST_DIGEST_VERSION

# `42501 insufficient_privilege`: lo que PostgreSQL devuelve cuando un rol
# intenta algo que su `GRANT` no cubre.
_INSUFFICIENT_PRIVILEGE = "42501"


def _new_owner_row(**overrides: object) -> dict[str, object]:
    now = datetime.now(timezone.utc)
    row: dict[str, object] = {
        "id": uuid.uuid4(),
        "username": f"user-{uuid.uuid4().hex[:8]}",
        "email": f"{uuid.uuid4().hex[:8]}@example.test",
        "display_name": "Test User",
        "password_hash": "$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo",
        "role": "listener",
        "status": "active",
        "created_at": now,
        "updated_at": now,
    }
    row.update(overrides)
    return row


_INSERT_APP_USER_SQL = text(
    "INSERT INTO app_user "
    "(id, username, email, display_name, password_hash, role, status, created_at, updated_at, "
    "subject_digest, digest_key_version) "
    "VALUES (:id, :username, :email, :display_name, :password_hash, :role, :status, "
    f":created_at, :updated_at, {SQL_SUBJECT_DIGEST_FROM_ID_PARAM}, {TEST_DIGEST_VERSION})"
)


@pytest.fixture(autouse=True)
async def _migrated_database(test_db_env: Settings) -> None:
    await apply_migrations()


async def test_las_tablas_y_sus_columnas_existen(test_db_env: Settings) -> None:
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            app_user_columns = await connection.execute(
                text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = 'public' AND table_name = 'app_user'"
                )
            )
            session_columns = await connection.execute(
                text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = 'public' AND table_name = 'session'"
                )
            )
            app_user_column_names = {row[0] for row in app_user_columns}
            session_column_names = {row[0] for row in session_columns}
    finally:
        await engine.dispose()

    assert app_user_column_names == {
        "id", "username", "email", "display_name", "password_hash",
        "role", "status", "created_at", "updated_at",
        # M5 §2.1 (migración 0005_permissions).
        "permissions_version",
        # M24a-1a (migración 0055): digest del sujeto y versión de la clave que lo calculó.
        "subject_digest", "digest_key_version",
        # M25 P6 (migración 0087, D-105): 'ok' o 'must_change'. La pone el break-glass y la reconciliación de
        # una restauración (que devuelve hashes antiguos); la limpia cualquier cambio real de contraseña.
        "credential_state",
    }
    assert session_column_names == {
        "id", "user_id", "access_token_hash", "access_token_expires_at",
        "device_name", "platform", "remember_device", "created_at",
        "last_seen_at", "revoked_at", "revoke_reason", "reauth_at",
        # M4 §2.1 (migración 0004_sessions): cuándo muere la sesión entera
        # (no solo el access token) y el tope duro fijado al iniciar sesión.
        "expires_at", "absolute_expires_at",
        # M5 §2.3 (D-96): el aparato que abrió la sesión, según lo que diga
        # el cliente. Anulable: un cliente que no lo mande sigue entrando.
        "device_id",
    }


async def test_role_check_constraint_rechaza_un_rol_desconocido(test_db_env: Settings) -> None:
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                with pytest.raises(IntegrityError):
                    await connection.execute(
                        _INSERT_APP_USER_SQL, _new_owner_row(role="superadmin")
                    )
    finally:
        await engine.dispose()


async def test_status_check_constraint_rechaza_un_estado_desconocido(
    test_db_env: Settings,
) -> None:
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                with pytest.raises(IntegrityError):
                    await connection.execute(
                        _INSERT_APP_USER_SQL, _new_owner_row(status="pending")
                    )
    finally:
        await engine.dispose()


@pytest.mark.parametrize(
    ("first_status", "second_status"),
    [
        pytest.param("active", "active", id="activo+activo"),
        pytest.param("active", "disabled", id="activo+desactivado"),
        pytest.param("disabled", "active", id="desactivado+activo"),
        pytest.param("disabled", "disabled", id="desactivado+desactivado"),
    ],
)
async def test_solo_puede_existir_un_owner_independientemente_del_estado(
    test_db_env: Settings, first_status: str, second_status: str
) -> None:
    """`ux_app_user_single_owner` (migración `0003`, revisión de código y
    auditoría de seguridad de M3, A2/A7 punto 3): la invariante es "como
    máximo un Owner", no "como máximo un Owner activo".

    Antes de `0003`, el índice (`ux_app_user_single_active_owner`) solo
    filtraba `role = 'owner' AND status = 'active'`, así que un Owner
    `disabled` y uno `active` convivían sin chocar -- la mitad
    `activo+desactivado`/`desactivado+activo` de esta prueba habría pasado
    igual con ese índice roto (no filtra por `status` en absoluto), que es
    justo lo que la versión anterior de esta prueba (solo `activo+activo`)
    no podía detectar.
    """
    # Toda la prueba vive en una única transacción externa que nunca se
    # confirma (`rollback()` explícito en el `finally`): sin esto, la primera
    # fila (válida) quedaría persistida en `melora_ci` y rompería la próxima
    # ejecución de esta misma prueba con un choque de unicidad real.
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            transaction = await connection.begin()
            try:
                await connection.execute(
                    _INSERT_APP_USER_SQL, _new_owner_row(role="owner", status=first_status)
                )
                # `begin_nested()` abre un SAVEPOINT: el fallo esperado del
                # segundo `INSERT` se deshace sin abortar la transacción
                # externa, que sigue viva para el `rollback()` final.
                with pytest.raises(IntegrityError):
                    async with connection.begin_nested():
                        await connection.execute(
                            _INSERT_APP_USER_SQL,
                            _new_owner_row(role="owner", status=second_status),
                        )
            finally:
                await transaction.rollback()
    finally:
        await engine.dispose()


async def test_username_y_email_son_unicos_sin_distinguir_mayusculas(
    test_db_env: Settings,
) -> None:
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            transaction = await connection.begin()
            try:
                await connection.execute(
                    _INSERT_APP_USER_SQL, _new_owner_row(username="SameUser")
                )
                with pytest.raises(IntegrityError):
                    async with connection.begin_nested():
                        await connection.execute(
                            _INSERT_APP_USER_SQL, _new_owner_row(username="sameuser")
                        )
            finally:
                await transaction.rollback()
    finally:
        await engine.dispose()


async def test_borrar_el_usuario_borra_en_cascada_sus_sesiones(test_db_env: Settings) -> None:
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    user_id = uuid.uuid4()
    session_id = uuid.uuid4()
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                await connection.execute(_INSERT_APP_USER_SQL, _new_owner_row(id=user_id))
                await connection.execute(
                    text(
                        "INSERT INTO session (id, user_id, access_token_hash, "
                        "access_token_expires_at, device_name, platform, remember_device, "
                        "created_at, last_seen_at) "
                        "VALUES (:id, :user_id, :access_token_hash, :expires_at, "
                        "'Unknown device', 'unknown', false, :now, :now)"
                    ),
                    {
                        "id": session_id,
                        "user_id": user_id,
                        "access_token_hash": b"\x00" * 32,
                        "expires_at": datetime.now(timezone.utc),
                        "now": datetime.now(timezone.utc),
                    },
                )
            async with connection.begin():
                await connection.execute(
                    text("DELETE FROM app_user WHERE id = :id"), {"id": user_id}
                )
            remaining = await connection.scalar(
                text("SELECT count(*) FROM session WHERE id = :id"), {"id": session_id}
            )
    finally:
        await engine.dispose()

    assert remaining == 0


async def test_melora_app_puede_hacer_el_dml_necesario(test_db_env: Settings) -> None:
    engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    row = _new_owner_row()
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                await connection.execute(_INSERT_APP_USER_SQL, row)
            async with connection.begin():
                await connection.execute(
                    text("UPDATE app_user SET display_name = 'Updated' WHERE id = :id"),
                    {"id": row["id"]},
                )
            async with connection.begin():
                display_name = await connection.scalar(
                    text("SELECT display_name FROM app_user WHERE id = :id"), {"id": row["id"]}
                )
            async with connection.begin():
                await connection.execute(
                    text("DELETE FROM app_user WHERE id = :id"), {"id": row["id"]}
                )
    finally:
        await engine.dispose()

    assert display_name == "Updated"


async def test_melora_app_no_puede_alterar_app_user(test_db_env: Settings) -> None:
    engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                with pytest.raises(DBAPIError) as excinfo:
                    await connection.execute(
                        text("ALTER TABLE app_user ADD COLUMN sneaky text")
                    )
        assert excinfo.value.orig.sqlstate == _INSUFFICIENT_PRIVILEGE
    finally:
        await engine.dispose()
