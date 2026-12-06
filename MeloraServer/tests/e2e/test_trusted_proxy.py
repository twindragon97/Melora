"""`MELORA_TRUSTED_PROXIES` con un proxy real en la red del compose: el límite por IP sigue a la cabecera sólo si el origen es de confianza.

El proxy es un contenedor más de la red del proyecto. Se confía únicamente en su IP, no en la subred: el tráfico
del puerto publicado llega desde la pasarela de esa misma subred y quedaría de confianza también.
"""

from __future__ import annotations

import json
import os
import subprocess
import urllib.error
import urllib.request
from collections.abc import Iterator

import pytest

pytestmark = pytest.mark.e2e

API_IMAGE = "melora-e2e/api:latest"
LOGIN_PATH = "/api/v1/auth/login"
LOGIN_LIMIT_PER_MINUTE = 5
BAD_CREDENTIALS = 401

# Cada petición se manda desde dentro del contenedor proxy; imprime los códigos HTTP en orden.
SEND_SCRIPT = """
import json, sys, urllib.error, urllib.request
url = sys.argv[1]
codes = []
for forwarded_for in sys.argv[2:]:
    request = urllib.request.Request(
        url,
        data=json.dumps({"username": "nobody", "password": "wrong-password"}).encode(),
        headers={"Content-Type": "application/json", "X-Forwarded-For": forwarded_for},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            codes.append(response.status)
    except urllib.error.HTTPError as error:
        codes.append(error.code)
print(json.dumps(codes))
"""


def docker(*args: str, check: bool = True, timeout: float = 120) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["docker", *args], capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=timeout, check=check, env={**os.environ, "MSYS_NO_PATHCONV": "1"},
    )


@pytest.fixture(scope="module")
def stack(compose_stack_factory):
    return compose_stack_factory()


@pytest.fixture(scope="module")
def proxy(stack) -> Iterator[tuple[str, str]]:
    """Contenedor en la red del compose; devuelve (nombre, IP). Se retira antes de que la pila se desmonte."""
    name = f"{stack.project}-proxy"
    network = f"{stack.project}_default"
    try:
        docker(
            "run", "-d", "--rm", "--name", name, "--network", network,
            "--entrypoint", "python", API_IMAGE, "-c", "import time; time.sleep(3600)",
        )
        template = f'{{{{(index .NetworkSettings.Networks "{network}").IPAddress}}}}'
        address = docker("inspect", "-f", template, name).stdout.strip()
        assert address, "el contenedor proxy no tiene IP en la red del compose"
        yield name, address
    finally:
        docker("rm", "-f", name, check=False)


def configure_trusted_proxies(stack, value: str) -> None:
    """Fija la variable y fuerza la recreación de `api`: el contador de límites vive en memoria y así empieza a cero."""
    stack.rewrite_env(MELORA_TRUSTED_PROXIES=value)
    stack.compose("up", "-d", "--force-recreate", "--no-deps", "api")
    stack.up()


def send_from_proxy(proxy_name: str, stack, forwarded_for: list[str]) -> list[int]:
    result = docker(
        "exec", proxy_name, "python", "-c", SEND_SCRIPT, f"http://api:8000{LOGIN_PATH}", *forwarded_for,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(f"docker exec falló ({result.returncode}): {result.stderr}")
    return json.loads(result.stdout)


def send_from_host(stack, forwarded_for: list[str]) -> list[int]:
    codes = []
    for header_value in forwarded_for:
        request = urllib.request.Request(
            f"{stack.base_url}{LOGIN_PATH}",
            data=json.dumps({"username": "nobody", "password": "wrong-password"}).encode(),
            headers={"Content-Type": "application/json", "X-Forwarded-For": header_value},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                codes.append(response.status)
        except urllib.error.HTTPError as error:
            codes.append(error.code)
    return codes


def test_trusted_proxy_gives_each_forwarded_ip_its_own_quota(stack, proxy) -> None:
    proxy_name, proxy_ip = proxy
    configure_trusted_proxies(stack, proxy_ip)

    ip_a, ip_b = "198.51.100.10", "198.51.100.20"
    codes_a = send_from_proxy(proxy_name, stack, [ip_a] * (LOGIN_LIMIT_PER_MINUTE + 1))
    assert codes_a[:LOGIN_LIMIT_PER_MINUTE] == [BAD_CREDENTIALS] * LOGIN_LIMIT_PER_MINUTE, codes_a
    assert codes_a[-1] == 429, f"la IP A debía agotar su cupo: {codes_a}"

    codes_b = send_from_proxy(proxy_name, stack, [ip_b])
    assert codes_b == [BAD_CREDENTIALS], f"la IP B debía conservar su cupo: {codes_b}"


def test_untrusted_origin_cannot_dodge_the_limit_by_forging_the_header(stack, proxy) -> None:
    _, proxy_ip = proxy
    configure_trusted_proxies(stack, proxy_ip)

    # El puerto publicado llega desde la pasarela, que no es el proxy: la cabecera se ignora.
    forged = [f"203.0.113.{index}" for index in range(1, LOGIN_LIMIT_PER_MINUTE + 4)]
    codes = send_from_host(stack, forged)
    assert codes[:LOGIN_LIMIT_PER_MINUTE] == [BAD_CREDENTIALS] * LOGIN_LIMIT_PER_MINUTE, codes
    assert 429 in codes[LOGIN_LIMIT_PER_MINUTE:], f"variar X-Forwarded-For no debe dar cupo nuevo: {codes}"


def test_without_the_variable_the_header_is_ignored_even_from_the_proxy(stack, proxy) -> None:
    proxy_name, _ = proxy
    configure_trusted_proxies(stack, "")

    forwarded = [f"192.0.2.{index}" for index in range(1, LOGIN_LIMIT_PER_MINUTE + 4)]
    codes = send_from_proxy(proxy_name, stack, forwarded)
    assert codes[:LOGIN_LIMIT_PER_MINUTE] == [BAD_CREDENTIALS] * LOGIN_LIMIT_PER_MINUTE, codes
    assert 429 in codes[LOGIN_LIMIT_PER_MINUTE:], f"sin la variable todos comparten el cupo del proxy: {codes}"
