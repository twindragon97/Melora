"""`GET /invite/{code}` (M24a-3 S7): página pública de un enlace de invitación.

Es para quien abre el enlace sin tener la app. **No consulta la base ni tiene
efectos** (no recibe engine): no distingue un código válido de uno inválido, así
que no sirve de oráculo. Un código que no tiene la forma de uno nuestro no se
repite en la página; se muestra la variante genérica.

La dirección del servidor es `MELORA_PUBLIC_URL` si el operador la fijó. Si no,
el `Host` de la petición, solo si tiene sintaxis de host segura
(`identity.link_base.is_valid_link_host`); nunca se almacena. Todo lo que se
pinta pasa por `html.escape`.

Sin JavaScript: la maqueta (W1/W2) pinta botones «Copy» que aquí no existen.
El código y la dirección van en texto seleccionable.

La ruta se redacta en todos los registros (`platform.logging`).
"""

from __future__ import annotations

from collections.abc import Callable
from html import escape

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, Response

from melora.identity.link_base import is_valid_link_host
from melora.identity.redeem_code import format_code, normalize_code
from melora.interfaces.http.problem_json import problem_response
from melora.interfaces.http.rate_limit import RETRY_AFTER_HEADER, client_rate_limit_key
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
from melora.interfaces.http.routes.auth import _request_id

INVITE_PAGE_RATE_LIMIT_PER_MINUTE = 30

_CONTENT_SECURITY_POLICY = (
    "default-src 'none'; style-src 'unsafe-inline'; img-src data:; base-uri 'none'; "
    "form-action 'none'; frame-ancestors 'none'"
)
_PAGE_HEADERS = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": _CONTENT_SECURITY_POLICY,
}
_GENERIC_ADDRESS_TEXT = "the address of this link"

_STYLE = """
*{box-sizing:border-box}
body{margin:0;min-height:100vh;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:20px;padding:32px 18px;background:radial-gradient(700px 400px at 20% -10%,rgba(46,123,255,.16),transparent 60%),radial-gradient(600px 400px at 90% 0%,rgba(255,45,135,.11),transparent 62%),#07080F;color:#F3F4FA;font:500 14px/1.5 system-ui,sans-serif;text-align:center}
.logo{display:block;width:48px;height:48px;border-radius:14px;background:linear-gradient(140deg,#00C2FF,#8B3DFF 55%,#FF2D87)}
h1{margin:0;font-size:26px}
.card{width:100%;max-width:440px;border-radius:18px;background:#131524;border:1px solid rgba(255,255,255,.07);padding:20px;display:flex;flex-direction:column;gap:14px;text-align:left}
.label{display:block;margin-bottom:3px;font:700 10px sans-serif;letter-spacing:1.2px;text-transform:uppercase;color:#8E93AE}
.value{display:block;font:600 15px ui-monospace,Consolas,monospace;color:#7FB0FF;overflow-wrap:anywhere}
.steps{margin:0;padding:0;list-style:none;display:flex;flex-direction:column;gap:10px;width:100%;max-width:440px;text-align:left}
.steps li{display:flex;gap:12px;align-items:flex-start;color:#B7BBD0}
.steps i{flex:none;width:24px;height:24px;border-radius:50%;background:rgba(46,123,255,.2);color:#7FB0FF;font:800 12px/24px sans-serif;text-align:center;font-style:normal}
.steps b{color:#F3F4FA;overflow-wrap:anywhere}
"""


def _display_address(public_url: str | None, host_header: str | None) -> str | None:
    if public_url:
        return public_url
    if host_header and is_valid_link_host(host_header):
        return host_header
    return None


def render_invite_page(*, code: str, public_url: str | None, host_header: str | None) -> str:
    normalized = normalize_code(code)
    address = _display_address(public_url, host_header)
    address_text = escape(address) if address else _GENERIC_ADDRESS_TEXT
    # La fila de la dirección se pinta siempre; sin dirección usable, con el texto genérico.
    rows = [f'<div><span class="label">Server</span><span class="value">{address_text}</span></div>']
    if normalized is not None:
        rows.append(
            f'<div><span class="label">Invite code</span>'
            f'<span class="value">{escape(format_code(normalized))}</span></div>'
        )
        paste_step = "Paste the code when the app asks for it."
    else:
        paste_step = "Paste the invite code when the app asks for it."
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<meta name="robots" content="noindex">'
        f"<title>Melora invitation</title><style>{_STYLE}</style></head><body>"
        '<span class="logo"></span>'
        "<h1>You have been invited to Melora</h1>"
        f'<div class="card">{"".join(rows)}</div>'
        '<ol class="steps">'
        "<li><i>1</i><span>Install the Melora app.</span></li>"
        f"<li><i>2</i><span>Add this server: <b>{address_text}</b></span></li>"
        f"<li><i>3</i><span>{paste_step}</span></li>"
        "</ol></body></html>"
    )


def build_invite_page_router(
    public_url: Callable[[], str | None], rate_limiter: RefreshSessionRateLimiter
) -> APIRouter:
    """`public_url` es `load_public_url` (se lee en cada petición)."""
    router = APIRouter()

    @router.get("/invite/{code}", include_in_schema=False)
    async def invite_page(code: str, request: Request) -> Response:
        allowed, retry_after = rate_limiter.hit(client_rate_limit_key(request.scope))
        if not allowed:
            response = problem_response(
                status_code=429,
                title="Demasiadas peticiones",
                code="rate_limited",
                detail="Demasiadas peticiones desde esta dirección.",
                request_id=_request_id(request),
                retry_after_s=retry_after,
            )
            response.headers[RETRY_AFTER_HEADER] = str(retry_after)
            response.headers["Cache-Control"] = "no-store"
            return response
        body = render_invite_page(
            code=code, public_url=public_url(), host_header=request.headers.get("host")
        )
        return HTMLResponse(body, headers=_PAGE_HEADERS)

    return router
