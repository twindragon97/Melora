"""`GET /api/v1/me/recently-played` (M8 S5, `m8-library.md` §2.4.2).

Estante «Recently played» de Home: **contextos** (álbum o artista), no pistas.
Se derivan de las mismas escuchas del historial (`playback.history_store`,
ventana de 30 días, últimas `SCAN_LIMIT`), y **esta ruta compone** con el
catálogo (ADR-0003): `playback` no importa `catalog`.

Reglas de derivación (§2.4.2): contexto `album` ⇒ ese álbum; `artist` ⇒ ese
artista; `search`/`genre`/`other` ⇒ el álbum de la pista (el mismo que elige
`load_local_track_metadata`), y sin álbum se salta. Un contexto `album`/`artist`
cuyo objetivo se borró (id `NULL` por SET NULL) también se salta, sin caer al
álbum de la pista. Distintos por `(kind, id)`; gana la escucha más reciente.

Solo sesión de usuario: la consulta usa el `user_id` de la sesión.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse
from sqlalchemy import bindparam, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.capability import requires_session_only
from melora.interfaces.http.local_track_metadata import load_local_track_metadata
from melora.interfaces.http.routes.search import database_unavailable_response, request_id_of
from melora.platform.errors import DatabaseUnavailableError
from melora.playback.history_store import HistoryListen, list_history, window_start

logger = logging.getLogger(__name__)

_PATH = "/api/v1/me/recently-played"
DEFAULT_LIMIT = 10
MAX_LIMIT = 20
#: Cota del recorrido (§2.4.2): últimas escuchas de la ventana que se examinan.
SCAN_LIMIT = 500

_ALBUMS_SQL = text(
    "SELECT al.id, al.title, al.release_date, al.release_type, al.edition, "
    "al.total_tracks, ar.id AS artist_id, ar.name AS artist_name "
    "FROM album al JOIN artist ar ON ar.id = al.primary_artist_id "
    "WHERE al.id IN :ids"
).bindparams(bindparam("ids", expanding=True))

_ARTISTS_SQL = text(
    "SELECT id, name, disambiguation FROM artist WHERE id IN :ids"
).bindparams(bindparam("ids", expanding=True))

ContextKey = tuple[str, UUID]


async def load_album_bodies(
    connection: AsyncConnection, album_ids: Sequence[UUID]
) -> dict[UUID, dict[str, object]]:
    """Forma de lista de álbum (`_album_summary_body`) más `artist`, el subtítulo de la tarjeta."""
    if not album_ids:
        return {}
    rows = (await connection.execute(_ALBUMS_SQL, {"ids": list(album_ids)})).mappings().all()
    return {
        row["id"]: {
            "id": str(row["id"]),
            "title": row["title"],
            "release_date": row["release_date"].isoformat() if row["release_date"] else None,
            "release_type": row["release_type"],
            "edition": row["edition"],
            "total_tracks": row["total_tracks"],
            "artwork": None,
            "artist": {"id": str(row["artist_id"]), "name": row["artist_name"]},
        }
        for row in rows
    }


async def load_artist_bodies(
    connection: AsyncConnection, artist_ids: Sequence[UUID]
) -> dict[UUID, dict[str, object]]:
    """Forma de lista de artista (`_artist_summary_body`)."""
    if not artist_ids:
        return {}
    rows = (await connection.execute(_ARTISTS_SQL, {"ids": list(artist_ids)})).mappings().all()
    return {
        row["id"]: {
            "id": str(row["id"]),
            "name": row["name"],
            "disambiguation": row["disambiguation"],
            "artwork": None,
        }
        for row in rows
    }


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _context_key(listen: HistoryListen, album_of_track: dict[UUID, UUID | None]) -> ContextKey | None:
    if listen.context_kind in ("album", "artist"):
        if listen.context_id is None:
            return None
        return listen.context_kind, UUID(listen.context_id)
    album_id = album_of_track.get(listen.track_id)
    return None if album_id is None else ("album", album_id)


def recent_context_keys(
    listens: Sequence[HistoryListen], album_of_track: dict[UUID, UUID | None]
) -> list[tuple[ContextKey, datetime]]:
    """Contextos distintos en el orden de la escucha más reciente de cada uno."""
    seen: set[ContextKey] = set()
    ordered: list[tuple[ContextKey, datetime]] = []
    for listen in listens:
        key = _context_key(listen, album_of_track)
        if key is None or key in seen:
            continue
        seen.add(key)
        ordered.append((key, listen.started_at))
    return ordered


def build_recently_played_router(
    engine: AsyncEngine, clock: Callable[[], datetime] = _utc_now
) -> APIRouter:
    router = APIRouter()

    @router.get(_PATH, include_in_schema=False, **requires_session_only())
    async def get_recently_played(
        request: Request,
        limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = request_id_of(request)
        try:
            async with engine.connect() as connection:
                listens = await list_history(
                    connection,
                    session.user_id,
                    window_start_at=window_start(clock()),
                    cursor=None,
                    limit=SCAN_LIMIT,
                )
                fallback_track_ids = list(
                    dict.fromkeys(
                        listen.track_id
                        for listen in listens
                        if listen.context_kind not in ("album", "artist")
                    )
                )
                metadata = await load_local_track_metadata(connection, fallback_track_ids)
                keys = recent_context_keys(
                    listens, {track_id: item.album_id for track_id, item in metadata.items()}
                )
                albums = await load_album_bodies(
                    connection, [key[1] for key, _ in keys if key[0] == "album"]
                )
                artists = await load_artist_bodies(
                    connection, [key[1] for key, _ in keys if key[0] == "artist"]
                )
        except (OSError, SQLAlchemyError, DatabaseUnavailableError):
            logger.error("recently-played: base de datos no disponible (request_id=%s)", request_id)
            return database_unavailable_response(request_id)

        items: list[dict[str, object]] = []
        for (kind, entity_id), last_played_at in keys:
            body = (albums if kind == "album" else artists).get(entity_id)
            if body is None:
                continue
            items.append(
                {
                    "kind": kind,
                    kind: body,
                    "last_played_at": last_played_at.astimezone(UTC).strftime(
                        "%Y-%m-%dT%H:%M:%S.%fZ"
                    ),
                }
            )
            if len(items) == limit:
                break
        return JSONResponse(status_code=200, content={"items": items})

    return router
