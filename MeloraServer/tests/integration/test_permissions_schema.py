"""Migración `0005_permissions` contra PostgreSQL real (M5 §2).

Lo que no se puede fingir con un motor falso: la cascada al borrar un usuario,
los permisos de los roles de base de datos y el valor por defecto de
`permissions_version`. Mismo estilo que `test_sessions_schema.py`.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations
from melora.platform.config import Settings
from tests.support.subject_digest import SQL_SUBJECT_DIGEST_FROM_ID_PARAM

_INSUFFICIENT_PRIVILEGE = "42501"

_INSERT_APP_USER_SQL = text(
    "INSERT INTO app_user "
    "(id, username, email, display_name, password_hash, role, status, created_at, updated_at, "
    "subject_digest, digest_key_version) "
    "VALUES (:id, :username, :email, :display_name, "
    "'$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo', "
    f"'listener', 'active', :now, :now, {SQL_SUBJECT_DIGEST_FROM_ID_PARAM}, 1)"
)

_INSERT_GRANT_SQL = text(
    "INSERT INTO user_permission_grant (user_id, permission, granted, created_at) "
    "VALUES (:user_id, :permission, :granted, :now)"
)


@pytest.fixture(autouse=True)
async def _migrated_database(test_db_env: Settings) -> None:
    await apply_migrations()


async def _insert_user(settings: Settings) -> uuid.UUID:
    user_id = uuid.uuid4()
    username = f"user-{uuid.uuid4().hex[:12]}"
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                await connection.execute(
                    _INSERT_APP_USER_SQL,
                    {
                        "id": user_id,
                        "username": username,
                        "email": f"{username}@example.test",
                        "display_name": username,
                        "now": datetime.now(timezone.utc),
                    },
                )
    finally:
        await engine.dispose()
    return user_id


async def test_permissions_version_arranca_en_uno(test_db_env: Settings) -> None:
    user_id = await _insert_user(test_db_env)

    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            version = await connection.scalar(
                text("SELECT permissions_version FROM app_user WHERE id = :id"),
                {"id": user_id},
            )
    finally:
        await engine.dispose()

    assert version == 1


async def test_una_concesion_no_puede_repetirse_para_el_mismo_permiso(
    test_db_env: Settings,
) -> None:
    """La clave primaria es `(user_id, permission)`.

    Sin ella, un usuario podría acabar con `downloads.request` concedido y
    retirado a la vez, y cuál gana dependería del orden en que la base
    devolviera las filas: autorización decidida por azar.
    """
    user_id = await _insert_user(test_db_env)
    now = datetime.now(timezone.utc)

    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                await connection.execute(
                    _INSERT_GRANT_SQL,
                    {
                        "user_id": user_id,
                        "permission": "downloads.request",
                        "granted": False,
                        "now": now,
                    },
                )
            with pytest.raises(DBAPIError):
                async with connection.begin():
                    await connection.execute(
                        _INSERT_GRANT_SQL,
                        {
                            "user_id": user_id,
                            "permission": "downloads.request",
                            "granted": True,
                            "now": now,
                        },
                    )
    finally:
        await engine.dispose()


async def test_borrar_el_usuario_se_lleva_sus_concesiones(
    test_db_env: Settings,
) -> None:
    """`ON DELETE CASCADE`: una concesión huérfana concedería un permiso a un
    identificador que ya no es de nadie, y el día que ese UUID se reutilizara
    -- o que alguien listara la tabla -- sería un privilegio fantasma.
    """
    user_id = await _insert_user(test_db_env)

    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                await connection.execute(
                    _INSERT_GRANT_SQL,
                    {
                        "user_id": user_id,
                        "permission": "audit.read",
                        "granted": True,
                        "now": datetime.now(timezone.utc),
                    },
                )
            async with connection.begin():
                await connection.execute(
                    text("DELETE FROM app_user WHERE id = :id"), {"id": user_id}
                )
            restantes = await connection.scalar(
                text(
                    "SELECT count(*) FROM user_permission_grant WHERE user_id = :id"
                ),
                {"id": user_id},
            )
    finally:
        await engine.dispose()

    assert restantes == 0


async def test_melora_app_puede_leer_las_concesiones(test_db_env: Settings) -> None:
    engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                await connection.execute(
                    text("SELECT count(*) FROM user_permission_grant")
                )
    finally:
        await engine.dispose()


async def test_melora_app_no_puede_escribir_concesiones(
    test_db_env: Settings,
) -> None:
    """M5 §2.2: la tabla se resuelve, no se escribe, hasta M24a.

    Conceder hoy una escritura que ningún código usa es privilegio sin
    consumidor, y un privilegio sin consumidor es el que nadie echa de menos
    cuando se usa mal.
    """
    user_id = await _insert_user(test_db_env)
    engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                with pytest.raises(DBAPIError) as excinfo:
                    await connection.execute(
                        _INSERT_GRANT_SQL,
                        {
                            "user_id": user_id,
                            "permission": "audit.read",
                            "granted": True,
                            "now": datetime.now(timezone.utc),
                        },
                    )
        assert excinfo.value.orig.sqlstate == _INSUFFICIENT_PRIVILEGE
    finally:
        await engine.dispose()


async def test_melora_worker_no_puede_ni_leer_las_concesiones(
    test_db_env: Settings,
) -> None:
    """El proceso que descarga música no tiene nada que hacer aquí (ADR-0004 §7.1)."""
    engine = create_async_engine(test_db_env.worker_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                with pytest.raises(DBAPIError) as excinfo:
                    await connection.execute(
                        text("SELECT 1 FROM user_permission_grant")
                    )
        assert excinfo.value.orig.sqlstate == _INSUFFICIENT_PRIVILEGE
    finally:
        await engine.dispose()


async def test_el_indice_de_dispositivo_existe_y_es_parcial(
    test_db_env: Settings,
) -> None:
    """D-96: la consulta que importa es "¿tiene este usuario una sesión viva
    en este mismo aparato?". El índice es sobre `(user_id, device_id)` y **no
    único**: dos sesiones vivas del mismo aparato son un estado transitorio
    legítimo mientras la revocación de la anterior ocurre en la misma
    transacción del login.
    """
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            definicion = await connection.scalar(
                text(
                    "SELECT indexdef FROM pg_indexes "
                    "WHERE tablename = 'session' AND indexname = 'ix_session_user_device'"
                )
            )
    finally:
        await engine.dispose()

    assert definicion is not None
    assert "user_id" in definicion and "device_id" in definicion
    assert "UNIQUE" not in definicion.upper()
    assert "revoked_at IS NULL" in definicion
