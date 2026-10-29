"""Orquestación de la importación de playlists externas (M20 S4, spec §1.2-§1.4 y §2.3).

Tres operaciones: `preview` (lee cabecera, no persiste), `start` (alta del trabajo en
`reading`, sin red) y `run_reading` (lectura completa en memoria y, sólo si salió bien, UNA
transacción que crea la copia; D-283.5). Quién llama a `run_reading` es el runner (S5); en
las pruebas, la propia prueba.

El mapeo de códigos del proveedor a HTTP y a `failure_class` vive aquí y en ningún otro sitio.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncEngine

from melora.library import playlist_import_store as store
from melora.library.playlist_import_store import AlreadyImported, ImportRecord
from melora.library.playlist_store import count_live_playlists, lock_playlist_creation
from melora.library.rules import MAX_PLAYLISTS_PER_USER
from melora.providers.playlist_import import (
    AlbumHead,
    ImportErrorCode,
    PlaylistHead,
    PlaylistImportError,
    PlaylistImportProvider,
)
from melora.providers.spotify_import import SpotifyKind, parse_spotify_url

logger = logging.getLogger(__name__)

ORIGIN_PROVIDER = "spotify"
#: Tiempo sugerido al cliente cuando choca con el tope de importaciones activas.
TOO_MANY_ACTIVE_RETRY_AFTER_SECONDS = 30
LISTED_IMPORTS_DAYS = 30


@dataclass(frozen=True, slots=True)
class ErrorMapping:
    http_status: int
    problem_code: str
    #: `failure_class` de `playlist_import` cuando la lectura de fondo falla con este código.
    failure_class: str


#: Exhaustivo sobre `ImportErrorCode` (lo comprueba una prueba): un código nuevo sin entrada
#: sería un 500. `too_large`, `incomplete_result` y `redirect_rejected` no tienen código en §1.8;
#: la elección es de S4.
ERROR_MAP: dict[ImportErrorCode, ErrorMapping] = {
    ImportErrorCode.URL_UNSUPPORTED: ErrorMapping(422, "url_unsupported", "provider_changed"),
    ImportErrorCode.NOT_FOUND: ErrorMapping(404, "not_found", "not_found"),
    ImportErrorCode.EMBED_SHAPE_CHANGED: ErrorMapping(503, "unavailable", "unavailable"),
    ImportErrorCode.TOKEN_NOT_FOUND: ErrorMapping(503, "unavailable", "unavailable"),
    ImportErrorCode.TOKEN_REJECTED: ErrorMapping(503, "unavailable", "unavailable"),
    ImportErrorCode.PERSISTED_QUERY_NOT_FOUND: ErrorMapping(503, "unavailable", "unavailable"),
    ImportErrorCode.PROVIDER_CHANGED: ErrorMapping(503, "unavailable", "provider_changed"),
    ImportErrorCode.REDIRECT_REJECTED: ErrorMapping(503, "unavailable", "unavailable"),
    ImportErrorCode.RATE_LIMITED: ErrorMapping(503, "rate_limited", "rate_limited"),
    ImportErrorCode.UPSTREAM_UNAVAILABLE: ErrorMapping(504, "upstream_timeout", "upstream_timeout"),
    ImportErrorCode.INCOMPLETE_RESULT: ErrorMapping(503, "unavailable", "incomplete"),
    ImportErrorCode.TOO_LARGE: ErrorMapping(422, "too_large", "too_large"),
}
#: La copia no se pudo crear porque el usuario llenó su cupo de playlists mientras se leía;
#: ninguna clase encaja mejor que «inténtalo de nuevo».
PLAYLIST_LIMIT_FAILURE_CLASS = "interrupted"
READ_DEADLINE_FAILURE_CLASS = ERROR_MAP[ImportErrorCode.UPSTREAM_UNAVAILABLE].failure_class
UNEXPECTED_READ_FAILURE_CLASS = "interrupted"


class WrongKindError(Exception):
    def __init__(self, kind: SpotifyKind) -> None:
        super().__init__(kind.value)
        self.kind = kind


class DownloadForbiddenError(Exception):
    """`download: true` sin el permiso `downloads.request` (D-282.4)."""


class TooManyActiveError(Exception):
    pass


class AlreadyImportedError(Exception):
    def __init__(self, existing: list[AlreadyImported]) -> None:
        super().__init__("already_imported")
        self.existing = existing


class PlaylistLimitError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class PreviewResult:
    head: PlaylistHead
    already_imported: list[AlreadyImported]


class PlaylistImportService:
    def __init__(
        self,
        engine: AsyncEngine,
        provider: PlaylistImportProvider,
        *,
        max_playlists: int = MAX_PLAYLISTS_PER_USER,
        max_reading: int = 1,
        max_unfinished: int = 5,
    ) -> None:
        self._engine = engine
        self._provider = provider
        self._max_playlists = max_playlists
        self._max_reading = max_reading
        self._max_unfinished = max_unfinished

    async def preview(self, user_id: uuid.UUID, url: str) -> PreviewResult:
        ref = parse_spotify_url(url)
        if ref.kind is not SpotifyKind.PLAYLIST:
            raise WrongKindError(ref.kind)
        head = await self._provider.read_playlist_head(ref.source_id)
        async with self._engine.connect() as connection:
            existing = await store.find_already_imported(
                connection, user_id, ORIGIN_PROVIDER, ref.source_id
            )
        return PreviewResult(head=head, already_imported=existing)

    async def read_album_head(self, url: str) -> AlbumHead:
        """Enlace de álbum (S7): valida el tipo y lee nombre y artistas; no persiste nada."""
        ref = parse_spotify_url(url)
        if ref.kind is not SpotifyKind.ALBUM:
            raise WrongKindError(ref.kind)
        return await self._provider.read_album(ref.source_id)

    async def start(
        self,
        user_id: uuid.UUID,
        url: str,
        *,
        download: bool,
        allow_duplicate: bool,
        can_download: bool,
    ) -> ImportRecord:
        """Alta del trabajo en `reading`. No toca la red: la lectura la hace `run_reading`."""
        ref = parse_spotify_url(url)
        if ref.kind is not SpotifyKind.PLAYLIST:
            raise WrongKindError(ref.kind)
        if download and not can_download:
            raise DownloadForbiddenError
        async with self._engine.begin() as connection:
            # Con el lock de altas del usuario los topes no se saltan con dos peticiones a la vez.
            await lock_playlist_creation(connection, user_id)
            if await count_live_playlists(connection, user_id) >= self._max_playlists:
                raise PlaylistLimitError
            active = await store.count_active_imports(connection, user_id)
            if active.reading >= self._max_reading or active.unfinished >= self._max_unfinished:
                raise TooManyActiveError
            if not allow_duplicate:
                existing = await store.find_already_imported(
                    connection, user_id, ORIGIN_PROVIDER, ref.source_id
                )
                if existing:
                    raise AlreadyImportedError(existing)
            import_id = await store.insert_reading_import(
                connection,
                user_id=user_id,
                provider=ORIGIN_PROVIDER,
                external_id=ref.source_id,
                download_requested=download,
            )
        record = await self.get(user_id, import_id)
        assert record is not None, "la importación recién creada no se puede leer"
        return record

    async def get(self, user_id: uuid.UUID, import_id: uuid.UUID) -> ImportRecord | None:
        async with self._engine.connect() as connection:
            return await store.get_import(connection, user_id, import_id)

    async def list_imports(self, user_id: uuid.UUID, *, active_only: bool) -> list[ImportRecord]:
        async with self._engine.connect() as connection:
            return await store.list_imports(
                connection, user_id, active_only=active_only, days=LISTED_IMPORTS_DAYS
            )

    async def run_reading(
        self, import_id: uuid.UUID, *, timeout_seconds: float | None = None
    ) -> str | None:
        """Lee la playlist entera en memoria y la crea; devuelve el estado final (o None).

        Lectura fallida => `failed` y NINGUNA escritura de playlist (D-283.5). La transacción
        de creación sólo se abre con el resultado completo ya en memoria.
        """
        async with self._engine.connect() as connection:
            pending = await store.get_reading_import(connection, import_id)
        if pending is None:
            return None
        user_id, source_id = pending
        try:
            result = await asyncio.wait_for(
                self._provider.read_playlist(source_id), timeout=timeout_seconds
            )
        except PlaylistImportError as error:
            logger.warning("playlist_import: lectura fallida (code=%s)", error.code.value)
            return await self._fail(import_id, ERROR_MAP[error.code].failure_class)
        except TimeoutError:
            logger.warning("playlist_import: la lectura superó su plazo total (id=%s)", import_id)
            return await self._fail(import_id, READ_DEADLINE_FAILURE_CLASS)
        except Exception:
            # Cualquier otra cosa (p. ej. un fallo de decodificación no previsto) no puede dejar
            # la fila en `reading` hasta el siguiente reinicio.
            logger.exception("playlist_import: fallo inesperado leyendo (id=%s)", import_id)
            return await self._fail(import_id, UNEXPECTED_READ_FAILURE_CLASS)
        try:
            async with self._engine.begin() as connection:
                await store.create_imported_playlist(
                    connection,
                    import_id=import_id,
                    user_id=user_id,
                    result=result,
                    max_playlists=self._max_playlists,
                )
        except store.ReadingNoLongerPendingError:
            return None
        except store.PlaylistLimitReachedError:
            return await self._fail(import_id, PLAYLIST_LIMIT_FAILURE_CLASS)
        async with self._engine.connect() as connection:
            row = await store.get_import(connection, user_id, import_id)
        return None if row is None else row.state

    async def _fail(self, import_id: uuid.UUID, failure_class: str) -> str:
        async with self._engine.begin() as connection:
            await store.mark_import_failed(connection, import_id, failure_class)
        return "failed"
