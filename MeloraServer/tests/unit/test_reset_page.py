"""`GET /reset` (M24a-4 S4): página pública con CSP por hash, `/reset/*` -> 404 genérico, redacción en registros."""

from __future__ import annotations

import base64
import hashlib
import inspect
import logging
import re

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
from melora.interfaces.http.routes import reset_page
from melora.interfaces.http.routes.reset_page import build_reset_page_router
from melora.platform.logging import MediaTicketRedactionFilter, redact_external_page_path

_SECRET = "K7Q29XMP4HR3D7WN8C2T6VBQZA"
_SCRIPT_PATTERN = re.compile(r"<script>(.*?)</script>", re.DOTALL)


def _client(limit: int = 1000) -> TestClient:
    app = FastAPI(redirect_slashes=False)  # como la app real (app.py)
    install_error_handlers(app)
    app.include_router(build_reset_page_router(RefreshSessionRateLimiter(limit_per_minute=limit)))
    return TestClient(app)


def _sha256_source(script: str) -> str:
    return "'sha256-" + base64.b64encode(hashlib.sha256(script.encode("utf-8")).digest()).decode() + "'"


def test_la_csp_lleva_exactamente_el_hash_del_unico_script_servido() -> None:
    response = _client().get("/reset")

    scripts = _SCRIPT_PATTERN.findall(response.text)
    assert len(scripts) == 1
    policy = response.headers["content-security-policy"]
    assert policy == (
        f"default-src 'none'; script-src {_sha256_source(scripts[0])}; style-src 'unsafe-inline'; "
        "frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
    )


def test_hay_un_unico_script_y_sin_red() -> None:
    response = _client().get("/reset")

    assert response.text.count("<script") == 1
    script = _SCRIPT_PATTERN.findall(response.text)[0]
    for forbidden in ("fetch", "XMLHttpRequest", "src=", "sendBeacon", "WebSocket", "Image("):
        assert forbidden not in script
    assert "src=" not in response.text
    assert "history.replaceState(null,'','/reset')" in script
    assert "textContent" in script


def test_cabeceras_exactas_y_html_con_noindex_y_titulo() -> None:
    response = _client().get("/reset", headers={"host": "music.example.com"})

    assert response.status_code == 200
    assert response.headers["content-type"] == "text/html; charset=utf-8"
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert '<meta name="robots" content="noindex">' in response.text
    assert "<title>Reset your Melora password</title>" in response.text
    assert "the code is what comes after #" in response.text
    assert "<noscript>" in response.text
    assert "Reset password" in response.text
    assert "music.example.com" not in response.text


def test_la_ruta_no_consulta_la_base_ni_recibe_engine_y_no_exige_sesion() -> None:
    assert list(inspect.signature(build_reset_page_router).parameters) == ["rate_limiter"]
    assert "sqlalchemy" not in inspect.getsource(reset_page)
    assert _client().get("/reset").status_code == 200  # sin Authorization


def test_el_limite_por_ip_devuelve_429_con_retry_after() -> None:
    client = _client(limit=2)

    statuses = [client.get("/reset").status_code for _ in range(3)]

    assert statuses == [200, 200, 429]
    assert int(client.get("/reset").headers["retry-after"]) >= 1


@pytest.mark.parametrize("method", ["get", "post", "put", "delete", "patch"])
def test_reset_con_sufijo_es_el_404_generico_de_una_ruta_inexistente_sin_eco(method: str) -> None:
    client = _client()

    reset = getattr(client, method)(f"/reset/{_SECRET}")
    unknown = getattr(client, method)("/no-existe/otra")

    assert reset.status_code == 404
    assert reset.status_code == unknown.status_code
    assert _SECRET not in reset.text
    assert reset.json()["code"] == unknown.json()["code"] == "api.route_not_found"
    assert reset.json()["detail"] == unknown.json()["detail"]
    assert "content-security-policy" not in reset.headers


def test_reset_con_barra_final_tampoco_es_ruta() -> None:
    assert _client().get("/reset/").status_code == 404


# --- Redacción en los registros -------------------------------------------------

_VARIANTS = [
    f"/reset/{_SECRET}",
    f"/RESET/{_SECRET}",
    f"/%72eset/{_SECRET}",
    f"/reset%2F{_SECRET}",
    f"/%2572eset/{_SECRET}",
    f"/x/reset/{_SECRET}",
    f"/reset;x/{_SECRET}",
    f"/melora/reset/{_SECRET}",
]


@pytest.mark.parametrize("path", _VARIANTS)
def test_redact_external_page_path_tapa_cada_variante_de_reset(path: str) -> None:
    redacted = redact_external_page_path(path)

    assert redacted == "/reset/<redactado>"
    assert _SECRET not in redacted


def test_rutas_parecidas_a_reset_no_se_tocan() -> None:
    for path in (
        "/reset",
        "/api/v1/auth/credential-reset/redeem",
        "/api/v1/admin/users/abc/credential-reset",
        "/resetX/abc",
    ):
        assert redact_external_page_path(path) == path


@pytest.mark.parametrize("path", _VARIANTS)
def test_el_filtro_de_acceso_tapa_cada_variante_de_reset(path: str) -> None:
    record = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        __file__,
        1,
        '%s - "%s %s HTTP/%s" %d',
        ("127.0.0.1:5000", "GET", path, "1.1", 404),
        None,
    )

    MediaTicketRedactionFilter().filter(record)

    assert _SECRET not in record.getMessage()
    assert "/reset/<redactado>" in record.getMessage()


def test_reset_a_secas_pasa_por_el_filtro_sin_romper() -> None:
    record = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        __file__,
        1,
        '%s - "%s %s HTTP/%s" %d',
        ("127.0.0.1:5000", "GET", "/reset", "1.1", 200),
        None,
    )

    MediaTicketRedactionFilter().filter(record)

    assert '"GET /reset HTTP/1.1" 200' in record.getMessage()
