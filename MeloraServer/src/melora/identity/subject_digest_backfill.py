"""Relleno del digest del sujeto de las cuentas anteriores a la migración 0055 (M24a-1a, S2).

Las cuentas creadas desde 0055 nacen con su digest (`bootstrap` y `create-user`). Las que ya
existían tienen `subject_digest` y `digest_key_version` a NULL; este paso las rellena al
arrancar `api`, antes de servir. Una fila cada vez y con `AND subject_digest IS NULL`: el
valor es determinista y el disparador sólo admite `NULL -> valor`, así que repetirlo o correrlo
a la vez desde dos `api` no cambia nada ni falla.

Necesita el llavero. Si no está disponible el arranque ya se ha detenido antes de llegar aquí
(`_load_keyring_or_fail`, D-91 y B1 de ADR-0039 §6): no hay camino que rellene sin la clave.
Ni el `user_id` ni el digest se escriben en ningún log; sólo el número de filas.
"""

from __future__ import annotations

import logging
import uuid

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.audit.tombstone import compute_subject_digest
from melora.data.engine import create_app_engine
from melora.platform.config import Settings
from melora.platform.keyring import Keyring

logger = logging.getLogger(__name__)

_SELECT_PENDING_SQL = text("SELECT id FROM app_user WHERE subject_digest IS NULL")

_FILL_SQL = text(
    "UPDATE app_user SET subject_digest = :subject_digest, digest_key_version = :digest_key_version "
    "WHERE id = :id AND subject_digest IS NULL"
)


async def fill_missing_subject_digests(connection: AsyncConnection, keyring: Keyring) -> int:
    """Rellena las filas sin digest y devuelve cuántas rellenó este proceso.

    Corre en la transacción de quien llama. Con dos procesos a la vez el segundo `UPDATE` de
    una misma fila espera al primero y luego no encuentra `NULL`: cuenta 0 para él.
    """
    pending_ids: list[uuid.UUID] = [row[0] for row in await connection.execute(_SELECT_PENDING_SQL)]
    filled = 0
    for user_id in pending_ids:
        filled += await fill_subject_digest(connection, keyring, user_id)
    return filled


async def fill_subject_digest(
    connection: AsyncConnection, keyring: Keyring, user_id: uuid.UUID
) -> int:
    """Rellena el digest de una cuenta si le falta; devuelve 1 si lo hizo y 0 si ya lo tenía.

    Lo usa también el break-glass: el diario exige el digest de la cuenta, y la cuenta que
    necesita el break-glass puede ser justo una a la que `api` no llegó a rellenársela.
    """
    result = await connection.execute(
        _FILL_SQL,
        {
            "id": user_id,
            "subject_digest": compute_subject_digest(keyring, user_id),
            "digest_key_version": keyring.active_version,
        },
    )
    return result.rowcount


async def backfill_subject_digests(settings: Settings, keyring: Keyring) -> None:
    """Punto de entrada de la preparación de `api`: abre su conexión como `melora_app`."""
    engine = create_app_engine(settings)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                filled = await fill_missing_subject_digests(connection, keyring)
    finally:
        await engine.dispose()
    if filled:
        logger.info("users.subject_digest.backfilled count=%d", filled)
