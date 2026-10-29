"""`GET /api/v1/server`: handshake público (ADR-0011 §5 y §6; D-23, D-73, D-84).

Endpoint público de la lista cerrada de
`interfaces/http/public_endpoints.py`: AT-4 lo acepta sin declarar
capacidad. **Prohibido cualquier estadística, recuento o dato de catálogo**
(D-23) — esta ruta no lee ninguna tabla, solo configuración estática del
proceso (`platform/config.py:load_handshake_settings`).

`supported_api_versions[]` no se implementa (ADR-0011 §5): se reserva para
cuando exista una segunda mayor, y hoy no existe.

**`load_handshake_settings()` se llama una sola vez, al construir la
aplicación** (revisión de código de M2, A6 punto 2), no en cada petición:
esa función recorre directorios buscando `.env` y lo lee si existe
(`platform/config.py:load_dotenv_into_environ`), y antes de este cambio
`handshake()` la invocaba en cada handshake anónimo -- una lectura de disco
por petición pública, sin límite de peticiones propio distinto del de esta
misma ruta. `build_server_router()` recibe el `HandshakeSettings` ya
resuelto y lo captura en el cierre del endpoint; `create_app()` es quien
decide cuándo se resuelve.
"""

from __future__ import annotations

from fastapi import APIRouter

from melora.media.artwork_profiles import ARTWORK_PROFILES
from melora.platform.config import HandshakeSettings

PRODUCT_ID = "melora"
API_VERSION = "v1"


def build_server_router(
    settings: HandshakeSettings, server_features: tuple[str, ...] = ()
) -> APIRouter:
    """Construye el router del handshake con la configuración ya resuelta.

    `server_features` también se resuelve una vez, al construir la aplicación (M21 §1.7).
    """
    router = APIRouter()

    @router.get("/api/v1/server", include_in_schema=False)
    async def handshake() -> dict[str, object]:
        body: dict[str, object] = {
            "product_id": PRODUCT_ID,
            "api_version": API_VERSION,
            "minimum_client_version": settings.minimum_client_version,
        }
        if settings.server_name:
            # Campo opcional del contrato (ADR-0011 §5): si no está
            # configurado se omite la clave entera, nunca se envía `null`
            # ni cadena vacía.
            body["server_name"] = settings.server_name
        body["authentication_required"] = True
        # Vacía significa "nada anunciado", no error (ADR-0011 §5, regla 3).
        body["server_features"] = list(server_features)
        # M27 §2.4: nombres opacos y lado mayor máximo; un cliente que no los
        # reciba (servidor antiguo) no pide imágenes.
        body["artwork_profiles"] = [
            {"name": name, "max_px": max_px} for name, max_px in ARTWORK_PROFILES
        ]
        return body

    return router
