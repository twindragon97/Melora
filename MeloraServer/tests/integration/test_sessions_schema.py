"""Migración `0004_sessions` contra `melora_ci`: esquema, invariantes y `GRANT`.

M4 §2 y §9 paso 2: las columnas nuevas de `session`, la tabla `refresh_token`
entera (índices incluidos, con el único parcial de un solo `active` por
sesión) y el reparto de permisos. Mismo estilo que
`tests/integration/test_identity_schema.py` para `0002_identity`.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations, downgrade_to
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

# Sin digest: para insertar con la base bajada a `0003`, antes de que existan las columnas de 0055.
_INSERT_APP_USER_BEFORE_0055_SQL = text(
    "INSERT INTO app_user "
    "(id, username, email, display_name, password_hash, role, status, created_at, updated_at) "
    "VALUES (:id, :username, :email, :display_name, "
    "'$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo', "
    "'listener', 'active', :now, :now)"
)

_INSERT_SESSION_SQL = text(
    "INSERT INTO session "
    "(id, user_id, access_token_hash, access_token_expires_at, device_name, "
    "platform, remember_device, created_at, last_seen_at) "
    "VALUES (:id, :user_id, :access_token_hash, :expires_at, 'Unknown device', "
    "'unknown', false, :now, :now)"
)


@pytest.fixture(autouse=True)
async def _migrated_database(test_db_env: Settings) -> None:
    await apply_migrations()


async def _insert_user_and_session(settings: Settings) -> tuple[uuid.UUID, uuid.UUID]:
    user_id = uuid.uuid4()
    session_id = uuid.uuid4()
    now = datetime.now(timezone.utc)
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                await connection.execute(
                    _INSERT_APP_USER_SQL,
                    {
                        "id": user_id,
                        "username": f"user-{uuid.uuid4().hex[:8]}",
                        "email": f"{uuid.uuid4().hex[:8]}@example.test",
                        "display_name": "Test User",
                        "now": now,
                    },
                )
                await connection.execute(
                    _INSERT_SESSION_SQL,
                    {
                        "id": session_id,
                        "user_id": user_id,
                        "access_token_hash": uuid.uuid4().bytes + uuid.uuid4().bytes,
                        "expires_at": now + timedelta(hours=1),
                        "now": now,
                    },
                )
    finally:
        await engine.dispose()
    return user_id, session_id


def _new_refresh_token_row(session_id: uuid.UUID, **overrides: object) -> dict[str, object]:
    now = datetime.now(timezone.utc)
    row: dict[str, object] = {
        "id": uuid.uuid4(),
        "session_id": session_id,
        "token_hash": uuid.uuid4().bytes + uuid.uuid4().bytes,
        "status": "active",
        "created_at": now,
        "expires_at": now + timedelta(days=90),
    }
    row.update(overrides)
    return row


_INSERT_REFRESH_TOKEN_SQL = text(
    "INSERT INTO refresh_token (id, session_id, token_hash, status, created_at, expires_at) "
    "VALUES (:id, :session_id, :token_hash, :status, :created_at, :expires_at)"
)


# ---------------------------------------------------------------------------
# Columnas y tabla.
# ---------------------------------------------------------------------------


async def test_las_columnas_nuevas_de_session_existen(test_db_env: Settings) -> None:
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            result = await connection.execute(
                text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = 'public' AND table_name = 'session' "
                    "AND column_name IN ('expires_at', 'absolute_expires_at')"
                )
            )
            columns = {row[0] for row in result}
    finally:
        await engine.dispose()

    assert columns == {"expires_at", "absolute_expires_at"}


async def test_la_tabla_refresh_token_y_sus_columnas_existen(test_db_env: Settings) -> None:
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            result = await connection.execute(
                text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = 'public' AND table_name = 'refresh_token'"
                )
            )
            columns = {row[0] for row in result}
    finally:
        await engine.dispose()

    assert columns == {
        "id", "session_id", "token_hash", "status", "replaced_by",
        "created_at", "expires_at", "used_at", "revoked_at", "revoke_reason",
    }


async def test_refresh_token_no_tiene_columna_user_id(test_db_env: Settings) -> None:
    """§2.2: la pertenencia es `session_id`, no `user_id` -- ni siquiera indirecta."""
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            has_user_id = await connection.scalar(
                text(
                    "SELECT count(*) FROM information_schema.columns "
                    "WHERE table_schema = 'public' AND table_name = 'refresh_token' "
                    "AND column_name = 'user_id'"
                )
            )
    finally:
        await engine.dispose()

    assert has_user_id == 0


# ---------------------------------------------------------------------------
# Backfill de las filas existentes antes de `0004` (§2.1).
# ---------------------------------------------------------------------------


async def test_el_backfill_rellena_las_filas_existentes_con_created_at_mas_24_horas(
    test_db_env: Settings,
) -> None:
    """Una sesión creada en el esquema de `0003` (sin `expires_at`) debe quedar,
    tras aplicar `0004`, con `expires_at = absolute_expires_at =
    created_at + 24 horas` -- el peor caso que la especificación fija (§2.1),
    no un valor arbitrario.
    """
    # `try`/`finally` alrededor del `downgrade_to` (mismo patrón que
    # `test_migrations.py:test_downgrading_to_base_reverses_every_migration`):
    # si algo falla a mitad, la base debe volver a `head` igualmente, o el
    # resto de la suite (que asume el esquema migrado) queda contaminado.
    try:
        await downgrade_to("0003_single_owner")

        user_id = uuid.uuid4()
        session_id = uuid.uuid4()
        created_at = datetime.now(timezone.utc) - timedelta(days=10)
        engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
        try:
            async with engine.connect() as connection:
                async with connection.begin():
                    await connection.execute(
                        _INSERT_APP_USER_BEFORE_0055_SQL,
                        {
                            "id": user_id,
                            "username": f"legacy-{uuid.uuid4().hex[:8]}",
                            "email": f"{uuid.uuid4().hex[:8]}@example.test",
                            "display_name": "Legacy session",
                            "now": created_at,
                        },
                    )
                    await connection.execute(
                        text(
                            "INSERT INTO session (id, user_id, access_token_hash, "
                            "access_token_expires_at, device_name, platform, remember_device, "
                            "created_at, last_seen_at) "
                            "VALUES (:id, :user_id, :access_token_hash, :expires_at, "
                            "'Unknown device', 'unknown', true, :created_at, :created_at)"
                        ),
                        {
                            "id": session_id,
                            "user_id": user_id,
                            "access_token_hash": uuid.uuid4().bytes + uuid.uuid4().bytes,
                            "expires_at": created_at + timedelta(seconds=900),
                            "created_at": created_at,
                        },
                    )
        finally:
            await engine.dispose()
    finally:
        await apply_migrations()

    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            row = (
                await connection.execute(
                    text(
                        "SELECT expires_at, absolute_expires_at, created_at "
                        "FROM session WHERE id = :id"
                    ),
                    {"id": session_id},
                )
            ).mappings().first()
    finally:
        await engine.dispose()

    assert row is not None
    expected = row["created_at"] + timedelta(hours=24)
    assert abs((row["expires_at"] - expected).total_seconds()) < 1
    assert abs((row["absolute_expires_at"] - expected).total_seconds()) < 1


# ---------------------------------------------------------------------------
# Invariante de esquema: como máximo un `active` por sesión (§2.2).
# ---------------------------------------------------------------------------


async def test_ux_refresh_token_one_active_impide_dos_activos_en_la_misma_sesion(
    test_db_env: Settings,
) -> None:
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        _, session_id = await _insert_user_and_session(test_db_env)
        async with engine.connect() as connection:
            transaction = await connection.begin()
            try:
                await connection.execute(
                    _INSERT_REFRESH_TOKEN_SQL, _new_refresh_token_row(session_id)
                )
                with pytest.raises(IntegrityError):
                    async with connection.begin_nested():
                        await connection.execute(
                            _INSERT_REFRESH_TOKEN_SQL, _new_refresh_token_row(session_id)
                        )
            finally:
                await transaction.rollback()
    finally:
        await engine.dispose()


async def test_un_active_y_un_rotated_en_la_misma_sesion_no_chocan(
    test_db_env: Settings,
) -> None:
    """El índice único es parcial (`WHERE status = 'active'`): dos filas no
    activas -- o una activa y una ya rotada -- de la misma sesión conviven,
    que es justo lo que necesita la rotación (M4, encargo posterior).
    """
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        _, session_id = await _insert_user_and_session(test_db_env)
        async with engine.connect() as connection:
            async with connection.begin():
                await connection.execute(
                    _INSERT_REFRESH_TOKEN_SQL,
                    _new_refresh_token_row(session_id, status="rotated"),
                )
                await connection.execute(
                    _INSERT_REFRESH_TOKEN_SQL,
                    _new_refresh_token_row(session_id, status="active"),
                )
    finally:
        await engine.dispose()


async def test_refresh_token_status_check_constraint_rechaza_un_estado_desconocido(
    test_db_env: Settings,
) -> None:
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        _, session_id = await _insert_user_and_session(test_db_env)
        async with engine.connect() as connection:
            async with connection.begin():
                with pytest.raises(IntegrityError):
                    await connection.execute(
                        _INSERT_REFRESH_TOKEN_SQL,
                        _new_refresh_token_row(session_id, status="pending"),
                    )
    finally:
        await engine.dispose()


async def test_borrar_la_sesion_borra_en_cascada_sus_refresh_tokens(
    test_db_env: Settings,
) -> None:
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        _, session_id = await _insert_user_and_session(test_db_env)
        refresh_token_id = uuid.uuid4()
        async with engine.connect() as connection:
            async with connection.begin():
                await connection.execute(
                    _INSERT_REFRESH_TOKEN_SQL,
                    _new_refresh_token_row(session_id, id=refresh_token_id),
                )
            async with connection.begin():
                await connection.execute(
                    text("DELETE FROM session WHERE id = :id"), {"id": session_id}
                )
            remaining = await connection.scalar(
                text("SELECT count(*) FROM refresh_token WHERE id = :id"),
                {"id": refresh_token_id},
            )
    finally:
        await engine.dispose()

    assert remaining == 0


# ---------------------------------------------------------------------------
# Permisos de rol (§2.3): la prueba de M3 se amplía a `refresh_token`.
# ---------------------------------------------------------------------------


async def test_melora_app_puede_hacer_el_dml_necesario_en_refresh_token(
    test_db_env: Settings,
) -> None:
    _, session_id = await _insert_user_and_session(test_db_env)
    row = _new_refresh_token_row(session_id)
    engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                await connection.execute(_INSERT_REFRESH_TOKEN_SQL, row)
            async with connection.begin():
                await connection.execute(
                    text("UPDATE refresh_token SET status = 'rotated' WHERE id = :id"),
                    {"id": row["id"]},
                )
            async with connection.begin():
                status = await connection.scalar(
                    text("SELECT status FROM refresh_token WHERE id = :id"), {"id": row["id"]}
                )
            async with connection.begin():
                await connection.execute(
                    text("DELETE FROM refresh_token WHERE id = :id"), {"id": row["id"]}
                )
    finally:
        await engine.dispose()

    assert status == "rotated"


async def test_melora_app_no_puede_alterar_refresh_token(test_db_env: Settings) -> None:
    engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                with pytest.raises(DBAPIError) as excinfo:
                    await connection.execute(
                        text("ALTER TABLE refresh_token ADD COLUMN sneaky text")
                    )
        assert excinfo.value.orig.sqlstate == _INSUFFICIENT_PRIVILEGE
    finally:
        await engine.dispose()


async def test_melora_app_no_puede_truncar_refresh_token(test_db_env: Settings) -> None:
    engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                with pytest.raises(DBAPIError) as excinfo:
                    await connection.execute(text("TRUNCATE refresh_token"))
        assert excinfo.value.orig.sqlstate == _INSUFFICIENT_PRIVILEGE
    finally:
        await engine.dispose()


async def test_melora_worker_no_puede_ni_leer_refresh_token(test_db_env: Settings) -> None:
    """§2.3: "nada para `melora_worker`" sobre `refresh_token`.

    Había pruebas de lo que `melora_app` **no** puede hacer, pero ninguna del
    rol que no debería poder hacer nada en absoluto. Un `GRANT` de más en una
    migración futura pondría las credenciales de larga duración de todos los
    usuarios al alcance del proceso que descarga música, que es el que más
    superficie externa toca. Hueco de cobertura encontrado en la revisión de
    M4.
    """
    engine = create_async_engine(test_db_env.worker_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                with pytest.raises(DBAPIError) as excinfo:
                    await connection.execute(text("SELECT 1 FROM refresh_token"))
        assert excinfo.value.orig.sqlstate == _INSUFFICIENT_PRIVILEGE
    finally:
        await engine.dispose()


async def test_melora_worker_no_puede_escribir_en_refresh_token(
    test_db_env: Settings,
) -> None:
    """La otra mitad: tampoco puede borrar sesiones ajenas ni inventarse una."""
    engine = create_async_engine(test_db_env.worker_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                with pytest.raises(DBAPIError) as excinfo:
                    await connection.execute(text("DELETE FROM refresh_token"))
        assert excinfo.value.orig.sqlstate == _INSUFFICIENT_PRIVILEGE
    finally:
        await engine.dispose()
