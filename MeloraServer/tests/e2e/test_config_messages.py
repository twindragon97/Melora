"""Con configuración inválida el api nombra cada variable, no repite su valor y no migra nada."""

from __future__ import annotations

import subprocess
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.e2e

OBSERVE_TIMEOUT_SECONDS = 150
LISTEN_RATE_VARIABLE = "MELORA_LISTEN_RATE_LIMIT_PER_MINUTE"
PLAYLIST_ITEMS_VARIABLE = "MELORA_PLAYLIST_ITEMS_MAX"
FIRST_SECRET_VALUE = "abc-valor-secreto"
SECOND_SECRET_VALUE = "xyz-otro-secreto"
HEADER_PREFIX = "Configuración inválida ("


def invalid_integer_message(variable: str, value: str) -> str:
    return f"{variable} no es un entero válido (llegaron {len(value)} caracteres)."


def write_api_override(directory: Path, environment: dict[str, str]) -> Path:
    """Compose de anulación que cambia el entorno sólo del servicio api."""
    lines = ["services:", "  api:", "    environment:"]
    lines += [f"      {name}: '{value}'" for name, value in environment.items()]
    path = directory / "api-override.yml"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def api_container_id(stack) -> str:
    return stack.compose("ps", "--all", "-q", "api").stdout.strip()


def inspect_api(stack, template: str) -> str:
    return subprocess.run(
        ["docker", "inspect", "--format", template, api_container_id(stack)],
        check=True, capture_output=True, text=True, timeout=60,
    ).stdout.strip()


def api_log(stack) -> str:
    result = stack.compose("logs", "--no-color", "api", check=False)
    return result.stdout + result.stderr


def wait_until_api_failed_with_message(stack, message: str) -> str:
    """El contenedor se reinicia: se espera a verlo parado con error y con el mensaje ya en el log."""
    deadline = time.monotonic() + OBSERVE_TIMEOUT_SECONDS
    seen: list[str] = []
    while time.monotonic() < deadline:
        if api_container_id(stack):
            state = inspect_api(stack, "{{.State.Status}} {{.State.ExitCode}} {{.RestartCount}}")
            seen.append(state)
            status, exit_code, _ = state.split()
            if status != "running" and int(exit_code) != 0:
                log = api_log(stack)
                if message in log:
                    return log
        time.sleep(1)
    raise AssertionError(
        f"api no cayó con el mensaje esperado; estados vistos: {seen[-5:]}\n{api_log(stack)[-800:]}"
    )


@pytest.fixture
def invalid_config_stack(compose_stack_factory, tmp_path: Path):
    """Levanta la pila con el entorno del api alterado y la baja al acabar, también si la prueba falla."""
    started = []

    def start(environment: dict[str, str], expected_message: str):
        override = write_api_override(tmp_path, environment)
        stack = compose_stack_factory(start=False, extra_compose_files=[override])
        started.append(stack)
        # El worker espera a que api sea sano, así que `up` termina con error: es lo que se prueba.
        stack.compose("up", "-d", check=False)
        return stack, wait_until_api_failed_with_message(stack, expected_message)

    yield start
    for stack in started:
        stack.down()


def assert_not_healthy_and_no_migration(stack, log: str, first_message: str) -> None:
    health = inspect_api(stack, "{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}")
    assert health != "healthy"
    assert HEADER_PREFIX in log
    # Antes del primer mensaje no se ha aplicado ninguna migración. Alembic sí registra la carga de
    # sus complementos («setup plugin») al arrancar, antes de conectar: eso no es migrar.
    before_message = log.split(first_message, 1)[0].lower()
    assert "migrat" not in before_message
    assert "running upgrade" not in before_message


def test_one_invalid_variable_is_named_without_its_value_and_before_any_migration(
    invalid_config_stack,
) -> None:
    message = invalid_integer_message(LISTEN_RATE_VARIABLE, FIRST_SECRET_VALUE)
    stack, log = invalid_config_stack({LISTEN_RATE_VARIABLE: FIRST_SECRET_VALUE}, message)

    assert message in log
    assert "(1 error):" in log
    assert FIRST_SECRET_VALUE not in log
    assert_not_healthy_and_no_migration(stack, log, message)


def test_two_invalid_variables_are_reported_together_without_their_values(
    invalid_config_stack,
) -> None:
    first_message = invalid_integer_message(LISTEN_RATE_VARIABLE, FIRST_SECRET_VALUE)
    second_message = invalid_integer_message(PLAYLIST_ITEMS_VARIABLE, SECOND_SECRET_VALUE)
    stack, log = invalid_config_stack(
        {LISTEN_RATE_VARIABLE: FIRST_SECRET_VALUE, PLAYLIST_ITEMS_VARIABLE: SECOND_SECRET_VALUE},
        first_message,
    )

    assert first_message in log
    assert second_message in log
    assert "(2 errores)" in log
    assert FIRST_SECRET_VALUE not in log
    assert SECOND_SECRET_VALUE not in log
    assert_not_healthy_and_no_migration(stack, log, first_message)
