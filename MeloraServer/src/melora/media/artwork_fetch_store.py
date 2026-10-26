"""Escrituras del paso 2 de la ingesta: la portada buena (m27-artwork §1.5, S5a).

Sólo escribe `melora_app` (SELECT/INSERT/UPDATE, sin DELETE). Cada función abre su
**propia transacción corta**; la reclamación se cierra antes de descargar, y el aviso
`notify_artwork_changed` va en la misma transacción que el cambio de estado final.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.media.artwork_models import ArtworkKind
from melora.media.artwork_notify import notify_artwork_changed
from melora.platform.errors import DatabaseUnavailableError


@dataclass(frozen=True, slots=True)
class ClaimedArtwork:
    """Una fila reclamada, con sus fuentes vivas."""

    artwork_id: UUID
    kind: ArtworkKind
    fetch_attempts: int
    has_blurhash: bool
    source_urls: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class StorageUsage:
    """Bytes de los originales con contenido (sin derivados) y los de las `persistent`."""

    total_bytes: int
    persistent_bytes: int


@dataclass(frozen=True, slots=True)
class PublishedOriginal:
    content_hash: str
    mime_type: str
    width: int
    height: int
    byte_size: int
    blurhash: str


class PublishOutcome(StrEnum):
    PUBLISHED = "published"
    #: Otra fila ya tiene ese `content_hash`: es el caso del colapso de S5b.
    DUPLICATE_HASH = "duplicate_hash"


# Condición `reclamable` de la spec §1.5. `next_attempt_at` es NULL en una fila
# nueva, así que la comparación sola nunca la reclamaría. Una fusionada no se elige.
# Una desalojada por el janitor ([DA-4]) vuelve a `pending` con `next_attempt_at` NULL: sin la
# última condición se re-descargaría en segundos y deshacería el desalojo. Sólo vuelve al
# fondo cuando alguien la ha vuelto a ver (`last_accessed_at > evicted_at`).
_CLAIM_SQL = text(
    """
    UPDATE artwork SET fetch_claimed_until = now() + make_interval(secs => :lease_seconds)
    WHERE id = (
        SELECT id FROM artwork
        WHERE state IN ('pending', 'failed')
          AND merged_into_id IS NULL
          AND (next_attempt_at IS NULL OR next_attempt_at <= now())
          AND (fetch_claimed_until IS NULL OR fetch_claimed_until < now())
          AND NOT (evicted_at IS NOT NULL
                   AND (last_accessed_at IS NULL OR last_accessed_at <= evicted_at))
        ORDER BY last_accessed_at DESC
        LIMIT 1
        FOR UPDATE SKIP LOCKED
    )
    RETURNING id, kind, fetch_attempts, blurhash IS NOT NULL AS has_blurhash
    """
)

# La misma condición `reclamable` sobre una fila concreta: es la del *fetch-through* (§1.7).
# Con `SKIP LOCKED` y el lease, dos peticiones o procesos no la reclaman a la vez.
_CLAIM_ONE_SQL = text(
    """
    UPDATE artwork SET fetch_claimed_until = now() + make_interval(secs => :lease_seconds)
    WHERE id = (
        SELECT id FROM artwork
        WHERE id = :artwork_id
          AND state IN ('pending', 'failed')
          AND merged_into_id IS NULL
          AND (next_attempt_at IS NULL OR next_attempt_at <= now())
          AND (fetch_claimed_until IS NULL OR fetch_claimed_until < now())
        FOR UPDATE SKIP LOCKED
    )
    RETURNING id, kind, fetch_attempts, blurhash IS NOT NULL AS has_blurhash
    """
)

_SELECT_ACTIVE_SOURCES_SQL = text(
    "SELECT source_url_canonical FROM artwork_source "
    "WHERE artwork_id = :artwork_id AND state = 'active' ORDER BY id"
)

_STORAGE_USAGE_SQL = text(
    """
    SELECT COALESCE(SUM(byte_size), 0),
           COALESCE(SUM(byte_size) FILTER (WHERE persistence = 'persistent'), 0)
    FROM artwork
    WHERE content_hash IS NOT NULL AND merged_into_id IS NULL AND byte_size IS NOT NULL
    """
)

_FIND_HASH_OWNER_SQL = text(
    "SELECT id FROM artwork WHERE content_hash = :content_hash AND id <> :artwork_id"
)

# Una portada que vuelve tras desalojarse ([DA-4]) limpia `evicted_at`: con él puesto
# la red la seguiría viendo `pending`. El BlurHash de la portada sólo entra si la fila
# no tenía ya el de la miniatura.
_PUBLISH_SQL = text(
    """
    UPDATE artwork SET
        content_hash = :content_hash, mime_type = :mime_type, width = :width,
        height = :height, byte_size = :byte_size, state = 'available',
        blurhash_computed_at = CASE WHEN blurhash IS NULL THEN now() ELSE blurhash_computed_at END,
        blurhash = COALESCE(blurhash, :blurhash),
        fetch_attempts = 0, next_attempt_at = NULL, fetch_claimed_until = NULL,
        evicted_at = NULL
    WHERE id = :artwork_id AND merged_into_id IS NULL
    """
)

_MARK_SOURCE_FETCHED_SQL = text(
    "UPDATE artwork_source SET fetched_at = now(), last_verified_at = now() "
    "WHERE artwork_id = :artwork_id AND source_url_canonical = :source_url_canonical"
)

_DEFER_SQL = text(
    "UPDATE artwork SET fetch_claimed_until = NULL, "
    "next_attempt_at = now() + make_interval(secs => :delay_seconds) "
    "WHERE id = :artwork_id AND merged_into_id IS NULL"
)

_RECORD_FAILURE_SQL = text(
    "UPDATE artwork SET state = 'failed', fetch_attempts = :attempts, fetch_claimed_until = NULL, "
    "next_attempt_at = now() + make_interval(secs => :delay_seconds) "
    "WHERE id = :artwork_id AND merged_into_id IS NULL"
)

_MARK_PERMANENT_SQL = text(
    "UPDATE artwork SET state = 'permanently_unavailable', fetch_attempts = :attempts, "
    "fetch_claimed_until = NULL, next_attempt_at = NULL "
    "WHERE id = :artwork_id AND merged_into_id IS NULL"
)

# Colapso por hash (spec §1.5, S5b). El orden de ejecución es el de esta lista.
# 1. La superviviente se bloquea antes de tocar nada: dos colapsos sobre la misma
#    no se bifurcan. Se lee su propio `merged_into_id` para comprobar que no es alias (L5).
_LOCK_SURVIVOR_SQL = text("SELECT merged_into_id FROM artwork WHERE id = :survivor_id FOR UPDATE")

# 2. La perdedora pasa a alias y suelta su lease. Nunca se borra (ADR-0007 §1).
_MERGE_LOSER_SQL = text(
    "UPDATE artwork SET merged_into_id = :survivor_id, "
    "fetch_claimed_until = NULL, next_attempt_at = NULL "
    "WHERE id = :loser_id AND merged_into_id IS NULL "
    "RETURNING persistence"
)

_REPOINT_SOURCES_SQL = text(
    "UPDATE artwork_source SET artwork_id = :survivor_id WHERE artwork_id = :loser_id"
)

# 3. Compresión de caminos (R-H2): los alias de la perdedora pasan a apuntar a la
#    superviviente, así que una cadena nunca pasa de un salto.
_COMPRESS_ALIASES_SQL = text(
    "UPDATE artwork SET merged_into_id = :survivor_id "
    "WHERE merged_into_id = :loser_id RETURNING id"
)

# 4. La promoción de la perdedora no se pierde por fusionarse.
_PROMOTE_SURVIVOR_SQL = text(
    "UPDATE artwork SET persistence = 'persistent' "
    "WHERE id = :survivor_id AND persistence <> 'persistent'"
)

_PERSISTENT = "persistent"

_MARK_SOURCES_GONE_SQL = text(
    "UPDATE artwork_source SET state = 'gone' WHERE artwork_id = :artwork_id AND state = 'active'"
)


class ArtworkFetchStore:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def claim_next(self, lease_seconds: int) -> ClaimedArtwork | None:
        """Reclama una fila con lease. La transacción se cierra antes de descargar."""
        return await self._claim(_CLAIM_SQL, {"lease_seconds": lease_seconds})

    async def claim_one(self, artwork_id: UUID, lease_seconds: int) -> ClaimedArtwork | None:
        """Como `claim_next` sobre una fila; `None` si no es reclamable ahora."""
        return await self._claim(
            _CLAIM_ONE_SQL, {"lease_seconds": lease_seconds, "artwork_id": artwork_id}
        )

    async def _claim(self, statement: Any, parameters: dict[str, Any]) -> ClaimedArtwork | None:
        try:
            async with self._engine.begin() as connection:
                row = (await connection.execute(statement, parameters)).first()
                if row is None:
                    return None
                sources = (
                    await connection.execute(_SELECT_ACTIVE_SOURCES_SQL, {"artwork_id": row[0]})
                ).all()
        except SQLAlchemyError as exc:
            raise DatabaseUnavailableError(
                "No se pudo reclamar una carátula: la base de datos no respondió."
            ) from exc
        return ClaimedArtwork(
            artwork_id=row[0],
            kind=ArtworkKind(row[1]),
            fetch_attempts=row[2],
            has_blurhash=row[3],
            source_urls=tuple(source[0] for source in sources),
        )

    async def storage_usage(self) -> StorageUsage:
        try:
            async with self._engine.connect() as connection:
                row = (await connection.execute(_STORAGE_USAGE_SQL)).one()
        except SQLAlchemyError as exc:
            raise DatabaseUnavailableError(
                "No se pudo medir el uso de carátulas: la base de datos no respondió."
            ) from exc
        return StorageUsage(total_bytes=int(row[0]), persistent_bytes=int(row[1]))

    async def find_hash_owner(self, artwork_id: UUID, content_hash: str) -> UUID | None:
        """Otra fila con ese hash (la superviviente del colapso de S5b), si la hay."""
        try:
            async with self._engine.connect() as connection:
                row = (
                    await connection.execute(
                        _FIND_HASH_OWNER_SQL,
                        {"artwork_id": artwork_id, "content_hash": content_hash},
                    )
                ).first()
        except SQLAlchemyError as exc:
            raise DatabaseUnavailableError(
                "No se pudo comprobar el hash de una carátula: la base de datos no respondió."
            ) from exc
        return None if row is None else row[0]

    async def publish(
        self, artwork_id: UUID, source_url_canonical: str, original: PublishedOriginal
    ) -> PublishOutcome:
        """Deja la fila `available` y avisa, en la misma transacción.

        Si otro proceso insertó el mismo hash entre la comprobación y aquí, el índice
        único lo detecta y se devuelve `DUPLICATE_HASH`, igual que si se hubiera visto antes.
        """
        try:
            async with self._engine.begin() as connection:
                try:
                    async with connection.begin_nested():
                        await connection.execute(
                            _PUBLISH_SQL,
                            {
                                "artwork_id": artwork_id,
                                "content_hash": original.content_hash,
                                "mime_type": original.mime_type,
                                "width": original.width,
                                "height": original.height,
                                "byte_size": original.byte_size,
                                "blurhash": original.blurhash,
                            },
                        )
                except IntegrityError:
                    return PublishOutcome.DUPLICATE_HASH
                await connection.execute(
                    _MARK_SOURCE_FETCHED_SQL,
                    {"artwork_id": artwork_id, "source_url_canonical": source_url_canonical},
                )
                await notify_artwork_changed(connection, [artwork_id])
        except SQLAlchemyError as exc:
            raise DatabaseUnavailableError(
                "No se pudo publicar una carátula: la base de datos no respondió."
            ) from exc
        return PublishOutcome.PUBLISHED

    async def collapse_into(self, loser_id: UUID, survivor_id: UUID) -> bool:
        """Funde `loser_id` en `survivor_id` en una transacción y avisa de ambos.

        `False` si no se pudo fusionar (la superviviente no existe o es ella misma un
        alias, o la perdedora ya no estaba libre): no se escribe nada y quien llama
        pospone la fila. Las referencias (`track.artwork_id`...) no se tocan: quien las
        lee sigue el alias un salto (spec §1.5).
        """
        parameters = {"loser_id": loser_id, "survivor_id": survivor_id}
        try:
            async with self._engine.begin() as connection:
                survivor = (await connection.execute(_LOCK_SURVIVOR_SQL, parameters)).first()
                if survivor is None or survivor[0] is not None:
                    return False
                merged = (await connection.execute(_MERGE_LOSER_SQL, parameters)).first()
                if merged is None:
                    return False
                await connection.execute(_REPOINT_SOURCES_SQL, parameters)
                repointed = (await connection.execute(_COMPRESS_ALIASES_SQL, parameters)).all()
                if merged[0] == _PERSISTENT:
                    await connection.execute(_PROMOTE_SURVIVOR_SQL, parameters)
                await notify_artwork_changed(
                    connection, [survivor_id, loser_id, *(alias[0] for alias in repointed)]
                )
        except SQLAlchemyError as exc:
            raise DatabaseUnavailableError(
                "No se pudo fusionar una carátula: la base de datos no respondió."
            ) from exc
        return True

    async def defer(self, artwork_id: UUID, delay_seconds: int) -> None:
        """Suelta el lease y pospone, sin consumir un intento (presupuesto, host frenado)."""
        await self._execute_one(_DEFER_SQL, artwork_id, {"delay_seconds": delay_seconds})

    async def record_failure(self, artwork_id: UUID, attempts: int, delay_seconds: int) -> None:
        await self._execute_one(
            _RECORD_FAILURE_SQL,
            artwork_id,
            {"attempts": attempts, "delay_seconds": delay_seconds},
        )

    async def mark_permanently_unavailable(self, artwork_id: UUID, attempts: int) -> None:
        """Estado final: marca las fuentes `gone` y avisa, en la misma transacción."""
        try:
            async with self._engine.begin() as connection:
                await connection.execute(
                    _MARK_PERMANENT_SQL, {"artwork_id": artwork_id, "attempts": attempts}
                )
                await connection.execute(_MARK_SOURCES_GONE_SQL, {"artwork_id": artwork_id})
                await notify_artwork_changed(connection, [artwork_id])
        except SQLAlchemyError as exc:
            raise DatabaseUnavailableError(
                "No se pudo cerrar una carátula: la base de datos no respondió."
            ) from exc

    async def _execute_one(self, statement: Any, artwork_id: UUID, params: dict[str, Any]) -> None:
        try:
            async with self._engine.begin() as connection:
                await connection.execute(statement, {"artwork_id": artwork_id, **params})
        except SQLAlchemyError as exc:
            raise DatabaseUnavailableError(
                "No se pudo anotar el resultado de una carátula: la base de datos no respondió."
            ) from exc
