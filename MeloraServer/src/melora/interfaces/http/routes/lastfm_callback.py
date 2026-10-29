"""`GET /api/v1/integrations/lastfm/callback?token=...` (M21 S6, spec §1.6/§2.6, ADR-0033).

Endpoint público de la lista cerrada (ADR-0011 §6): lo abre el navegador del usuario cuando Last.fm
lo redirige, sin sesión de Melora. Responde **siempre** lo mismo (200, misma página, mismas
cabeceras) para token válido, desconocido, caducado, usado o ausente: ni el código ni el cuerpo ni
el tiempo hasta la primera respuesta dicen si hubo vínculo. El trabajo (buscar por hash, hablar con
Last.fm) corre como tarea posterior a la respuesta.

El token viaja en la *query*: se lee de `request.query_params` (no como parámetro declarado, porque
una validación fallida daría un 422 distinguible) y no se registra jamás; el *access log* de
Uvicorn lo tapa con `MediaTicketRedactionFilter`. El límite de 20/min por IP está en `app.py`.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from starlette.background import BackgroundTask

from melora.lastfm.link_service import LastFmLinkService
from melora.providers.lastfm_client import CALLBACK_PATH

logger = logging.getLogger(__name__)

CALLBACK_RATE_LIMIT_PER_MINUTE = 20

_PAGE = (
    "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
    "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
    "<title>Melora</title>"
    "<style>body{font-family:sans-serif;text-align:center;margin-top:20vh}</style></head>"
    "<body><p>Melora &mdash; You can close this tab and go back to Melora.</p></body></html>"
)

_PAGE_HEADERS = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'",
    "X-Content-Type-Options": "nosniff",
}


def build_lastfm_callback_router(service: LastFmLinkService) -> APIRouter:
    router = APIRouter()

    async def _confirm(token: str | None) -> None:
        try:
            await service.confirm_from_callback(token)
        except Exception as error:  # noqa: BLE001 - tarea posterior: nadie a quien propagar
            # Sólo el tipo: el mensaje de una excepción puede arrastrar parámetros de SQL o de Last.fm.
            logger.error("lastfm_callback: fallo al confirmar (%s)", type(error).__name__)

    @router.get(CALLBACK_PATH, include_in_schema=False)
    async def lastfm_callback(request: Request) -> HTMLResponse:
        return HTMLResponse(
            _PAGE,
            status_code=200,
            headers=_PAGE_HEADERS,
            background=BackgroundTask(_confirm, request.query_params.get("token")),
        )

    return router
