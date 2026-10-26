"""El manejador de `POST /api/v1/me/downloads/search-result` (M7 S18, 2/2; ADR-0020 §6, pasos 4 a 8).

Las barreras (permiso, cuerpo, limitador, clic en vuelo) viven en
`search_result_download.py`; aquí está lo que ocurre después, en este orden y
cortando sin escribir nada hasta el paso 7:

4. tope diario y cuota de solicitudes activas, **como lecturas**;
5. proveedor (`get_song_details`), fuera de toda transacción;
6. D-153, `playabilityStatus` y duración (`plan_materialization`, pura);
7. materialización (R0 o RS), con el tope repetido dentro de su transacción;
8. `ensure_playable(track_id, ...)`, el mismo que usa `POST /me/downloads`.

La respuesta del paso 8 es la de `POST /me/downloads` y no distingue R0 de RS
(ADR-0020 §3.3): quien mira no averigua si el vídeo ya estaba en la pool.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from uuid import UUID

from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.acquisition.models import RequesterOrigin
from melora.acquisition.service import (
    ActiveRequestQuotaExceededError,
    AcquisitionService,
    OnFailedPolicy,
    TrackIdentityNotConfirmedError,
    TrackNotFoundError,
    VariantKeyMismatchError,
)
from melora.audit.search_result_audit import (
    SearchResultDailyCapReachedError,
    ensure_under_search_result_cap,
)
from melora.catalog.materialization import (
    IncompleteVideoDetailsError,
    MissingDurationError,
    NotOfficialVideoError,
    VideoNotAudioError,
    plan_materialization,
)
from melora.catalog.search_result_materialization import (
    MaterializationResult,
    materialize_search_result,
)
from melora.interfaces.http.problem_json import problem_response
from melora.interfaces.http.rate_limit import RETRY_AFTER_HEADER
from melora.interfaces.http.routes.downloads import (
    ensure_playable_error_response,
    ensured_availability_response,
)
from melora.platform.errors import DatabaseUnavailableError
from melora.providers.catalog import MusicCatalogProvider, SongDetails
from melora.media.artwork_store import ArtworkStore
from melora.providers.errors import ProviderError

logger = logging.getLogger(__name__)

#: Código estable de «el proveedor no contestó o limita el ritmo»; el cliente lo
#: distingue de `unavailable` (base de datos) y de `network`.
PROVIDER_UNAVAILABLE_CODE = "provider_unavailable"

_RETRY_AFTER_SECONDS = 5

_DATABASE_NOW_SQL = text("SELECT now()")

#: Las comprobaciones de lectura y la alta, como funciones para poder sustituirlas
#: en las pruebas sin base de datos.
CapReader = Callable[[UUID], Awaitable[None]]
Materializer = Callable[[UUID, UUID, SongDetails], Awaitable[MaterializationResult]]


def build_cap_reader(engine: AsyncEngine, *, cap: int) -> CapReader:
    """Paso 4: el tope diario leído con el `now()` de la base, sin escribir."""

    async def read_cap(user_id: UUID) -> None:
        try:
            async with engine.connect() as connection:
                now = await connection.scalar(_DATABASE_NOW_SQL)
                await ensure_under_search_result_cap(connection, user_id, now, limit=cap)
        except SQLAlchemyError as exc:
            raise DatabaseUnavailableError("No se pudo leer el tope diario.") from exc

    return read_cap


def build_materializer(
    engine: AsyncEngine,
    *,
    cap: int,
    provider: MusicCatalogProvider,
    artwork_store: ArtworkStore | None = None,
) -> Materializer:
    async def materialize(
        user_id: UUID, session_id: UUID, details: SongDetails
    ) -> MaterializationResult:
        return await materialize_search_result(
            engine,
            user_id=user_id,
            session_id=session_id,
            details=details,
            cap=cap,
            provider=provider,
            artwork_store=artwork_store,
        )

    return materialize


def _database_unavailable_response(request_id: str | None) -> JSONResponse:
    response = problem_response(
        status_code=503,
        title="Servicio no disponible",
        code="unavailable",
        detail="No se pudo completar la operación: la base de datos no está disponible.",
        request_id=request_id,
        retry_after_s=_RETRY_AFTER_SECONDS,
    )
    response.headers[RETRY_AFTER_HEADER] = str(_RETRY_AFTER_SECONDS)
    return response


def _provider_unavailable_response(request_id: str | None) -> JSONResponse:
    response = problem_response(
        status_code=503,
        title="Proveedor no disponible",
        code=PROVIDER_UNAVAILABLE_CODE,
        detail="No se pudo consultar el proveedor de música. Inténtalo de nuevo en un momento.",
        request_id=request_id,
        retry_after_s=_RETRY_AFTER_SECONDS,
    )
    response.headers[RETRY_AFTER_HEADER] = str(_RETRY_AFTER_SECONDS)
    return response


def _problem_from_error(exc: Exception, request_id: str | None) -> JSONResponse | None:
    """Los rechazos propios de este endpoint; `None` si `exc` no es ninguno."""
    if isinstance(exc, SearchResultDailyCapReachedError):
        return problem_response(
            status_code=exc.http_status,
            title="Tope diario alcanzado",
            code=exc.code,
            detail="Has alcanzado el límite diario de descargas desde la búsqueda.",
            request_id=request_id,
            extra={"limit": exc.limit},
        )
    if isinstance(
        exc,
        (
            NotOfficialVideoError,
            VideoNotAudioError,
            MissingDurationError,
            IncompleteVideoDetailsError,
        ),
    ):
        return problem_response(
            status_code=exc.http_status,
            title="Vídeo no válido",
            code=exc.code,
            detail="Este resultado no se puede descargar.",
            request_id=request_id,
        )
    return None


class SearchResultClick:
    """Compone los pasos 4 a 8; cada colaborador entra por el constructor."""

    def __init__(
        self,
        *,
        acquisition: AcquisitionService,
        provider: MusicCatalogProvider,
        read_cap: CapReader,
        materialize: Materializer,
    ) -> None:
        self._acquisition = acquisition
        self._provider = provider
        self._read_cap = read_cap
        self._materialize = materialize

    async def __call__(
        self,
        user_id: UUID,
        session_id: UUID,
        video_id: str,
        request_id: str | None,
        on_failed: OnFailedPolicy = OnFailedPolicy.SKIP,
    ) -> JSONResponse:
        try:
            return await self._handle(user_id, session_id, video_id, on_failed)
        except DatabaseUnavailableError:
            logger.error(
                "downloads.search_result: base de datos no disponible (request_id=%s)",
                request_id,
            )
            return _database_unavailable_response(request_id)
        except ProviderError:
            logger.warning(
                "downloads.search_result: proveedor no disponible (request_id=%s)", request_id
            )
            return _provider_unavailable_response(request_id)
        except (
            SearchResultDailyCapReachedError,
            NotOfficialVideoError,
            VideoNotAudioError,
            MissingDurationError,
            IncompleteVideoDetailsError,
            ActiveRequestQuotaExceededError,
            TrackNotFoundError,
            VariantKeyMismatchError,
            TrackIdentityNotConfirmedError,
        ) as exc:
            response = _problem_from_error(exc, request_id) or ensure_playable_error_response(
                exc, request_id
            )
            assert response is not None  # las nueve clases están cubiertas arriba
            return response

    async def _handle(
        self, user_id: UUID, session_id: UUID, video_id: str, on_failed: OnFailedPolicy
    ) -> JSONResponse:
        await self._read_cap(user_id)
        await self._acquisition.ensure_quota_available(user_id=user_id)

        details = await self._provider.get_song_details(video_id)
        plan_materialization(details)

        materialized = await self._materialize(user_id, session_id, details)

        variant_key = await self._acquisition.track_variant_key(materialized.track_id)
        if variant_key is None:
            raise TrackNotFoundError(f"No existe la pista {materialized.track_id}.")
        result = await self._acquisition.ensure_playable(
            track_id=materialized.track_id,
            variant_key=variant_key,
            user_id=user_id,
            origin=RequesterOrigin.EXPLICIT_DOWNLOAD,
            on_failed=on_failed,
        )
        return await ensured_availability_response(
            self._acquisition,
            result,
            user_id=user_id,
            uniform_admission_variant_key=variant_key,
        )
