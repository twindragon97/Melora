"""Si PostgreSQL rechaza la conexión del api, el log dice qué variable revisar y el proceso sale con código 5."""

from __future__ import annotations

import secrets
import subprocess
import time
from pathlib import Path

import pytest

from .test_db_secrets import Secret

pytestmark = pytest.mark.e2e

REJECTED_EXIT_CODE = 5
MISSING_DATABASE = "base_que_no_existe"
OBSERVE_TIMEOUT_SECONDS = 150

WRONG_PASSWORD_MESSAGE = (
    "PostgreSQL rechazó la autenticación al conectar con el rol «melora_owner»: "
    "revisa el usuario (MELORA_DB_OWNER_USER) y su contraseña (MELORA_DB_OWNER_PASSWORD). "
    "Reintentar no lo arregla."
)
MISSING_DATABASE_MESSAGE = (
    f"La base de datos «{MISSING_DATABASE}» no existe en PostgreSQL. "
    "Revisa la variable MELORA_DB_NAME; reintentar no lo arregla."
)


def write_api_override(directory: Path, environment: dict[str, str | Secret]) -> Path:
    """Compose de anulación que cambia el entorno sólo del servicio api."""
    lines = ["services:", "  api:", "    environment:"]
    lines += [
        f"      {name}: {value.value if isinstance(value, Secret) else value}"
        for name, value in environment.items()
    ]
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


def wait_until_api_exited_with_rejection(stack) -> None:
    """El contenedor se reinicia, así que se espera a verlo parado con el código de rechazo."""
    deadline = time.monotonic() + OBSERVE_TIMEOUT_SECONDS
    seen: list[str] = []
    while time.monotonic() < deadline:
        container = api_container_id(stack)
        if container:
            state = inspect_api(stack, "{{.State.Status}} {{.State.ExitCode}} {{.RestartCount}}")
            seen.append(state)
            status, exit_code, _ = state.split()
            if status != "running" and int(exit_code) == REJECTED_EXIT_CODE:
                return
        time.sleep(1)
    raise AssertionError(f"api no salió con código {REJECTED_EXIT_CODE}; estados vistos: {seen[-5:]}\n{api_log(stack)[-500:]}")


def api_log(stack) -> str:
    result = stack.compose("logs", "--no-color", "api", check=False)
    return result.stdout + result.stderr


@pytest.fixture
def rejected_stack(compose_stack_factory, tmp_path: Path):
    """Levanta la pila con el entorno del api alterado y la baja al acabar, también si la prueba falla."""
    started = []

    def start(environment: dict[str, str | Secret]):
        override = write_api_override(tmp_path, environment)
        stack = compose_stack_factory(start=False, extra_compose_files=[override])
        started.append(stack)
        # El worker espera a que api sea sano, así que `up` termina con error: es lo que se prueba.
        stack.compose("up", "-d", check=False)
        wait_until_api_exited_with_rejection(stack)
        return stack

    yield start
    for stack in started:
        stack.down()


def assert_not_healthy_and_clean_start(
    stack, log: str, message: str, *, forbidden: str | Secret
) -> None:
    health = inspect_api(stack, "{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}")
    assert health != "healthy"
    assert message in log
    # El booleano va fuera del `assert`: la introspección de pytest imprimiría el valor prohibido si fuera una contraseña.
    forbidden_text = forbidden.value if isinstance(forbidden, Secret) else forbidden
    forbidden_is_in_log = forbidden_text in log
    assert not forbidden_is_in_log, "el log contiene el texto prohibido"
    # Antes del mensaje no se ha aplicado ninguna migración. Alembic sí registra la carga de sus
    # complementos («setup plugin») al arrancar, antes de conectar: eso no es migrar.
    before_message = log.split(message, 1)[0].lower()
    assert "migrat" not in before_message
    assert "running upgrade" not in before_message


def test_wrong_owner_password_names_the_variables_and_exits_with_code_5(rejected_stack) -> None:
    wrong_password = Secret(secrets.token_hex(8))
    stack = rejected_stack({"MELORA_DB_OWNER_PASSWORD": wrong_password})

    assert_not_healthy_and_clean_start(
        stack, api_log(stack), WRONG_PASSWORD_MESSAGE, forbidden=wrong_password
    )


def test_missing_database_names_the_variable_and_exits_with_code_5(rejected_stack) -> None:
    stack = rejected_stack({"MELORA_DB_NAME": MISSING_DATABASE})

    log = api_log(stack)
    assert_not_healthy_and_clean_start(stack, log, MISSING_DATABASE_MESSAGE, forbidden="Traceback")
