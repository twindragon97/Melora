"""Traduce todo lo que FastAPI/Starlette generan solas a `problem+json` (ADR-0011 §2).

Sin este módulo, un 404 o 405 de enrutado, un 422 de validación de FastAPI o
una excepción no controlada salían con la forma por defecto de Starlette
(`{"detail": "..."}`, `application/json` liso). ADR-0011 §2 abre sin
excepciones ("en toda respuesta ≥ 400"), y un cliente que decide la UI por
`code` no puede hacerlo si la mitad de los errores no lo llevan.

También resuelve la fila de la matriz de compatibilidad de ADR-0011 §5 para
una mayor de API que el servidor no sirve: para Starlette, una petición a
`/api/v2/...` es un 404 de enrutado igual que cualquier otro. Aquí se
distingue por la forma del camino y se traduce a `api.version_unsupported`
con la mayor soportada en `detail`, en vez de un `not_found` genérico que no
le diría al cliente por qué.
"""

from __future__ import annotations

import logging
import re

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.requests import Request
from starlette.responses import Response

from melora.interfaces.http.problem_json import problem_response
from melora.interfaces.http.response_headers import REQUEST_ID_HEADER
from melora.interfaces.http.routes.server import API_VERSION

logger = logging.getLogger(__name__)

_API_VERSION_PREFIX_PATTERN = re.compile(r"^/api/v(?P<major>\d+)(?:/|$)")


def _request_id(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


def _requested_unsupported_api_major(path: str) -> str | None:
    """`"v2"` si `path` tiene forma `/api/v{n}/...` con `n` distinto de la
    mayor servida; `None` si coincide con la mayor servida o si `path` no
    tiene esa forma en absoluto (entonces es un 404 corriente).
    """
    match = _API_VERSION_PREFIX_PATTERN.match(path)
    if match is None:
        return None
    requested = f"v{match.group('major')}"
    return requested if requested != API_VERSION else None


async def _handle_http_exception(request: Request, exc: StarletteHTTPException) -> Response:
    if exc.status_code == 404:
        unsupported_major = _requested_unsupported_api_major(request.url.path)
        if unsupported_major is not None:
            return problem_response(
                status_code=404,
                title="Versión de API no soportada",
                code="api.version_unsupported",
                detail=(
                    f"Este servidor no sirve la API {unsupported_major}. "
                    f"La mayor soportada es {API_VERSION}."
                ),
                request_id=_request_id(request),
            )
        return problem_response(
            status_code=404,
            title="No encontrado",
            code="not_found",
            detail="El recurso solicitado no existe.",
            request_id=_request_id(request),
        )

    if exc.status_code == 405:
        return problem_response(
            status_code=405,
            title="Método no permitido",
            code="method_not_allowed",
            detail="El método HTTP usado no está permitido para esta ruta.",
            request_id=_request_id(request),
        )

    # Ningún endpoint de M2 levanta `HTTPException` con otro `status_code`
    # (no hay autenticación todavía). Esta rama es la red de seguridad para
    # que, si alguno lo hiciera más adelante, la respuesta siga saliendo en
    # `problem+json` en vez de colarse con la forma por defecto de Starlette.
    detail = exc.detail if isinstance(exc.detail, str) else "Error de petición."
    return problem_response(
        status_code=exc.status_code,
        title=detail,
        code="http_error",
        detail=detail,
        request_id=_request_id(request),
    )


async def _handle_validation_error(request: Request, exc: RequestValidationError) -> Response:
    errors = [
        {"field": ".".join(str(part) for part in error["loc"][1:]), "code": error["type"]}
        for error in exc.errors()
    ]
    return problem_response(
        status_code=422,
        title="Datos inválidos",
        code="validation_error",
        detail="Los datos enviados no son válidos.",
        request_id=_request_id(request),
        extra={"errors": errors},
    )


async def _handle_unexpected_exception(request: Request, exc: Exception) -> Response:
    # El tipo y la traza se registran en el log del servidor junto al
    # `request_id`; el cuerpo de la respuesta nunca los lleva
    # (`.claude/rules/security.md`): podrían contener rutas de fichero,
    # fragmentos de consulta o cualquier otro detalle interno.
    logger.exception(
        "Excepción no controlada sirviendo %s %s (request_id=%s)",
        request.method,
        request.url.path,
        _request_id(request),
    )
    response = problem_response(
        status_code=500,
        title="Error interno",
        code="internal_error",
        detail=(
            "Ha ocurrido un error inesperado. Consulta los registros del "
            "servidor con el request_id indicado."
        ),
        request_id=_request_id(request),
    )
    # `Exception` (a diferencia de `StarletteHTTPException` y
    # `RequestValidationError`) no la maneja `ExceptionMiddleware`: Starlette
    # la separa como el `error_handler` de `ServerErrorMiddleware`, que
    # `Starlette.build_middleware_stack()` coloca **por fuera** de toda la
    # pila de middlewares de usuario (`response_headers.py` incluido). La
    # respuesta que devuelve este manejador se envía por el `send` original
    # de `ServerErrorMiddleware`, nunca por el `send_with_base_headers` de
    # `ResponseHeadersMiddleware` -- verificado con
    # `test_unhandled_exception_carries_the_base_headers` en
    # `tests/integration/test_error_handling.py`, que fallaba sin esto
    # (revisión de seguridad y de código de M2, A4). Por eso este único
    # manejador replica aquí, a mano, las dos cabeceras base que todo el
    # resto de respuestas recibe gratis de ese middleware: es justo el caso
    # donde más falta hace `X-Request-Id` para correlacionar con el log.
    request_id = _request_id(request)
    if request_id:
        response.headers[REQUEST_ID_HEADER] = request_id
    response.headers.setdefault("Cache-Control", "private")
    return response


def install_error_handlers(app: FastAPI) -> None:
    """Registra los manejadores que hacen que toda respuesta >= 400 sea `problem+json`.

    `StarletteHTTPException` cubre los 404/405 que genera el enrutado de
    Starlette (y cualquier `HTTPException` explícita futura);
    `RequestValidationError` cubre el 422 de validación de FastAPI;
    `Exception` es la red de seguridad para lo no controlado (500) —
    Starlette la trata aparte, como `error_handler` de `ServerErrorMiddleware`,
    no como una entrada más de `ExceptionMiddleware`, así que no compite con
    las otras dos por la misma excepción.
    """
    app.add_exception_handler(StarletteHTTPException, _handle_http_exception)
    app.add_exception_handler(RequestValidationError, _handle_validation_error)
    app.add_exception_handler(Exception, _handle_unexpected_exception)
