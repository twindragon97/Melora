"""Cliente HTTP de imágenes, anti-SSRF (m27-artwork §1.3, S3).

Sólo descarga bytes a memoria y los devuelve con su `Content-Type`; decodificar
es de S4a y el reparto de cupos de S4b1. La URL sale siempre de un `ImageRef`
del proveedor, nunca de una petición del cliente.

Defensas, con la condición de la auditoría que cubre cada una:
- M2: sólo vale una dirección `is_global` tras desenvolver IPv4 mapeada, 6to4,
  Teredo y NAT64; si falla una cualquiera de las devueltas, se rechaza el host.
- L4: se conecta a la IP ya comprobada (`https://<ip>/`), con `Host` explícito y
  `sni_hostname` para que el certificado se verifique contra el nombre y no
  contra la IP. `verify` queda en el valor por defecto, nunca `False`.
- M1: `Accept-Encoding: identity`, cualquier otro `Content-Encoding` se rechaza
  y el tope cuenta bytes ya decodificados.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable
from dataclasses import dataclass
from typing import Final, Literal, Protocol

import httpx

from melora.providers.artwork_url import ALLOWED_ARTWORK_HOSTS

THUMBNAIL_MAX_BYTES: Final = 64 * 1024
COVER_MAX_BYTES: Final = 2 * 1024 * 1024
MAX_REDIRECTS: Final = 3
USER_AGENT: Final = "Melora/1 (image-fetch)"
COVER_CONNECT_TIMEOUT_SECONDS: Final = 2.0
COVER_READ_TIMEOUT_SECONDS: Final = 5.0
# La especificación no fija plazo total; elegido aquí (auditoría L-1/plazo total).
THUMBNAIL_DEADLINE_SECONDS: Final = 10.0
COVER_DEADLINE_SECONDS: Final = 30.0

_REDIRECT_STATUSES: Final = frozenset({301, 302, 303, 307, 308})
_HTTPS_PORT: Final = 443
_NAT64_WELL_KNOWN = ipaddress.ip_network("64:ff9b::/96")
_NAT64_LOCAL_USE = ipaddress.ip_network("64:ff9b:1::/48")
_IPV4_COMPATIBLE = ipaddress.ip_network("::/96")
# Rangos que `is_global` ha tratado como globales según la versión de CPython (L-1:
# `fec0::/10` lo es en 3.12 y 3.14). Se niegan por nombre para no depender de ella;
# el resto es cinturón por si una versión futura o pasada cambia su tabla.
_DENIED_NETWORKS: Final = tuple(
    ipaddress.ip_network(text)
    for text in (
        "fec0::/10",
        "100::/64",
        "2001:db8::/32",
        "0.0.0.0/8",
        "192.0.0.0/24",
        "198.18.0.0/15",
        "192.0.2.0/24",
        "198.51.100.0/24",
        "203.0.113.0/24",
        "240.0.0.0/4",
    )
)

ImageKind = Literal["thumbnail", "cover"]
Resolver = Callable[[str], Awaitable[list[str]]]


class ImageFetchError(Exception):
    """Descarga rechazada. `reason` es estable; el mensaje no lleva datos del host remoto."""

    def __init__(self, reason: str, status_code: int | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        # Sólo con `bad_status`: quien descarga decide con él si frena el host (S4b1).
        self.status_code = status_code


@dataclass(frozen=True, slots=True)
class FetchedImage:
    content: bytes
    content_type: str
    final_url: str


class _FetchedResponse(Protocol):
    status_code: int
    headers: httpx.Headers

    def aiter_bytes(self) -> AsyncIterator[bytes]: ...


class _StreamedResponse(Protocol):
    def aiter_bytes(self) -> AsyncIterator[bytes]: ...


async def resolve_with_getaddrinfo(host: str) -> list[str]:
    infos = await asyncio.get_running_loop().getaddrinfo(
        host, _HTTPS_PORT, type=socket.SOCK_STREAM
    )
    return list(dict.fromkeys(str(info[4][0]).split("%", 1)[0] for info in infos))


def is_allowed_address(text: str) -> bool:
    """Lista de permitidas: `is_global` también para toda IPv4 embebida (M2)."""
    try:
        address = ipaddress.ip_address(text)
    except ValueError:
        return False
    for candidate in _with_embedded(address):
        if candidate is None or not candidate.is_global:
            return False
        if any(candidate in network for network in _DENIED_NETWORKS):
            return False
    return True


def _with_embedded(
    address: ipaddress.IPv4Address | ipaddress.IPv6Address,
) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address | None]:
    found: list[ipaddress.IPv4Address | ipaddress.IPv6Address | None] = [address]
    if not isinstance(address, ipaddress.IPv6Address):
        return found
    if address.ipv4_mapped is not None:
        found.append(address.ipv4_mapped)
    if address.sixtofour is not None:
        found.append(address.sixtofour)
    if address.teredo is not None:
        server, client = address.teredo
        found.extend([server, client])
    if address in _NAT64_LOCAL_USE or address in _IPV4_COMPATIBLE:
        found.append(None)
    elif address in _NAT64_WELL_KNOWN:
        found.append(ipaddress.IPv4Address(int(address) & 0xFFFFFFFF))
    return found


class ImageFetcher:
    """Descarga una imagen del CDN permitido. El resolutor, la lista y el transporte
    se inyectan sólo aquí, para las pruebas; producción usa los valores por defecto."""

    def __init__(
        self,
        *,
        resolver: Resolver = resolve_with_getaddrinfo,
        allowed_hosts: Iterable[str] = ALLOWED_ARTWORK_HOSTS,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._resolver = resolver
        self._allowed_hosts = frozenset(allowed_hosts)
        # `verify` no se pasa nunca: el valor por defecto verifica la cadena y el nombre.
        # `trust_env=False`: sin proxies ni certificados del entorno.
        self._client = httpx.AsyncClient(
            transport=transport,
            trust_env=False,
            follow_redirects=False,
            headers={"User-Agent": USER_AGENT, "Accept-Encoding": "identity"},
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def fetch(
        self,
        url: str,
        *,
        kind: ImageKind,
        connect_timeout: float = COVER_CONNECT_TIMEOUT_SECONDS,
        read_timeout: float = COVER_READ_TIMEOUT_SECONDS,
    ) -> FetchedImage:
        max_bytes = THUMBNAIL_MAX_BYTES if kind == "thumbnail" else COVER_MAX_BYTES
        timeout = httpx.Timeout(
            connect=connect_timeout, read=read_timeout, write=read_timeout, pool=connect_timeout
        )
        deadline = THUMBNAIL_DEADLINE_SECONDS if kind == "thumbnail" else COVER_DEADLINE_SECONDS
        # Los plazos por operación no acotan un servidor que gotea un byte cada pocos
        # segundos; éste cubre todas las redirecciones y la lectura del cuerpo.
        try:
            async with asyncio.timeout(deadline):
                return await self._fetch_following_redirects(url, max_bytes, timeout)
        except TimeoutError as error:
            raise ImageFetchError("deadline_exceeded") from error

    async def _fetch_following_redirects(
        self, url: str, max_bytes: int, timeout: httpx.Timeout
    ) -> FetchedImage:
        current = url
        for _ in range(MAX_REDIRECTS + 1):
            parsed = self._checked_url(current)
            addresses = await self._checked_addresses(parsed.host)
            response_or_location = await self._get_pinned(
                parsed, addresses, max_bytes, timeout
            )
            if isinstance(response_or_location, FetchedImage):
                return response_or_location
            current = str(parsed.join(response_or_location))
        raise ImageFetchError("too_many_redirects")

    def _checked_url(self, url: str) -> httpx.URL:
        try:
            parsed = httpx.URL(url)
        except (httpx.InvalidURL, ValueError) as error:
            raise ImageFetchError("invalid_url") from error
        if parsed.scheme != "https" or parsed.userinfo:
            raise ImageFetchError("url_not_allowed")
        if parsed.port not in (None, _HTTPS_PORT):
            raise ImageFetchError("url_not_allowed")
        try:
            ipaddress.ip_address(parsed.host.strip("[]"))
        except ValueError:
            pass
        else:
            raise ImageFetchError("url_not_allowed")
        if parsed.host not in self._allowed_hosts:
            raise ImageFetchError("host_not_allowed")
        return parsed

    async def _checked_addresses(self, host: str) -> list[str]:
        addresses = await self._resolver(host)
        if not addresses or not all(is_allowed_address(a) for a in addresses):
            raise ImageFetchError("address_not_allowed")
        return addresses

    async def _get_pinned(
        self, parsed: httpx.URL, addresses: list[str], max_bytes: int, timeout: httpx.Timeout
    ) -> FetchedImage | str:
        """Una petición a la primera dirección comprobada que conteste.

        Devuelve la imagen o, si es una redirección, el valor de `Location`.
        """
        for address in addresses:
            literal = f"[{address}]" if ":" in address else address
            target = f"https://{literal}{parsed.raw_path.decode('ascii')}"
            try:
                async with self._client.stream(
                    "GET",
                    target,
                    headers={"Host": parsed.host},
                    extensions={"sni_hostname": parsed.host, "timeout": timeout.as_dict()},
                ) as response:
                    return await self._read(response, parsed, max_bytes)
            except (httpx.ConnectError, httpx.ConnectTimeout):
                continue
            except httpx.HTTPError as error:
                raise ImageFetchError("transport_error") from error
            finally:
                self._client.cookies.clear()
        raise ImageFetchError("unreachable")

    async def _read(
        self, response: _FetchedResponse, parsed: httpx.URL, max_bytes: int
    ) -> FetchedImage | str:
        if response.status_code in _REDIRECT_STATUSES:
            location = response.headers.get("location")
            if not location:
                raise ImageFetchError("bad_redirect")
            return location
        if response.status_code != 200:
            raise ImageFetchError("bad_status", response.status_code)
        encoding = response.headers.get("content-encoding", "identity").strip().lower()
        if encoding not in ("", "identity"):
            raise ImageFetchError("content_encoding_not_allowed")
        content_type = response.headers.get("content-type", "").split(";")[0].strip().lower()
        if not content_type.startswith("image/"):
            raise ImageFetchError("not_an_image")
        declared = response.headers.get("content-length")
        if declared is not None and declared.isdigit() and int(declared) > max_bytes:
            raise ImageFetchError("too_large")
        content = await read_capped(response, max_bytes)
        return FetchedImage(content=content, content_type=content_type, final_url=str(parsed))


async def read_capped(response: _StreamedResponse, max_bytes: int) -> bytes:
    """Lee hasta `max_bytes` de bytes ya decodificados; pasarse es un error (M1)."""
    chunks: list[bytes] = []
    total = 0
    async for chunk in response.aiter_bytes():
        total += len(chunk)
        if total > max_bytes:
            raise ImageFetchError("too_large")
        chunks.append(chunk)
    return b"".join(chunks)
