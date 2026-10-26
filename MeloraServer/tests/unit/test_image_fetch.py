"""S3 (M27): cliente HTTP de imágenes anti-SSRF. Sin red: DNS y transporte simulados."""

from __future__ import annotations

import asyncio
import gzip
import ssl
from collections.abc import AsyncIterator, Callable

import httpx
import pytest

from melora.media import image_fetch
from melora.media.image_fetch import (
    COVER_MAX_BYTES,
    THUMBNAIL_MAX_BYTES,
    ImageFetcher,
    ImageFetchError,
    is_allowed_address,
    read_capped,
)

HOST = "yt3.googleusercontent.com"
URL = f"https://{HOST}/abc_DEF-123"
GOOD_V4 = "142.250.74.110"
GOOD_V6 = "2a00:1450:4001:81b::2001"


def resolver_for(*addresses: str):
    calls: list[str] = []

    async def resolve(host: str) -> list[str]:
        calls.append(host)
        return list(addresses)

    resolve.calls = calls  # type: ignore[attr-defined]
    return resolve


def png_response(body: bytes = b"x" * 100, **headers: str) -> httpx.Response:
    return httpx.Response(200, content=body, headers={"content-type": "image/png", **headers})


def fetcher(
    handler: Callable[[httpx.Request], httpx.Response],
    *addresses: str,
    resolver=None,
) -> tuple[ImageFetcher, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    return (
        ImageFetcher(
            resolver=resolver or resolver_for(*(addresses or (GOOD_V4,))),
            transport=httpx.MockTransport(record),
        ),
        seen,
    )


# --- M2: direcciones -------------------------------------------------------


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "10.0.0.1",
        "169.254.169.254",
        "0.0.0.0",
        "100.64.0.1",
        "::1",
        "fd00:ec2::254",
        "fe80::1",
        "::ffff:127.0.0.1",
        "::ffff:169.254.169.254",
        "64:ff9b::a9fe:a9fe",
        "64:ff9b:1::1",
        "2002:7f00:1::",
        "2002:a9fe:a9fe::",
        "::7f00:1",
        "not-an-ip",
    ],
)
def test_forbidden_addresses_are_rejected(address: str) -> None:
    assert not is_allowed_address(address)


@pytest.mark.parametrize(
    "address",
    [
        "fec0::1",
        "feff::1",
        "100::1",
        "2001:db8::1",
        "192.0.0.8",
        "198.18.0.1",
        "192.0.2.1",
        "240.0.0.1",
        # IPv4 embebida en un rango negado: mapeada, 6to4 y servidor Teredo.
        "::ffff:192.0.2.1",
        "::ffff:240.0.0.1",
        "2002:c000:201::",
        "2001:0:c612:1:0:0:80ff:fffe",
    ],
)
def test_ranges_global_for_some_cpython_versions_are_denied_by_name(address: str) -> None:
    assert not is_allowed_address(address)


def test_teredo_with_private_embedded_ipv4_is_rejected() -> None:
    # 2001:0::/32: servidor 1.2.3.4 global, cliente ofuscado = 127.0.0.1 (xor 0xffffffff).
    assert not is_allowed_address("2001:0:102:304:0:0:80ff:fffe")


def test_global_addresses_are_allowed() -> None:
    assert is_allowed_address(GOOD_V4)
    assert is_allowed_address(GOOD_V6)


async def test_one_bad_address_rejects_the_whole_host() -> None:
    client, seen = fetcher(lambda r: png_response(), GOOD_V4, "127.0.0.1")
    with pytest.raises(ImageFetchError) as error:
        await client.fetch(URL, kind="cover")
    assert error.value.reason == "address_not_allowed"
    assert seen == []


async def test_ipv4_mapped_loopback_from_dns_is_rejected() -> None:
    client, seen = fetcher(lambda r: png_response(), "::ffff:127.0.0.1")
    with pytest.raises(ImageFetchError):
        await client.fetch(URL, kind="cover")
    assert seen == []


