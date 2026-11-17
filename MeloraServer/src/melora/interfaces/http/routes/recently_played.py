"""`GET /api/v1/me/recently-played` (M8 S5, `m8-library.md` §2.4.2).

Estante «Recently played» de Home: **contextos** (álbum o artista), no pistas.
Se derivan de las mismas escuchas del historial (`playback.history_store`,
ventana de 30 días, últimas `SCAN_LIMIT`), y **esta ruta compone** con el
catálogo (ADR-0003): `playback` no importa `catalog`.

Reglas de derivación (§2.4.2, M9 §2.3): contexto `playlist` ⇒ esa playlist si es viva y
del usuario (nombre leído por id; borrada o ajena se salta); `album` ⇒ ese álbum; `artist` ⇒ ese
artista; `liked_songs` ⇒ la tarjeta de Liked Songs (una por usuario, sin id, con
`track_count` de sus likes; sale aunque sea 0 y nunca cae al álbum de la pista);
`search`/`genre`/`other` ⇒ el álbum de la pista (el mismo que elige
`load_local_track_metadata`), y sin álbum se salta. Un contexto `album`/`artist`
cuyo objetivo se borró (id `NULL` por SET NULL) también se salta, sin caer al
álbum de la pista. Si ese álbum (o el de un contexto `album`) es la copia de un álbum de
YouTube Music, la tarjeta es `external_album` con su browse id, la misma que abre Library, y se
funde con las escuchas explícitas de ese mismo browse id. Distintos por `(kind, id)`; gana la
escucha más reciente.

Solo sesión de usuario: la consulta usa el `user_id` de la sesión.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from melora.catalog.album_copy_read import (
    CopyCard,
    browse_ids_by_album_id,
    copy_cards_by_browse_id,
)
from melora.catalog.artist_identity import resolve_live_artist_ids
from melora.catalog.queries import load_albums_with_primary_artist, load_visible_artist_summaries
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.artwork_serving import ArtworkServing, RequestArtwork, touch_task_of
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.capability import requires_session_only
from melora.interfaces.http.local_track_metadata import load_local_track_metadata
from melora.interfaces.http.routes.catalog import album_summary_body, artist_summary_body
from melora.interfaces.http.routes.playlists import playlist_summary_body
from melora.interfaces.http.routes.search import database_unavailable_response, request_id_of
from melora.library.like_store import count_liked_tracks
from melora.library.playlist_store import list_playlists_by_ids
from melora.platform.errors import DatabaseUnavailableError
from melora.platform.timestamps import format_contract_timestamp
from melora.playback.history_store import HistoryListen, list_history, window_start

logger = logging.getLogger(__name__)

_PATH = "/api/v1/me/recently-played"
DEFAULT_LIMIT = 10
MAX_LIMIT = 20
#: Cota del recorrido (§2.4.2): últimas escuchas de la ventana que se examinan.
SCAN_LIMIT = 500

#: `(kind, id)`; `liked_songs` no tiene id: hay una Liked por usuario.
#: El id es un UUID local, o el browse id de YouTube Music en `external_album`.
ContextKey = tuple[str, UUID | str | None]
#: Contextos que llevan su propio id: si ese id es nulo se saltan, sin caer al álbum de la pista.
_ID_CONTEXT_KINDS = ("album", "artist", "playlist")
_LIKED_SONGS = "liked_songs"
_EXTERNAL_ALBUM = "external_album"
#: Contextos que no necesitan la pista para saber qué tarjeta son.
_SELF_DESCRIBING_KINDS = (*_ID_CONTEXT_KINDS, _LIKED_SONGS, _EXTERNAL_ALBUM)


async def load_album_bodies(
    connection: AsyncConnection,
    album_ids: Sequence[UUID],
    *,
    artwork: RequestArtwork | None = None,
) -> dict[UUID, dict[str, object]]:
    """Cuerpo de lista de álbum del catálogo más `artist`, el subtítulo de la tarjeta."""
    cards = await load_albums_with_primary_artist(connection, album_ids)
    return {
        album_id: {
            **album_summary_body(
                card.album, None if artwork is None else artwork.album_artwork(album_id)
            ),
            "artist": {"id": str(card.artist_id), "name": card.artist_name},
        }
        for album_id, card in cards.items()
    }


async def load_artist_bodies(
    connection: AsyncConnection,
    artist_ids: Sequence[UUID],
    *,
    artwork: RequestArtwork | None = None,
) -> dict[UUID, dict[str, object]]:
    """Cuerpo de lista de artista del catálogo; los no visibles no salen."""
    artists = await load_visible_artist_summaries(connection, artist_ids)
    return {
        artist_id: artist_summary_body(
            artist, None if artwork is None else artwork.artist_artwork(artist_id)
        )
        for artist_id, artist in artists.items()
    }


def _utc_now() -> datetime:
    return datetime.now(UTC)


async def _with_live_artist_contexts(
    connection: AsyncConnection, listens: Sequence[HistoryListen]
) -> list[HistoryListen]:
    """Reescribe el `context_id` de los contextos de artista al artista vivo (M24d-2 S10a-4).

    Las escuchas registradas antes de una fusión guardan el id del absorbido. Se traduce aquí,
    antes de derivar claves, para que `recent_context_keys` deduplique por el artista vivo y
    quede pura: el resto de la ruta (claves, orden, ids de carátula) sólo ve ids vivos.
    """
    artist_ids = list(
        dict.fromkeys(
            UUID(listen.context_id)
            for listen in listens
            if listen.context_kind == "artist" and listen.context_id is not None
        )
    )
    if not artist_ids:
        return list(listens)
    live_of = await resolve_live_artist_ids(connection, artist_ids)
    return [
        replace(listen, context_id=str(live_of[UUID(listen.context_id)]))
        if listen.context_kind == "artist" and listen.context_id is not None
        else listen
        for listen in listens
    ]


def _ids_of_kind(keys: Sequence[tuple[ContextKey, datetime]], kind: str) -> list[UUID]:
    return [key[1] for key, _ in keys if key[0] == kind and isinstance(key[1], UUID)]


def _album_key(album_id: UUID, copy_browse_ids: dict[UUID, str]) -> ContextKey:
    # Las pistas de un álbum guardado de YouTube Music cuelgan de su copia en el catálogo; la
    # tarjeta debe ser la del browse id (página externa), no la del álbum local de la copia.
    browse_id = copy_browse_ids.get(album_id)
    return (_EXTERNAL_ALBUM, browse_id) if browse_id is not None else ("album", album_id)


def _context_key(
    listen: HistoryListen,
    album_of_track: dict[UUID, UUID | None],
    copy_browse_ids: dict[UUID, str],
) -> ContextKey | None:
    # Explícito: lo que no está en `_ID_CONTEXT_KINDS` cae al álbum de la pista, y Liked
    # es un contexto que el usuario eligió, no uno que se pueda adivinar desde la pista.
    if listen.context_kind == _LIKED_SONGS:
        return _LIKED_SONGS, None
    if listen.context_kind == _EXTERNAL_ALBUM:
        if listen.context_id is None or listen.external_album_title is None:
            return None
        return _EXTERNAL_ALBUM, listen.context_id
    if listen.context_kind in _ID_CONTEXT_KINDS:
        if listen.context_id is None:
            return None
        if listen.context_kind == "album":
            return _album_key(UUID(listen.context_id), copy_browse_ids)
        return listen.context_kind, UUID(listen.context_id)
    album_id = album_of_track.get(listen.track_id)
    return None if album_id is None else _album_key(album_id, copy_browse_ids)


def _latest_track_of_external_albums(
    listens: Sequence[HistoryListen],
    album_of_track: dict[UUID, UUID | None],
    copy_browse_ids: dict[UUID, str],
) -> dict[str, UUID]:
    """`browse_id -> pista de su escucha más reciente` (`listens` va de la más reciente a la más antigua).

    Cuenta toda escucha cuya clave sea `external_album`, también las que llegan por la copia.
    """
    latest: dict[str, UUID] = {}
    for listen in listens:
        key = _context_key(listen, album_of_track, copy_browse_ids)
        if key is not None and key[0] == _EXTERNAL_ALBUM and isinstance(key[1], str):
            latest.setdefault(key[1], listen.track_id)
    return latest


def _external_album_artwork(
    artwork: RequestArtwork | None,
    listened_track_id: UUID,
    copy: CopyCard | None = None,
) -> dict[str, object] | None:
    """Copia del catálogo (cadena normal del álbum, que ya acuña el `V` si falta); si no, la pista escuchada.

    Nunca se acuña un `V` desde el browse id: es compartido entre usuarios (D-252).
    """
    if artwork is None:
        return None
    if copy is not None:
        album_artwork = artwork.album_artwork(copy.album_id)
        if album_artwork is not None:
            return album_artwork
    return artwork.track_artwork(listened_track_id)


def recent_context_keys(
    listens: Sequence[HistoryListen],
    album_of_track: dict[UUID, UUID | None],
    copy_browse_ids: dict[UUID, str],
) -> list[tuple[ContextKey, datetime]]:
    """Contextos distintos en el orden de la escucha más reciente de cada uno."""
    seen: set[ContextKey] = set()
    ordered: list[tuple[ContextKey, datetime]] = []
    for listen in listens:
        key = _context_key(listen, album_of_track, copy_browse_ids)
        if key is None or key in seen:
            continue
        seen.add(key)
        ordered.append((key, listen.started_at))
    return ordered


def build_recently_played_router(
    engine: AsyncEngine,
    clock: Callable[[], datetime] = _utc_now,
    *,
    artwork: ArtworkServing | None = None,
) -> APIRouter:
    """`artwork` (M27 S8b): sin él las carátulas de álbum y artista siguen a `null`."""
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
                listens = await _with_live_artist_contexts(
                    connection,
                    await list_history(
                        connection,
                        session.user_id,
                        window_start_at=window_start(clock()),
                        cursor=None,
                        limit=SCAN_LIMIT,
                    ),
                )
                fallback_track_ids = list(
                    dict.fromkeys(
                        listen.track_id
                        for listen in listens
                        if listen.context_kind not in _SELF_DESCRIBING_KINDS
                    )
                )
                metadata = await load_local_track_metadata(connection, fallback_track_ids)
                album_of_track = {track_id: item.album_id for track_id, item in metadata.items()}
                candidate_album_ids = [
                    *(album_id for album_id in album_of_track.values() if album_id is not None),
                    *(
                        UUID(listen.context_id)
                        for listen in listens
                        if listen.context_kind == "album" and listen.context_id is not None
                    ),
                ]
                copy_browse_ids = await browse_ids_by_album_id(connection, candidate_album_ids)
                keys = recent_context_keys(listens, album_of_track, copy_browse_ids)
                album_ids = _ids_of_kind(keys, "album")
                artist_ids = _ids_of_kind(keys, "artist")
                external_ids = [
                    key[1] for key, _ in keys if key[0] == _EXTERNAL_ALBUM and isinstance(key[1], str)
                ]
                copies = await copy_cards_by_browse_id(connection, external_ids)
                listened_track_of = _latest_track_of_external_albums(
                    listens, album_of_track, copy_browse_ids
                )
                request_artwork = (
                    None
                    if artwork is None
                    else await artwork.load(
                        session,
                        track_ids=[listened_track_of[browse_id] for browse_id in external_ids],
                        album_ids=list(
                            dict.fromkeys([*album_ids, *(card.album_id for card in copies.values())])
                        ),
                        artist_ids=artist_ids,
                        playlist_ids=_ids_of_kind(keys, "playlist"),
                    )
                )
                albums = await load_album_bodies(connection, album_ids, artwork=request_artwork)
                artists = await load_artist_bodies(
                    connection, artist_ids, artwork=request_artwork
                )
                # Solo las vivas y del usuario: borrada o ajena no sale (M9 §2.3).
                playlists = {
                    summary.id: playlist_summary_body(
                        summary,
                        [] if request_artwork is None else request_artwork.playlist_tiles_of(summary.id),
                    )
                    for summary in await list_playlists_by_ids(
                        connection,
                        session.user_id,
                        _ids_of_kind(keys, "playlist"),
                    )
                }
                # Con 0 likes la tarjeta sale igual: lo que se reprodujo fue Liked (§2.3).
                liked_track_count = (
                    await count_liked_tracks(connection, session.user_id)
                    if any(key[0] == _LIKED_SONGS for key, _ in keys)
                    else 0
                )
        except DatabaseUnavailableError as error:
            # Sólo el mensaje: dice qué id cerró un ciclo de fusión.
            logger.error("recently-played: %s (request_id=%s)", error, request_id)
            return database_unavailable_response(request_id)
        except (OSError, SQLAlchemyError):
            logger.error("recently-played: base de datos no disponible (request_id=%s)", request_id)
            return database_unavailable_response(request_id)

        # `listens` va de la más reciente a la más antigua: gana el título de la última.
        external_titles: dict[str, str] = {}
        for listen in listens:
            if listen.context_kind == _EXTERNAL_ALBUM and listen.context_id is not None:
                if listen.external_album_title is not None:
                    external_titles.setdefault(listen.context_id, listen.external_album_title)

        items: list[dict[str, object]] = []
        for (kind, entity_id), last_played_at in keys:
            body: dict[str, object] | None
            if kind == _LIKED_SONGS:
                body = {"track_count": liked_track_count}
            elif kind == _EXTERNAL_ALBUM:
                copy = copies.get(str(entity_id))
                # Una clave que llegó por la copia no trae título de escucha: si la copia no se
                # resuelve (borrada entre las dos lecturas) la tarjeta se salta.
                title = external_titles.get(str(entity_id)) if copy is None else copy.title
                if title is None:
                    continue
                body = {
                    "browse_id": entity_id,
                    "title": title,
                    "artwork": _external_album_artwork(
                        request_artwork,
                        listened_track_of[str(entity_id)],
                        copy,
                    ),
                }
            else:
                bodies = {"album": albums, "artist": artists, "playlist": playlists}[kind]
                body = bodies.get(entity_id) if entity_id is not None else None
            if body is None:
                continue
            items.append(
                {
                    "kind": kind,
                    kind: body,
                    "last_played_at": format_contract_timestamp(last_played_at),
                }
            )
            if len(items) == limit:
                break
        return JSONResponse(
            status_code=200,
            content={"items": items},
            background=touch_task_of(artwork, request_artwork),
        )

    return router
