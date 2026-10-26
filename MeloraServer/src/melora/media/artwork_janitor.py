"""Bucle `artwork-janitor`: promoción y desalojo de carátulas (m27-artwork §1.11, S12, [DA-3]).

Sólo escribe `melora_app` (SELECT/INSERT/UPDATE, sin DELETE): la fila de `artwork`, sus
fuentes y su BlurHash **no se borran nunca** (D-246.2). Desalojar es devolver la fila a
`pending` con `content_hash` NULL y `evicted_at` puesto ([DA-4]); lo único que desaparece
son los **ficheros**, y sólo **después** del `COMMIT`.

La consulta de referencias lee tablas privadas de usuario (likes, historial, listas...) pero
sólo devuelve ids de `artwork`: nada de usuarios sale de este módulo (L3), y ninguna columna
nueva se expone en la red.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import shutil
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Final
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.media.artwork_fetch_store import StorageUsage
from melora.media.artwork_files import (
    ORIGINAL_EXTENSIONS,
    InvalidArtworkPathError,
    artwork_root,
    derivative_path,
    original_path,
)
from melora.media.artwork_ingest import (
    PERSISTENT_WARNING_RATIO,
    STORAGE_FACTOR,
    ArtworkStorageLimits,
)
from melora.media.artwork_profiles import ARTWORK_PROFILE_NAMES
from melora.platform.errors import DatabaseUnavailableError

logger = logging.getLogger(__name__)

JANITOR_INTERVAL_SECONDS: Final = 3600.0
#: `artwork_ttl` (D-59): siete días desde el último acceso.
ARTWORK_TTL_SECONDS: Final = 7 * 24 * 3600
BATCH_SIZE: Final = 500
#: Un lote de desalojo LRU: el del momento (paso 2) y el de la pasada si hay exceso.
LRU_BATCH_SIZE: Final = 50
#: Cota de lotes por pasada, para que ni un error de datos ni una base enorme la alarguen sin fin.
MAX_BATCHES_PER_PASS: Final = 200

# --- La consulta de referencias, con el alias resuelto (R-H1) --------------------------
# Pistas con algo propio de algún usuario. Una sola definición: la usan la promoción y el
# `NOT EXISTS` del desalojo.
_REFERENCED_TRACKS = (
    "SELECT track_id FROM track_like "
    "UNION SELECT track_id FROM playlist_item "
    "UNION SELECT track_id FROM listen "
    "UNION SELECT track_id FROM track_asset"
)

# Cada eslabón de la cadena de una pista referenciada (pista, álbumes, artista principal de
# la pista y de sus álbumes): la herencia de D-246.1. `artwork_id` es el valor **crudo**, que
# puede apuntar a un alias.
_RAW_REFERENCES = f"""
    SELECT t.artwork_id AS artwork_id FROM track t
        WHERE t.id IN ({_REFERENCED_TRACKS})
    UNION ALL
    SELECT art.artwork_id FROM artist art JOIN track t ON t.primary_artist_id = art.id
        WHERE t.id IN ({_REFERENCED_TRACKS})
    UNION ALL
    SELECT al.artwork_id FROM album al JOIN album_track at ON at.album_id = al.id
        WHERE at.track_id IN ({_REFERENCED_TRACKS})
    UNION ALL
    SELECT alart.artwork_id FROM artist alart
        JOIN album al ON al.primary_artist_id = alart.id
        JOIN album_track at ON at.album_id = al.id
        WHERE at.track_id IN ({_REFERENCED_TRACKS})
    UNION ALL
    SELECT al.artwork_id FROM album al JOIN saved_album sa ON sa.album_id = al.id
    UNION ALL
    SELECT art.artwork_id FROM artist art JOIN followed_artist fa ON fa.artist_id = art.id
    UNION ALL
    SELECT artwork_id FROM followed_external_artist
    UNION ALL
    SELECT artwork_id FROM saved_external_album