# --- URL y lista de permitidos ---------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "http://yt3.googleusercontent.com/a",
        "https://evil.example.com/a",
        "https://yt3.googleusercontent.com:8443/a",
        "https://user:pw@yt3.googleusercontent.com/a",
        "https://127.0.0.1/a",
        "https://[::1]/a",
        "https://yt3.googleusercontent.com.evil.com/a",
    ],
)
async def test_urls_outside_the_allowlist_never_resolve_or_connect(url: str) -> None:
    resolver = resolver_for(GOOD_V4)
    client, seen = fetcher(lambda r: png_response(), resolver=resolver)
    with pytest.raises(ImageFetchError):
        await client.fetch(url, kind="cover")
    assert resolver.calls == [] and seen == []


# --- L4: conexión fijada ---------------------------------------------------


async def test_connects_to_the_checked_ip_with_host_and_sni() -> None:
    client, seen = fetcher(lambda r: png_response(), GOOD_V4)
    result = await client.fetch(URL, kind="cover")
    request = seen[0]
    assert request.url.host == GOOD_V4
    assert request.headers["host"] == HOST
    assert request.extensions["sni_hostname"] == HOST
    assert result.content_type == "image/png" and result.final_url == URL


async def test_ipv6_is_bracketed() -> None:
    client, seen = fetcher(lambda r: png_response(), GOOD_V6)
    await client.fetch(URL, kind="cover")
    assert str(seen[0].url).startswith(f"https://[{GOOD_V6}]/")


async def test_second_dns_answer_cannot_change_the_destination() -> None:
    answers = iter([[GOOD_V4], ["127.0.0.1"]])

    async def rebinding(host: str) -> list[str]:
        return next(answers)

    client, seen = fetcher(lambda r: png_response(), resolver=rebinding)
    await client.fetch(URL, kind="cover")
    assert [r.url.host for r in seen] == [GOOD_V4]


def test_tls_verification_is_on_for_the_real_transport() -> None:
    """Sin red no se puede provocar un certificado erróneo: lo que sí se prueba es que
    el contexto TLS del cliente real exige cadena y nombre, y que `sni_hostname` (probado
    arriba) es lo que httpcore pasa como `server_hostname` al apretón (connection.py:151),
    así que un certificado que no sea el del host falla."""
    client = ImageFetcher(resolver=resolver_for(GOOD_V4))
    transport = client._client._transport  # noqa: SLF001
    context = transport._pool._ssl_context  # noqa: SLF001
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname is True


async def test_fixed_headers_no_env_and_no_cookies() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return png_response(**{"set-cookie": "a=b"})

    client, seen = fetcher(handler)
    await client.fetch(URL, kind="cover")
    await client.fetch(URL, kind="cover")
    assert seen[0].headers["accept-encoding"] == "identity"
    assert seen[0].headers["user-agent"].startswith("Melora/")
    assert "cookie" not in seen[1].headers
    assert client._client.trust_env is False  # noqa: SLF001


# --- redirecciones ----------------------------------------------------------


def redirect(location: str) -> httpx.Response:
    return httpx.Response(302, headers={"location": location})


async def test_redirect_is_followed_within_the_allowlist() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.headers["host"] == HOST:
            return redirect("https://lh3.googleusercontent.com/other")
        return png_response()

    client, seen = fetcher(handler)
    result = await client.fetch(URL, kind="cover")
    assert result.final_url == "https://lh3.googleusercontent.com/other"
    assert len(seen) == 2


@pytest.mark.parametrize(
    "target", ["https://evil.example.com/x", "https://127.0.0.1/x", "http://yt3.ggpht.com/x"]
)
async def test_redirect_to_a_forbidden_target_is_not_followed(target: str) -> None:
    client, seen = fetcher(lambda r: redirect(target))
    with pytest.raises(ImageFetchError):
        await client.fetch(URL, kind="cover")
    assert len(seen) == 1


async def test_each_redirect_hop_is_resolved_again() -> None:
    answers = {HOST: [GOOD_V4], "lh3.googleusercontent.com": ["10.0.0.5"]}

    async def per_host(host: str) -> list[str]:
        return answers[host]

    def handler(request: httpx.Request) -> httpx.Response:
        return redirect("https://lh3.googleusercontent.com/x")

    client, seen = fetcher(handler, resolver=per_host)
    with pytest.raises(ImageFetchError) as error:
        await client.fetch(URL, kind="cover")
    assert error.value.reason == "address_not_allowed" and len(seen) == 1


