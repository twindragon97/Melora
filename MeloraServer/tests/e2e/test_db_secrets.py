"""El compose publicado arranca entero con contraseñas de base que genera él mismo."""

from __future__ import annotations

import json
import os
import re
import subprocess

import pytest

pytestmark = pytest.mark.e2e

ROLES = ("superuser", "owner", "app", "worker", "backup")
PASSWORD_PATTERN = re.compile(r"[0-9a-f]{64}")
ALIGNED_MARKER = "contraseña alineada"
DATABASE_NAME = "melora"
APP_ROLE = "melora_app"
POSTGRES_IMAGE = "postgres:16-alpine"


def read_passwords(stack) -> dict[str, str]:
    """Lee del contenedor postgres el fichero de contraseña de cada rol."""
    return {
        role: stack.compose(
            "exec", "-T", "postgres", "cat", f"/run/melora/db/{role}/password"
        ).stdout.strip()
        for role in ROLES
    }


def service_health(stack) -> dict[str, str]:
    """Salud de cada servicio; el worker no tiene healthcheck, así que se informa su estado."""
    output = stack.compose("ps", "--all", "--format", "json").stdout
    rows = [json.loads(line) for line in output.splitlines() if line.strip()]
    return {row["Service"]: row.get("Health") or row["State"] for row in rows}


def aligned_count(stack) -> int:
    logs = stack.compose("logs", "--no-color", "postgres").stdout
    return logs.count(ALIGNED_MARKER)


@pytest.fixture(scope="module")
def stack(compose_stack_factory):
    return compose_stack_factory()


@pytest.fixture(scope="module")
def initial_passwords(stack) -> dict[str, str]:
    return read_passwords(stack)


def test_clean_deploy_without_database_passwords_is_healthy(stack, initial_passwords) -> None:
    env_names = set(stack.env_file.read_text(encoding="utf-8").replace("=", "\n").split())
    assert not [name for name in env_names if name.startswith("MELORA_DB_") and name.endswith("_PASSWORD")]

    health = service_health(stack)
    assert health["api"] == "healthy"
    assert health["worker"] == "running"

    # Se comprueba la forma sin volcar los valores: son contraseñas.
    shapes = {role: bool(PASSWORD_PATTERN.fullmatch(value)) for role, value in initial_passwords.items()}
    assert shapes == {role: True for role in ROLES}
    assert len(set(initial_passwords.values())) == len(ROLES)


def test_restart_keeps_passwords_and_realigns_roles(stack, initial_passwords) -> None:
    aligned_before = aligned_count(stack)

    stack.compose("restart", "postgres", "api", "worker")
    stack.compose("up", "-d", "--wait", "--wait-timeout", "180", timeout=300)
    stack._wait_for_healthz()

    health = service_health(stack)
    assert health["api"] == "healthy"
    assert health["worker"] == "running"

    after = read_passwords(stack)
    unchanged = {role: after[role] == initial_passwords[role] for role in ROLES}
    assert unchanged == {role: True for role in ROLES}
    assert aligned_count(stack) - aligned_before == len(ROLES)


def test_app_password_from_file_logs_in_over_tcp_from_another_container(stack, initial_passwords) -> None:
    # Desde otro contenedor y por la red del proyecto: dentro de postgres el bucle local es `trust`.
    def run_psql(password: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [
                "docker", "run", "--rm", "--network", f"{stack.project}_default",
                "-e", "PGPASSWORD", "-e", "PGCONNECT_TIMEOUT=10",
                POSTGRES_IMAGE,
                "psql", "-h", "postgres", "-U", APP_ROLE, "-d", DATABASE_NAME,
                "-tAc", "select current_user",
            ],
            capture_output=True, text=True, timeout=120,
            env={**os.environ, "PGPASSWORD": password, "MSYS_NO_PATHCONV": "1"},
        )

    accepted = run_psql(initial_passwords["app"])
    assert (accepted.returncode, accepted.stdout.strip()) == (0, APP_ROLE)

    # Contraprueba: con otra contraseña la misma vía sí rechaza, así que el verde no es de `trust`.
    rejected = run_psql(initial_passwords["owner"])
    assert rejected.returncode != 0


def test_no_database_password_appears_in_project_logs(stack, initial_passwords) -> None:
    logs = stack.compose("logs", "--no-color").stdout
    leaked = [role for role, value in initial_passwords.items() if value in logs]
    assert leaked == []
