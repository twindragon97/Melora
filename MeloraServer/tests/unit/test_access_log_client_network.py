"""El log de acceso guarda solo la red del cliente (/24 en IPv4, /48 en IPv6), nunca la IP completa."""

from __future__ import annotations

import logging
import logging.config

import pytest

from melora.entrypoints.api_entrypoint import _access_log_config_without_tickets
from melora.platform.logging import MediaTicketRedactionFilter

_TICKET = "eyJhbGciOiJub25lIn0.c2VjcmV0bw"


def _record(client: str, path: str = "/api/v1/server") -> logging.LogRecord:
    # La forma de uvicorn.access: (cliente, método, ruta, versión HTTP, estado), con el cliente
    # tal como lo da get_client_addr: "%s:%d" % (host, puerto), sin corchetes en IPv6.
    return logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        __file__,
        1,
        '%s - "%s %s HTTP/%s" %d',
        (client, "GET", path, "1.1", 200),
        None,
    )


def _client_after_filter(client: str) -> str:
    record = _record(client)
    assert MediaTicketRedactionFilter().filter(record) is True
    assert isinstance(record.args, tuple)
    return str(record.args[0])


@pytest.mark.parametrize(
    ("client", "expected"),
    [
        ("203.0.113.57:51234", "203.0.113.0/24"),
        ("127.0.0.1:5000", "127.0.0.0/24"),
        ("2001:db8:abcd:1234:5678:9abc:def0:1234:51234", "2001:db8:abcd::/48"),
        ("::1:5000", "::/48"),
        ("::ffff:203.0.113.57:443", "203.0.113.0/24"),
        ("fe80::1%eth0:80", "fe80::/48"),
        ("", ""),
        ("evil text with \"quotes\" 1.2.3.4:80", "?"),
        ("not-an-ip:80", "?"),
        ("203.0.113.57", "?"),
        ("203.0.113.57:", "?"),
        ("203.0.113.57:port", "?"),
    ],
)
def test_el_cliente_se_reduce_a_su_red_y_lo_que_no_es_ip_no_se_escribe(client: str, expected: str) -> None:
    assert _client_after_filter(client) == expected


def test_la_ip_completa_y_el_puerto_no_estan_en_el_mensaje() -> None:
    record = _record("203.0.113.57:51234")

    MediaTicketRedactionFilter().filter(record)

    message = record.getMessage()
    assert message.startswith('203.0.113.0/24 - "GET')
    assert "57" not in message.split(" - ")[0]
    assert "51234" not in message


def test_la_redaccion_del_ticket_sigue_funcionando_a_la_vez() -> None:
    record = _record("203.0.113.57:51234", f"/api/v1/media/audio/abc?ticket={_TICKET}")

    MediaTicketRedactionFilter().filter(record)

    message = record.getMessage()
    assert _TICKET not in message
    assert "/api/v1/media/audio/abc?<redactado> HTTP" in message
    assert message.startswith("203.0.113.0/24 - ")


def test_la_configuracion_real_de_uvicorn_no_escribe_la_ip_completa(capsys: pytest.CaptureFixture[str]) -> None:
    logger = logging.getLogger("uvicorn.access")
    saved = (logger.handlers[:], logger.filters[:], logger.level, logger.propagate)
    try:
        logging.config.dictConfig(_access_log_config_without_tickets())
        logger.info(
            '%s - "%s %s HTTP/%s" %d',
            "203.0.113.57:51234",
            "GET",
            f"/api/v1/media/audio/abc?ticket={_TICKET}",
            "1.1",
            200,
        )
        logger.info('%s - "%s %s HTTP/%s" %d', "2001:db8:abcd:1234::7:51234", "GET", "/x", "1.1", 200)
        output = capsys.readouterr()
    finally:
        logger.handlers[:] = saved[0]
        logger.filters[:] = saved[1]
        logger.setLevel(saved[2])
        logger.propagate = saved[3]

    emitted = output.out + output.err
    assert "203.0.113.0/24" in emitted
    assert "2001:db8:abcd::/48" in emitted
    assert "203.0.113.57" not in emitted
    assert "51234" not in emitted
    assert "1234::7" not in emitted
    assert _TICKET not in emitted