"""

# El alias se resuelve en el lado **referenciado**: una referencia a `X` cuenta para
# `COALESCE(X.merged_into_id, X.id)`. Sin esto, una superviviente cuya única referencia
# apunta a su alias se desalojaría.
_RESOLVED_REFERENCES = (
    "SELECT COALESCE(x.merged_into_id, x.id) AS id FROM artwork x "
    f"JOIN ({_RAW_REFERENCES}) r ON r.artwork_id = x.id"
)

_NOT_REFERENCED = "NOT EXISTS (SELECT 1 FROM ({resolved}) ref WHERE ref.id = {column})"


def _not_referenced(column: str) -> str:
    return _NOT_REFERENCED.format(resolved=_RESOLVED_REFERENCES, column=column)


# Una `temporary_ttl` con referencia pasa a `persistent`, esté caducada o no (§1.11.1). En
# un solo sentido: nunca vuelve a temporal.
_PROMOTE_SQL = text(
    f"""
    WITH batch AS (
        SELECT a.id FROM artwork a
        WHERE a.persistence = 'temporary_ttl' AND a.merged_into_id IS NULL
          AND a.id IN ({_RESOLVED_REFERENCES})
        ORDER BY a.id
        LIMIT :limit
        FOR UPDATE OF a SKIP LOCKED
    )
    UPDATE artwork SET persistence = 'persistent'
    FROM batch WHERE artwork.id = batch.id
    RETURNING artwork.id
    """
)


def _eviction_sql(extra_condition: str, order_by: str) -> str:
    """La sentencia de desalojo ([DA-3]): bloquea, **y vuelve a comprobar la referencia en la
    propia sentencia que marca la fila**, no sólo al elegirla.

    `RETURNING` devuelve el hash **anterior** (el de `picked`): es el de los ficheros que
    hay que borrar tras el `COMMIT`. Las fusionadas (`merged_into_id`) nunca se eligen:
    sus bytes son los de la superviviente.
    """
    return f"""
    WITH picked AS (
        SELECT a.id, a.content_hash FROM artwork a
        WHERE a.persistence = 'temporary_ttl' AND a.merged_into_id IS NULL
          AND a.content_hash IS NOT NULL
          {extra_condition}
          AND {_not_referenced("a.id")}
        ORDER BY {order_by}
        LIMIT :limit
        FOR UPDATE OF a SKIP LOCKED
    )
    UPDATE artwork SET state = 'pending', content_hash = NULL, evicted_at = now(),
        fetch_attempts = 0
    FROM picked
    WHERE artwork.id = picked.id
      AND artwork.persistence = 'temporary_ttl'
      AND {_not_referenced("artwork.id")}
    RETURNING artwork.id, picked.content_hash
    """


_EVICT_EXPIRED_SQL = text(
    _eviction_sql(
        "AND a.last_accessed_at + make_interval(secs => :ttl_seconds) < now()",
        "a.last_accessed_at ASC, a.id ASC",
    )
)

# Presupuesto (ADR-0007 §8.4): las menos recientes primero, caducadas o no.
_EVICT_LRU_SQL = text(_eviction_sql("", "a.last_accessed_at ASC, a.id ASC"))

# Tras el desalojo otra fila puede haber publicado el mismo hash (vuelta con el hash de otra,
# §1.5): sus ficheros ya no son huérfanos.
_HASH_IN_USE_SQL = text("SELECT 1 FROM artwork WHERE content_hash = :content_hash LIMIT 1")


@dataclass(frozen=True, slots=True)
class EvictedArtwork:
    artwork_id: UUID
    content_hash: str


class ArtworkJanitorStore:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def promote_referenced(self, limit: int = BATCH_SIZE) -> int:
        try:
            async with self._engine.begin() as connection:
                promoted = (await connection.execute(_PROMOTE_SQL, {"limit": limit})).all()
        except SQLAlchemyError as exc:
            raise DatabaseUnavailableError(
                "No se pudo promocionar carátulas: la base de datos no respondió."
            ) from exc
        return len(promoted)

    async def evict_expired(
        self, ttl_seconds: int = ARTWORK_TTL_SECONDS, limit: int = BATCH_SIZE
    ) -> tuple[EvictedArtwork, ...]:
        return await self._evict(_EVICT_EXPIRED_SQL, {"ttl_seconds": ttl_seconds, "limit": limit})

    async def evict_lru(self, limit: int = LRU_BATCH_SIZE) -> tuple[EvictedArtwork, ...]:
        return await self._evict(_EVICT_LRU_SQL, {"limit": limit})

    async def _evict(self, statement: object, parameters: dict[str, int]) -> tuple[EvictedArtwork, ...]:
        """Devuelve lo desalojado **una vez confirmada** la transacción: salir del `async with`
        es el `COMMIT`, y quien llama borra los ficheros después."""
        try:
            async with self._engine.begin() as connection:
                rows = (await connection.execute(statement, parameters)).all()  # type: ignore[call-overload]
        except SQLAlchemyError as exc:
            raise DatabaseUnavailableError(
                "No se pudo desalojar carátulas: la base de datos no respondió."
            ) from exc
        return tuple(EvictedArtwork(artwork_id=row[0], content_hash=row[1]) for row in rows)

    async def is_hash_in_use(self, content_hash: str) -> bool:
        try:
            async with self._engine.connect() as connection:
                row = (await connection.execute(_HASH_IN_USE_SQL, {"content_hash": content_hash})).first()
        except SQLAlchemyError as exc:
            raise DatabaseUnavailableError(
                "No se pudo comprobar el hash de una carátula: la base de datos no respondió."
            ) from exc
        return row is not None


def _free_bytes(path: Path) -> int:
    return shutil.disk_usage(path).free


class ArtworkJanitor:
    def __init__(
        self,
        *,
        store: ArtworkJanitorStore,
        storage_usage: Callable[[], Awaitable[StorageUsage]],
        media_root: Path,
        limits: ArtworkStorageLimits,
        interval_seconds: float = JANITOR_INTERVAL_SECONDS,
        free_bytes: Callable[[Path], int] = _free_bytes,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._store = store
        self._storage_usage = storage_usage
        self._root = artwork_root(media_root)
        self._limits = limits
        self._interval_seconds = interval_seconds
        self._free_bytes = free_bytes
        self._sleep = sleep
        # Sin exclusión, una rejilla de 48 derivados sin caché desalojaría ~2400 originales.
        self._make_room_lock = asyncio.Lock()
        self._passes_completed = 0
        self._last_pass_evicted = 0

    async def run_forever(self) -> None:
        # Un fallo no mata el bucle: sin él nada se desalojaría y nada lo diría.
        while True:
            try:
                await self.run_once()
            except asyncio.CancelledError:
                raise
            except DatabaseUnavailableError:
                logger.warning("La limpieza de carátulas no pudo hablar con la base de datos")
            except Exception:
                logger.exception("Fallo inesperado en la limpieza de carátulas")
            await self._sleep(self._interval_seconds)

    async def run_once(self) -> None:
        """Una pasada: referencias con alias -> promoción -> desalojo -> presupuesto."""
        await self._promote()
        await self._evict_expired()
        await self._enforce_budget()

    async def make_room(self) -> int:
        """Desalojo LRU de **un lote**, para que el paso 2 lo llame antes de negarse (M3).

        Devuelve cuántas filas se desalojaron. Nunca toca una `persistent`.
        """
        passes_seen = self._passes_completed
        async with self._make_room_lock:
            if self._passes_completed != passes_seen and await self._exceeded_limit() is None:
                # Otra petición desalojó mientras esperábamos y ya cabe: no se desaloja
                # otro lote. Se devuelve lo que liberó esa pasada (> 0) para que quien
                # llama vuelva a medir con sus propios bytes.
                return self._last_pass_evicted
            evicted = await self._store.evict_lru(LRU_BATCH_SIZE)
            await self._delete_files(evicted)
            self._passes_completed += 1
            self._last_pass_evicted = len(evicted)
            return len(evicted)

    async def _promote(self) -> None:
        for _ in range(MAX_BATCHES_PER_PASS):
            if await self._store.promote_referenced(BATCH_SIZE) < BATCH_SIZE:
                return

    async def _evict_expired(self) -> None:
        for _ in range(MAX_BATCHES_PER_PASS):
            evicted = await self._store.evict_expired(ARTWORK_TTL_SECONDS, BATCH_SIZE)
            await self._delete_files(evicted)
            if len(evicted) < BATCH_SIZE:
                return

    async def _enforce_budget(self) -> None:
        reason = await self._exceeded_limit()
        for _ in range(MAX_BATCHES_PER_PASS):
            if reason is None or await self.make_room() == 0:
                break
            reason = await self._exceeded_limit()
        usage = await self._storage_usage()
        self._warn_if_persistent_near_budget(usage)
        if reason is not None:
            logger.warning(
                "Carátulas: %s y no queda nada temporal que desalojar; "
                "las persistentes no se liberan solas",
                reason,
            )

    async def _exceeded_limit(self) -> str | None:
        usage = await self._storage_usage()
        if usage.total_bytes * STORAGE_FACTOR > self._limits.storage_budget_bytes:
            return "se supera el presupuesto de disco"
        try:
            free = await asyncio.to_thread(self._free_bytes, self._root)
        except OSError:
            logger.warning("No se pudo medir el espacio libre del volumen de carátulas")
            return None
        if free < self._limits.min_free_bytes:
            return "el volumen está por debajo del espacio libre mínimo"
        return None

    def _warn_if_persistent_near_budget(self, usage: StorageUsage) -> None:
        if usage.persistent_bytes * STORAGE_FACTOR > PERSISTENT_WARNING_RATIO * (
            self._limits.storage_budget_bytes
        ):
            logger.warning(
                "Las carátulas persistentes pasan del 80 %% del presupuesto: "
                "el desalojo no puede liberarlas"
            )

    async def _delete_files(self, evicted: tuple[EvictedArtwork, ...]) -> None:
        """Se llama **después** del `COMMIT`. Un fallo se registra y no tumba la pasada."""
        for item in evicted:
            try:
                if await self._store.is_hash_in_use(item.content_hash):
                    continue
                await asyncio.to_thread(self._remove_files, item.content_hash)
            except InvalidArtworkPathError:
                logger.error("Una carátula desalojada tenía un hash no válido: no se borra nada")
            except OSError as error:
                logger.warning("No se pudieron borrar los ficheros de una carátula (%s)", type(error).__name__)

    def _remove_files(self, content_hash: str) -> None:
        for extension in ORIGINAL_EXTENSIONS:
            original_path(self._root, content_hash, extension).unlink(missing_ok=True)
        for profile in ARTWORK_PROFILE_NAMES:
            derivative_path(self._root, content_hash, profile).unlink(missing_ok=True)
        # El directorio del hash sólo se quita si quedó vacío.
        with contextlib.suppress(OSError):
            original_path(self._root, content_hash, ORIGINAL_EXTENSIONS[0]).parent.rmdir()
