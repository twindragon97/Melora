"""La comprobacion de que la clave maestra es la misma: `data/keyring_check.py`.

Hallazgo SEC-F4 de la auditoria de M5b. El fallo cerrado de D-91 cubria la clave
que **falta**; una clave **distinta** arrancaba en silencio y acunaba seudonimos
nuevos para las mismas personas.

Estas pruebas van contra `melora_ci`: la tabla y sus privilegios son parte de lo
que se comprueba.
"""

from __future__ import annotations

import os

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.keyring_check import verify_or_record_check_value
from melora.data.migrate import apply_migrations
from melora.platform.config import Settings
from melora.platform.errors import KeyringUnavailableError
from melora.platform.keyring import Keyring, check_value

pytestmark = pytest.mark.asyncio

_INSUFFICIENT_PRIVILEGE = "42501"



def _keyring(master_key: bytes | None = None) -> Keyring:
    return Keyring(active_version=1, keys_by_version={1: master_key or os.urandom(32)})


async def _execute(url: str, sql: str, params: dict[str, object] | None = None) -> None:
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(text(sql), params or {})
    finally:
        await engine.dispose()


async def _stored_value(settings: Settings, version: int = 1) -> bytes | None:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            return await connection.scalar(
                text("SELECT check_value FROM keyring_check WHERE key_version = :v"),
                {"v": version},
            )
    finally:
        await engine.dispose()


@pytest.fixture(autouse=True)
async def _clean(test_db_env: Settings):
    await apply_migrations()
    await _execute(test_db_env.owner_database_url, "DELETE FROM keyring_check")
    yield
    await _execute(test_db_env.owner_database_url, "DELETE FROM keyring_check")


async def test_el_primer_arranque_escribe_el_valor(test_db_env: Settings) -> None:
    """Sin fila no hay con que comparar: se escribe y a partir de ahi si la hay."""
    keyring = _keyring()

    await verify_or_record_check_value(test_db_env.owner_database_url, keyring)

    assert await _stored_value(test_db_env) == check_value(keyring)


async def test_la_misma_clave_pasa_las_veces_que_haga_falta(test_db_env: Settings) -> None:
    master_key = os.urandom(32)

    for _ in range(3):
        await verify_or_record_check_value(test_db_env.owner_database_url, _keyring(master_key))

    assert await _stored_value(test_db_env) == check_value(_keyring(master_key))


async def test_una_clave_distinta_impide_arrancar(test_db_env: Settings) -> None:
    """El agujero de SEC-F4: esto arrancaba en silencio.

    Es el escenario canonico -- restaurar un backup en un anfitrion nuevo y poner
    cualquier base64 de 32 bytes en `MELORA_SECRET_KEY` --, y con la clave
    equivocada `compute_subject_digest` no vuelve a coincidir con ningun
    `user_tombstone`.
    """
    await verify_or_record_check_value(test_db_env.owner_database_url, _keyring())
    guardado = await _stored_value(test_db_env)

    with pytest.raises(KeyringUnavailableError) as excinfo:
        await verify_or_record_check_value(test_db_env.owner_database_url, _keyring())

    # Dice que no es la clave de esta base, y no arrastra la clave al mensaje.
    assert "no es la que" in str(excinfo.value)
    assert "D-91" in str(excinfo.value)
    # Y no ha pisado el valor bueno: el llavero correcto sigue sirviendo.
    assert await _stored_value(test_db_env) == guardado


async def test_el_valor_no_contiene_la_clave_maestra(test_db_env: Settings) -> None:
    """Un HMAC de una etiqueta fija: no revela la clave ni sirve para derivar nada."""
    master_key = os.urandom(32)
    keyring = _keyring(master_key)

    valor = check_value(keyring)

    assert master_key not in valor
    assert len(valor) == 32
    # Y cambia con la clave, que es lo que lo hace util.
    assert valor != check_value(_keyring())


async def test_la_aplicacion_no_puede_reescribir_el_valor(test_db_env: Settings) -> None:
    """Con `UPDATE` o `INSERT`, una aplicacion comprometida legitimaria una clave
    cambiada, que es justo lo que esta tabla existe para impedir. Misma leccion
    que la migracion `0009`.
    """
    await verify_or_record_check_value(test_db_env.owner_database_url, _keyring())

    for sentencia in (
        "UPDATE keyring_check SET check_value = :v WHERE key_version = 1",
        "INSERT INTO keyring_check (key_version, check_value) VALUES (2, :v)",
        "DELETE FROM keyring_check",
    ):
        with pytest.raises(DBAPIError) as excinfo:
            await _execute(test_db_env.app_database_url, sentencia, {"v": os.urandom(32)})
        assert excinfo.value.orig.sqlstate == _INSUFFICIENT_PRIVILEGE, sentencia

    # Leerlo si puede: lo necesita para comprobar, no para decidir.
    engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            assert await connection.scalar(text("SELECT count(*) FROM keyring_check")) == 1
    finally:
        await engine.dispose()


async def test_la_base_rechaza_un_valor_de_otra_longitud(test_db_env: Settings) -> None:
    """La longitud la impone la base, no solo Python."""
    with pytest.raises(DBAPIError):
        await _execute(
            test_db_env.owner_database_url,
            "INSERT INTO keyring_check (key_version, check_value) VALUES (:v, :c)",
            {"v": 9, "c": b"corto"},
        )


async def test_cada_version_tiene_su_propio_valor(test_db_env: Settings) -> None:
    """ADR-0006 10 prohibe retirar una version referenciada, asi que conviven."""
    primera = os.urandom(32)
    segunda = os.urandom(32)
    await verify_or_record_check_value(test_db_env.owner_database_url, _keyring(primera))
    await verify_or_record_check_value(
        test_db_env.owner_database_url,
        Keyring(active_version=2, keys_by_version={1: primera, 2: segunda}),
    )

    assert await _stored_value(test_db_env, 1) is not None
    assert await _stored_value(test_db_env, 2) is not None
    assert await _stored_value(test_db_env, 1) != await _stored_value(test_db_env, 2)

