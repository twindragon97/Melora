"""`GET /api/v1/albums/{ref}`: la vista única de álbum (D-262/D-263, `unified-album-view.md` §2).

Una referencia es un UUID del catálogo o `ytm:{browse_id}` de YouTube Music. El servidor
elige la fuente (§2.2) y devuelve siempre la misma forma (§2.3):

1. `ref` inválida: 404 `album.invalid_ref`, sin base de datos ni proveedor.
2. UUID con fila en `album_provider_ref`: es una copia; se sirve como `ytm:` sin proveedor.
3. UUID sin ella: álbum del servidor (`catalog`).
4. `ytm:` con copia con lista: copia, cero llamadas al proveedor.
5. `ytm:` sin copia (o con copia sin lista): página viva de YouTube Music. Abrir **no escribe**
   en el catálogo compartido.

Las lecturas son las de siempre: `serve_external_album` (copia y vivo) en `external_pages` y
`serve_catalog_album` en `catalog`; aquí sólo se elige y se viste la respuesta.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.catalog.album_copy_read import AlbumCopy, browse_ids_by_album_id
from melora.catalog.queries import CatalogStore
from melora.identity.permission_store import PermissionStore
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.album_refresh import DEFAULT_MAX_AGE, AlbumRefresher
from melora.interfaces.http.artwork_serving import ArtworkServing
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.capability import requires_session_only
from melora.interfaces.http.external_search import ExternalSearchService, ExternalStatus
from melora.interfaces.http.problem_json import problem_response
from melora.interfaces.http.routes import external_pages
from melora.interfaces.http.routes.catalog import serve_catalog_album
from melora.interfaces.http.routes.external_pages import AlbumPage, serve_external_album
from melora.interfaces.http.routes.search import request_id_of

_YTM_PREFIX = "ytm:"
#: El CHECK de las migraciones 0031/0040 sobre `album_provider_ref.external_id`.
_YTM_REF_PATTERN = re.compile(r"^ytm:MPREb_[A-Za-z0-9_-]{1,32}$")
_UUID_PATTERN = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)


@dataclass(frozen=True, slots=True)
class AlbumRefParsed:
    """Exactamente uno de los dos campos está presente."""

    album_id: UUID | None = None
    browse_id: str | None = None


def parse_album_ref(ref: str) -> AlbumRefParsed | None:
    """UUID desnudo o `ytm:MPREb_…`; cualquier otra cosa es `None` (§1.1)."""
    if _UUID_PATTERN.fullmatch(ref):
        return AlbumRefParsed(album_id=UUID(ref))
    if _YTM_REF_PATTERN.fullmatch(ref):
        return AlbumRefParsed(browse_id=ref[len(_YTM_PREFIX) :])
    return None


def canonical_ref_of_browse_id(browse_id: str) -> str:
    return _YTM_PREFIX + browse_id


def _track_list_of(canonical_ref: str, album_id: UUID | None) -> dict[str, object]:
    if canonical_ref.startswith(_YTM_PREFIX):
        return {"kind": "external_album", "id": canonical_ref[len(_YTM_PREFIX) :]}
    return {"kind": "album", "id": str(album_id)}


def catalog_album_view(content: dict[str, object]) -> dict[str, object]:
    """Viste el cuerpo de un álbum sólo del servidor con la forma de §2.3."""
    album_id = str(content["id"])
    release_date = content["release_date"]
    year = int(str(release_date)[:4]) if release_date else None
    return {
        "version": content["version"],
        "source": "catalog",
        "album": {
            "canonical_ref": album_id,
            "album_id": album_id,
            "browse_id": None,
            "title": content["title"],
            "artists": [
                {"id": content["primary_artist_id"], "browse_id": None, "name": content["primary_artist_name"]}
            ],
            "year": year,
            "release_date": release_date,
            "release_type": content["release_type"],
            "edition": content["edition"],
            "total_tracks": content["total_tracks"],
            "artwork": content["artwork"],
        },
        "user_state": content["user_state"],
        "available_actions": content["available_actions"],
        "items": content["items"],
        "track_list": content["track_list"],
        "active_bulk": content["active_bulk"],
        "download_summary": content["download_summary"],
        "external": {"status": ExternalStatus.OK.value},
    }


def external_album_view(page: AlbumPage, browse_id: str) -> dict[str, object]:
    """Viste el cuerpo de la página externa (copia o viva) con la forma de §2.3.

    La página viva que no se pudo leer (`album` nulo) conserva su `external.status`, sin
    `version`: no hubo lectura de «mis descargas» (como la página externa de hoy).
    """
    content = page.content
    canonical_ref = canonical_ref_of_browse_id(browse_id)
    album = content["album"]
    if album is None:
        return {
            "source": page.source,
            "album": None,
            "user_state": {"is_saved": False, "saved_at": None},
            "available_actions": [],
            "items": [],
            "track_list": _track_list_of(canonical_ref, page.album_id),
            "active_bulk": None,
            "external": content["external"],
        }
    assert isinstance(album, dict)
    items = content["tracks"]
    assert isinstance(items, list)
    return {
        "version": content["version"],
        "source": page.source,
        "album": {
            "canonical_ref": canonical_ref,
            "album_id": album.get("album_id"),
            "browse_id": browse_id,
            "title": album["title"],
            "artists": [{"id": None, "browse_id": None, "name": name} for name in album["artists"]],
            "year": album["year"],
            "release_date": None,
            "release_type": None,
            "edition": None,
            "total_tracks": len(items),
            "artwork": album["artwork"],
        },
        "user_state": content["user_state"],
        "available_actions": content["available_actions"],
        "items": items,
        "track_list": _track_list_of(canonical_ref, page.album_id),
        "active_bulk": content["active_bulk"],
        "download_summary": content["download_summary"],
        "external": content["external"],
    }


def _invalid_ref_response(request_id: str | None) -> JSONResponse:
    return problem_response(
        status_code=404,
        title="No encontrado",
        code="album.invalid_ref",
        detail="La referencia del álbum no es válida.",
        request_id=request_id,
    )


def build_albums_router(
    catalog_store: CatalogStore,
    permission_store: PermissionStore,
    engine: AsyncEngine,
    external_search: ExternalSearchService,
    *,
    artwork: ArtworkServing | None = None,
    album_refresher: AlbumRefresher | None = None,
    album_refresh_max_age: timedelta = DEFAULT_MAX_AGE,
) -> APIRouter:
    router = APIRouter()

    async def read_copy_of_album_id(album_id: UUID) -> tuple[str, AlbumCopy | None] | None:
        """`(browse_id, copia)` si el UUID es una copia de YouTube Music; `None` si no."""
        async with engine.connect() as connection:
            browse_id = (await browse_ids_by_album_id(connection, [album_id])).get(album_id)
        if browse_id is None:
            return None
        return browse_id, await external_pages._read_album_copy(engine, browse_id)

    async def serve_ytm(
        request: Request,
        session: AuthenticatedSession,
        browse_id: str,
        copy: AlbumCopy | None,
    ) -> JSONResponse:
        page = await serve_external_album(
            engine,
            permission_store,
            external_search,
            artwork,
            album_refresher,
            album_refresh_max_age,
            request,
            session,
            browse_id,
            copy,
        )
        if isinstance(page, JSONResponse):
            return page
        return JSONResponse(
            status_code=200,
            content=external_album_view(page, browse_id),
            background=page.background,
        )

    @router.get("/api/v1/albums/{ref}", include_in_schema=False, **requires_session_only())
    async def get_album(
        ref: str,
        request: Request,
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = request_id_of(request)
        parsed = parse_album_ref(ref)
        if parsed is None:
            return _invalid_ref_response(request_id)

        if parsed.browse_id is not None:
            copy = await external_pages._lookup_or_problem(
                lambda: external_pages._read_album_copy(engine, parsed.browse_id), request_id
            )
            if isinstance(copy, JSONResponse):
                return copy
            return await serve_ytm(request, session, parsed.browse_id, copy)

        assert parsed.album_id is not None
        album_id = parsed.album_id
        linked = await external_pages._lookup_or_problem(
            lambda: read_copy_of_album_id(album_id), request_id
        )
        if isinstance(linked, JSONResponse):
            return linked
        if linked is not None:
            browse_id, copy = linked
            return await serve_ytm(request, session, browse_id, copy)

        page = await serve_catalog_album(
            catalog_store, permission_store, engine, artwork, request, session, album_id
        )
        if isinstance(page, JSONResponse):
            return page
        return JSONResponse(
            status_code=200, content=catalog_album_view(page.content), background=page.background
        )

    return router
