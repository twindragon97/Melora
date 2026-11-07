"""Base de los enlaces de invitación y reset (M24a-3, ADR-0039 §4, B5).

Módulo puro: sin E/S y sin DNS. Decide qué base se pone delante del código
de un enlace y valida la que manda el cliente, que es entrada no confiable:
un enlace con un esquema o un host manipulados acabaría en el correo o el
portapapeles de otra persona.

`Host` y `X-Forwarded-*` nunca construyen la base; `is_valid_link_host` solo
sirve para que la página `/invite/{código}` decida si puede mostrar el `Host`.
"""

from __future__ import annotations

import ipaddress
import re

# Tope de la dirección completa que acepta el servidor del cliente.
MAX_LINK_BASE_LENGTH = 2048
# RFC 1035: 63 por etiqueta y 253 en total para un nombre DNS.
MAX_DNS_LABEL_LENGTH = 63
MAX_DNS_NAME_LENGTH = 253
MAX_PORT = 65535

_ALLOWED_SCHEMES = ("http", "https")
_DNS_LABEL = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?")
_ASCII_DIGITS = re.compile(r"[0-9]+")
_IPV4_SHAPE = re.compile(r"[0-9.]+")

# `http` sin cifrar solo es tolerable dentro de la red local: se comprueba
# por sintaxis, nunca resolviendo nombres. No se usa `is_private` de
# `ipaddress` porque incluye rangos de documentación y `0.0.0.0`.
_PRIVATE_NETWORKS = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("fc00::/7"),
)


class InvalidLinkBase(ValueError):
    """Base de enlace rechazada. El motivo nunca incluye el valor recibido."""


def _is_local_address(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return (
        address.is_loopback
        or address.is_link_local
        or any(address in network for network in _PRIVATE_NETWORKS if network.version == address.version)
    )


def _parse_port(text: str) -> int:
    if not _ASCII_DIGITS.fullmatch(text):
        raise InvalidLinkBase("el puerto no es numérico")
    port = int(text)
    if not 1 <= port <= MAX_PORT:
        raise InvalidLinkBase("el puerto está fuera de rango")
    return port


def _parse_host(text: str) -> tuple[str, ipaddress.IPv4Address | ipaddress.IPv6Address | None]:
    """Devuelve el host normalizado y su IP si es literal."""
    if not text:
        raise InvalidLinkBase("falta el host")
    if _IPV4_SHAPE.fullmatch(text):
        try:
            return text, ipaddress.IPv4Address(text)
        except ValueError:
            raise InvalidLinkBase("la IPv4 no es válida") from None
    if len(text) > MAX_DNS_NAME_LENGTH:
        raise InvalidLinkBase("el nombre del host es demasiado largo")
    for label in text.split("."):
        if len(label) > MAX_DNS_LABEL_LENGTH:
            raise InvalidLinkBase("una etiqueta del host es demasiado larga")
        if not _DNS_LABEL.fullmatch(label):
            raise InvalidLinkBase("el nombre del host no es válido")
    return text.lower(), None


def _parse_authority(
    authority: str,
) -> tuple[str, ipaddress.IPv4Address | ipaddress.IPv6Address | None, int | None]:
    """Valida `host[:puerto]`. Devuelve host (con corchetes si es IPv6), IP y puerto."""
    if "@" in authority:
        raise InvalidLinkBase("no se admite userinfo")
    if authority.startswith("["):
        end = authority.find("]")
        if end == -1:
            raise InvalidLinkBase("falta el corchete de cierre de la IPv6")
        try:
            address = ipaddress.IPv6Address(authority[1:end])
        except ValueError:
            raise InvalidLinkBase("la IPv6 no es válida") from None
        # `IPv6Address` acepta cualquier texto tras `%` y `.compressed` lo devuelve tal cual.
        if address.scope_id is not None:
            raise InvalidLinkBase("una IPv6 con zona no sirve en un enlace para compartir")
        rest = authority[end + 1 :]
        host = f"[{address.compressed}]"
        if not rest:
            return host, address, None
        if not rest.startswith(":"):
            raise InvalidLinkBase("sobra texto tras la IPv6")
        return host, address, _parse_port(rest[1:])
    if authority.count(":") > 1:
        raise InvalidLinkBase("una IPv6 debe ir entre corchetes")
    host_text, separator, port_text = authority.partition(":")
    host, address = _parse_host(host_text)
    return host, address, _parse_port(port_text) if separator else None


def _reject_unsafe_characters(value: str) -> None:
    if any(ord(char) <= 0x20 or ord(char) >= 0x7F or char == "\\" for char in value):
        raise InvalidLinkBase("contiene espacios, caracteres de control o no ASCII")


def validate_client_base_url(raw: str) -> str:
    """Normaliza la base que manda el cliente (sin barra final) o lanza `InvalidLinkBase`."""
    if len(raw) > MAX_LINK_BASE_LENGTH:
        raise InvalidLinkBase("la dirección es demasiado larga")
    _reject_unsafe_characters(raw)
    scheme, separator, rest = raw.partition("://")
    scheme = scheme.lower()
    if not separator or scheme not in _ALLOWED_SCHEMES:
        raise InvalidLinkBase("solo se admite http o https")
    if "?" in rest or "#" in rest:
        raise InvalidLinkBase("no se admiten consulta ni fragmento")
    authority, slash, path = rest.partition("/")
    if slash and path:
        raise InvalidLinkBase("no se admite ruta")
    host, address, port = _parse_authority(authority)
    if scheme == "http":
        is_local = host == "localhost" or (address is not None and _is_local_address(address))
        if not is_local:
            raise InvalidLinkBase("http solo se admite para localhost o una IP privada")
    return f"{scheme}://{host}" + (f":{port}" if port is not None else "")


def is_valid_link_host(host_header: str) -> bool:
    """Indica si `host_header` (`host[:puerto]`, sin esquema) tiene sintaxis segura."""
    if len(host_header) > MAX_DNS_NAME_LENGTH + len(":65535"):
        return False
    try:
        _reject_unsafe_characters(host_header)
        if any(char in host_header for char in "/?#"):
            return False
        _parse_authority(host_header)
    except InvalidLinkBase:
        return False
    return True


def link_base(public_url: str | None, client_base_url: str | None) -> str:
    """`MELORA_PUBLIC_URL` gana si existe (ya validada al arrancar); si no, la del cliente."""
    if public_url:
        return public_url
    if not client_base_url:
        raise InvalidLinkBase("falta la dirección base del enlace")
    return validate_client_base_url(client_base_url)
