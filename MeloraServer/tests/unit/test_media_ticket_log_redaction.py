"""El MediaTicket de la URL no llega al log de acceso (ADR-0006 §9, regla de seguridad)."""

from __future__ import annotations

import logging

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from melora.interfaces.http.error_handlers import install_error_handlers
from melora.platform.logging import MediaTicketRedactionFilter, redact_external_page_path

_TICKET = "eyJhbGciOiJub25lIn0.c2VjcmV0bw"


def _access_record(request_path: str) -> logging.LogRecord:
    # La forma de uvicorn.access: (cliente, método, ruta, versión HTTP, estado).
    return logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        __file__,
        1,
        '%s - "%s %s HTTP/%s" %d',
        ("127.0.0.1:5000", "GET", request_path, "1.1", 200),
        None,
    )


def test_el_ticket_se_tapa_y_el_resto_de_la_linea_se_conserva() -> None:
    record = _access_record(f"/api/v1/media/audio/abc?prf=original&ticket={_TICKET}")

    assert MediaTicketRedactionFilter().filter(record) is True

    message = record.getMessage()
    assert _TICKET not in message
    assert "ticket" not in message
    assert "/api/v1/media/audio/abc?<redactado> HTTP" in message
    assert message.endswith("HTTP/1.1\" 200")


def test_el_ticket_se_tapa_tambien_si_es_el_primer_parametro_o_hay_otros_detras() -> None:
    record = _access_record(f"/x?ticket={_TICKET}&prf=high")

    MediaTicketRedactionFilter().filter(record)

    assert record.getMessage().count(_TICKET) == 0
    assert "/x?<redactado> HTTP" in record.getMessage()


def test_una_linea_sin_ticket_no_cambia() -> None:
    record = _access_record("/api/v1/server")

    MediaTicketRedactionFilter().filter(record)

    assert "/api/v1/server" in record.getMessage()


def test_un_registro_que_no_tiene_la_forma_de_acceso_pasa_sin_romper() -> None:
    record = logging.LogRecord("x", logging.INFO, __file__, 1, "hola", None, None)

    assert MediaTicketRedactionFilter().filter(record) is True


def test_la_consulta_de_busqueda_se_tapa_en_el_log_de_acceso() -> None:
    record = _access_record("/api/v1/search?q=mi%20canci%C3%B3n%20secreta&type=songs")

    MediaTicketRedactionFilter().filter(record)

    message = record.getMessage()
    assert "secreta" not in message
    assert "/api/v1/search?<redactado> HTTP" in message
    assert "type=songs" not in message


def _redacted_message(request_path: str) -> str:
    record = _access_record(request_path)
    MediaTicketRedactionFilter().filter(record)
    return record.getMessage()


def test_toda_la_query_se_sustituye_y_la_ruta_se_conserva() -> None:
    message = _redacted_message("/api/v1/search?q=x")

    assert message == '127.0.0.1:5000 - "GET /api/v1/search?<redactado> HTTP/1.1" 200'


def test_el_nombre_del_parametro_codificado_no_esquiva_el_filtro() -> None:
    # Starlette decodifica `%71` como `q`; Uvicorn registra la query en crudo.
    assert "secreto" not in _redacted_message("/api/v1/search?%71=secreto")
    assert "secreto" not in _redacted_message("/api/v1/media/audio/a?%74icket=secreto")


def test_una_comilla_sin_codificar_no_corta_la_redaccion() -> None:
    message = _redacted_message('/api/v1/search?q=ab"secreto')

    assert "secreto" not in message
    assert "/api/v1/search?<redactado> HTTP" in message


def test_varias_claves_y_parametros_ajenos_quedan_tapados() -> None:
    message = _redacted_message("/x?prf=high&ticket=aaa&otro=privado&q=bbb")

    for leaked in ("aaa", "bbb", "privado", "prf=high"):
        assert leaked not in message
    assert "/x?<redactado> HTTP" in message


def test_el_identificador_de_una_pagina_externa_se_tapa_con_y_sin_query() -> None:
    for prefix in ("/api/v1/external/artists/", "/api/v1/albums/ytm:", "/api/v1/albums/ytm%3A"):
        assert _redacted_message(f"{prefix}MPREb_secreto") == (
            f'127.0.0.1:5000 - "GET {prefix}<redactado> HTTP/1.1" 200'
        )
        with_query = _redacted_message(f"{prefix}UCsecreto?x=privado")
        assert "secreto" not in with_query
        assert "privado" not in with_query
        assert f"{prefix}<redactado>?<redactado> HTTP" in with_query


def test_la_ruta_retirada_de_album_externo_sigue_tapando_el_id() -> None:
    # Un cliente antiguo aun la llama (404): el browse id no debe quedar en el log.
    path = "/api/v1/external/albums/MPREb_secreto"
    assert redact_external_page_path(path) == "/api/v1/external/albums/<redactado>"
    assert "secreto" not in _redacted_message(path)


def test_rutas_parecidas_no_se_tocan() -> None:
    for path in (
        "/api/v1/genres/rock",
        "/api/v1/albums/3f2b8c1e-0000-4000-8000-000000000000",
        "/api/v1/external/albums",
        "/api/v1/albums/ytmx",
    ):
        assert _redacted_message(path) == f'127.0.0.1:5000 - "GET {path} HTTP/1.1" 200'


def test_una_ruta_sin_query_no_cambia() -> None:
    message = _redacted_message("/api/v1/server")

    assert message == '127.0.0.1:5000 - "GET /api/v1/server HTTP/1.1" 200'


def test_la_ruta_de_una_pagina_externa_se_tapa_con_la_funcion_publica() -> None:
    assert (
        redact_external_page_path("/api/v1/albums/ytm:MPREb_abc")
        == "/api/v1/albums/ytm:<redactado>"
    )
    assert redact_external_page_path("/api/v1/genres/pop") == "/api/v1/genres/pop"


def test_el_registro_de_errores_no_lleva_el_browse_id(caplog: pytest.LogCaptureFixture) -> None:
    app = FastAPI()
    install_error_handlers(app)

    @app.get("/api/v1/albums/{ref}")
    async def boom(ref: str) -> None:
        raise RuntimeError("fallo")

    with caplog.at_level(logging.ERROR):
        response = TestClient(app, raise_server_exceptions=False).get(
            "/api/v1/albums/ytm:MPREb_secreto"
        )

    assert response.status_code == 500
    assert "MPREb_secreto" not in caplog.text
    assert "/api/v1/albums/ytm:<redactado>" in caplog.text


def test_un_identificador_con_barra_codificada_se_tapa_entero() -> None:
    # `%2F` llega a la ruta como `/`: lo que sigue al primer segmento tambien es el id.
    for prefix in ("/api/v1/external/artists/", "/api/v1/albums/ytm:"):
        path = f"{prefix}MPREb_a/secreto"
        assert "secreto" not in redact_external_page_path(path)
        assert redact_external_page_path(path) == f"{prefix}<redactado>"
        assert "secreto" not in _redacted_message(path)


def test_un_salto_de_linea_decodificado_no_deja_el_identificador_en_claro() -> None:
    # En el manejador de excepciones `request.url.path` ya viene decodificado (`%0A`).
    for prefix in ("/api/v1/external/artists/", "/api/v1/albums/ytm:"):
        path = f"{prefix}MPREb_a\nsecreto"
        assert redact_external_page_path(path) == f"{prefix}<redactado>"
