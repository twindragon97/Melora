"""Migración 0076: lo que `melora_backup` puede leer (y lo que no puede escribir).

Casi todo son consultas de catálogo ejecutadas como `melora_owner`: no hace falta
la contraseña de `melora_backup`. Los objetos se cuentan desde `pg_class`, no
desde una lista escrita a mano, para que la prueba siga diciendo lo que dice
cuando llegue la tabla siguiente.

La excepción es `test_default_privileges_reach_future_table_and_sequence`, que
sí ejecuta DDL (crea una tabla y una secuencia), pero dentro de una transacción
que se deshace: no deja objetos ni ante un `SIGKILL`.

`test_no_user_object_lacks_select` exige `SELECT` en TODO esquema que no sea de
sistema, mientras la 0076 sólo concede en `public`. Es deliberado: no verifica la
migración, verifica un invariante más amplio (que un esquema nuevo con tablas no
deje fuera de la copia de seguridad a ninguna).
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations
from melora.platform.config import Settings

pytestmark = pytest.mark.asyncio

_BACKUP_ROLE = "melora_backup"

# Objetos de usuario de cualquier esquema que no sea de sistema.
_USER_OBJECTS_FROM_WHERE = (
    "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
    "WHERE n.nspname NOT IN ('pg_catalog','information_schema','pg_toast') "
    "AND n.nspname NOT LIKE 'pg_temp%' AND n.nspname NOT LIKE 'pg_toast_temp%' "
    "AND c.relkind IN ('r','p','S','v','m','f') "
)


@pytest.fixture(autouse=True)
async def _migrated(test_db_env: Settings):
    await apply_migrations()


async def _owner_rows(settings: Settings, sql: str, params: dict | None = None):
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            result = await connection.execute(text(sql), params or {})
            return [dict(row) for row in result.mappings()]
    finally:
        await engine.dispose()


async def _owner_scalar(settings: Settings, sql: str, params: dict | None = None):
    rows = await _owner_rows(settings, sql, params)
    return next(iter(rows[0].values()))


async def test_no_user_object_lacks_select(test_db_env: Settings):
    rows = await _owner_rows(
        test_db_env,
        "SELECT n.nspname::text AS esquema, c.relname::text AS nombre, "
        "c.relkind::text AS kind "
        + _USER_OBJECTS_FROM_WHERE
        + "AND NOT has_table_privilege(:role, c.oid, 'SELECT') ORDER BY 1, 2",
        {"role": _BACKUP_ROLE},
    )
    assert rows == [], (
        f"{_BACKUP_ROLE} no puede leer: {[(r['esquema'], r['nombre'], r['kind']) for r in rows]}"
    )

    total = await _owner_scalar(test_db_env, "SELECT count(*) " + _USER_OBJECTS_FROM_WHERE)
    assert total > 0, "la consulta no vio ningún objeto: la prueba sería vacua"


async def test_backup_role_can_use_schema_public(test_db_env: Settings):
    assert await _owner_scalar(
        test_db_env,
        "SELECT has_schema_privilege(:role, 'public', 'USAGE')",
        {"role": _BACKUP_ROLE},
    )


# `has_any_column_privilege` ve las concesiones por columna, que
# `has_table_privilege` no ve. Las secuencias necesitan su propia función.
_WRITABLE_OBJECTS_SQL = (
    "SELECT n.nspname::text AS esquema, c.relname::text AS nombre, "
    "c.relkind::text AS kind "
    + _USER_OBJECTS_FROM_WHERE
    + "AND CASE WHEN c.relkind = 'S' "
    "THEN has_sequence_privilege(:role, c.oid, 'USAGE,UPDATE') "
    "ELSE has_table_privilege(:role, c.oid, "
    "'INSERT,UPDATE,DELETE,TRUNCATE,TRIGGER,REFERENCES') "
    "OR has_any_column_privilege(:role, c.oid, 'INSERT,UPDATE,REFERENCES') "
    "END ORDER BY 1, 2"
)

# Sólo `SECURITY DEFINER`, y no «ninguna función ejecutable»: PostgreSQL concede
# `EXECUTE` a `PUBLIC` al crear una función, así que `melora_backup` ejecuta 38 de 67
# (medido en `melora_ci`, 2026-11-20) sin que eso le dé escritura; las de disparador e
# `IMMUTABLE` lo conservan. Lo que sí sería escritura es una `SECURITY DEFINER` propiedad
# de `melora_owner`, el camino canónico de escritura de este proyecto para un rol sin
# `INSERT`/`DELETE`. Medido: 0 de 23 para `melora_backup`.
_EXECUTABLE_DEFINER_FUNCTIONS_SQL = (
    "SELECT n.nspname::text AS esquema, p.proname::text AS nombre, "
    "pg_get_function_identity_arguments(p.oid) AS firma "
    "FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
    "WHERE n.nspname NOT IN ('pg_catalog','information_schema') "
    "AND p.prosecdef "
    "AND has_function_privilege(:role, p.oid, 'EXECUTE') ORDER BY 1, 2, 3"
)


async def test_backup_role_cannot_write_anything(test_db_env: Settings):
    rows = await _owner_rows(test_db_env, _WRITABLE_OBJECTS_SQL, {"role": _BACKUP_ROLE})
    assert rows == [], (
        f"{_BACKUP_ROLE} puede escribir en: "
        f"{[(r['esquema'], r['nombre'], r['kind']) for r in rows]}"
    )

    total = await _owner_scalar(test_db_env, "SELECT count(*) " + _USER_OBJECTS_FROM_WHERE)
    assert total > 0, "la consulta no vio ningún objeto: la prueba sería vacua"


async def test_backup_role_cannot_execute_security_definer_functions(test_db_env: Settings):
    rows = await _owner_rows(
        test_db_env, _EXECUTABLE_DEFINER_FUNCTIONS_SQL, {"role": _BACKUP_ROLE}
    )
    assert rows == [], (
        f"{_BACKUP_ROLE} puede ejecutar SECURITY DEFINER: "
        f"{[(r['esquema'], r['nombre'], r['firma']) for r in rows]}"
    )

    total = await _owner_scalar(
        test_db_env,
        "SELECT count(*) FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
        "WHERE n.nspname NOT IN ('pg_catalog','information_schema') AND p.prosecdef",
    )
    assert total > 0, "la consulta no vio ninguna función SECURITY DEFINER: la prueba sería vacua"


async def test_los_predicados_saben_decir_si(test_db_env: Settings):
    # Control positivo: `melora_app` ya tiene estos privilegios, así que las dos consultas
    # de «no puede» deben devolver filas contra él. Sin esto, un nombre de privilegio mal
    # escrito daría un `false` constante y las pruebas pasarían siendo vacuas. Medido en
    # `melora_ci` el 2026-11-20: 59 objetos escribibles y 7 funciones SECURITY DEFINER
    # ejecutables; un cero futuro es un defecto de la consulta, no del clúster.
    app_role = test_db_env.db_app.user
    writable = await _owner_rows(test_db_env, _WRITABLE_OBJECTS_SQL, {"role": app_role})
    assert len(writable) > 0, f"{app_role} debería poder escribir en algún objeto"
    definers = await _owner_rows(
        test_db_env, _EXECUTABLE_DEFINER_FUNCTIONS_SQL, {"role": app_role}
    )
    assert len(definers) > 0, f"{app_role} debería poder ejecutar alguna SECURITY DEFINER"


async def test_backup_role_has_no_role_memberships(test_db_env: Settings):
    # Subsume a `test_backup_role_is_not_member_of_pg_read_all_data`; ésta se conserva
    # porque documenta el motivo medido: `pg_read_all_data` alcanza `pg_authid.rolpassword`.
    rows = await _owner_rows(
        test_db_env,
        "SELECT pg_get_userbyid(roleid)::text AS rol FROM pg_auth_members "
        "WHERE member = (SELECT oid FROM pg_roles WHERE rolname = :role)",
        {"role": _BACKUP_ROLE},
    )
    assert rows == [], f"{_BACKUP_ROLE} es miembro de: {[r['rol'] for r in rows]}"


async def test_backup_role_is_not_member_of_pg_read_all_data(test_db_env: Settings):
    # Esa pertenencia se retiró porque alcanza `pg_authid.rolpassword`.
    assert not await _owner_scalar(
        test_db_env,
        "SELECT pg_has_role(:role, 'pg_read_all_data', 'member')",
        {"role": _BACKUP_ROLE},
    )


async def test_default_privileges_reach_future_table_and_sequence(test_db_env: Settings):
    suffix = uuid.uuid4().hex[:8]
    prefix = "zz_backup_grants_"
    table = f"{prefix}{suffix}"
    sequence = f"{prefix}seq_{suffix}"
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            # Descarta el `begin` implícito de SQLAlchemy; sin esto `connection.begin()`
            # lanza `InvalidRequestError`.
            await connection.rollback()
            async with connection.begin() as transaction:
                await connection.execute(text(f"CREATE TABLE public.{table} (id integer)"))
                await connection.execute(text(f"CREATE SEQUENCE public.{sequence}"))
                result = await connection.execute(
                    text(
                        "SELECT "
                        "has_table_privilege(:role, :t, 'SELECT') AS table_select, "
                        "has_table_privilege(:role, :t, 'INSERT') AS table_insert, "
                        "has_sequence_privilege(:role, :s, 'SELECT') AS seq_select, "
                        "has_sequence_privilege(:role, :s, 'UPDATE') AS seq_update"
                    ),
                    {"role": _BACKUP_ROLE, "t": f"public.{table}", "s": f"public.{sequence}"},
                )
                row = result.mappings().one()
                await transaction.rollback()
            leftovers = (
                await connection.execute(
                    text("SELECT count(*) FROM pg_class WHERE relname IN (:t, :s)"),
                    {"t": table, "s": sequence},
                )
            ).scalar_one()
    finally:
        await engine.dispose()

    assert row["table_select"] is True
    assert row["table_insert"] is False
    assert row["seq_select"] is True
    assert row["seq_update"] is False
    assert leftovers == 0, "la transacción deshecha dejó objetos de prueba"


async def test_backup_role_cannot_read_password_verifiers(test_db_env: Settings):
    # Aserción PRIMARIA de lo medido el 2026-11-19: `pg_authid.rolpassword`
    # guarda los verificadores de contraseña. `test_backup_role_is_not_member_of_pg_read_all_data`
    # es un proxy: hoy equivale a esto sólo porque `PUBLIC` no tiene ese SELECT.
    rows = await _owner_rows(
        test_db_env,
        "SELECT has_column_privilege(:role, 'pg_authid', 'rolpassword', 'SELECT') "
        "AS column_select, has_table_privilege(:role, 'pg_authid', 'SELECT') AS table_select",
        {"role": _BACKUP_ROLE},
    )
    assert rows == [{"column_select": False, "table_select": False}]


async def test_backup_role_properties(test_db_env: Settings):
    # Hoy las garantiza el script de inicialización del rol, que no tiene prueba propia.
    rows = await _owner_rows(
        test_db_env,
        "SELECT rolcanlogin, rolsuper, rolcreaterole, rolbypassrls, rolcreatedb, "
        "rolreplication FROM pg_roles WHERE rolname = :role",
        {"role": _BACKUP_ROLE},
    )
    assert rows == [
        {
            "rolcanlogin": True,
            "rolsuper": False,
            "rolcreaterole": False,
            "rolbypassrls": False,
            "rolcreatedb": False,
            "rolreplication": False,
        }
    ]


async def test_backup_role_default_privileges_are_exactly_select(test_db_env: Settings):
    # No se comprueba el `downgrade`: `melora_ci` es persistente y la comparten todos los
    # tests, y un `downgrade` que fallara a mitad la dejaría en 0075 y rompería la batería.
    # La simetría del `downgrade` la vigila estáticamente
    # `tests/architecture/test_migration_0076_backup_role_read_grants.py`.
    # Se compara el conjunto completo, no un recuento: un recuento dejaría pasar que
    # SELECT se convirtiera en UPDATE. Se filtra por rol, no por toda la tabla.
    rows = await _owner_rows(
        test_db_env,
        "SELECT n.nspname::text AS esquema, d.defaclobjtype::text AS tipo, "
        "pg_get_userbyid(d.defaclrole)::text AS concedente, a.privilege_type::text AS privilegio "
        "FROM pg_default_acl d "
        "LEFT JOIN pg_namespace n ON n.oid = d.defaclnamespace, "
        "aclexplode(d.defaclacl) a "
        "WHERE pg_get_userbyid(a.grantee) = :role",
        {"role": _BACKUP_ROLE},
    )
    actual = sorted((r["esquema"], r["tipo"], r["concedente"], r["privilegio"]) for r in rows)
    assert actual == sorted(
        [
            ("public", "S", "melora_owner", "SELECT"),
            ("public", "r", "melora_owner", "SELECT"),
        ]
    )
