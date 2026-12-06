"""El límite por IP con la cadena real: `ProxyHeadersMiddleware` de Uvicorn delante de `RateLimitMiddleware`.

El middleware de Uvicorn lo construye `uvicorn.Config` con los mismos argumentos que usa el
entrypoint, así que `scope["client"]` llega al limitador tal como llega en producción y no
fabricado a mano.
"""

from __future__ import annotations

import asyncio
from typing import Any

import uvicorn

from melora.entrypoints.api_entrypoint import _proxy_header_options
from melora.interfaces.http.rate_limit import RateLimitMiddleware, RateLimitRule
from melora.platform.config import parse_trusted_proxies

PROXY = ("172.18.0.2", 50000)
PATH = "/limited"
LIMIT = 2


async def _ok_app(scope: Any, receive: Any, send: Any) -> None:
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": b""})


def _build(raw_trusted_proxies: str) -> Any:
    limited = RateLimitMiddleware(_ok_app, rules=(RateLimitRule("GET", PATH, LIMIT),))
    config = uvicorn.Config(limited, **_proxy_header_options(parse_trusted_proxies(raw_trusted_proxies)))
    config.load()
    return config.loaded_app


def _get(app: Any, forwarded_for: str | None, client: tuple[str, int] = PROXY) -> int:
    headers = [] if forwarded_for is None else [(b"x-forwarded-for", forwarded_for.encode("latin1"))]
    scope = {
        "type": "http",
        "method": "GET",
        "path": PATH,
        "scheme": "http",
        "client": client,
        "headers": headers,
    }
    statuses: list[int] = []

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: dict[str, Any]) -> None:
        if message["type"] == "http.response.start":
            statuses.append(message["status"])

    asyncio.run(app(scope, receive, send))
    return statuses[0]


def _exhaust(app: Any, forwarded_for: str | None) -> list[int]:
    return [_get(app, forwarded_for) for _ in range(LIMIT + 1)]


def test_dos_ip_reales_distintas_tras_un_proxy_de_confianza_no_comparten_cupo() -> None:
    app = _build("172.18.0.0/16")

    assert _exhaust(app, "203.0.113.9") == [200, 200, 429]
    assert _get(app, "203.0.113.10") == 200


def test_sin_la_variable_las_dos_ip_comparten_el_cupo_de_la_ip_del_proxy() -> None:
    app = _build("")

    assert _exhaust(app, "203.0.113.9") == [200, 200, 429]
    assert _get(app, "203.0.113.10") == 429


def test_un_cliente_basura_no_lanza_y_cuenta_como_su_propio_cubo() -> None:
    app = _build("172.18.0.0/16")

    assert _exhaust(app, "not-an-ip") == [200, 200, 429]
    assert _get(app, "203.0.113.10") == 200


def test_un_cliente_basura_llega_al_limitador_sin_ser_una_ip() -> None:
    # Fija el límite documentado de Uvicorn: el elemento más a la derecha no confiable se
    # entrega tal cual, sea o no una IP; el limitador debe tolerarlo.
    seen: list[Any] = []

    async def spy(scope: Any, receive: Any, send: Any) -> None:
        seen.append(scope["client"][0])
        await _ok_app(scope, receive, send)

    limited = RateLimitMiddleware(spy, rules=(RateLimitRule("GET", PATH, LIMIT),))
    config = uvicorn.Config(limited, **_proxy_header_options(parse_trusted_proxies("172.18.0.0/16")))
    config.load()

    assert _get(config.loaded_app, "not-an-ip") == 200
    assert seen == ["not-an-ip"]
