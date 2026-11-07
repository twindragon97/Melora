"""`GET /invite/{code}` (M24a-3 S7): página pública sin base y redacción de la ruta en los registros."""

from __future__ import annotations

import logging

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from melora.identity.redeem_code import format_code, generate_code
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
from melora.interfaces.http.routes import invite_page
from melora.interfaces.http.routes.invite_page import build_invite_page_router
from melora.platform.logging import MediaTicketRedactionFilter, redact_external_page_path

_EXPECTED_HEADERS = {
    "cache-control": "no-store",
    "referrer-policy": "no-referrer",
    "x-content-type-options": "nosniff",
    "content-security-policy": (
        "default-src 'none'; style-src 'unsafe-inline'; img-src data:; base-uri 'none'; "
        "form-action 'none'; frame-ancestors 'none'"
    ),
}
_GENERIC_ADDRESS = "the address of this link"


def _client(public_url: str | None = None, limit: int = 1000) -> TestClient:
    app = FastAPI()
    app.include_router(
        build_invite_page_router(
            lambda: public_url, RefreshSessionRateLimiter(limit_per_minute=limit)
        )
    )
    return TestClient(app)


def test_codigo_valido_muestra_el_codigo_formateado_y_las_cabeceras_exactas() -> None:
    code = generate_code()

    response = _client().get(f"/invite/{code.lower()}", headers={"host": "music.example.com"})

    assert response.status_code == 200
    assert response.headers["content-type"] == "text/html; charset=utf-8"
    for name, value in _EXPECTED_HEADERS.items():
        assert response.headers[name] == value
    assert "script-src" not in response.headers["content-security-policy"]
    assert "<script" not in response.text
    assert format_code(code) in response.text
    assert "You have been invited to Melora" in response.text
    assert "Paste the code when the app asks for it." in response.text
    assert "music.example.com" in response.text


@pytest.mark.parametrize(
    "bad_code",
    ["%3Cscript%3Ealert(1)%3C", "A" * 600, "UUUUUUUUUUUUUUUUUUUUUUUUUU", "abc"],
)
def test_codigo_invalido_da_la_pagina_generica_sin_repetirlo(bad_code: str) -> None:
    response = _client().get(f"/invite/{bad_code}", headers={"host": "music.example.com"})

    assert response.status_code == 200
    assert "Invite code" not in response.text
    assert "alert(1)" not in response.text
    assert "AAAAAAAA" not in response.text
    assert "UUUUUUUU" not in response.text
    assert "Paste the invite code when the app asks for it." in response.text
    for name, value in _EXPECTED_HEADERS.items():
        assert response.headers[name] == value


def test_host_malicioso_no_aparece_y_se_usa_el_texto_generico() -> None:
    evil = 'evil.com"><script>alert(1)</script>'

    response = _client().get(f"/invite/{generate_code()}", headers={"host": evil})

    assert "evil.com" not in response.text
    assert "<script" not in response.text
    assert _GENERIC_ADDRESS in response.text


def test_host_ipv6_con_zona_no_aparece_y_se_usa_el_texto_generico() -> None:
    response = _client().get(f"/invite/{generate_code()}", headers={"host": '[fe80::1%"><x>]'})

    assert "<x>" not in response.text
    assert "fe80" not in response.text
    assert _GENERIC_ADDRESS in response.text


def test_con_url_publica_se_usa_y_se_ignora_el_host_y_se_escapa() -> None:
    response = _client(public_url="https://music.example.com/melora?a=1&b=<2>").get(
        f"/invite/{generate_code()}", headers={"host": "otro.example.org"}
    )

    assert "otro.example.org" not in response.text
    assert "https://music.example.com/melora?a=1&amp;b=&lt;2&gt;" in response.text
    assert "<2>" not in response.text


def test_la_ruta_no_consulta_la_base_ni_recibe_engine() -> None:
    import inspect

    assert list(inspect.signature(build_invite_page_router).parameters) == [
        "public_url",
        "rate_limiter",
    ]
    assert "sqlalchemy" not in inspect.getsource(invite_page)


def test_la_ruta_no_exige_sesion() -> None:
    response = _client().get(f"/invite/{generate_code()}")  # sin Authorization

    assert response.status_code == 200


def test_el_limite_por_ip_devuelve_429_con_retry_after() -> None:
    client = _client(limit=2)
    code = generate_code()

    statuses = [client.get(f"/invite/{code}").status_code for _ in range(3)]

    assert statuses == [200, 200, 429]
    blocked = client.get(f"/invite/{code}")
    assert int(blocked.headers["retry-after"]) >= 1
    assert code not in blocked.text


# --- Redacción en los registros -------------------------------------------------

_SECRET = "K7Q29XMP4HR3D7WN8C2T6VBQZA"
_VARIANTS = [
    f"/invite/{_SECRET}",
    f"/invite/{_SECRET}/",
    f"/INVITE/{_SECRET}",
    f"/Invite/{_SECRET}",
    f"/%69nvite/{_SECRET}",
    f"/invite%2F{_SECRET}",
    f"//invite/{_SECRET}",
    f"/x/invite/{_SECRET}",
    f"/./invite/{_SECRET}",
    f"/%2569nvite/{_SECRET}",
    f"/invite;x/{_SECRET}",
    f"/melora/invite/{_SECRET}",
]


@pytest.mark.parametrize("path", _VARIANTS)
def test_redact_external_page_path_tapa_cada_variante_de_invite(path: str) -> None:
    assert redact_external_page_path(path) == "/invite/<redactado>"


def test_rutas_parecidas_a_invite_no_se_tocan() -> None:
    for path in (
        "/invitations/x",
        "/api/v1/invitations/preview",
        "/api/v1/admin/invitations/abc",
        "/inviteX/abc",
        "/invite",
    ):
        assert redact_external_page_path(path) == path


@pytest.mark.parametrize("path", _VARIANTS)
def test_el_filtro_de_acceso_tapa_cada_variante_de_invite(path: str) -> None:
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
    assert "/invite/<redactado>" in record.getMessage()


@pytest.mark.parametrize("path", [variant for variant in _VARIANTS if not variant.startswith(("//", "/./"))])
def test_el_registro_de_errores_no_lleva_el_codigo_de_invitacion(
    path: str, caplog: pytest.LogCaptureFixture
) -> None:
    app = FastAPI()
    install_error_handlers(app)

    @app.get("/{anything:path}")
    async def boom(anything: str) -> None:
        raise RuntimeError("fallo")

    with caplog.at_level(logging.ERROR):
        response = TestClient(app, raise_server_exceptions=False).get(path)

    assert response.status_code == 500
    assert _SECRET not in caplog.text
    assert "/invite/<redactado>" in caplog.text
