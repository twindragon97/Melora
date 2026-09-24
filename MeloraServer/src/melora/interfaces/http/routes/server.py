"""`GET /api/v1/server`: handshake público (ADR-0011 §5 y §6; D-23, D-73, D-84).

Endpoint público de la lista cerrada de
`interfaces/http/public_endpoints.py`: AT-4 lo acepta sin declarar
capacidad. **Prohibido cualquier estadística, recuento o dato de catálogo**
(D-23) — esta ruta no lee ninguna tabla, solo configuración estática del
proceso (`platform/config.py:load_handshake_settings`).

`supported_api_versions[]` no se implementa (ADR-0011 §5): se reserva para
cuando exista una segunda mayor, y hoy no existe.
"""

from __future__ import annotations

from fastapi import APIRouter

from melora.platform.config import load_handshake_settings

router = APIRouter()

PRODUCT_ID = "melora"
API_VERSION = "v1"


@router.get("/api/v1/server", include_in_schema=False)
async def handshake() -> dict[str, object]:
    settings = load_handshake_settings()
    body: dict[str, object] = {
        "product_id": PRODUCT_ID,
        "api_version": API_VERSION,
        "minimum_client_version": settings.minimum_client_version,
    }
    if settings.server_name:
        # Campo opcional del contrato (ADR-0011 §5): si no está configurado
        # se omite la clave entera, nunca se envía `null` ni cadena vacía.
        body["server_name"] = settings.server_name
    body["authentication_required"] = True
    # Vacía en M2 a propósito (ADR-0011 §5, regla 3): ninguna función
    # opcional de servidor existe todavía (ni `invitations.preview` ni
    # `lastfm.callback`). Vacía significa "nada anunciado", no error.
    body["server_features"] = []
    return body
