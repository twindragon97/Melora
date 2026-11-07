"""Base de enlaces de invitación (M24a-3, ADR-0039 §4, B5)."""

from __future__ import annotations

import pytest

from melora.identity.link_base import (
    InvalidLinkBase,
    is_valid_link_host,
    link_base,
    validate_client_base_url,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("http://10.0.2.2:8000", "http://10.0.2.2:8000"),
        ("http://localhost:8000/", "http://localhost:8000"),
        ("http://192.168.1.10", "http://192.168.1.10"),
        ("https://melora.example", "https://melora.example"),
        ("HTTPS://Melora.Example/", "https://melora.example"),
        ("http://[fd00::1]:8000", "http://[fd00::1]:8000"),
        ("http://127.0.0.1", "http://127.0.0.1"),
        ("http://169.254.1.1", "http://169.254.1.1"),
        ("http://172.16.0.5", "http://172.16.0.5"),
    ],
)
def test_accepts_valid_bases(raw: str, expected: str) -> None:
    assert validate_client_base_url(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "javascript:alert(1)",
        "ftp://10.0.0.1",
        "10.0.0.1",
        "http://u:p@10.0.0.1",
        "https://melora.example/x",
        "http://10.0.0.1/x",
        "https://melora.example?a=1",
        "https://melora.example/?a=1",
        "https://melora.example#frag",
        "http://8.8.8.8",
        "http://172.32.0.1",
        "http://melora.example",
        "https://::1",
        "https://fd00::1:8000",
        "https://melora.example:abc",
        "https://melora.example:65536",
        "https://melora.example:0",
        "https://melora.example:",
        "https://" + "a" * 64 + ".example",
        "https://" + ".".join(["a" * 60] * 5),
        "https://melora.example/" + "a" * 2100,
        "https://melora .example",
        "https://melora.example\n",
        "https://melora\x00.example",
        "https://",
        "https://-bad.example",
        "https://999.1.1.1",
        "https://[fd00::1",
        "https://[fd00::1]x",
        "https://melora.example\\x",
        'http://[fe80::1%"onmouseover="alert(1)"x=\']',
        "https://[::1%javascript:alert(1)]",
        "http://[fe80::1%x]",
    ],
)
def test_rejects_invalid_bases(raw: str) -> None:
    with pytest.raises(InvalidLinkBase):
        validate_client_base_url(raw)


def test_reason_does_not_repeat_the_value() -> None:
    secret = "http://user:s3cr3tpass@10.0.0.1"
    with pytest.raises(InvalidLinkBase) as caught:
        validate_client_base_url(secret)
    assert "s3cr3tpass" not in str(caught.value)


@pytest.mark.parametrize(
    "host", ["melora.example", "melora.example:8000", "10.0.2.2:8000", "localhost", "[fd00::1]:8000", "[fe80::1]", "[::1]:8000"]
)
def test_valid_link_hosts(host: str) -> None:
    assert is_valid_link_host(host)


@pytest.mark.parametrize(
    "host",
    ["", "a b", "evil.example/x", "u@evil.example", "::1", "x.example:99999", "a" * 70 + ".example", "evil.example\r\n",
     "[fe80::1%x]", '[fe80::1%"><x>]:80'],
)
def test_invalid_link_hosts(host: str) -> None:
    assert not is_valid_link_host(host)


def test_link_base_prefers_public_url() -> None:
    assert link_base("https://public.example", "http://10.0.0.1") == "https://public.example"
    assert link_base("https://public.example", "javascript:x") == "https://public.example"


def test_link_base_validates_client_value_without_public_url() -> None:
    assert link_base(None, "http://10.0.2.2:8000/") == "http://10.0.2.2:8000"
    with pytest.raises(InvalidLinkBase):
        link_base(None, "http://8.8.8.8")


@pytest.mark.parametrize("client", [None, ""])
def test_link_base_requires_a_base(client: str | None) -> None:
    with pytest.raises(InvalidLinkBase):
        link_base(None, client)
