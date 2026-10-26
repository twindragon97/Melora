"""Escrituras de las carátulas que hace el paso 1 (m27-artwork §1.5, S4b2).

Sólo escribe `melora_app` (SELECT/INSERT/UPDATE, sin DELETE). Cada función abre
su **propia transacción de escritura**, corta: nunca va dentro de una de lectura
`READ ONLY` ni de la de la ruta que la llama.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.media.artwork_models import ArtworkKind
from melora.media.artwork_notify import notify_artwork_changed
from melora.platform.errors import DatabaseUnavailableError
from melora.providers.artwork_url import ARTWORK_URL_NORMALIZER_VERSION, canonical_source_url
from melora.providers.catalog import ImageRef

ARTWORK_PROVIDER: Final = "ytmusic"
INGEST_PROFILE_VERSION: Final = 1

# Primero la fuente, con un `uuid4` nuevo, y la fila `artwork` sólo de las que se
# insertaron de verdad: la FK diferida (0039) permite ese orden. Quien pierde la
# carrera no inserta nada y no deja ninguna `artwork` huérfana (R-M2).
_INSERT_SOURCES_SQL = text(
    """
    WITH incoming AS (
        SELECT * FROM unnest(
            CAST(:artwork_ids AS uuid[]), CAST(:urls AS text[]), CAST(:kinds AS text[])
        ) AS t(artwork_id, source_url_canonical, kind)
    ),
    new_source AS (
        INSERT INTO artwork_source
            (id, artwork_id, provider, source_url_canonical,
             url_normalizer_version, ingest_profile_version)
        SELECT gen_random_uuid(), artwork_id, :provider, source_url_canonical,
               :normalizer_version, :profile_version
        FROM incoming
        ON CONFLICT (provider, source_url_canonical) DO NOTHING
        RETURNING artwork_id, source_url_canonical
    ),
    new_artwork AS (
        INSERT INTO artwork (id, kind)
        SELECT incoming.artwork_id, incoming.kind
        FROM incoming JOIN new_source USING (artwork_id)
        RETURNING id
    )
    SELECT artwork_id, source_url_canonical FROM new_source
    """
)

_SELECT_EXISTING_SQL = text(
    "SELECT artwork_id, source_url_canonical FROM artwork_source "
    "WHERE provider = :provider AND source_url_canonical = ANY(CAST(:urls AS text[]))"
)

# `blurhash IS NULL`: el paso 2 pudo llegar antes con el de la portada, que manda.
_WRITE_BLURHASHES_SQL = text(
    """
    UPDATE artwork SET blurhash = pending.blurhash, blurhash_computed_at = now()
    FROM unnest(CAST(:artwork_ids AS uuid[]), CAST(:blurhashes AS text[]))
        AS pending(artwork_id, blurhash)
    WHERE artwork.id = pending.artwork_id AND artwork.blurhash IS NULL
    RETURNING artwork.id
    """
)


_SELECT_THUMBNAIL_SOURCES_SQL = text(
    "SELECT DISTINCT ON (a.id) a.id, a.kind, s.source_url_canonical "
    "FROM artwork a JOIN artwork_source s ON s.artwork_id = a.id AND s.state = 'active' "
    "WHERE a.id = ANY(CAST(:artwork_ids AS uuid[])) "
    "ORDER BY a.id, s.id"
)


@dataclass(frozen=True, slots=True)
class ThumbnailSource:
    """De dónde sale la miniatura de una carátula: su primera fuente activa."""

    source_url_canonical: str
    kind: ArtworkKind


@dataclass(frozen=True, slots=True)
class SourceRef:
    """Una imagen del proveedor y de qué tipo de carátula es."""

    url: str
    kind: ArtworkKind


def largest_image_source(images: Sequence[ImageRef], kind: ArtworkKind) -> SourceRef | None:
    """La imagen más grande que el proveedor ofrece (spec §1.5, paso 1); `None` si no hay.

    Sin dimensiones cuenta como 0: sólo gana si no hay otra con tamaño. Ante un empate
    manda la primera, que es el orden del proveedor.
    """
    if not images:
        return None
    best = max(images, key=lambda image: (image.width or 0) * (image.height or 0))
    return SourceRef(url=best.url, kind=kind)


class ArtworkStore:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def upsert_sources(self, refs: Sequence[SourceRef]) -> dict[str, UUID]:
        """`{source_url_canonical: artwork_id}`, sin filas huérfanas y sin duplicados.

        Las URL que el normalizador no acepta no salen en el resultado.
        """
        # El `uuid4` no es del contenido: un id derivable de una URL pública
        # serviría de canal para saber si alguien vio esa carátula (R-M2).
        by_canonical = {
            canonical: (uuid4(), ref.kind)
            for ref in refs
            if (canonical := canonical_source_url(ref.url, ref.kind)) is not None
        }
        if not by_canonical:
            return {}
        try:
            async with self._engine.begin() as connection:
                inserted = (
                    await connection.execute(
                        _INSERT_SOURCES_SQL,
                        {
                            "artwork_ids": [artwork_id for artwork_id, _ in by_canonical.values()],
                            "urls": list(by_canonical),
                            "kinds": [str(kind) for _, kind in by_canonical.values()],
                            "provider": ARTWORK_PROVIDER,
                            "normalizer_version": ARTWORK_URL_NORMALIZER_VERSION,
                            "profile_version": INGEST_PROFILE_VERSION,
                        },
                    )
                ).all()
                result = {row[1]: row[0] for row in inserted}
                collided = [url for url in by_canonical if url not in result]
                if collided:
                    existing = (
                        await connection.execute(
                            _SELECT_EXISTING_SQL,
                            {"provider": ARTWORK_PROVIDER, "urls": collided},
                        )
                    ).all()
                    result.update({row[1]: row[0] for row in existing})
        except SQLAlchemyError as exc:
            raise DatabaseUnavailableError(
                "No se pudieron registrar las carátulas: la base de datos no respondió."
            ) from exc
        return result

    async def thumbnail_sources(
        self, artwork_ids: Sequence[UUID]
    ) -> dict[UUID, ThumbnailSource]:
        """Una lectura corta (conexión devuelta al volver) para la espera acotada de §1.9."""
        if not artwork_ids:
            return {}
        try:
            async with self._engine.connect() as connection:
                rows = (
                    await connection.execute(
                        _SELECT_THUMBNAIL_SOURCES_SQL, {"artwork_ids": list(artwork_ids)}
                    )
                ).all()
        except SQLAlchemyError as exc:
            raise DatabaseUnavailableError(
                "No se pudieron leer las fuentes de miniatura: la base de datos no respondió."
            ) from exc
        return {row[0]: ThumbnailSource(row[2], ArtworkKind(row[1])) for row in rows}

    async def write_blurhashes(self, blurhash_by_artwork: dict[UUID, str]) -> list[UUID]:
        """Un `UPDATE` para todo el lote y el aviso en la misma transacción.

        Devuelve los ids que cambiaron (los que ya tenían BlurHash se respetan).
        """
        if not blurhash_by_artwork:
            return []
        try:
            async with self._engine.begin() as connection:
                rows = (
                    await connection.execute(
                        _WRITE_BLURHASHES_SQL,
                        {
                            "artwork_ids": list(blurhash_by_artwork),
                            "blurhashes": list(blurhash_by_artwork.values()),
                        },
                    )
                ).all()
                changed = [row[0] for row in rows]
                await notify_artwork_changed(connection, changed)
        except SQLAlchemyError as exc:
            raise DatabaseUnavailableError(
                "No se pudieron guardar los BlurHash: la base de datos no respondió."
            ) from exc
        return changed
