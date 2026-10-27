"""Artistas externos seguidos y albumes externos guardados (M10 S16 y S19 prima; §7.3, §7.6, §7.13).

```
PUT    /api/v1/me/library/external-artists?browse_id=<id>   -> 200 {"followed_at": "..."}
DELETE /api/v1/me/library/external-artists?browse_id=<id>   -> 204
GET    /api/v1/me/library/external-artists?limit=&cursor=
```

Mismas reglas que `routes/library.py`: lectura con sesión, escritura con
`library.manage.own`, `user_id` del token, `browse_id` en la **query** (la línea
de acceso la tapa), sin cuerpo (el `RequestBodyLimitMiddleware` ya cubre el
prefijo `LIBRARY_PATH`) y el limitador de escritura de la biblioteca, que la
aplicación pasa como **la misma instancia**.

`PUT` nuevo: el nombre sale del proveedor (`fetch_artist`, mismo cupo que la
página externa), nunca del cliente, y la llamada va **fuera de transacción**.
Un `browse_id` ya seguido responde con su fecha original sin proveedor ni cupo.
Limitado es 429 `external.rate_limited`; inexistente, caído o roto es 503
`provider_unavailable` y no se escribe nada. El `browse_id` no va a ningún
registro propio.

`/external-albums` (D-257, `saved-album-import.md` §2): `PUT` guarda el album **copiandolo al
catalogo** compartido. Si la copia ya existe (`album_provider_ref`) basta `library.manage.own`:
sin proveedor ni tope. Crearla exige ademas `downloads.request` (403), lee el album del proveedor
fuera de transaccion y la importa y guarda en una sola (`import_and_save`, con tope diario).
Responde 200 `{"saved_at", "album_id"}`; limitado 429, caido o sustitucion fallida 503,
inexistente 404, no importable 422 `library.album_not_importable`, tope 429
`catalog.album_import_daily_cap`. `DELETE` quita el guardado del usuario (y su fila antigua de
`saved_external_album`); la copia del catalogo no se borra. `GET` sigue listando las filas antiguas.

Las filas llevan `catalog_artist_id` si el canal es un artista del catalogo
(identidad, S25; una consulta por pagina) y `null` si no; dejar de seguir borra
tambien la relacion del catalogo (`follow_identity`).
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Sequence
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.catalog.album_import import (
    AlbumNotImportableError,
    AlbumProviderUnavailableError,
    plan_album_import,
)
from melora.catalog.artist_identity import resolve_catalog_artists
from melora.identity.permissions import Permission
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.artwork_serving import ArtworkServing, RequestArtwork, touch_task_of
from melora.media.artwork_backfill import ArtworkBackfillQueue, BackfillEntity
from melora.media.artwork_virtual import VirtualArtworkKind
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.authorization import require_permission
from melora.interfaces.http.capability import requires_permission, requires_session_only
from melora.interfaces.http.external_search import ExternalSearchService, ExternalStatus
from melora.interfaces.http.follow_identity import unfollow_external_identity
from melora.interfaces.http.problem_json import problem_response
from melora.interfaces.http.rate_limit import RETRY_AFTER_HEADER
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
from melora.interfaces.http.routes.search import database_unavailable_response, request_id_of
from melora.library.followed_external_artist_store import (
    DEFAULT_FOLLOWED_EXTERNAL_ARTISTS_LIMIT,
    MAX_FOLLOWED_EXTERNAL_ARTISTS_LIMIT,
    FollowedExternalArtist,
    followed_at_of_external_artist,
    list_followed_external_artists,
    put_external_follow,
)
from melora.library.external_album_save import (
    ALBUM_IMPORT_DAILY_CAP_ERROR_CODE,
    ALBUM_IMPORT_DAILY_CAP_HTTP_STATUS,
    DEFAULT_ALBUM_IMPORT_DAILY_CAP,
    AlbumImportDailyCapReachedError,
    SaveResult,
    count_recent_imports,
    find_imported_album,
    import_and_save,
    save_existing,
)
from melora.library.saved_album_store import delete_saved_album
from melora.library.saved_external_album_store import (
    DEFAULT_SAVED_EXTERNAL_ALBUMS_LIMIT,
    MAX_SAVED_EXTERNAL_ALBUMS_LIMIT,
    SavedExternalAlbum,
    delete_external_save,
    list_saved_external_albums,
)
from melora.platform.errors import DatabaseUnavailableError
from melora.platform.pagination import InvalidCursorError, encode_cursor
from melora.platform.timestamps import format_contract_timestamp
from melora.providers.artwork_url import ArtworkKind
from melora.providers.catalog import ImageRef
from melora.providers.catalog import is_album_browse_id
from melora.providers.youtube_music import is_artist_browse_id

logger = logging.getLogger(__name__)

EXTERNAL_ARTISTS_PATH = "/api/v1/me/library/external-artists"
EXTERNAL_ALBUMS_PATH = "/api/v1/me/library/external-albums"
#: Misma cota que `CHECK (char_length(name) BETWEEN 1 AND 500)` de `0029`.
MAX_EXTERNAL_ARTIST_NAME_LENGTH = 500
#: `fetch_artist` no devuelve el tiempo de espera del cupo del proveedor.
PROVIDER_RETRY_AFTER_S = 60
_ARTIST_UNAVAILABLE_DETAIL = "No se pudo leer el artista en el proveedor."
#: Misma espera que el bloqueo de crear lista: pasada, la peticion falla con 503 en vez de colgarse.
ALBUM_IMPORT_LOCK_TIMEOUT_MS = 5000
_ALBUM_UNAVAILABLE_DETAIL = "No se pudo leer el álbum en el proveedor."

BrowseIdQuery = Annotated[str, Query(alias="browse_id")]


def followed_external_artists_body(
    page: list[FollowedExternalArtist],
    next_cursor: str | None,
    catalog_artist_ids: dict[str, uuid.UUID] | None = None,
    artwork: RequestArtwork | None = None,
) -> dict[str, object]:
    resolved = catalog_artist_ids or {}
    return {
        "items": [
            {
                "followed_at": format_contract_timestamp(followed.followed_at),
                "artist": {
                    "provider": followed.provider,
                    "browse_id": followed.browse_id,
                    "name": followed.name,
                    "catalog_artist_id": (
                        str(resolved[followed.browse_id])
                        if followed.browse_id in resolved
                        else None
                    ),
                    "artwork": None if artwork is None else artwork.artwork_of_id(followed.artwork_id, followed.id),
                },
            }
            for followed in page
        ],
        "next_cursor": next_cursor,
    }


def saved_external_albums_body(
    page: list[SavedExternalAlbum],
    next_cursor: str | None,
    artwork: RequestArtwork | None = None,
) -> dict[str, object]:
    return {
        "items": [
            {
                "saved_at": format_contract_timestamp(saved.saved_at),
                "album": {
                    "provider": saved.provider,
                    "browse_id": saved.browse_id,
                    "title": saved.title,
                    "artist_name": saved.artist_name,
                    "artwork": None if artwork is None else artwork.artwork_of_id(saved.artwork_id, saved.id),
                },
            }
            for saved in page
        ],
        "next_cursor": next_cursor,
    }


async def _source_artwork_id(
    artwork: ArtworkServing | None, images: Sequence[ImageRef], kind: ArtworkKind
) -> uuid.UUID | None:
    """El `artwork_id` de la fila nueva: sale de las imágenes que el proveedor dio a la ruta.

    La petición no lleva cuerpo, así que no hay id del cliente que validar.
    """
    if artwork is None:
        return None
    return await artwork.register_source(images, kind)


def _invalid_response(request_id: str | None, detail: str) -> JSONResponse:
    return problem_response(
        status_code=422,
        title="Solicitud no válida",
        code="validation_error",
        detail=detail,
        request_id=request_id,
    )


def _invalid_browse_id_response(request_id: str | None) -> JSONResponse:
    return _invalid_response(request_id, "El identificador del artista no tiene un formato válido.")


def _provider_unavailable_response(request_id: str | None, detail: str) -> JSONResponse:
    return problem_response(
        status_code=503,
        title="Proveedor no disponible",
        code="provider_unavailable",
        detail=detail,
        request_id=request_id,
    )


def _throttled_response(
    request_id: str | None, code: str, detail: str, retry_after_s: int
) -> JSONResponse:
    response = problem_response(
        status_code=429,
        title="Demasiadas peticiones",
        code=code,
        detail=detail,
        request_id=request_id,
        retry_after_s=retry_after_s,
    )
    response.headers[RETRY_AFTER_HEADER] = str(retry_after_s)
    return response


def build_external_library_router(
    engine: AsyncEngine,
    write_rate_limiter: RefreshSessionRateLimiter,
    external_search: ExternalSearchService,
    artwork: ArtworkServing | None = None,
    artwork_backfill: ArtworkBackfillQueue | None = None,
    album_import_daily_cap: int = DEFAULT_ALBUM_IMPORT_DAILY_CAP,
) -> APIRouter:
    """`write_rate_limiter` es el de `build_library_router`; `external_search`, el de la búsqueda.

    `artwork` (M27 S9b): sin él `artwork_id` queda `NULL` al escribir y las filas salen con `null`.
    `artwork_backfill` (S-bf2): las filas servidas sin `artwork_id` se encolan para resolverse.
    `album_import_daily_cap` (D-257): albumes creados por usuario y 24 h en `PUT /external-albums`.
    """
    router = APIRouter()
    require_downloads_request = require_permission(Permission.DOWNLOADS_REQUEST)

    def _import_cap_response(request_id: str, limit: int) -> JSONResponse:
        return problem_response(
            status_code=ALBUM_IMPORT_DAILY_CAP_HTTP_STATUS,
            title="Tope diario alcanzado",
            code=ALBUM_IMPORT_DAILY_CAP_ERROR_CODE,
            detail="Has alcanzado el límite diario de álbumes importados.",
            request_id=request_id,
            extra={"limit": limit},
        )

    def _saved_album_response(result: SaveResult) -> JSONResponse:
        return JSONResponse(
            status_code=200,
            content={
                "saved_at": format_contract_timestamp(result.saved_at),
                "album_id": str(result.album_id),
            },
        )

    async def load_artwork(
        session: AuthenticatedSession,
        rows: Sequence[tuple[uuid.UUID, uuid.UUID | None]],
        virtual_kind: VirtualArtworkKind,
    ) -> RequestArtwork | None:
        """`rows`: `(clave primaria, artwork_id)`. Sin `artwork_id`, la fila recibe el `V` de su clave."""
        if artwork is None:
            return None
        return await artwork.load(
            session,
            artwork_ids=[artwork_id for _, artwork_id in rows if artwork_id],
            virtual_rows=[(virtual_kind, row_id) for row_id, artwork_id in rows if artwork_id is None],
        )

    @router.get(EXTERNAL_ARTISTS_PATH, include_in_schema=False, **requires_session_only())
    async def get_followed_external_artists(
        request: Request,
        limit: Annotated[
            int, Query(ge=1, le=MAX_FOLLOWED_EXTERNAL_ARTISTS_LIMIT)
        ] = DEFAULT_FOLLOWED_EXTERNAL_ARTISTS_LIMIT,
        cursor: str | None = None,
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = request_id_of(request)
        try:
            async with engine.connect() as connection:
                fetched = await list_followed_external_artists(
                    connection, session.user_id, cursor=cursor, limit=limit + 1
                )
                page = fetched[:limit]
                resolved = await resolve_catalog_artists(
                    connection, [followed.browse_id for followed in page]
                )
            request_artwork = await load_artwork(
                session,
                [(followed.id, followed.artwork_id) for followed in page],
                VirtualArtworkKind.FOLLOWED_EXTERNAL_ARTIST,
            )
        except InvalidCursorError:
            return _invalid_response(request_id, "El cursor de paginación no es válido.")
        except (OSError, SQLAlchemyError, DatabaseUnavailableError):
            logger.error("library: base de datos no disponible (request_id=%s)", request_id)
            return database_unavailable_response(request_id)
        if artwork_backfill is not None:
            artwork_backfill.enqueue_many(
                BackfillEntity.FOLLOWED_EXTERNAL_ARTIST,
                [followed.id for followed in page if followed.artwork_id is None],
            )
        next_cursor = (
            encode_cursor(page[-1].followed_at, page[-1].id) if len(fetched) > limit else None
        )
        return JSONResponse(
            status_code=200,
            content=followed_external_artists_body(page, next_cursor, resolved, request_artwork),
            background=touch_task_of(artwork, request_artwork),
        )

    @router.put(
        EXTERNAL_ARTISTS_PATH,
        include_in_schema=False,
        **requires_permission(Permission.LIBRARY_MANAGE_OWN),
    )
    async def put_external_artist_follow(
        request: Request,
        browse_id: BrowseIdQuery,
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = request_id_of(request)
        # Antes de cualquier consulta o llamada al proveedor (§7.6).
        if not is_artist_browse_id(browse_id):
            return _invalid_browse_id_response(request_id)
        allowed, retry_after_s = write_rate_limiter.hit(str(session.user_id))
        if not allowed:
            return _throttled_response(
                request_id,
                "rate_limited",
                "Demasiados cambios en tu biblioteca. Inténtalo de nuevo en un momento.",
                retry_after_s,
            )
        try:
            async with engine.connect() as connection:
                followed_at = await followed_at_of_external_artist(
                    connection, session.user_id, browse_id
                )
        except (OSError, SQLAlchemyError, DatabaseUnavailableError):
            logger.error("library: base de datos no disponible (request_id=%s)", request_id)
            return database_unavailable_response(request_id)
        if followed_at is None:
            fetched = await external_search.fetch_artist(
                user_id=session.user_id, browse_id=browse_id
            )
            if fetched.status is ExternalStatus.RATE_LIMITED:
                return _throttled_response(
                    request_id,
                    "external.rate_limited",
                    "El proveedor está limitado. Inténtalo de nuevo en un momento.",
                    PROVIDER_RETRY_AFTER_S,
                )
            name = fetched.artist.name.strip() if fetched.artist is not None else ""
            # Un nombre vacío o fuera de la cota del `CHECK` es una respuesta rota.
            if not 1 <= len(name) <= MAX_EXTERNAL_ARTIST_NAME_LENGTH:
                return _provider_unavailable_response(request_id, _ARTIST_UNAVAILABLE_DETAIL)
            try:
                artwork_id = await _source_artwork_id(artwork, fetched.artist.images, "artist")
                async with engine.begin() as connection:
                    followed_at = await put_external_follow(
                        connection, session.user_id, browse_id, name, artwork_id=artwork_id
                    )
            except (OSError, SQLAlchemyError, DatabaseUnavailableError):
                logger.error("library: base de datos no disponible (request_id=%s)", request_id)
                return database_unavailable_response(request_id)
        return JSONResponse(
            status_code=200, content={"followed_at": format_contract_timestamp(followed_at)}
        )

    @router.delete(
        EXTERNAL_ARTISTS_PATH,
        include_in_schema=False,
        **requires_permission(Permission.LIBRARY_MANAGE_OWN),
    )
    async def delete_external_artist_follow(
        request: Request,
        browse_id: BrowseIdQuery,
        session: AuthenticatedSession = Depends(require_session),
    ) -> Response:
        request_id = request_id_of(request)
        if not is_artist_browse_id(browse_id):
            return _invalid_browse_id_response(request_id)
        allowed, retry_after_s = write_rate_limiter.hit(str(session.user_id))
        if not allowed:
            return _throttled_response(
                request_id,
                "rate_limited",
                "Demasiados cambios en tu biblioteca. Inténtalo de nuevo en un momento.",
                retry_after_s,
            )
        try:
            async with engine.begin() as connection:
                await unfollow_external_identity(connection, session.user_id, browse_id)
        except (OSError, SQLAlchemyError, DatabaseUnavailableError):
            logger.error("library: base de datos no disponible (request_id=%s)", request_id)
            return database_unavailable_response(request_id)
        return Response(status_code=204)

    def _reject_write(
        session: AuthenticatedSession, request_id: str | None, is_valid_browse_id: bool
    ) -> JSONResponse | None:
        if not is_valid_browse_id:
            return _invalid_response(
                request_id, "El identificador del álbum no tiene un formato válido."
            )
        allowed, retry_after_s = write_rate_limiter.hit(str(session.user_id))
        if allowed:
            return None
        return _throttled_response(
            request_id,
            "rate_limited",
            "Demasiados cambios en tu biblioteca. Inténtalo de nuevo en un momento.",
            retry_after_s,
        )

    @router.get(EXTERNAL_ALBUMS_PATH, include_in_schema=False, **requires_session_only())
    async def get_saved_external_albums(
        request: Request,
        limit: Annotated[
            int, Query(ge=1, le=MAX_SAVED_EXTERNAL_ALBUMS_LIMIT)
        ] = DEFAULT_SAVED_EXTERNAL_ALBUMS_LIMIT,
        cursor: str | None = None,
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = request_id_of(request)
        try:
            async with engine.connect() as connection:
                fetched = await list_saved_external_albums(
                    connection, session.user_id, cursor=cursor, limit=limit + 1
                )
            page = fetched[:limit]
            request_artwork = await load_artwork(
                session,
                [(saved.id, saved.artwork_id) for saved in page],
                VirtualArtworkKind.SAVED_EXTERNAL_ALBUM,
            )
        except InvalidCursorError:
            return _invalid_response(request_id, "El cursor de paginación no es válido.")
        except (OSError, SQLAlchemyError, DatabaseUnavailableError):
            logger.error("library: base de datos no disponible (request_id=%s)", request_id)
            return database_unavailable_response(request_id)
        if artwork_backfill is not None:
            artwork_backfill.enqueue_many(
                BackfillEntity.SAVED_EXTERNAL_ALBUM,
                [saved.id for saved in page if saved.artwork_id is None],
            )
        next_cursor = (
            encode_cursor(page[-1].saved_at, page[-1].id) if len(fetched) > limit else None
        )
        return JSONResponse(
            status_code=200,
            content=saved_external_albums_body(page, next_cursor, request_artwork),
            background=touch_task_of(artwork, request_artwork),
        )

    @router.put(
        EXTERNAL_ALBUMS_PATH,
        include_in_schema=False,
        **requires_permission(Permission.LIBRARY_MANAGE_OWN),
    )
    async def put_external_album_save(
        request: Request,
        browse_id: BrowseIdQuery,
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = request_id_of(request)
        rejected = _reject_write(session, request_id, is_album_browse_id(browse_id))
        if rejected is not None:
            return rejected
        try:
            async with engine.connect() as connection:
                existing_album_id = await find_imported_album(connection, browse_id)
            if existing_album_id is not None:
                # Copia ya hecha: no hay proveedor ni tope, y basta `library.manage.own`.
                result = await save_existing(
                    engine, user_id=session.user_id, album_id=existing_album_id, browse_id=browse_id
                )
                return _saved_album_response(result)
        except (OSError, SQLAlchemyError, DatabaseUnavailableError):
            logger.error("library: base de datos no disponible (request_id=%s)", request_id)
            return database_unavailable_response(request_id)
        # Crear la copia escribe en el catalogo compartido: exige ademas `downloads.request`
        # (ADR-0020). Si falta, `PermissionDeniedError` sale como 403 por los manejadores.
        await require_downloads_request(request, session)
        # Pre-comprobacion sin bloqueo: quien ya esta en el tope no gasta lectura de proveedor
        # ni el upsert de caratula antes del 429. La cuenta con bloqueo de `import_and_save` manda.
        try:
            async with engine.connect() as connection:
                recent_imports = await count_recent_imports(connection, session.user_id)
        except (OSError, SQLAlchemyError, DatabaseUnavailableError):
            logger.error("library: base de datos no disponible (request_id=%s)", request_id)
            return database_unavailable_response(request_id)
        if recent_imports >= album_import_daily_cap:
            return _import_cap_response(request_id, album_import_daily_cap)
        fetched = await external_search.fetch_album(user_id=session.user_id, browse_id=browse_id)
        if fetched.status is ExternalStatus.RATE_LIMITED:
            return _throttled_response(
                request_id,
                "external.rate_limited",
                "El proveedor está limitado. Inténtalo de nuevo en un momento.",
                PROVIDER_RETRY_AFTER_S,
            )
        if fetched.status is ExternalStatus.NOT_FOUND:
            return problem_response(
                status_code=404,
                title="No encontrado",
                code="not_found",
                detail="El álbum no existe en el proveedor.",
                request_id=request_id,
            )
        if fetched.album is None:
            return _provider_unavailable_response(request_id, _ALBUM_UNAVAILABLE_DETAIL)
        try:
            plan = plan_album_import(
                fetched.album, audio_versions_resolved=fetched.audio_versions_resolved
            )
        except AlbumNotImportableError:
            return problem_response(
                status_code=422,
                title="Álbum no importable",
                code="library.album_not_importable",
                detail="Este álbum no se puede guardar en la biblioteca.",
                request_id=request_id,
            )
        except AlbumProviderUnavailableError:
            return _provider_unavailable_response(request_id, _ALBUM_UNAVAILABLE_DETAIL)
        try:
            artwork_id = await _source_artwork_id(artwork, fetched.album.images, "cover")
            result = await import_and_save(
                engine,
                user_id=session.user_id,
                session_id=session.session_id,
                plan=plan,
                artwork_id=artwork_id,
                daily_cap=album_import_daily_cap,
                lock_timeout_ms=ALBUM_IMPORT_LOCK_TIMEOUT_MS,
            )
        except AlbumImportDailyCapReachedError as exc:
            return _import_cap_response(request_id, exc.limit)
        except (OSError, SQLAlchemyError, DatabaseUnavailableError):
            logger.error("library: base de datos no disponible (request_id=%s)", request_id)
            return database_unavailable_response(request_id)
        return _saved_album_response(result)

    @router.delete(
        EXTERNAL_ALBUMS_PATH,
        include_in_schema=False,
        **requires_permission(Permission.LIBRARY_MANAGE_OWN),
    )
    async def delete_external_album_save(
        request: Request,
        browse_id: BrowseIdQuery,
        session: AuthenticatedSession = Depends(require_session),
    ) -> Response:
        request_id = request_id_of(request)
        rejected = _reject_write(session, request_id, is_album_browse_id(browse_id))
        if rejected is not None:
            return rejected
        try:
            async with engine.begin() as connection:
                album_id = await find_imported_album(connection, browse_id)
                if album_id is not None:
                    await delete_saved_album(connection, session.user_id, album_id)
                # Filas anteriores a la copia (R9); la copia del catalogo no se borra nunca.
                await delete_external_save(connection, session.user_id, browse_id)
        except (OSError, SQLAlchemyError, DatabaseUnavailableError):
            logger.error("library: base de datos no disponible (request_id=%s)", request_id)
            return database_unavailable_response(request_id)
        return Response(status_code=204)

    return router
