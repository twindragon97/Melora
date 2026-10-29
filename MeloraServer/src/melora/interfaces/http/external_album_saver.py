"""Guardado de un álbum externo en la Biblioteca (D-257): la única implementación.

La usan `PUT /me/library/external-albums` y `POST /me/spotify-imports/album` (M20 S7, spec §1.6:
«topes del guardado de D-257 sin cambios»). Lo que varía entre ellas, el permiso de crear, entra
como `ensure_can_create`; los fallos salen como `AlbumSaveError` tipado y cada ruta sólo los mapea
a HTTP (`routes/external_library.py::album_save_failure_response`). El limitador de escritura por
usuario es de las rutas, no de este servicio: las dos aplican **el mismo** antes de llamar aquí.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from enum import StrEnum

from sqlalchemy.ext.asyncio import AsyncEngine

from melora.catalog.album_import import (
    AlbumNotImportableError,
    AlbumProviderUnavailableError,
    plan_album_import,
)
from melora.interfaces.http.artwork_serving import ArtworkServing
from melora.interfaces.http.external_search import ExternalSearchService, ExternalStatus
from melora.library.external_album_save import (
    AlbumImportDailyCapReachedError,
    SaveResult,
    count_recent_imports,
    find_imported_album,
    import_and_save,
    save_existing,
)

#: Espera del bloqueo de importación: pasada, la petición falla con 503 en vez de colgarse.
ALBUM_IMPORT_LOCK_TIMEOUT_MS = 5000


class AlbumSaveFailure(StrEnum):
    RATE_LIMITED = "rate_limited"
    UNAVAILABLE = "unavailable"
    ALBUM_GONE = "album_gone"
    NOT_IMPORTABLE = "not_importable"
    DAILY_CAP = "daily_cap"


class AlbumSaveError(Exception):
    def __init__(self, failure: AlbumSaveFailure, *, limit: int | None = None) -> None:
        super().__init__(failure.value)
        self.failure = failure
        self.limit = limit


class ExternalAlbumSaver:
    def __init__(
        self,
        engine: AsyncEngine,
        external_search: ExternalSearchService,
        artwork: ArtworkServing | None,
        *,
        daily_cap: int,
    ) -> None:
        self._engine = engine
        self._external_search = external_search
        self._artwork = artwork
        self._daily_cap = daily_cap

    async def save(
        self,
        user_id: uuid.UUID,
        session_id: uuid.UUID | None,
        browse_id: str,
        ensure_can_create: Callable[[], Awaitable[object]],
    ) -> SaveResult:
        """`ensure_can_create` lanza si falta `downloads.request`; sólo se llama al crear la copia."""
        async with self._engine.connect() as connection:
            existing = await find_imported_album(connection, browse_id)
        if existing is not None:
            # Copia ya hecha: sin proveedor ni tope, y basta `library.manage.own`.
            return await save_existing(self._engine, user_id=user_id, album_id=existing)
        await ensure_can_create()
        # Pre-comprobación sin bloqueo: quien ya está en el tope no gasta lectura de proveedor ni el
        # upsert de carátula antes del 429. La cuenta con bloqueo de `import_and_save` manda.
        async with self._engine.connect() as connection:
            recent = await count_recent_imports(connection, user_id)
        if recent >= self._daily_cap:
            raise AlbumSaveError(AlbumSaveFailure.DAILY_CAP, limit=self._daily_cap)
        fetched = await self._external_search.fetch_album(user_id=user_id, browse_id=browse_id)
        if fetched.status is ExternalStatus.RATE_LIMITED:
            raise AlbumSaveError(AlbumSaveFailure.RATE_LIMITED)
        if fetched.status is ExternalStatus.NOT_FOUND:
            raise AlbumSaveError(AlbumSaveFailure.ALBUM_GONE)
        if fetched.album is None:
            raise AlbumSaveError(AlbumSaveFailure.UNAVAILABLE)
        try:
            plan = plan_album_import(fetched.album, audio_versions_resolved=fetched.audio_versions_resolved)
        except AlbumNotImportableError:
            raise AlbumSaveError(AlbumSaveFailure.NOT_IMPORTABLE) from None
        except AlbumProviderUnavailableError:
            raise AlbumSaveError(AlbumSaveFailure.UNAVAILABLE) from None
        artwork_id = (
            None if self._artwork is None else await self._artwork.register_source(fetched.album.images, "cover")
        )
        try:
            return await import_and_save(
                self._engine,
                user_id=user_id,
                session_id=session_id,
                plan=plan,
                artwork_id=artwork_id,
                daily_cap=self._daily_cap,
                lock_timeout_ms=ALBUM_IMPORT_LOCK_TIMEOUT_MS,
            )
        except AlbumImportDailyCapReachedError as error:
            raise AlbumSaveError(AlbumSaveFailure.DAILY_CAP, limit=error.limit) from None
