"""`GET /reset` (M24a-4 S4): página pública para quien abre el enlace de reset sin tener la app.

El enlace es `https://servidor/reset#CÓDIGO`. El código va en el **fragmento**, que el
navegador no envía: el servidor nunca lo ve, ni en la ruta, ni en la query, ni en un
registro. Por eso la ruta no recibe parámetros, **no consulta la base** (no recibe
engine) y no tiene efectos.

La página lleva un único `<script>` inline que lee `location.hash`, pinta el código en
grupos de cuatro con `textContent` y borra el fragmento con `history.replaceState`. No
usa la red. La CSP permite solo ese script, por hash: el hash se calcula aquí, una vez,
desde la constante `_SCRIPT`, así que cambiar el script sin recalcularlo es imposible.

`/reset/<lo que sea>` **no es una ruta**: lo contesta el 404 genérico del enrutador, que
no repite el valor. Si alguien pone el código en la ruta en vez de en el fragmento, no se
queda en claro en los registros (`platform.logging` redacta `/reset/…`).
"""

from __future__ import annotations

import base64
import hashlib

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, Response

from melora.identity.redeem_code import CODE_ALPHABET, CODE_LENGTH
from melora.interfaces.http.problem_json import problem_response
from melora.interfaces.http.rate_limit import RETRY_AFTER_HEADER, client_rate_limit_key
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
from melora.interfaces.http.routes.auth import _request_id

RESET_PAGE_RATE_LIMIT_PER_MINUTE = 30

# Misma normalización que `redeem_code.normalize_code`: mayúsculas, sin guiones ni
# espacios, O -> 0, I/L -> 1; vale si quedan 26 caracteres del alfabeto Crockford.
_SCRIPT = (
    "(function(){"
    f"var alphabet='{CODE_ALPHABET}';"
    "var code=location.hash.replace(/^#/,'').toUpperCase()"
    ".replace(/[\\s-]/g,'').replace(/O/g,'0').replace(/[IL]/g,'1');"
    f"var valid=code.length==={CODE_LENGTH};"
    "for(var i=0;valid&&i<code.length;i++){if(alphabet.indexOf(code.charAt(i))<0){valid=false;}}"
    "if(valid){"
    "var groups=[];"
    "for(var j=0;j<code.length;j+=4){groups.push(code.slice(j,j+4));}"
    "document.getElementById('code').textContent=groups.join('-');"
    "document.getElementById('code-row').hidden=false;"
    "document.getElementById('step-generic').hidden=true;"
    "document.getElementById('step-code').hidden=false;"
    "}"
    "history.replaceState(null,'','/reset');"
    "})();"
)
_SCRIPT_HASH = base64.b64encode(hashlib.sha256(_SCRIPT.encode("utf-8")).digest()).decode("ascii")

_CONTENT_SECURITY_POLICY = (
    f"default-src 'none'; script-src 'sha256-{_SCRIPT_HASH}'; style-src 'unsafe-inline'; "
    "frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
)
_PAGE_HEADERS = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": _CONTENT_SECURITY_POLICY,
}

_STYLE = """
*{box-sizing:border-box}
body{margin:0;min-height:100vh;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:20px;padding:32px 18px;background:radial-gradient(700px 400px at 20% -10%,rgba(46,123,255,.16),transparent 60%),radial-gradient(600px 400px at 90% 0%,rgba(255,45,135,.11),transparent 62%),#07080F;color:#F3F4FA;font:500 14px/1.5 system-ui,sans-serif;text-align:center}
.logo{display:block;width:48px;height:48px;border-radius:14px;background:linear-gradient(140deg,#00C2FF,#8B3DFF 55%,#FF2D87)}
h1{margin:0;font-size:26px}
.card{width:100%;max-width:440px;border-radius:18px;background:#131524;border:1px solid rgba(255,255,255,.07);padding:20px;text-align:left}
.label{display:block;margin-bottom:3px;font:700 10px sans-serif;letter-spacing:1.2px;text-transform:uppercase;color:#8E93AE}
.value{display:block;font:600 15px ui-monospace,Consolas,monospace;color:#7FB0FF;overflow-wrap:anywhere}
.steps{margin:0;padding:0;list-style:none;display:flex;flex-direction:column;gap:10px;width:100%;max-width:440px;text-align:left}
.steps li{color:#B7BBD0}
noscript{display:block;width:100%;max-width:440px;color:#B7BBD0;text-align:left}
"""

_PAGE = (
    '<!doctype html><html lang="en"><head><meta charset="utf-8">'
    '<meta name="viewport" content="width=device-width,initial-scale=1">'
    '<meta name="robots" content="noindex">'
    f"<title>Reset your Melora password</title><style>{_STYLE}</style></head><body>"
    '<span class="logo"></span>'
    "<h1>Reset your Melora password</h1>"
    '<div class="card" id="code-row" hidden>'
    '<span class="label">Reset code</span><span class="value" id="code"></span></div>'
    "<noscript>This page needs JavaScript to show your code. Your link ends in #, and "
    "the code is what comes after #: copy it, or copy the whole link.</noscript>"
    '<ol class="steps">'
    "<li>1. Install or open the Melora app.</li>"
    '<li>2. On the sign-in screen, choose "Reset password".</li>'
    '<li id="step-generic">3. Paste the code, or the whole link, when the app asks for it.</li>'
    '<li id="step-code" hidden>3. Paste the code above, or the whole link, when the app asks for it.</li>'
    "<li>4. Choose a new password.</li>"
    f"</ol><script>{_SCRIPT}</script></body></html>"
)


def build_reset_page_router(rate_limiter: RefreshSessionRateLimiter) -> APIRouter:
    router = APIRouter()

    @router.get("/reset", include_in_schema=False)
    async def reset_page(request: Request) -> Response:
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
        return HTMLResponse(_PAGE, headers=_PAGE_HEADERS)

    return router
