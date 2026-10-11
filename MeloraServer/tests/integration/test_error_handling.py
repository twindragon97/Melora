"""Toda respuesta >= 400 en `problem+json` (ADR-0011 §2), incluida la que
FastAPI/Starlette generan solas: 404/405 de enrutado, 422 de validación y
500 no controlado. También la fila de la matriz de ADR-0011 §5 para una
mayor de API que el servidor no sirve (`api.version_unsupported`).

Los casos de 422 y 500 necesitan una ruta con parámetros/errores que M2 no
tiene todavía, así que se montan aquí, solo para estas pruebas, igual que
`test_client_version_gate.py` monta su ruta de sondeo.
"""

from __future__ import annotations

import httpx
from fastapi import APIRouter, HTTPException

from melora.interfaces.http.app import create_app
from melora.interfaces.http.response_headers import REQUEST_ID_HEADER

_VALIDATION_PROBE_PATH = "/api/v1/_test/validation-probe"
_CRASH_PROBE_PATH = "/api/v1/_test/crash-probe"
_HTTP_EXCEPTION_PROBE_PATH = "/api/v1/_test/http-exception-probe"
_SECRET_SENTINEL = "conn-string://melora_owner:s3cr3t@internal-host/db"


def _mount_validation_probe_route(app: object) -> None:
    router = APIRouter()

    @router.get(_VALIDATION_PROBE_PATH)
    async def _probe(required: int) -> dict[str, int]:  # pragma: no cover - solo si pasa la validación
        return {"required": required}

    app.include_router(router)


def _mount_crash_probe_route(app: object) -> None:
    router = APIRouter()

    @router.get(_CRASH_PROBE_PATH)
    async def _probe() -> dict[str, bool]:
        raise RuntimeError(f"fallo interno simulado con un secreto: {_SECRET_SENTINEL}")

    app.include_router(router)


def _mount_http_exception_probe_route(app: object) -> None:
    router = APIRouter()

    @router.get(_HTTP_EXCEPTION_PROBE_PATH)
    async def _probe() -> dict[str, bool]:  # pragma: no cover - siempre levanta
        raise HTTPException(
            status_code=401, detail=f"credencial rechazada: {_SECRET_SENTINEL}"
        )

    app.include_router(router)


def _client(app: object) -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app)
    return httpx.AsyncClient(transport=transport, base_url="http://testserver")


async def test_unmatched_route_is_problem_json_route_not_found() -> None:
    """Ruta que Starlette no pudo encajar: `api.route_not_found`, distinto
    del `not_found` de dominio (una pista/recurso que sí existe como ruta
    pero cuyo dato no está). Confundirlos le costó tiempo real al owner: un
    despliegue con una imagen vieja sin `/me/downloads` todavía le pareció
    "esa pista no existe".
    """
    app = create_app()

    async with _client(app) as client:
        response = await client.get("/api/v1/no-existe")

    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/problem+json")
    body = response.json()
    assert body["code"] == "api.route_not_found"
    assert body["request_id"]


async def test_trailing_slash_is_404_not_a_redirect() -> None:
    """A6 punto 1: por defecto, Starlette responde a una ruta registrada sin
    barra final, pedida con barra final, con un `307` cuyo `Location` se
    construye a partir del `Host` de la petición entrante -- `Host:
    evil.example` produce `location: http://evil.example/api/v1/server` -- y
    esa ruta con barra no la cubre ninguna regla de límite de peticiones.
    `redirect_slashes=False` la convierte en un `404` corriente.
    """
    app = create_app()

    async with _client(app) as client:
        response = await client.get(
            "/api/v1/server/", headers={"Host": "evil.example"}
        )

    assert response.status_code == 404
    assert "location" not in response.headers
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.json()["code"] == "api.route_not_found"


async def test_method_not_allowed_is_problem_json() -> None:
    app = create_app()

    async with _client(app) as client:
        response = await client.post("/api/v1/server")

    assert response.status_code == 405
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.json()["code"] == "method_not_allowed"


