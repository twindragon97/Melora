"""Cabeceras base presentes en toda respuesta (ADR-0011 §2.2), no solo en el handshake.

`X-Request-Id` y `Cache-Control: private` se agrupan en un solo middleware
porque las dos son "valores por defecto de toda respuesta" del mismo párrafo
del contrato, no dos responsabilidades separadas.

**Excepción por prefijo:** bajo `_NO_STORE_PREFIXES` la respuesta va siempre
`Cache-Control: no-store`, sobrescribiendo lo que fije la ruta; fuera de esos
prefijos `private` es solo un valor por defecto y se conserva el de la ruta.

**`X-Request-Id` lo genera siempre el servidor** (revisión de seguridad de
M2, A5). Antes se reutilizaba el valor entrante si pasaba `_is_acceptable`
—sin inyección de cabecera ni de log, pero sin garantía de unicidad tampoco:
quien llama elige el identificador que correlaciona sus propias peticiones
con el log, y nada le impedía repetir el mismo valor en miles de peticiones
distintas, momento en el que deja de identificar una petición. Un valor
entrante aceptable se registra aparte, en `scope["state"]["client_request_id"]`
y en el log, pero nunca sustituye al generado por el servidor.
`docs/specifications/m2-handshake.md` §2.2 decía lo contrario; se corrigió
ahí, no aquí.

Este middleware se añade **último** en `app.py` (`add_middleware` antepone
cada llamada: la última añadida queda más externa), de forma deliberada:
tiene que envolver también las respuestas `429`/`426`/`4xx` que generan
`rate_limit.py`, `client_version_gate.py` y los manejadores de
`StarletteHTTPException`/`RequestValidationError` de `error_handlers.py`, y
`scope["state"]["request_id"]` tiene que existir ya cuando esos construyan
su cuerpo `problem+json`.

**El `500` de una excepción no controlada es la excepción a esa regla**
(revisión de seguridad y de código de M2, A4): Starlette trata el manejador
de `Exception` a secas como el `error_handler` de `ServerErrorMiddleware`,
que queda **por fuera** de toda esta pila de middlewares de usuario, así que
su respuesta nunca pasa por `send_with_base_headers`. Este middleware no
puede arreglar eso desde aquí -- no hay forma de envolver algo que está por
fuera de uno mismo --, así que `error_handlers.py:_handle_unexpected_exception`
replica a mano las dos cabeceras de este módulo para ese único caso.

**ASGI puro, no `BaseHTTPMiddleware`**, igual que `rate_limit.py` y
`client_version_gate.py`: con tres `BaseHTTPMiddleware` anidados, una
excepción no controlada en una ruta llega a `ServerErrorMiddleware`
envuelta en un `ExceptionGroup` de `anyio` (cada capa de
`BaseHTTPMiddleware` usa su propio grupo de tareas para poder transmitir el
cuerpo) y se escapa sin pasar por el manejador de 500 de
`error_handlers.py` — verificado con la prueba de
`tests/integration/test_error_handling.py` que ejercita justo ese camino.
El middleware ASGI puro no tiene ese problema porque no envuelve la llamada
interior en un grupo de tareas.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

logger = logging.getLogger(__name__)

REQUEST_ID_HEADER = "X-Request-Id"

# Límite defensivo: un `X-Request-Id` entrante desmesurado no aporta nada a
# la correlación y no debe reflejarse tal cual en la respuesta.
_MAX_ACCEPTABLE_LENGTH = 200


# Rutas cuyas respuestas, éxito o error, van `no-store` (M24c §0.3). Las dependencias
# y el enrutado rechazan antes de llegar al handler de la ruta, así que la cabecera
# solo puede decidirse aquí. No se generaliza a todas las rutas: el `private` del
# resto tiene pruebas que lo comprueban. M24b §0.2 añade el estado de administración
# (`storage`, `security-journal`, `lastfm-cache`: ninguna prueba fija su `private`) y
# las estadísticas del servidor, que son del instante de la consulta.
_NO_STORE_PREFIXES = (
    "/api/v1/admin/providers",
    "/api/v1/admin/downloads/",
    "/api/v1/admin/catalog/",
    "/api/v1/admin/status/",
    "/api/v1/server/stats",
)


def cache_control_for_path(path: str) -> str:
    """`no-store` bajo `_NO_STORE_PREFIXES`; `private` en el resto."""
    if path.startswith(_NO_STORE_PREFIXES):
        return "no-store"
    return "private"


def _is_acceptable(candidate: str) -> bool:
    """Vacío, de más de 200 caracteres, o con control/espacio: no aceptable.

    Excluir controles y espacios no es solo higiene: un valor con salto de
    línea reflejado en la respuesta sería una inyección de cabecera.
    """
    if not candidate or len(candidate) > _MAX_ACCEPTABLE_LENGTH:
        return False
    return all(33 <= ord(character) < 127 for character in candidate)


class ResponseHeadersMiddleware:
    """Genera siempre `X-Request-Id` y fija `Cache-Control: private` por defecto.

    Excepción: bajo `_NO_STORE_PREFIXES` fija `no-store` y sobrescribe el de la ruta.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        # El servidor genera siempre su propio `X-Request-Id` (A5): quien
        # llama no elige el identificador que correlaciona su petición con
        # el log. Un valor entrante aceptable se guarda aparte, nunca
        # sustituye al generado aquí.
        incoming = Headers(scope=scope).get(REQUEST_ID_HEADER, "").strip()
        request_id = str(uuid.uuid4())
        # `scope["state"]` es el diccionario que respalda `Request.state`
        # (Starlette lo lee con `scope.setdefault("state", {})`): escribirlo
        # aquí, antes de llamar al resto de la pila, es lo que hace que
        # `request.state.request_id` exista ya para `rate_limit.py`,
        # `client_version_gate.py` y `error_handlers.py`.
        state: dict[str, Any] = scope.setdefault("state", {})
        state["request_id"] = request_id
        if _is_acceptable(incoming):
            state["client_request_id"] = incoming
            logger.info(
                "client_request_id=%s correlacionado con request_id=%s",
                incoming,
                request_id,
            )

        async def send_with_base_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers[REQUEST_ID_HEADER] = request_id
                cache_control = cache_control_for_path(scope.get("path", ""))
                if cache_control == "no-store":
                    headers["Cache-Control"] = cache_control
                else:
                    headers.setdefault("Cache-Control", cache_control)
            await send(message)

        await self.app(scope, receive, send_with_base_headers)
