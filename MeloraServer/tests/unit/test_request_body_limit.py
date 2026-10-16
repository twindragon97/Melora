"""`RequestBodyLimitMiddleware`: 413 antes de que la aplicación lea el cuerpo (H3)."""

from __future__ import annotations

import json
from typing import Any

from melora.interfaces.http.request_body_limit import RequestBodyLimitMiddleware
from melora.interfaces.http.response_headers import ResponseHeadersMiddleware

_LIMIT = 100


class _Probe:
    """App interna: cuenta llamadas y lee el cuerpo entero como haría FastAPI."""

    def __init__(self) -> None:
        self.calls = 0
        self.body_read = b""

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        self.calls += 1
        while True:
            message = await receive()
            if message["type"] != "http.request":
                break
            self.body_read += message.get("body", b"")
            if not message.get("more_body", False):
                break
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})


async def _run(
    chunks: list[bytes],
    headers: list[tuple[bytes, bytes]],
    method: str = "POST",
    wrap_headers: bool = False,
) -> tuple[_Probe, list[dict]]:
    probe = _Probe()
    app: Any = RequestBodyLimitMiddleware(probe, max_body_bytes=_LIMIT)
    if wrap_headers:
        app = ResponseHeadersMiddleware(app)
    pending = list(chunks)

    async def receive() -> dict:
        if not pending:
            return {"type": "http.disconnect"}
        body = pending.pop(0)
        return {"type": "http.request", "body": body, "more_body": bool(pending)}

    sent: list[dict] = []

    async def send(message: dict) -> None:
        sent.append(message)

    scope = {"type": "http", "method": method, "path": "/x", "headers": headers}
    await app(scope, receive, send)
    return probe, sent


def _status(sent: list[dict]) -> int:
    return next(m["status"] for m in sent if m["type"] == "http.response.start")


async def test_declared_content_length_above_limit_is_413_without_calling_app() -> None:
    probe, sent = await _run([b"x"], [(b"content-length", str(_LIMIT + 1).encode())])
    assert _status(sent) == 413
    assert probe.calls == 0


async def test_declared_content_length_within_limit_passes() -> None:
    probe, sent = await _run([b"x" * _LIMIT], [(b"content-length", str(_LIMIT).encode())])
    assert _status(sent) == 200
    assert probe.body_read == b"x" * _LIMIT


async def test_chunked_body_over_limit_is_413() -> None:
    probe, sent = await _run([b"x" * 60, b"x" * 60], [])
    assert _status(sent) == 413
    assert [m for m in sent if m["type"] == "http.response.start"].__len__() == 1


async def test_lying_content_length_is_413() -> None:
    probe, sent = await _run([b"x" * 60, b"x" * 60], [(b"content-length", b"10")])
    assert _status(sent) == 413


async def test_get_without_body_passes() -> None:
    probe, sent = await _run([b""], [], method="GET")
    assert _status(sent) == 200
    assert probe.calls == 1


async def test_413_carries_request_id_and_problem_json() -> None:
    _, sent = await _run(
        [b"x"], [(b"content-length", b"1000")], wrap_headers=True
    )
    start = next(m for m in sent if m["type"] == "http.response.start")
    headers = {k.lower(): v for k, v in start["headers"]}
    assert headers[b"content-type"].startswith(b"application/problem+json")
    assert headers[b"x-request-id"]
    body = json.loads(next(m for m in sent if m["type"] == "http.response.body")["body"])
    assert body["code"] == "request.body_too_large"
    assert body["status"] == 413
    assert body["request_id"] == headers[b"x-request-id"].decode()


async def _run_on_path(path: str, method: str, size: int) -> tuple[_Probe, list[dict]]:
    probe = _Probe()
    app = RequestBodyLimitMiddleware(
        probe, max_body_bytes=_LIMIT, route_limits={"/api/v1/me/playlists": 4}
    )
    sent: list[dict] = []

    async def receive() -> dict:
        return {"type": "http.request", "body": b"x" * size, "more_body": False}

    async def send(message: dict) -> None:
        sent.append(message)

    headers = [(b"content-length", str(size).encode())]
    await app({"type": "http", "method": method, "path": path, "headers": headers}, receive, send)
    return probe, sent


async def test_route_limit_lowers_the_cap_for_writes_under_its_prefix() -> None:
    probe, sent = await _run_on_path("/api/v1/me/playlists/abc", "PATCH", 5)
    assert _status(sent) == 413
    assert probe.calls == 0


async def test_route_limit_does_not_touch_other_paths_or_bodyless_methods() -> None:
    other, other_sent = await _run_on_path("/api/v1/me/playlistsx", "POST", 5)
    assert _status(other_sent) == 200 and other.calls == 1
    read, read_sent = await _run_on_path("/api/v1/me/playlists", "GET", 5)
    assert _status(read_sent) == 200 and read.calls == 1