async def test_fourth_redirect_is_refused() -> None:
    client, seen = fetcher(lambda r: redirect(URL))
    with pytest.raises(ImageFetchError) as error:
        await client.fetch(URL, kind="cover")
    assert error.value.reason == "too_many_redirects"
    assert len(seen) == 4


async def test_three_redirects_then_success_is_allowed() -> None:
    hops = iter([redirect(URL)] * 3 + [png_response()])
    client, seen = fetcher(lambda r: next(hops))
    await client.fetch(URL, kind="cover")
    assert len(seen) == 4


# --- M1: topes y codificación ----------------------------------------------


async def test_gzip_bomb_is_rejected_by_content_encoding() -> None:
    bomb = gzip.compress(b"\0" * (20 * 1024 * 1024))
    assert len(bomb) < THUMBNAIL_MAX_BYTES  # pasaría un tope contado en el cable
    client, _ = fetcher(lambda r: png_response(bomb, **{"content-encoding": "gzip"}))
    with pytest.raises(ImageFetchError) as error:
        await client.fetch(URL, kind="thumbnail")
    assert error.value.reason == "content_encoding_not_allowed"


async def test_cap_counts_decoded_bytes_not_wire_bytes() -> None:
    class Decoded:
        """Lo decodificado es mucho mayor que lo que viajó (lo que haría una bomba)."""

        async def aiter_bytes(self) -> AsyncIterator[bytes]:
            for _ in range(3):
                yield b"\0" * 40_000

        async def aiter_raw(self) -> AsyncIterator[bytes]:
            yield b"x" * 100

    with pytest.raises(ImageFetchError) as error:
        await read_capped(Decoded(), THUMBNAIL_MAX_BYTES)
    assert error.value.reason == "too_large"


async def test_oversized_content_length_is_rejected_before_reading() -> None:
    class Unreadable(httpx.AsyncByteStream):
        async def __aiter__(self) -> AsyncIterator[bytes]:
            raise AssertionError("body must not be read")
            yield b""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "image/png", "content-length": str(THUMBNAIL_MAX_BYTES + 1)},
            stream=Unreadable(),
        )

    client, _ = fetcher(handler)
    with pytest.raises(ImageFetchError) as error:
        await client.fetch(URL, kind="thumbnail")
    assert error.value.reason == "too_large"


async def test_thumbnail_and_cover_caps_differ() -> None:
    body = b"x" * (THUMBNAIL_MAX_BYTES + 1)
    client, _ = fetcher(lambda r: png_response(body))
    with pytest.raises(ImageFetchError):
        await client.fetch(URL, kind="thumbnail")
    assert (await client.fetch(URL, kind="cover")).content == body
    big = b"x" * (COVER_MAX_BYTES + 1)
    client, _ = fetcher(lambda r: png_response(big))
    with pytest.raises(ImageFetchError):
        await client.fetch(URL, kind="cover")


@pytest.mark.parametrize("kind", ["thumbnail", "cover"])
async def test_dripping_server_is_cut_off_by_the_overall_deadline(
    monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    monkeypatch.setattr(image_fetch, "THUMBNAIL_DEADLINE_SECONDS", 0.3)
    monkeypatch.setattr(image_fetch, "COVER_DEADLINE_SECONDS", 0.3)

    class Dripping(httpx.AsyncByteStream):
        async def __aiter__(self) -> AsyncIterator[bytes]:
            while True:  # cada byte llega antes del plazo por operación
                await asyncio.sleep(0.05)
                yield b"x"

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "image/png"}, stream=Dripping())

    client, _ = fetcher(handler)
    with pytest.raises(ImageFetchError) as error:
        # Tope propio: si el plazo total faltara, la prueba falla en vez de colgarse.
        await asyncio.wait_for(client.fetch(URL, kind=kind), timeout=5)  # type: ignore[arg-type]
    assert error.value.reason == "deadline_exceeded"
    assert error.value.status_code is None  # no frena el host como throttle


async def test_non_image_and_bad_status_are_rejected() -> None:
    client, _ = fetcher(lambda r: httpx.Response(200, content=b"x", headers={"content-type": "text/html"}))
    with pytest.raises(ImageFetchError):
        await client.fetch(URL, kind="cover")
    client, _ = fetcher(lambda r: httpx.Response(404))
    with pytest.raises(ImageFetchError):
        await client.fetch(URL, kind="cover")
