"""`require_session`: la dependencia de sesión (M4 §3.1).

Único módulo del servidor que lee la cabecera `Authorization`. Toda ruta
autenticada la declara como dependencia de FastAPI -- `AT-6`
(`session_enforcement.py`) recorre `app.routes` ya construido y falla la
build si una ruta que no está en `public_endpoints.py` no la tiene en su
árbol de dependencias real.

La validación de negocio (la consulta, los seis rechazos de §3.2, el
estrangulamiento de `last_seen_at`) vive en `identity/session_validation.py`,
que no importa nada de FastAPI: este módulo solo traduce su resultado a un
`401`/`503` concreto (a través de las excepciones de más abajo, que
`error_handlers.py` convierte en `problem+json`) o deja pasar la petición.
"""

from __future__ import annotations

from fastapi import BackgroundTasks, Header, Request

from melora.identity.session_validation import (
    TOKEN_MISSING,
    AuthenticatedSession,
    SessionRejected,
    SessionValidator,
)
from melora.platform.errors import DatabaseUnavailableError

_BEARER_PREFIX = "Bearer "


class SessionAuthenticationError(Exception):
    """Un `401` concreto de §3.2. `error_handlers.py` lo traduce a `problem+json`.

    `code` es uno de `auth.token_missing`, `auth.token_invalid`,
    `auth.token_expired` o `auth.session_revoked` (`identity/session_validation.py`).
    """

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


class SessionValidationUnavailableError(Exception):
    """La base de datos no respondió al validar la sesión.

    Se traduce a `503`, nunca a `401`: decir que un token es inválido cuando
    en realidad no se pudo comprobar sería mentir sobre la credencial, igual
    que ya evita `identity/login.py` para el login (M3 §3.3).
    """


def _extract_bearer_token(authorization: str | None) -> str:
    """§3.2, primer rechazo: cabecera ausente o sin forma `Bearer <token>`."""
    if not authorization or not authorization.startswith(_BEARER_PREFIX):
        raise SessionAuthenticationError(TOKEN_MISSING)
    token = authorization[len(_BEARER_PREFIX) :].strip()
    if not token:
        raise SessionAuthenticationError(TOKEN_MISSING)
    return token


async def _touch_last_seen_in_background(validator: SessionValidator, session_id: object) -> None:
    await validator.touch_last_seen(session_id)  # type: ignore[arg-type]


async def require_session(
    request: Request,
    background_tasks: BackgroundTasks,
    authorization: str | None = Header(default=None),
) -> AuthenticatedSession:
    """La única pregunta que M4 autoriza responder (§1.1): ¿quién es el
    portador de este token y su sesión sigue viva? Nunca decide un permiso.

    El validador vive en `request.app.state.session_validator`, resuelto una
    sola vez al construir la aplicación (`app.py`, mismo patrón que
    `login_service`): esta función es un único objeto reutilizable en todas
    las rutas y todas las apps, lo que permite a `AT-6` identificarlo por
    identidad en el árbol de dependencias, no por una cadena de texto.
    """
    token = _extract_bearer_token(authorization)
    validator: SessionValidator = request.app.state.session_validator

    try:
        result = await validator.validate(token)
    except DatabaseUnavailableError as exc:
        raise SessionValidationUnavailableError from exc

    if isinstance(result, SessionRejected):
        raise SessionAuthenticationError(result.code)

    # §3.4: se lanza después de responder, sin bloquear la respuesta.
    # `BackgroundTasks` es justo eso en FastAPI: se ejecuta tras enviar el
    # cuerpo de la respuesta, dentro del mismo ciclo ASGI.
    background_tasks.add_task(_touch_last_seen_in_background, validator, result.session_id)
    return result
