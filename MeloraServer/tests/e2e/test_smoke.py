from __future__ import annotations

import json
import subprocess
import urllib.request

import pytest

pytestmark = pytest.mark.e2e


def docker_lines(*args: str) -> list[str]:
    output = subprocess.run(
        ["docker", *args], capture_output=True, text=True, timeout=60, check=True
    ).stdout
    return [line for line in output.splitlines() if line.strip()]


def api_environment(stack) -> dict[str, str]:
    config = json.loads(stack.compose("config", "--format", "json").stdout)
    return config["services"]["api"]["environment"]


def test_extra_env_and_rewrite_env_reach_compose_config(compose_stack_factory) -> None:
    first_url = "http://first.example.test"
    stack = compose_stack_factory(start=False, extra_env={"MELORA_PUBLIC_URL": first_url})
    before = api_environment(stack)
    assert before["MELORA_PUBLIC_URL"] == first_url
    owner_password = stack.owner_password

    second_url = "http://second.example.test"
    stack.rewrite_env(MELORA_PUBLIC_URL=second_url)
    after = api_environment(stack)
    assert after["MELORA_PUBLIC_URL"] == second_url
    # Se compara sin que un fallo vuelque los valores: son contraseñas.
    passwords_kept = (
        after["MELORA_DB_APP_PASSWORD"] == before["MELORA_DB_APP_PASSWORD"]
        and after["MELORA_DB_OWNER_PASSWORD"] == before["MELORA_DB_OWNER_PASSWORD"]
        and after["MELORA_OWNER_PASSWORD"] == owner_password == stack.owner_password
    )
    assert passwords_kept

    stack.rewrite_env(MELORA_PUBLIC_URL=None)
    assert not api_environment(stack).get("MELORA_PUBLIC_URL")


def test_stack_healthz_and_clean_teardown(compose_stack_factory) -> None:
    stack = compose_stack_factory()
    label = f"label=com.docker.compose.project={stack.project}"

    config = stack.compose("config").stdout
    # Sin volcar `config` en un fallo: contiene las contraseñas.
    port_published = str(stack.port) in config
    pull_never = "pull_policy: never" in config
    assert port_published
    assert pull_never

    with urllib.request.urlopen(f"{stack.base_url}/healthz", timeout=10) as response:
        assert response.status == 200
    assert docker_lines("ps", "-a", "--filter", label, "-q"), "el proyecto no tiene contenedores"

    stack.down()

    assert docker_lines("ps", "-a", "--filter", label, "-q") == []
    assert docker_lines("volume", "ls", "--filter", label, "-q") == []
