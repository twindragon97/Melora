"""Migracion 0077: `restore_reconciliation`, fila unica sembrada en `idle`.

Las escrituras que deben fallar se hacen como `melora_owner` dentro de una
transaccion que se deshace: la tabla compartida `melora_ci` no cambia.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations
from melora.platform.config import Settings

pytestmark = pytest.mark.asyncio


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


async def _rejected_insert(settings: Settings, sql: str) -> str:
    """El texto del error de una escritura que debe fallar; la transaccion se deshace."""
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            with pytest.raises(IntegrityError) as raised:
                await connection.execute(text(sql))
            await connection.rollback()
            return str(raised.value)
    finally:
        await engine.dispose()


async def test_la_tabla_tiene_exactamente_una_fila_en_idle(test_db_env: Settings):
    rows = await _owner_rows(
        test_db_env,
        "SELECT id, state, claimed_by, lease_expires_at, last_reconciled_at, failed_step, "
        "error_code FROM restore_reconciliation",
    )
    # `melora_ci` es compartida: otra prueba pudo dejarla en otro estado, pero siempre una fila.
    assert len(rows) == 1
    assert rows[0]["id"] == 1


async def test_la_fila_sembrada_por_la_migracion_es_idle(test_db_env: Settings):
    # La fila del servidor de pruebas puede haber sido tocada; se comprueba el valor por
    # omision del esquema, que es lo que sembro la migracion.
    rows = await _owner_rows(
        test_db_env,
        "SELECT column_default FROM information_schema.columns "
        "WHERE table_name = 'restore_reconciliation' AND column_name = 'state'",
    )
    assert rows == [{"column_default": "'idle'::text"}]


async def test_no_se_puede_insertar_una_segunda_fila_con_el_mismo_id(test_db_env: Settings):
    mensaje = await _rejected_insert(test_db_env, "INSERT INTO restore_reconciliation (id) VALUES (1)")
    assert "restore_reconciliation_pkey" in mensaje


async def test_no_se_puede_insertar_una_fila_con_otro_id(test_db_env: Settings):
    mensaje = await _rejected_insert(test_db_env, "INSERT INTO restore_reconciliation (id) VALUES (2)")
    assert "ck_restore_reconciliation_single_row" in mensaje


async def test_un_estado_invalido_se_rechaza(test_db_env: Settings):
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            with pytest.raises(IntegrityError) as raised:
                await connection.execute(
                    text("UPDATE restore_reconciliation SET state = 'bogus' WHERE id = 1")
                )
            await connection.rollback()
    finally:
        await engine.dispose()
    assert "ck_restore_reconciliation_state" in str(raised.value)


async def test_failed_exige_paso_y_codigo(test_db_env: Settings):
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            with pytest.raises(IntegrityError) as raised:
                await connection.execute(
                    text("UPDATE restore_reconciliation SET state = 'failed' WHERE id = 1")
                )
            await connection.rollback()
    finally:
        await engine.dispose()
    assert "ck_restore_reconciliation_failure_pair" in str(raised.value)


async def test_un_mensaje_de_excepcion_no_entra_como_error_code(test_db_env: Settings):
    """El camino natural de un `except` es guardar `str(error)`, y eso no debe caber.

    `error_code` promete ser un codigo cerrado sin datos personales. Lo impone un `CHECK` de forma, no un
    comentario: se prueba con un mensaje realista que llevaria un correo dentro.
    """
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    mensaje = "could not purge user ana@example.com: /data/media/x.opus missing"
    try:
        async with engine.connect() as connection:
            with pytest.raises(IntegrityError) as raised:
                await connection.execute(
                    text(
                        "UPDATE restore_reconciliation "
                        "SET state = 'failed', failed_step = 5, error_code = :codigo WHERE id = 1"
                    ),
                    {"codigo": mensaje},
                )
            await connection.rollback()
            # Y un codigo de verdad si entra: sin esto no sabria si el CHECK acepta algo alguna vez.
            await connection.execute(
                text(
                    "UPDATE restore_reconciliation "
                    "SET state = 'failed', failed_step = 5, error_code = 'media_missing' WHERE id = 1"
                )
            )
            await connection.rollback()
    finally:
        await engine.dispose()
    assert "ck_restore_reconciliation_error_code_shape" in str(raised.value)


async def test_running_exige_reclamacion(test_db_env: Settings):
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            with pytest.raises(IntegrityError) as raised:
                await connection.execute(
                    text("UPDATE restore_reconciliation SET state = 'running' WHERE id = 1")
                )
            await connection.rollback()
    finally:
        await engine.dispose()
    assert "ck_restore_reconciliation_running_claimed" in str(raised.value)


async def test_ni_app_ni_worker_escriben_y_los_dos_leen(test_db_env: Settings):
    """Los dos roles de servicio leen la fila y **ninguno** la escribe: solo el propietario reconcilia.

    El `SELECT` del worker lo concede la 0084, y lo necesita para evaluar S3 (ADR-0010 §3.3.2): sin
    leer `restore_reconciliation` no puede saber que hay una reconciliacion pendiente y no debe drenar.
    Antes de la 0084 esta prueba afirmaba que el worker no tenia **ningun** privilegio; se afina en vez
    de relajarse, porque lo que importa no es que no lea, sino que no escriba.
    """
    app_role = test_db_env.db_app.user
    worker_role = test_db_env.db_worker.user
    rows = await _owner_rows(
        test_db_env,
        "SELECT has_table_privilege(:app, 'restore_reconciliation', 'SELECT') AS app_select, "
        "has_table_privilege(:app, 'restore_reconciliation', 'UPDATE') AS app_update, "
        "has_table_privilege(:app, 'restore_reconciliation', 'INSERT,DELETE') AS app_other, "
        "has_table_privilege(:worker, 'restore_reconciliation', 'SELECT') AS worker_select, "
        "has_table_privilege(:worker, 'restore_reconciliation', 'INSERT,UPDATE,DELETE') AS worker_write",
        {"app": app_role, "worker": worker_role},
    )
    assert rows == [
        {"app_select": True, "app_update": False, "app_other": False,
         "worker_select": True, "worker_write": False}
    ]


async def test_el_rol_configurado_no_conserva_los_privilegios_que_revoca_el_0082(test_db_env: Settings):
    """Estado final en la cabeza para el rol **configurado**, no para un literal.

    Caza un REVOKE que apunte a otro rol y la trampa de reejecutar 0078/0079/0080, que llevan
    `GRANT EXECUTE ... TO app`.
    """
    rows = await _owner_rows(
        test_db_env,
        "SELECT has_function_privilege(:app, 'public.delete_user_account(uuid,text,boolean)', 'EXECUTE') AS delete_three, "
        "has_function_privilege(:app, 'public.restore_journal_tombstone(uuid,bytea,integer,text,timestamptz)', "
        "'EXECUTE') AS tombstone, "
        "has_function_privilege(:app, 'public.restore_purge_expired_audit(integer)', 'EXECUTE') AS purge, "
        "has_function_privilege(:app, 'public.delete_user_account(uuid,text)', 'EXECUTE') AS delete_two, "
        "has_table_privilege(:app, 'restore_reconciliation', 'UPDATE') AS upd",
        {"app": test_db_env.db_app.user},
    )
    # La cuarta (`delete_two`, el borrado normal) debe conservarse: prueba que la revocacion fue quirurgica.
    assert rows == [
        {"delete_three": False, "tombstone": False, "purge": False, "delete_two": True, "upd": False}
    ]


async def test_melora_app_no_puede_ponerse_en_running_para_llamar_a_las_funciones(test_db_env: Settings):
    """El agujero que motivo el 0082: reclamarse a si misma y llamar a la funcion en la misma transaccion.

    Las funciones leen la fila sin confirmar, asi que con `UPDATE` la guarda `ME020` no imponia nada.
    Se comprueba el SQLSTATE, no el texto: 42501 es `insufficient_privilege`.
    """
    engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            assert (await connection.execute(text("SELECT session_user"))).scalar_one() == test_db_env.db_app.user
            assert (await connection.execute(text("SELECT current_database()"))).scalar_one() == test_db_env.db_name
            with pytest.raises(DBAPIError) as raised:
                await connection.execute(
                    text(
                        "UPDATE restore_reconciliation SET state = 'running', claimed_by = 'attacker', "
                        "lease_expires_at = now() + interval '1 hour' WHERE id = 1"
                    )
                )
            await connection.rollback()
    finally:
        await engine.dispose()
    assert raised.value.orig.sqlstate == "42501"


async def test_no_referencia_app_user(test_db_env: Settings):
    rows = await _owner_rows(
        test_db_env,
        "SELECT count(*) AS n FROM pg_constraint "
        "WHERE conrelid = 'restore_reconciliation'::regclass AND contype = 'f'",
    )
    assert rows == [{"n": 0}]
