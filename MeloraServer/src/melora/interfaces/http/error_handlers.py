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
con la mayor soportada en `detail`, en vez de un `api.route_not_found`
genérico que no le diría al cliente por qué.

`api.route_not_found` es el otro código de esta rama, para una ruta que
Starlette no pudo encajar por ningún motivo que no sea una mayor no servida.
No comparte código con el `not_found` de dominio (un recurso que la ruta sí
sirve pero cuyo dato no existe, p. ej. una pista): son fallos de naturaleza
distinta -- uno es de despliegue/enrutado, el otro es de dato -- y un
cliente que decide la UI por `code` necesita distinguirlos.
"""

from __future__ import annotations

import logging
import re

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.requests import Request
from starlette.responses import Response

from melora.interfaces.http.authorization import (
    PermissionCheckUnavailableError,
    PermissionDeniedError,
)
from melora.interfaces.http.authentication import (
    SessionAuthenticationError,
    SessionValidationUnavailableError,
)
from melora.interfaces.http.problem_json import problem_response
from melora.interfaces.http.recent_reauth import REAUTH_REQUIRED, RecentReauthRequiredError
from melora.interfaces.http.rate_limit import RETRY_AFTER_HEADER
from melora.interfaces.http.response_headers import REQUEST_ID_HEADER
from melora.interfaces.http.routes.server import API_VERSION
from melora.platform.logging import redact_external_page_path
from melora.realtime.stream_registry import RETRY_AFTER_SECONDS, EventStreamUnavailableError

logger = logging.getLogger(__name__)

# M4 §3.3: igual que el login (M3 §3.3), un fallo de base de datos al
# validar la sesión es `503`, nunca un veredicto sobre la credencial.
_SESSION_VALIDATION_UNAVAILABLE_RETRY_AFTER_SECONDS = 5

_API_VERSION_PREFIX_PATTERN = re.compile(r"^/api/v(?P<major>\d+)(?:/|$)")

# Texto fijo por código de estado para la red de seguridad de
# `HTTPException` (A7): el mensaje de `exc.detail` nunca llega al cuerpo de
# la respuesta, solo al log. Cubre los códigos que un endpoint de dominio
# levantaría de forma más probable (autenticación/autorización llegan en
# milestones posteriores); cualquier otro cae en `_DEFAULT_HTTP_EXCEPTION_MESSAGE`.
_GENERIC_HTTP_EXCEPTION_MESSAGES: dict[int, tuple[str, str]] = {
    400: ("Solicitud incorrecta", "La petición no es válida."),
    401: ("No autenticado", "Se requiere autenticación para acceder a este recurso."),
    403: ("Prohibido", "No tienes permiso para acceder a este recurso."),
    409: ("Conflicto", "La petición entra en conflicto con el estado actual del recurso."),
    500: ("Error interno", "Ha ocurrido un error inesperado."),
}
_DEFAULT_HTTP_EXCEPTION_MESSAGE: tuple[str, str] = (
    "Error de petición",
    "No se pudo procesar la petición.",
)


def _generic_http_exception_message(status_code: int) -> tuple[str, str]:
    return _GENERIC_HTTP_EXCEPTION_MESSAGES.get(status_code, _DEFAULT_HTTP_EXCEPTION_MESSAGE)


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
        # Esta rama es la ruta que Starlette no pudo encajar con ningún
        # endpoint: un problema de enrutado/despliegue (ruta borrada,
        # renombrada o -- como pasó hoy -- un contenedor con una imagen
        # vieja que todavía no tiene la ruta). `not_found` lo usan los
        # endpoints de dominio para un recurso que sí existe como ruta pero
        # cuyo dato no está (p. ej. `ensure_playable_error_response`); si
        # este caso compartiera ese código, el cliente no podría distinguir
        # "esa pista no existe" de "este servidor ni siquiera sirve esa
        # ruta todavía", que es justo la confusión que hizo perder tiempo
        # buscando en el sitio equivocado un fallo de despliegue.
        return problem_response(
            status_code=404,
            title="Ruta no encontrada",
            code="api.route_not_found",
            detail=(
                "Esta ruta no existe en este servidor. Puede ser una URL "
                "incorrecta o una versión de servidor desactualizada."
            ),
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
    #
    # `title`/`detail` son texto fijo por código de estado (revisión de
    # código de M2, A7): antes se hacía `title=detail` con `exc.detail` sin
    # filtrar, así que el primer `HTTPException(500, f"...{secreto}...")` de
    # M3 habría publicado ese mensaje entero, contra ADR-0011 §2 ("nunca
    # secretos en `title`, `detail` ni `errors`). El mensaje original solo va
    # al log, junto al `request_id` para poder correlacionarlo.
    logger.info(
        "HTTPException genérica status=%s detail=%r (request_id=%s)",
        exc.status_code,
        exc.detail,
        _request_id(request),
    )
    title, detail = _generic_http_exception_message(exc.status_code)
    return problem_response(
        status_code=exc.status_code,
        title=title,
        code="http_error",
        detail=detail,
        request_id=_request_id(request),
    )


_ADMIN_DOWNLOADS_PREFIX = "/api/v1/admin/downloads/"


def _no_store_under_admin_downloads(request: Request, response: Response) -> Response:
    """M24c §0.3: las respuestas de la cola admin, también las de error, van `no-store`.

    Las rechazan dependencias (permiso, validación) antes de llegar al handler de
    la ruta, así que la cabecera solo puede ponerse aquí.
    """
    if request.url.path.startswith(_ADMIN_DOWNLOADS_PREFIX):
        response.headers["Cache-Control"] = "no-store"
    return response


async def _handle_validation_error(request: Request, exc: RequestValidationError) -> Response:
    errors = [
        {"field": ".".join(str(part) for part in error["loc"][1:]), "code": error["type"]}
        for error in exc.errors()
    ]
    return _no_store_under_admin_downloads(
        request,
        problem_response(
            status_code=422,
            title="Datos inválidos",
            code="validation_error",
            detail="Los datos enviados no son válidos.",
            request_id=_request_id(request),
            extra={"errors": errors},
        ),
    )


async def _handle_session_authentication_error(
    request: Request, exc: SessionAuthenticationError
) -> Response:
    """M4 §3.2: los seis rechazos de `require_session`, traducidos a `401`.

    `detail` es texto neutro: `exc.code` ya es el contrato (ADR-0011 §2) que
    distingue token ausente, inválido, caducado o sesión terminada; no hay
    nada más que decir sin arriesgar divulgación (§3.2, por qué los tres
    motivos de "sesión terminada" comparten un único `code`).
    """
    return problem_response(
        status_code=401,
        title="No autenticado",
        code=exc.code,
        detail="La sesión no es válida o ha terminado.",
        request_id=_request_id(request),
    )


async def _handle_permission_check_unavailable(
    request: Request, exc: PermissionCheckUnavailableError
) -> Response:
    """No se pudo **decidir**, que no es lo mismo que denegar.

    Un `500` aquí sería mentirle al cliente sobre la naturaleza del fallo y
    sugerirle que el problema es suyo. Mismo trato que la indisponibilidad
    en la validación de sesión.
    """
    logger.error(
        "authz: base de datos no disponible (request_id=%s)", _request_id(request)
    )
    return problem_response(
        status_code=503,
        title="Servicio no disponible",
        code="unavailable",
        detail=(
            "No se pudo completar la operación: la base de datos no está "
            "disponible."
        ),
        request_id=_request_id(request),
    )


async def _handle_permission_denied(
    request: Request, exc: PermissionDeniedError
) -> Response:
    """M5 §5: autenticado, pero sin el permiso que la ruta exige.

    El `403` **no dice qué permiso falta**. ADR-0006 §2 exige que una
    denegación no revele de más, y enumerarle a quien no puede ver algo el
    permiso exacto que le falta es dibujarle el mapa de la instancia: qué
    existe, cómo se llama y qué tendría que conseguir. El permiso sí va al
    log, con el `request_id`, que es donde lo necesita el operador.
    """
    logger.warning(
        "authz.denied permiso=%s request_id=%s",
        exc.permission.value,
        _request_id(request),
    )
    return _no_store_under_admin_downloads(
        request,
        problem_response(
            status_code=403,
            title="Prohibido",
            code="auth.permission_denied",
            detail="Tu cuenta no puede hacer esto.",
            request_id=_request_id(request),
        ),
    )


async def _handle_recent_reauth_required(
    request: Request, exc: RecentReauthRequiredError
) -> Response:
    """ADR-0006 §8: la sesión y el permiso valen, pero la contraseña no es reciente.

    El cliente debe pedirla otra vez (`POST /auth/reauth`) **sin** cerrar la
    sesión, por eso no es `401` ni comparte `code` con `auth.permission_denied`.
    El texto no dice cuánto hace de la última reautenticación ni el límite.
    """
    return problem_response(
        status_code=403,
        title="Reautenticación necesaria",
        code=REAUTH_REQUIRED,
        detail="Esta operación exige confirmar tu contraseña de nuevo.",
        request_id=_request_id(request),
    )


async def _handle_session_validation_unavailable(
    request: Request, exc: SessionValidationUnavailableError
) -> Response:
    logger.error(
        "auth.require_session: base de datos no disponible (request_id=%s)",
        _request_id(request),
    )
    response = problem_response(
        status_code=503,
        title="Servicio no disponible",
        code="unavailable",
        detail="No se pudo validar la sesión: la base de datos no está disponible.",
        request_id=_request_id(request),
        retry_after_s=_SESSION_VALIDATION_UNAVAILABLE_RETRY_AFTER_SECONDS,
    )
    response.headers[RETRY_AFTER_HEADER] = str(_SESSION_VALIDATION_UNAVAILABLE_RETRY_AFTER_SECONDS)
    return response


async def _handle_event_stream_unavailable(
    request: Request, exc: EventStreamUnavailableError
) -> Response:
    logger.info("events: sin stream que dar (%s)", exc)
    response = problem_response(
        status_code=503,
        title="Servicio no disponible",
        code="unavailable",
        detail="No hay un stream de eventos disponible ahora mismo.",
        request_id=_request_id(request),
        retry_after_s=RETRY_AFTER_SECONDS,
    )
    response.headers[RETRY_AFTER_HEADER] = str(RETRY_AFTER_SECONDS)
    return response


async def _handle_unexpected_exception(request: Request, exc: Exception) -> Response:
    # El tipo y la traza se registran en el log del servidor junto al
    # `request_id`; el cuerpo de la respuesta nunca los lleva
    # (`.claude/rules/security.md`): podrían contener rutas de fichero,
    # fragmentos de consulta o cualquier otro detalle interno.
    logger.exception(
        "Excepción no controlada sirviendo %s %s (request_id=%s)",
        request.method,
        redact_external_page_path(request.url.path),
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
    app.add_exception_handler(SessionAuthenticationError, _handle_session_authentication_error)
    app.add_exception_handler(PermissionDeniedError, _handle_permission_denied)
    app.add_exception_handler(RecentReauthRequiredError, _handle_recent_reauth_required)
    app.add_exception_handler(
        PermissionCheckUnavailableError, _handle_permission_check_unavailable
    )
    app.add_exception_handler(
        SessionValidationUnavailableError, _handle_session_validation_unavailable
    )
    app.add_exception_handler(EventStreamUnavailableError, _handle_event_stream_unavailable)
    app.add_exception_handler(Exception, _handle_unexpected_exception)
