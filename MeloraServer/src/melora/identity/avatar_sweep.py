"""Barrido de ficheros de avatar huérfanos (M24a-1b S4, m24a-users §2.3).

Borrar un usuario (`ON DELETE CASCADE`) quita la fila de `user_avatar` pero no el fichero; una subida muerta a
mitad deja un `.tmp-*`; un borrado post-commit que falló deja un fichero suelto. Este bucle los recoge. Vive en
`api` porque el worker no monta la raíz de carátulas en escritura.

Sólo se miran los ficheros más viejos que `grace_seconds`: una subida en vuelo ya escribió su fichero pero aún
no hizo `COMMIT`. Se lista **primero** y se pregunta a la base **después**, así un fichero que gana su fila
entre medias nunca se borra por error (la fila ya existe cuando se pregunta).
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Final

from sqlalchemy import bindparam, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.media.avatar_files import (
    delete_avatar_file,
    delete_temporary_avatar_file,
    list_old_avatar_entries,
)
from melora.platform.errors import DatabaseUnavailableError

logger = logging.getLogger(__name__)

DEFAULT_GRACE_SECONDS: Final = 3600.0
DEFAULT_INTERVAL_SECONDS: Final = 6 * 3600.0
_BATCH_SIZE: Final = 500

_REFERENCED_SQL = text("SELECT file_key FROM user_avatar WHERE file_key IN :keys").bindparams(
    bindparam("keys", expanding=True)
)


class AvatarOrphanSweeper:
    def __init__(
        self,
        *,
        engine: AsyncEngine,
        artwork_root: Path,
        grace_seconds: float = DEFAULT_GRACE_SECONDS,
        interval_seconds: float = DEFAULT_INTERVAL_SECONDS,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._engine = engine
        self._artwork_root = artwork_root
        self._grace_seconds = grace_seconds
        self._interval_seconds = interval_seconds
        self._clock = clock
        self._sleep = sleep

    async def run_forever(self) -> None:
        # Un fallo no mata el bucle: sin él nada se limpiaría y nada lo diría.
        while True:
            try:
                await self.sweep_once()
            except asyncio.CancelledError:
                raise
            except DatabaseUnavailableError:
                logger.warning("El barrido de avatares no pudo hablar con la base de datos")
            except Exception:
                logger.exception("Fallo inesperado en el barrido de avatares")
            await self._sleep(self._interval_seconds)

    async def sweep_once(self) -> int:
        """Borra los huérfanos viejos y devuelve cuántos ficheros quitó."""
        cutoff = self._clock() - self._grace_seconds
        keys, temporaries = await asyncio.to_thread(
            list_old_avatar_entries, self._artwork_root, cutoff
        )
        removed = 0
        for name in temporaries:
            if await self._delete_or_skip(delete_temporary_avatar_file, name):
                removed += 1
        for start in range(0, len(keys), _BATCH_SIZE):
            batch = keys[start : start + _BATCH_SIZE]
            referenced = await self._referenced(batch)
            for file_key in batch:
                if file_key not in referenced and await self._delete_or_skip(
                    delete_avatar_file, file_key
                ):
                    removed += 1
        if removed:
            logger.info("avatares: %d ficheros huérfanos borrados", removed)
        return removed

    async def _delete_or_skip(self, delete: Callable[[Path, str], None], name: str) -> bool:
        """Un fichero que no se deja borrar no debe frenar al resto hasta el siguiente barrido (6 h)."""
        try:
            await asyncio.to_thread(delete, self._artwork_root, name)
        except OSError:
            # Sin el nombre: no se registra nada del contenido de la carpeta.
            logger.warning("avatares: no se pudo borrar un fichero huérfano; se reintentará en el siguiente barrido")
            return False
        return True

    async def _referenced(self, batch: list[str]) -> set[str]:
        try:
            async with self._engine.connect() as connection:
                rows = (await connection.execute(_REFERENCED_SQL, {"keys": batch})).all()
        except (OSError, SQLAlchemyError) as exc:
            raise DatabaseUnavailableError(
                "No se pudo comprobar los avatares: la base de datos no respondió."
            ) from exc
        return {row[0] for row in rows}
