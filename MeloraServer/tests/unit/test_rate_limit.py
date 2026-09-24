"""`RateLimitMiddleware`: purga, tope duro de memoria y agrupamiento IPv6.

Revisión de seguridad de M2, A2: `_windows` no purgaba nunca y crecía sin
límite (200 000 IPs -> 200 000 entradas, +47,4 MiB medidos sobre el
middleware real), y como el límite es *por* IP, esas mismas peticiones nunca
se limitaban entre sí. Estas pruebas ejercitan la clase directamente (sin
`create_app()` ni HTTP real) porque lo que hay que demostrar es el estado
interno del diccionario, no la respuesta HTTP.
"""

from __future__ import annotations

from typing import Any

import pytest

from melora.interfaces.http import rate_limit as rate_limit_module
from melora.interfaces.http.rate_limit import (
    RateLimitMiddleware,
    RateLimitRule,
    _rate_limit_key_host,
)

_RULE = RateLimitRule(method="GET", path="/x", limit_per_minute=1_000_000)


async def _dummy_app(scope: dict, receive: Any, send: Any) -> None:
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": b""})


def _scope(client_host: str) -> dict:
    return {
        "type": "http",
        "method": _RULE.method,
        "path": _RULE.path,
        "client": (client_host, 12345),
        "state": {},
    }


async def _hit(middleware: RateLimitMiddleware, client_host: str) -> None:
    sent: list[dict] = []

    async def receive() -> dict:
        return {"type": "http.request"}

    async def send(message: dict) -> None:
        sent.append(message)

    await middleware(_scope(client_host), receive, send)


# --- Tope duro de entradas -------------------------------------------------


async def test_windows_dict_never_grows_past_the_hard_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rate_limit_module, "_MAX_WINDOW_ENTRIES", 50)
    monkeypatch.setattr(rate_limit_module.time, "monotonic", lambda: 1_000.0)
    middleware = RateLimitMiddleware(app=_dummy_app, rules=(_RULE,))

    for i in range(500):
        await _hit(middleware, f"198.51.100.{i}")

    assert len(middleware._windows) <= 50


async def test_hard_cap_evicts_the_least_recently_used_entry_first(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(rate_limit_module, "_MAX_WINDOW_ENTRIES", 2)
    monkeypatch.setattr(rate_limit_module.time, "monotonic", lambda: 1_000.0)
    middleware = RateLimitMiddleware(app=_dummy_app, rules=(_RULE,))

    await _hit(middleware, "10.0.0.1")
    await _hit(middleware, "10.0.0.2")
    # Reusar 10.0.0.1 la marca como la más reciente; 10.0.0.2 pasa a ser la
    # más antigua sin tocar, y es la que debe expulsarse al llegar una nueva.
    await _hit(middleware, "10.0.0.1")
    await _hit(middleware, "10.0.0.3")

    keys = {key[2] for key in middleware._windows}
    assert keys == {"10.0.0.1", "10.0.0.3"}


# --- Purga de ventanas caducadas -------------------------------------------


async def test_purge_removes_a_window_expired_long_ago(monkeypatch: pytest.MonkeyPatch) -> None:
    current_time = [0.0]
    monkeypatch.setattr(rate_limit_module.time, "monotonic", lambda: current_time[0])
    middleware = RateLimitMiddleware(app=_dummy_app, rules=(_RULE,))

    await _hit(middleware, "10.0.0.1")
    assert ("GET", "/x", "10.0.0.1") in middleware._windows

    # Muy por encima de _WINDOW_SECONDS: la ventana de 10.0.0.1 caducó hace
    # rato. Otra IP dispara la purga (se limita a una vez por ventana).
    current_time[0] = 10_000.0
    await _hit(middleware, "10.0.0.2")

    assert ("GET", "/x", "10.0.0.1") not in middleware._windows


async def test_purge_does_not_lose_the_counter_of_a_still_live_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """La purga no debe llevarse por delante una ventana que todavía no caducó.

    Sin esto, purgar "de más" perdería el contador de un cliente que sigue
    dentro de su minuto en curso, dándole de facto un límite nuevo gratis.
    """
    current_time = [0.0]
    monkeypatch.setattr(rate_limit_module.time, "monotonic", lambda: current_time[0])
    middleware = RateLimitMiddleware(app=_dummy_app, rules=(_RULE,))

    # t=0: una IP que va a quedar caducada para cuando se dispare la purga.
    await _hit(middleware, "10.0.0.1")

    # t=10: una IP cuya ventana sigue viva en el momento de la purga.
    current_time[0] = 10.0
    await _hit(middleware, "10.0.0.2")
    await _hit(middleware, "10.0.0.2")

    # t=65: han pasado >= _WINDOW_SECONDS desde t=0 (caduca 10.0.0.1) pero
    # < _WINDOW_SECONDS desde t=10 (10.0.0.2 sigue vivo). Una tercera IP
    # dispara la purga, que ya toca (>= _WINDOW_SECONDS desde la última).
    current_time[0] = 65.0
    await _hit(middleware, "10.0.0.3")

    assert ("GET", "/x", "10.0.0.1") not in middleware._windows
    live_window = middleware._windows[("GET", "/x", "10.0.0.2")]
    assert live_window.count == 2


# --- Agrupamiento de IPv6 por /64 ------------------------------------------


def test_ipv6_addresses_in_the_same_64_share_a_key() -> None:
    first = _rate_limit_key_host("2001:db8:1234:5678:aaaa:bbbb:cccc:dddd")
    second = _rate_limit_key_host("2001:db8:1234:5678:1111:2222:3333:4444")
    assert first == second


def test_ipv6_addresses_in_different_64_get_different_keys() -> None:
    first = _rate_limit_key_host("2001:db8:1234:5678::1")
    second = _rate_limit_key_host("2001:db8:1234:5679::1")
    assert first != second


def test_ipv4_addresses_are_not_grouped() -> None:
    assert _rate_limit_key_host("203.0.113.7") == "203.0.113.7"
    assert _rate_limit_key_host("203.0.113.8") == "203.0.113.8"


def test_unreadable_client_host_is_kept_as_is() -> None:
    assert _rate_limit_key_host("unknown") == "unknown"


async def test_ipv6_addresses_sharing_a_64_share_the_rate_limit_bucket(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(rate_limit_module.time, "monotonic", lambda: 1_000.0)
    middleware = RateLimitMiddleware(app=_dummy_app, rules=(_RULE,))

    await _hit(middleware, "2001:db8::1")
    await _hit(middleware, "2001:db8::2")

    assert len(middleware._windows) == 1
    ((_key, window),) = middleware._windows.items()
    assert window.count == 2
