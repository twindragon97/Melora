"""`MELORA_TRUSTED_PROXIES`: lectura de la variable y efecto real sobre `scope["client"]`.

El efecto se mide con el `ProxyHeadersMiddleware` de Uvicorn construido por `uvicorn.Config`
con los mismos argumentos que usa el entrypoint, no con una copia de su lógica.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
import uvicorn
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from melora.entrypoints.api_entrypoint import _proxy_header_options
from melora.platform.config import (
    APP_PASSWORD_ENV,
    BACKUP_PASSWORD_ENV,
    OWNER_PASSWORD_ENV,
    WORKER_PASSWORD_ENV,
    load_settings,
    parse_trusted_proxies,
)
from melora.platform.errors import ConfigurationError
from tests.conftest import isolate_from_real_dotenv

ORIGIN = ("172.18.0.2", 50000)


async def _inner_app(scope: Any, receive: Any, send: Any) -> None:
    scope["seen"] = True


def _build(raw: str) -> Any:
    config = uvicorn.Config(_inner_app, **_proxy_header_options(parse_trusted_proxies(raw)))
    config.load()
    return config.loaded_app


def _call(app: Any, headers: list[tuple[bytes, bytes]], client: tuple[str, int] | None = ORIGIN) -> dict[str, Any]:
    scope: dict[str, Any] = {"type": "http", "scheme": "http", "client": client, "headers": headers}
    asyncio.run(app(scope, None, None))
    return scope


def _xff(value: str) -> list[tuple[bytes, bytes]]:
    return [(b"x-forwarded-for", value.encode("latin1"))]


def test_sin_variable_se_ignoran_las_cabeceras_aunque_el_origen_sea_loopback() -> None:
    app = _build("")

    assert not isinstance(app, ProxyHeadersMiddleware)
    scope = _call(app, _xff("203.0.113.9") + [(b"x-forwarded-proto", b"https")], client=("127.0.0.1", 1))
    assert scope["client"] == ("127.0.0.1", 1)
    assert scope["scheme"] == "http"


def test_origen_fuera_de_la_lista_se_ignoran_las_cabeceras() -> None:
    scope = _call(_build("10.0.0.0/8"), _xff("203.0.113.9") + [(b"x-forwarded-proto", b"https")])

    assert scope["client"] == ORIGIN
    assert scope["scheme"] == "http"


def test_origen_de_confianza_el_cliente_es_la_ip_real_y_el_esquema_se_respeta() -> None:
    scope = _call(_build("172.18.0.0/16"), _xff("203.0.113.9") + [(b"x-forwarded-proto", b"https")])

    assert scope["client"][0] == "203.0.113.9"
    assert scope["scheme"] == "https"


def test_cadena_con_ip_inventada_a_la_izquierda_gana_la_mas_a_la_derecha_no_confiable() -> None:
    # El cliente envió `1.1.1.1`; el proxy añadió la IP que vio de verdad.
    scope = _call(_build("172.18.0.0/16"), _xff("1.1.1.1, 203.0.113.9"))

    assert scope["client"][0] == "203.0.113.9"


def test_varios_saltos_de_confianza_se_saltan_hasta_el_primero_que_no_lo_es() -> None:
    scope = _call(_build("172.18.0.0/16,10.1.1.1"), _xff("1.1.1.1, 203.0.113.9, 10.1.1.1, 172.18.0.7"))

    assert scope["client"][0] == "203.0.113.9"


def test_varias_cabeceras_xff_se_tratan_como_una_sola_cadena() -> None:
    headers = _xff("1.1.1.1") + _xff("203.0.113.9")

    assert _call(_build("172.18.0.0/16"), headers)["client"][0] == "203.0.113.9"


def test_ipv6_en_la_cadena_y_en_la_lista() -> None:
    scope = _call(_build("172.18.0.0/16,fd00::/16"), _xff("2001:db8::5, fd00::7"))

    assert scope["client"][0] == "2001:db8::5"


def test_ipv6_con_corchetes_y_puerto() -> None:
    scope = _call(_build("172.18.0.0/16"), _xff("[2001:db8::5]:4433"))

    assert scope["client"] == ("2001:db8::5", 4433)


def test_origen_ipv6_de_confianza() -> None:
    scope = _call(_build("fd00::/16"), _xff("203.0.113.9"), client=("fd00::2", 1))

    assert scope["client"][0] == "203.0.113.9"


@pytest.mark.parametrize("garbage", ["", " , ,", "\x00\xff", "a" * 5000])
def test_basura_en_la_cabecera_no_rompe_y_no_deja_el_cliente_vacio(garbage: str) -> None:
    scope = _call(_build("172.18.0.0/16"), _xff(garbage))

    assert scope["seen"] is True
    assert scope["client"][0]


def test_basura_a_la_izquierda_no_se_elige_si_hay_una_ip_a_su_derecha() -> None:
    scope = _call(_build("172.18.0.0/16"), _xff("not-an-ip, 203.0.113.9"))

    assert scope["client"][0] == "203.0.113.9"


def test_esquema_invalido_se_ignora() -> None:
    scope = _call(_build("172.18.0.0/16"), [(b"x-forwarded-proto", b"gopher")])

    assert scope["scheme"] == "http"


def test_sin_cliente_en_el_scope_no_rompe() -> None:
    scope = _call(_build("172.18.0.0/16"), _xff("203.0.113.9"), client=None)

    assert scope["client"] is None


def test_lista_se_normaliza_y_deduplica() -> None:
    assert parse_trusted_proxies(" 10.0.0.1 , 10.0.0.1,fd00:0::/16 ") == ("10.0.0.1", "fd00::/16")


def test_vacio_o_blancos_significa_sin_proxies() -> None:
    assert parse_trusted_proxies("") == ()
    assert parse_trusted_proxies("   ") == ()


@pytest.mark.parametrize("bad", ["*", "nginx", "10.0.0.1/8", "10.0.0.0/33", "10.0.0.1,", "10.0.0.1,,::1"])
def test_valor_invalido_hace_fallar_el_arranque_con_mensaje_claro(bad: str) -> None:
    with pytest.raises(ConfigurationError, match="MELORA_TRUSTED_PROXIES"):
        parse_trusted_proxies(bad)


@pytest.mark.parametrize("everything", ["0.0.0.0/0", "::/0", "172.18.0.0/16,0.0.0.0/0"])
def test_una_red_de_prefijo_cero_se_rechaza_por_confiar_en_cualquier_origen(everything: str) -> None:
    with pytest.raises(ConfigurationError, match="confiaría en cualquier origen"):
        parse_trusted_proxies(everything)


@pytest.mark.parametrize("too_wide", ["0.0.0.0/1", "128.0.0.0/1", "0.0.0.0/7"])
def test_una_red_ipv4_mas_amplia_que_8_se_rechaza(too_wide: str) -> None:
    with pytest.raises(ConfigurationError, match="más amplia que /8"):
        parse_trusted_proxies(too_wide)


@pytest.mark.parametrize("too_wide", ["::/1", "::/15"])
def test_una_red_ipv6_mas_amplia_que_16_se_rechaza(too_wide: str) -> None:
    with pytest.raises(ConfigurationError, match="más amplia que /16"):
        parse_trusted_proxies(too_wide)


@pytest.mark.parametrize("allowed", ["10.0.0.0/8", "fd00::/16", "8.8.8.8", "203.0.113.7/32"])
def test_el_tope_de_amplitud_acepta_redes_en_el_limite_e_ips_concretas(allowed: str) -> None:
    assert parse_trusted_proxies(allowed) == (allowed,)


@pytest.mark.parametrize(
    "embedding",
    ["::ffff:0:0/96", "::/96", "64:ff9b::/96", "::ffff:0:0/103", "::/16"],
)
def test_una_red_ipv6_que_incrusta_ipv4_se_juzga_por_su_prefijo_ipv4(embedding: str) -> None:
    with pytest.raises(ConfigurationError, match="equivalente IPv4"):
        parse_trusted_proxies(embedding)


@pytest.mark.parametrize(
    "allowed",
    ["::ffff:10.0.0.0/104", "::ffff:203.0.113.7", "64:ff9b::cb00:7100/120", "fd00::/16", "2001:db8::/32"],
)
def test_las_redes_ipv6_con_ipv4_incrustado_estrecho_y_las_ajenas_se_aceptan(allowed: str) -> None:
    assert len(parse_trusted_proxies(allowed)) == 1


def test_la_variable_llega_a_los_ajustes_al_cargarlos(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    isolate_from_real_dotenv(monkeypatch, tmp_path)
    for password_env in (OWNER_PASSWORD_ENV, APP_PASSWORD_ENV, WORKER_PASSWORD_ENV, BACKUP_PASSWORD_ENV):
        monkeypatch.setenv(password_env, "contrasena-de-prueba")
    monkeypatch.setenv("MELORA_TRUSTED_PROXIES", "172.18.0.0/16")

    assert load_settings().trusted_proxies == ("172.18.0.0/16",)
