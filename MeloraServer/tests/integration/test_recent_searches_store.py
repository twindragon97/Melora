"""Almacén de búsquedas recientes (M7 S19, `0019`) contra PostgreSQL real.

Todo se ejecuta con el rol real de la aplicación (`melora_app`); el borrado de
la cuenta usa el rol dueño, como lo haría la cascada.
"""

from __future__ import annotations

import os
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations
from melora.identity.permissions import Role
from melora.identity.user_deletion import delete_user
from melora.identity.user_provisioning import NewUser, create_user
from melora.platform.config import Settings
from melora.platform.keyring import Keyring
from tests.support.subject_digest import TEST_KEYRING
from melora.search.recent_store import (
    MAX_RECENT_SEARCHES,
    clear_recent,
    list_recent,
    record_recent,
    remove_recent,
)

_PASSWORD = "correcaminos-azul-42"


@pytest.fixture(autouse=True)
async def _migrated_database(test_db_env: Settings):
    await apply_migrations()
    yield


async def _user(settings: Settings) -> uuid.UUID:
    nombre = f"user-{uuid.uuid4().hex[:12]}"
    return await create_user(
        settings,
        NewUser(
            username=nombre,
            email=f"{nombre}@example.test",
            password=_PASSWORD,
            role=Role.LISTENER,
        ),
        TEST_KEYRING,
    )


async def _app(settings: Settings, action):
    """Ejecuta `action(connection)` como `melora_app` en una transacción."""
    engine = create_async_engine(settings.app_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                return await action(connection)
    finally:
        await engine.dispose()


async def _record(settings: Settings, user_id: uuid.UUID, query: str):
    return await _app(settings, lambda c: record_recent(c, user_id, query))


async def _list(settings: Settings, user_id: uuid.UUID):
    return await _app(settings, lambda c: list_recent(c, user_id))


async def test_tope_de_diez_con_poda_de_la_mas_antigua(test_db_env: Settings) -> None:
    usuario = await _user(test_db_env)
    for numero in range(MAX_RECENT_SEARCHES + 2):
        items = await _record(test_db_env, usuario, f"busqueda {numero}")

    textos = [item.query for item in items]
    assert len(textos) == MAX_RECENT_SEARCHES
    assert textos[0] == "busqueda 11"
    assert "busqueda 0" not in textos and "busqueda 1" not in textos
    assert textos[-1] == "busqueda 2"
    assert [i.query for i in await _list(test_db_env, usuario)] == textos
    # La lista ya está acotada con LIMIT: lo que prueba la poda son las filas.
    filas = await _app(
        test_db_env,
        lambda c: c.scalar(
            text("SELECT count(*) FROM recent_search WHERE user_id = :u"), {"u": usuario}
        ),
    )
    assert filas == MAX_RECENT_SEARCHES


async def test_repetida_sube_sin_duplicar_y_conserva_el_texto_nuevo(
    test_db_env: Settings,
) -> None:
    usuario = await _user(test_db_env)
    await _record(test_db_env, usuario, "Metallica")
    await _record(test_db_env, usuario, "otra cosa")
    items = await _record(test_db_env, usuario, "métallica")
    assert [i.query for i in items] == ["métallica", "otra cosa"]

    items = await _record(test_db_env, usuario, "METALLICA ")
    assert [i.query for i in items] == ["METALLICA", "otra cosa"]


async def test_remove_de_otro_usuario_no_borra_nada(test_db_env: Settings) -> None:
    ana, beto = await _user(test_db_env), await _user(test_db_env)
    de_ana = (await _record(test_db_env, ana, "privada"))[0]

    await _app(test_db_env, lambda c: remove_recent(c, beto, de_ana.id))
    assert [i.query for i in await _list(test_db_env, ana)] == ["privada"]

    await _app(test_db_env, lambda c: remove_recent(c, ana, de_ana.id))
    assert await _list(test_db_env, ana) == []
    # Ya no existe: no falla ni dice nada.
    await _app(test_db_env, lambda c: remove_recent(c, ana, de_ana.id))


async def test_clear_solo_borra_las_del_usuario(test_db_env: Settings) -> None:
    ana, beto = await _user(test_db_env), await _user(test_db_env)
    await _record(test_db_env, ana, "a")
    await _record(test_db_env, beto, "b")

    await _app(test_db_env, lambda c: clear_recent(c, ana))
    assert await _list(test_db_env, ana) == []
    assert [i.query for i in await _list(test_db_env, beto)] == ["b"]


async def test_cada_usuario_tiene_su_propio_tope_y_su_propia_clave(
    test_db_env: Settings,
) -> None:
    ana, beto = await _user(test_db_env), await _user(test_db_env)
    await _record(test_db_env, ana, "rock")
    items = await _record(test_db_env, beto, "rock")
    assert [i.query for i in items] == ["rock"]
    assert len(await _list(test_db_env, ana)) == 1


async def test_borrar_el_usuario_arrastra_sus_filas(test_db_env: Settings) -> None:
    nombre = f"user-{uuid.uuid4().hex[:12]}"
    ana = await create_user(
        test_db_env,
        NewUser(
            username=nombre,
            email=f"{nombre}@example.test",
            password=_PASSWORD,
            role=Role.LISTENER,
        ),
        TEST_KEYRING,
    )
    beto =await _user(test_db_env)
    await _record(test_db_env, ana, "a")
    await _record(test_db_env, beto, "b")

    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        # Llavero de un solo uso: el valor de comprobación de otra prueba chocaría.
        async with engine.begin() as connection:
            await connection.execute(text("DELETE FROM keyring_check"))
        await delete_user(
            test_db_env, Keyring(active_version=1, keys_by_version={1: os.urandom(32)}), nombre
        )
        async with engine.connect() as connection:
            restantes = (
                await connection.execute(text("SELECT user_id FROM recent_search"))
            ).scalars().all()
    finally:
        await engine.dispose()
    assert beto in restantes and ana not in restantes


async def test_el_rol_app_no_puede_reatribuir_una_fila(test_db_env: Settings) -> None:
    ana, beto = await _user(test_db_env), await _user(test_db_env)
    await _record(test_db_env, ana, "a")
    with pytest.raises(Exception, match="permission denied"):
        await _app(
            test_db_env,
            lambda c: c.execute(
                text("UPDATE recent_search SET user_id = :b WHERE user_id = :a"),
                {"a": ana, "b": beto},
            ),
        )
