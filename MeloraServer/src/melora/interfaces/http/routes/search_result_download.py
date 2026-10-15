"""`POST /api/v1/me/downloads/search-result` (M7 S18, ADR-0020 §6), barreras.

Esta pieza es la **primera mitad** de S18: las barreras que cortan antes de
llamar al proveedor. Lo que viene después (tope diario y cuota como lecturas,
proveedor, materialización, `ensurePlayable`) lo compone `SearchResultClickHandler`,
que se inyecta; aquí solo se garantiza el orden, que es obligatorio y en el que
cada paso corta antes del siguiente sin escribir nada:

1. permiso `downloads.request` (dependencia de la ruta);
2. cuerpo: `video_id` contra `^[A-Za-z0-9_-]{11}$` (422);
3. limitador propio por usuario (`429`), que cuenta todos los clics;
4. como mucho un clic en vuelo por usuario (`409 search_result_click_in_flight`),
   rechazado al momento y no encolado;
5. el manejador.

El registro de clics en vuelo es en memoria y por proceso, como el limitador.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from melora.identity.permissions import Permission
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.capability import requires_permission
from melora.interfaces.http.problem_json import problem_response
from melora.interfaces.http.rate_limit import RETRY_AFTER_HEADER
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter

#: Mismo patrón que `routes/matching.py`.
_VIDEO_ID_PATTERN = r"^[A-Za-z0-9_-]{11}$"

#: Un segundo clic simultáneo se rechaza con este código estable.
CLICK_IN_FLIGHT_CODE = "search_result_click_in_flight"

#: El manejador recibe (usuario, `video_id`) y devuelve la respuesta HTTP final.
SearchResultClickHandler = Callable[[UUID, str], Awaitable[JSONResponse]]


class SearchResultBody(BaseModel):
    model_config = {"extra": "forbid"}

    video_id: str = Field(pattern=_VIDEO_ID_PATTERN)


class InFlightClicks:
    """Usuarios con un clic en curso, en memoria y por proceso.

    `try_acquire` comprueba y marca sin `await` entre medias, así que en un
    solo bucle de `asyncio` dos clics no pueden pasar a la vez.
    """

    def __init__(self) -> None:
        self._user_ids: set[UUID] = set()

    def try_acquire(self, user_id: UUID) -> bool:
        if user_id in self._user_ids:
            return False
        self._user_ids.add(user_id)
        return True

    def release(self, user_id: UUID) -> None:
        self._user_ids.discard(user_id)


async def handler_not_composed(user_id: UUID, video_id: str) -> JSONResponse:
    """Sustituto hasta la segunda mitad de S18: la ruta existe, no hace nada."""
    return problem_response(
        status_code=501,
        title="No implementado",
        code="not_implemented",
        detail="La descarga desde un resultado de búsqueda aún no está disponible.",
    )


def _request_id(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


def build_search_result_download_router(
    click_handler: SearchResultClickHandler,
    rate_limiter: RefreshSessionRateLimiter,
    in_flight: InFlightClicks | None = None,
) -> APIRouter:
    """La ruta, con su limitador propio (10/min por usuario) y su registro."""
    router = APIRouter()
    registry = in_flight or InFlightClicks()

    @router.post(
        "/api/v1/me/downloads/search-result",
        include_in_schema=False,
        **requires_permission(Permission.DOWNLOADS_REQUEST),
    )
    async def click_search_result(
        request: Request,
        body: SearchResultBody,
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = _request_id(request)
        allowed, retry_after_s = rate_limiter.hit(str(session.user_id))
        if not allowed:
            response = problem_response(
                status_code=429,
                title="Demasiadas peticiones",
                code="rate_limited",
                detail=(
                    "Se ha superado el límite de descargas desde la búsqueda por minuto. "
                    "Inténtalo de nuevo en un momento."
                ),
                request_id=request_id,
                retry_after_s=retry_after_s,
            )
            response.headers[RETRY_AFTER_HEADER] = str(retry_after_s)
            return response

        if not registry.try_acquire(session.user_id):
            return problem_response(
                status_code=409,
                title="Ya hay una descarga en curso",
                code=CLICK_IN_FLIGHT_CODE,
                detail="Espera a que termine la descarga anterior antes de pedir otra.",
                request_id=request_id,
            )
        try:
            return await click_handler(session.user_id, body.video_id)
        finally:
            registry.release(session.user_id)

    return router