async def test_generic_http_exception_never_reflects_its_own_message() -> None:
    """A7: la rama genérica de `HTTPException` hacía `title=detail` y
    `detail=exc.detail`, así que publicaba el mensaje entero -- contra
    ADR-0011 §2 ("nunca secretos en `title`, `detail` ni `errors`"). Hoy
    ningún endpoint de M2 la alcanza; esta ruta de sondeo simula el primer
    `HTTPException` con datos sensibles que llegará en M3.
    """
    app = create_app()
    _mount_http_exception_probe_route(app)

    async with _client(app) as client:
        response = await client.get(_HTTP_EXCEPTION_PROBE_PATH)

    assert response.status_code == 401
    assert response.headers["content-type"].startswith("application/problem+json")
    body = response.json()
    assert body["code"] == "http_error"
    assert _SECRET_SENTINEL not in response.text
    assert "credencial rechazada" not in response.text
    assert body["title"] and body["detail"]


async def test_unsupported_api_major_is_404_with_stable_code_and_supported_version_in_detail() -> None:
    app = create_app()

    async with _client(app) as client:
        response = await client.get("/api/v2/server")

    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/problem+json")
    body = response.json()
    assert body["code"] == "api.version_unsupported"
    assert "v1" in body["detail"]


async def test_unsupported_api_major_applies_to_any_path_under_it() -> None:
    app = create_app()

    async with _client(app) as client:
        response = await client.get("/api/v2/whatever/does/not/exist")

    assert response.status_code == 404
    assert response.json()["code"] == "api.version_unsupported"


async def test_supported_major_with_unknown_route_is_plain_route_not_found() -> None:
    """`/api/v1/...` es la mayor servida: un camino inexistente ahí es
    `api.route_not_found`, no `api.version_unsupported` (ese código es solo
    para una mayor distinta a la servida).
    """
    app = create_app()

    async with _client(app) as client:
        response = await client.get("/api/v1/algo-que-no-existe")

    assert response.json()["code"] == "api.route_not_found"


async def test_fastapi_validation_error_is_problem_json_422() -> None:
    app = create_app()
    _mount_validation_probe_route(app)

    async with _client(app) as client:
        response = await client.get(_VALIDATION_PROBE_PATH)  # falta `required`

    assert response.status_code == 422
    assert response.headers["content-type"].startswith("application/problem+json")
    body = response.json()
    assert body["code"] == "validation_error"
    assert body["errors"]


async def test_unhandled_exception_is_problem_json_500_without_leaking_internals() -> None:
    """`ServerErrorMiddleware` siempre relanza la excepción tras enviar la
    respuesta (para que un servidor real la registre), así que aquí hace
    falta `raise_app_exceptions=False`: sin eso, `httpx.ASGITransport`
    propaga la excepción a la prueba en vez de devolver la respuesta 500 que
    de verdad se envió (comportamiento documentado del propio transporte, no
    un fallo de la app: sobre un servidor real el cliente HTTP sí recibe los
    bytes ya enviados).
    """
    app = create_app()
    _mount_crash_probe_route(app)

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.get(_CRASH_PROBE_PATH)

    assert response.status_code == 500
    assert response.headers["content-type"].startswith("application/problem+json")
    body = response.json()
    assert body["code"] == "internal_error"
    assert _SECRET_SENTINEL not in response.text
    assert "RuntimeError" not in response.text


async def test_unhandled_exception_carries_the_base_headers() -> None:
    """Revisión de seguridad y de código de M2, A4: `ServerErrorMiddleware`
    corre por fuera de `ResponseHeadersMiddleware`, así que su respuesta no
    pasaba por `send_with_base_headers` -- justo el caso donde más falta hace
    `X-Request-Id` para correlacionar con el log.
    """
    app = create_app()
    _mount_crash_probe_route(app)

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.get(_CRASH_PROBE_PATH)

    assert response.status_code == 500
    assert response.headers.get(REQUEST_ID_HEADER)
    assert response.headers.get(REQUEST_ID_HEADER) == response.json()["request_id"]
    assert response.headers.get("Cache-Control") == "private"
