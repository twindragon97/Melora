"""`GET /healthz`: 200 sin cuerpo (ADR-0011 §6).

Endpoint público de la lista cerrada de `interfaces/http/public_endpoints.py`
(ADR-0011 §6): no declara capacidad requerida y por eso queda exento de la
prueba de arquitectura AT-4 (`interfaces/http/capability_audit.py`), no
porque se haya olvidado.
"""

from __future__ import annotations

from fastapi import APIRouter, Response

router = APIRouter()


@router.get("/healthz", include_in_schema=False)
async def healthz() -> Response:
    return Response(status_code=200)
