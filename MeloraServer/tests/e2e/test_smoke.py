from __future__ import annotations

import subprocess
import urllib.request

import pytest

pytestmark = pytest.mark.e2e


def docker_lines(*args: str) -> list[str]:
    output = subprocess.run(
        ["docker", *args], capture_output=True, text=True, timeout=60, check=True
    ).stdout
    return [line for line in output.splitlines() if line.strip()]


def test_stack_healthz_and_clean_teardown(compose_stack_factory) -> None:
    stack = compose_stack_factory()
    label = f"label=com.docker.compose.project={stack.project}"

    config = stack.compose("config").stdout
    assert str(stack.port) in config
    assert "pull_policy: never" in config

    with urllib.request.urlopen(f"{stack.base_url}/healthz", timeout=10) as response:
        assert response.status == 200
    assert docker_lines("ps", "-a", "--filter", label, "-q"), "el proyecto no tiene contenedores"

    stack.down()

    assert docker_lines("ps", "-a", "--filter", label, "-q") == []
    assert docker_lines("volume", "ls", "--filter", label, "-q") == []
