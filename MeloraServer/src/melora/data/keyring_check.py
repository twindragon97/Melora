"""Comprueba que la clave maestra cargada es la misma con la que se escribió.

Hallazgo SEC-F4 de la auditoría de M5b, explicado en la migración `0010` y en
`platform/keyring.py::check_value`: el fallo cerrado de D-91 cubre la clave que
**falta**, no la clave que es **otra**.

Este módulo es la mitad que habla con la base de datos. El cálculo del valor es
puro y vive en `platform/keyring.py`, que no toca PostgreSQL a propósito (por eso
`load_keyring` recibe una función y no un conjunto).
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.platform.errors import KeyringUnavailableError
from melora.platform.keyring import Keyring, check_value

_SELECT_SQL = text("SELECT check_value FROM keyring_check WHERE key_version = :version")

#: `ON CONFLICT DO NOTHING` y no un `INSERT` a secas: dos procesos que arrancan a
#: la vez en el primer arranque no deben hacer fallar uno de los dos. El que
#: pierde la carrera lee la fila del otro y la compara, que es lo que hace esta
#: función de todos modos.
_INSERT_SQL = text(
    "INSERT INTO keyring_check (key_version, check_value) "
    "VALUES (:version, :check_value) ON CONFLICT (key_version) DO NOTHING"
)


async def verify_or_record_check_value(database_url: str, keyring: Keyring) -> None:
    """Se niega a seguir si la clave activa no es la que produjo el valor guardado.

    Si no hay valor guardado para la versión activa, lo escribe: es el primer
    arranque de esa versión, o una instancia anterior a esta comprobación. No se
    puede distinguir una de otra, y tampoco hace falta -- en los dos casos no hay
    nada con que comparar, y a partir de ahí sí lo habrá.

    Un fallo de la base **propaga**. No se traduce a "no había valor": eso es
    justo el error que `load_keyring` evita recibiendo una función, y aquí tendría
    el mismo efecto de convertir una base caída en un arranque permisivo.
    """
    expected = check_value(keyring)
    engine = create_async_engine(database_url, poolclass=NullPool, hide_parameters=True)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                stored = await connection.scalar(
                    _SELECT_SQL, {"version": keyring.active_version}
                )
                if stored is None:
                    await connection.execute(
                        _INSERT_SQL,
                        {"version": keyring.active_version, "check_value": expected},
                    )
                    stored = await connection.scalar(
                        _SELECT_SQL, {"version": keyring.active_version}
                    )
    finally:
        await engine.dispose()

    if stored != expected:
        raise KeyringUnavailableError(
            f"La clave maestra de la versión {keyring.active_version} no es la que "
            "produjo el estado guardado en esta base de datos. Arrancar con ella "
            "dejaría los digests de tombstone sin coincidir, de modo que la "
            "seudonimización acuñaría seudónimos nuevos para las mismas personas, y "
            "cualquier secreto cifrado quedaría indescifrable. El servidor no "
            "arranca (D-91): restaure el llavero que corresponde a esta base de "
            "datos desde la copia del operador."
        )
