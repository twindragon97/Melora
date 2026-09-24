"""`application/problem+json` (RFC 9457): forma común de error de ADR-0011 §2.

Toda respuesta con estado >= 400 que sale de `interfaces/http/` usa esta
forma. `code` es el contrato que lee el cliente y decide la UI a partir de
él; `detail` es texto neutro de diagnóstico para logs, nunca para mostrar
tal cual, y nunca lleva secretos (`.claude/rules/security.md`).
"""

from __future__ import annotations

from starlette.responses import JSONResponse

PROBLEM_MEDIA_TYPE = "application/problem+json"


def problem_response(
    *,
    status_code: int,
    title: str,
    code: str,
    detail: str,
    request_id: str | None,
    retry_after_s: float | int | None = None,
    extra: dict[str, object] | None = None,
) -> JSONResponse:
    """Construye una respuesta `problem+json` con la forma de ADR-0011 §2.

    `retry_after_s` es parte fija del contrato (siempre presente, `null`
    cuando no aplica); solo el `429` de `rate_limit.py` lo rellena hoy,
    porque es su caso natural, pero el campo existe en toda respuesta para
    que un cliente que lo lea no dependa de qué `code` llegó.

    `extra` añade campos adicionales del error concreto (por ejemplo,
    `minimum_client_version` en `client.too_old`); nunca sobrescribe las
    claves fijas del contrato.
    """
    body: dict[str, object] = {
        "type": "about:blank",
        "title": title,
        "status": status_code,
        "detail": detail,
        "code": code,
        "request_id": request_id,
        "retry_after_s": retry_after_s,
    }
    for key, value in (extra or {}).items():
        body.setdefault(key, value)
    return JSONResponse(status_code=status_code, content=body, media_type=PROBLEM_MEDIA_TYPE)
