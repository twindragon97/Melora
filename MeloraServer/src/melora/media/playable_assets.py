"""¿Cuáles de estos assets se pueden reproducir hoy? (ADR-0001 §7, ADR-0008 §5).

Un asset es reproducible si su fila de `audio_asset` está en `available`: la
misma condición que `catalog/availability.py` usa para decir `available` de
una pista. Es dato **compartido** de la pool; la consulta no recibe ni lee
nada de ningún usuario (frontera 3 de ADR-0003).
"""

from __future__ import annotations

from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import bindparam, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from melora.platform.errors import DatabaseUnavailableError

_SELECT_PLAYABLE_SQL = text(
    "SELECT id FROM audio_asset WHERE id IN :asset_ids AND state = 'available'"
).bindparams(bindparam("asset_ids", expanding=True))


_SELECT_AVAILABLE_STORAGE_REFS_SQL = text("SELECT storage_ref FROM audio_asset WHERE state = 'available'")


async def read_available_storage_refs_on(connection: AsyncConnection) -> tuple[str, ...]:
    """Los `storage_ref` de todos los assets `available`, ordenados y sin repetidos.

    Recibe la conexion de quien llama (la de la instantanea de la copia de seguridad): un lector que abriera
    su propio motor leeria fuera de la instantanea. Los lee la copia para comprobar el invariante «`available`
    implica fichero en su ruta» (`acquisition/publication.py`) contra lo que de verdad copio.
    """
    result = await connection.execute(_SELECT_AVAILABLE_STORAGE_REFS_SQL)
    return tuple(sorted({row[0] for row in result}))


class PlayableAssets:
    """Consulta de solo lectura con el motor de `melora_app` (`SELECT` sobre medios)."""

    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def filter_playable(self, asset_ids: Sequence[UUID]) -> frozenset[UUID]:
        """Los ids de `asset_ids` que existen y están `available`.

        Un id inexistente y uno no disponible son indistinguibles en el
        resultado: ambos simplemente no están.
        """
        if not asset_ids:
            return frozenset()
        try:
            async with self._engine.connect() as connection:
                rows = (
                    await connection.execute(_SELECT_PLAYABLE_SQL, {"asset_ids": list(asset_ids)})
                ).all()
        except (OSError, SQLAlchemyError) as exc:
            raise DatabaseUnavailableError(
                "No se pudo comprobar los assets: la base de datos no respondió."
            ) from exc
        return frozenset(row[0] for row in rows)
