"""Lectura de la copia de un álbum externo en el catálogo (D-257, `saved-album-import.md` §3.2).

Sólo lectura y sin red. `upstream_missing_since` **no sale de aquí como fecha**: el
llamador sólo recibe `is_missing_upstream`, porque la fecha revelaría cuándo alguien
abrió el álbum [A3].
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.catalog.album_refresh_plan import CopyPosition as PlanCopyPosition
from melora.library.external_album_save import ALBUM_IMPORT_PROVIDER

_SELECT_COPY_SQL = text(
    "SELECT r.album_id, r.fetched_at, a.title, a.release_year, ar.name AS artist_name "
    "FROM album_provider_ref r "
    "JOIN album a ON a.id = r.album_id "
    "LEFT JOIN artist ar ON ar.id = a.primary_artist_id "
    "WHERE r.provider = :provider AND r.external_id = :external_id"
)

_SELECT_POSITIONS_SQL = text(
    "SELECT track_id, provider_video_id, upstream_missing_since IS NOT NULL AS is_missing "
    "FROM album_track WHERE album_id = :album_id ORDER BY disc_no, track_no"
)


@dataclass(frozen=True, slots=True)
class CopyPosition:
    track_id: uuid.UUID
    video_id: str | None
    is_missing_upstream: bool


@dataclass(frozen=True, slots=True)
class AlbumCopy:
    album_id: uuid.UUID
    #: `None`: convertida sin lista de pistas (§6); se sirve la página viva.
    fetched_at: datetime | None
    title: str
    release_year: int | None
    artist_name: str | None
    #: Vacío mientras `fetched_at` es `None`: no se leen.
    positions: tuple[CopyPosition, ...]


async def load_album_copy(connection: AsyncConnection, browse_id: str) -> AlbumCopy | None:
    """La copia de `browse_id` con sus posiciones en orden, o `None` si no hay copia."""
    row = (
        await connection.execute(
            _SELECT_COPY_SQL, {"provider": ALBUM_IMPORT_PROVIDER, "external_id": browse_id}
        )
    ).one_or_none()
    if row is None:
        return None
    positions: tuple[CopyPosition, ...] = ()
    if row.fetched_at is not None:
        result = await connection.execute(_SELECT_POSITIONS_SQL, {"album_id": row.album_id})
        positions = tuple(
            CopyPosition(item.track_id, item.provider_video_id, bool(item.is_missing))
            for item in result
        )
    return AlbumCopy(
        album_id=row.album_id,
        fetched_at=row.fetched_at,
        title=row.title,
        release_year=row.release_year,
        artist_name=row.artist_name,
        positions=positions,
    )


_SELECT_SUSPECT_SQL = text(
    "SELECT album_id, upstream_suspect_since FROM album_provider_ref "
    "WHERE provider = :provider AND external_id = :external_id"
)

# Una posición sin `provider_video_id` no puede casarse con la lectura del proveedor: no entra
# en el refresco y queda donde está (el aplicador sólo renumera las que recibe).
_SELECT_REFRESH_POSITIONS_SQL = text(
    "SELECT track_id, provider_video_id, upstream_missing_since IS NOT NULL AS is_missing "
    "FROM album_track WHERE album_id = :album_id AND provider_video_id IS NOT NULL "
    "ORDER BY disc_no, track_no"
)


@dataclass(frozen=True, slots=True)
class RefreshInput:
    upstream_suspect_since: datetime | None
    positions: tuple[PlanCopyPosition, ...]


async def load_refresh_input(connection: AsyncConnection, browse_id: str) -> RefreshInput | None:
    """Lo que `plan_album_refresh` necesita de la copia, o `None` si ya no hay copia.

    Lee las posiciones aunque `fetched_at` sea `None` (copia convertida sin lista): el
    refresco es justo lo que la rellena.
    """
    ref = (
        await connection.execute(
            _SELECT_SUSPECT_SQL, {"provider": ALBUM_IMPORT_PROVIDER, "external_id": browse_id}
        )
    ).one_or_none()
    if ref is None:
        return None
    result = await connection.execute(_SELECT_REFRESH_POSITIONS_SQL, {"album_id": ref.album_id})
    positions = tuple(
        PlanCopyPosition(item.track_id, item.provider_video_id, bool(item.is_missing))
        for item in result
    )
    return RefreshInput(ref.upstream_suspect_since, positions)


_SELECT_BROWSE_IDS_SQL = text(
    "SELECT album_id, external_id FROM album_provider_ref "
    "WHERE provider = :provider AND album_id = ANY(:album_ids)"
)

_SELECT_TITLES_SQL = text(
    "SELECT r.external_id, r.album_id, a.title "
    "FROM album_provider_ref r JOIN album a ON a.id = r.album_id "
    "WHERE r.provider = :provider AND r.external_id = ANY(:browse_ids)"
)


@dataclass(frozen=True, slots=True)
class CopyCard:
    album_id: uuid.UUID
    title: str


async def browse_ids_by_album_id(
    connection: AsyncConnection, album_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, str]:
    """`album_id -> browse_id` de los álbumes que son copia de uno externo; una consulta, sin usuario."""
    if not album_ids:
        return {}
    result = await connection.execute(
        _SELECT_BROWSE_IDS_SQL,
        {"provider": ALBUM_IMPORT_PROVIDER, "album_ids": list(dict.fromkeys(album_ids))},
    )
    return {row.album_id: row.external_id for row in result}


async def copy_cards_by_browse_id(
    connection: AsyncConnection, browse_ids: Sequence[str]
) -> dict[str, CopyCard]:
    """`browse_id -> (album_id, título del catálogo)` de los que tienen copia; una consulta, sin usuario."""
    if not browse_ids:
        return {}
    result = await connection.execute(
        _SELECT_TITLES_SQL,
        {"provider": ALBUM_IMPORT_PROVIDER, "browse_ids": list(dict.fromkeys(browse_ids))},
    )
    return {row.external_id: CopyCard(row.album_id, row.title) for row in result}
