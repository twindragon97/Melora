"""El compose publicado arranca entero con contraseñas de base que genera él mismo."""

from __future__ import annotations

import json
import os
import re
import secrets
import subprocess
from pathlib import Path

import pytest

from .conftest import SERVER_ROOT, compose_subprocess_environment, read_env_file, write_stack_override
from .secret import Secret

pytestmark = pytest.mark.e2e

ROLES = ("superuser", "owner", "app", "worker", "backup")
PASSWORD_PATTERN = re.compile(r"[0-9a-f]{64}")
ALIGNED_MARKER = "contraseña alineada"
DATABASE_NAME = "melora"
APP_ROLE = "melora_app"
POSTGRES_IMAGE = "postgres:16-alpine"
# Sólo las imágenes construidas en local para api y worker; postgres queda con la oficial del compose anterior.
PREVIOUS_OVERRIDE = """\
services:
  api:
    image: melora-e2e/api:latest
    pull_policy: never
  worker:
    image: melora-e2e/worker:latest
    pull_policy: never
"""
DEPLOY_COMPOSE_PATH = "MeloraServer/deploy/docker-compose.yml"
# Línea que sólo tenía el compose de despliegue que pedía las contraseñas de la base en el `.env`. Se busca
# el commit que la retiró en vez de fijar un hash, que cambiaría si se reescribe el historial.
LEGACY_PASSWORD_LINE = "MELORA_DB_APP_PASSWORD: ${MELORA_DB_APP_PASSWORD:?"


def read_passwords(stack) -> dict[str, Secret]:
    """Lee del contenedor postgres el fichero de contraseña de cada rol."""
    return {
        role: Secret(
            stack.compose("exec", "-T", "postgres", "cat", f"/run/melora/db/{role}/password").stdout.strip()
        )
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


def run_psql(stack, password: Secret, network: str | None = None) -> subprocess.CompletedProcess[str]:
    """Entra como el rol de app por TCP desde otro contenedor: dentro de postgres el bucle local es `trust`.

    `network` sólo se indica para el compose anterior, cuyos servicios están en la red por defecto del proyecto.
    """
    __tracebackhide__ = True
    return subprocess.run(
        [
            "docker", "run", "--rm", "--network", network or stack.network,
            "-e", "PGPASSWORD", "-e", "PGCONNECT_TIMEOUT=10",
            POSTGRES_IMAGE,
            "psql", "-h", "postgres", "-U", APP_ROLE, "-d", DATABASE_NAME,
            "-tAc", "select current_user",
        ],
        capture_output=True, text=True, timeout=120,
        env={**os.environ, "PGPASSWORD": password.value, "MSYS_NO_PATHCONV": "1"},
    )


def assert_app_login(stack, *, accepted: Secret, rejected: Secret) -> None:
    """La contraseña `accepted` entra como el rol de app y `rejected` no."""
    __tracebackhide__ = True
    login = run_psql(stack, accepted)
    assert (login.returncode, login.stdout.strip()) == (0, APP_ROLE)
    assert run_psql(stack, rejected).returncode != 0


@pytest.fixture(scope="module")
def stack(compose_stack_factory):
    return compose_stack_factory()


@pytest.fixture(scope="module")
def initial_passwords(stack) -> dict[str, Secret]:
    return read_passwords(stack)


def test_clean_deploy_without_database_passwords_is_healthy(stack, initial_passwords) -> None:
    env_names = set(stack.env_file.read_text(encoding="utf-8").replace("=", "\n").split())
    assert not [name for name in env_names if name.startswith("MELORA_DB_") and name.endswith("_PASSWORD")]

    health = service_health(stack)
    assert health["api"] == "healthy"
    assert health["worker"] == "running"

    # Se comprueba la forma sin volcar los valores: son contraseñas.
    shapes = {role: bool(PASSWORD_PATTERN.fullmatch(value.value)) for role, value in initial_passwords.items()}
    assert shapes == {role: True for role in ROLES}
    all_distinct = len(set(initial_passwords.values())) == len(ROLES)
    assert all_distinct, "dos roles comparten contraseña"


def test_restart_keeps_passwords_and_realigns_roles(stack, initial_passwords) -> None:
    aligned_before = aligned_count(stack)

    stack.compose("restart", "postgres", "api", "worker")
    stack.up()

    health = service_health(stack)
    assert health["api"] == "healthy"
    assert health["worker"] == "running"

    after = read_passwords(stack)
    unchanged = {role: after[role] == initial_passwords[role] for role in ROLES}
    assert unchanged == {role: True for role in ROLES}
    assert aligned_count(stack) - aligned_before == len(ROLES)


def test_app_password_from_file_logs_in_over_tcp_from_another_container(stack, initial_passwords) -> None:
    accepted = run_psql(stack, initial_passwords["app"])
    assert (accepted.returncode, accepted.stdout.strip()) == (0, APP_ROLE)

    # Contraprueba: con otra contraseña la misma vía sí rechaza, así que el verde no es de `trust`.
    rejected = run_psql(stack, initial_passwords["owner"])
    assert rejected.returncode != 0


def test_deleting_one_secret_volume_rotates_only_that_role(compose_stack_factory) -> None:
    rotating = compose_stack_factory()
    before = read_passwords(rotating)

    # Sin `-v`: se conservan pgdata y los otros cuatro volúmenes de secretos.
    rotating.compose("down")
    subprocess.run(
        ["docker", "volume", "rm", f"{rotating.project}_dbsecret-app"],
        check=True, capture_output=True, text=True, timeout=60,
        env={**os.environ, "MSYS_NO_PATHCONV": "1"},
    )
    rotating.up()

    health = service_health(rotating)
    assert health["api"] == "healthy"
    assert health["worker"] == "running"

    after = read_passwords(rotating)
    changed = {role: after[role] != before[role] for role in ROLES}
    assert changed == {role: role == "app" for role in ROLES}
    app_password_has_expected_shape = bool(PASSWORD_PATTERN.fullmatch(after["app"].value))
    assert app_password_has_expected_shape
    assert_app_login(rotating, accepted=after["app"], rejected=before["app"])


def previous_compose_file(destination: Path) -> Path:
    """Escribe el compose anterior al cambio, que exigía las contraseñas de la base en el `.env`."""
    def git(*arguments: str) -> str:
        return subprocess.run(
            ["git", *arguments], cwd=SERVER_ROOT, capture_output=True, text=True, encoding="utf-8",
            check=True, timeout=60,
        ).stdout

    # El commit más reciente que cambió el número de apariciones de la línea es el que la retiró.
    removal = git("log", "-1", "--format=%H", "-S", LEGACY_PASSWORD_LINE, "--", f":/{DEPLOY_COMPOSE_PATH}").strip()
    assert removal, "no se encuentra en el historial el compose que pedía las contraseñas en el .env"
    previous = git("show", f"{removal}^:{DEPLOY_COMPOSE_PATH}")
    assert LEGACY_PASSWORD_LINE in previous
    destination.write_text(previous, encoding="utf-8")
    return destination


def test_upgrade_of_existing_install_realigns_roles_to_generated_passwords(
    compose_stack_factory, tmp_path
) -> None:
    legacy_passwords = {
        f"MELORA_DB_{role.upper()}_PASSWORD": secrets.token_hex(16)
        for role in ("superuser", "owner", "app", "worker", "backup")
    }
    upgrading = compose_stack_factory(start=False, extra_env=legacy_passwords)
    previous_compose = previous_compose_file(tmp_path / "docker-compose.yml")
    # El compose anterior usaba la imagen oficial de postgres y no tiene `restore`: la sobrescritura
    # compartida de las pruebas (que fija la imagen propia de postgres) no encaja con esa forma.
    previous_override = tmp_path / "previous.override.yml"
    previous_override.write_text(PREVIOUS_OVERRIDE, encoding="utf-8")

    # Que el entorno del proceso no tape al env-file: las contraseñas viejas deben venir sólo de él.
    inherited_environment = {
        name: value for name, value in compose_subprocess_environment().items()
        if name != "POSTGRES_PASSWORD"
    }

    def compose_previous(*args: str) -> None:
        __tracebackhide__ = True
        result = subprocess.run(
            [
                "docker", "compose", "-p", upgrading.project,
                "--env-file", str(upgrading.env_file),
                "-f", str(previous_compose), "-f", str(previous_override), *args,
            ],
            cwd=tmp_path, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=400, env=inherited_environment,
        )
        if result.returncode != 0:
            raise RuntimeError(
                f"docker compose (anterior) {' '.join(args)} salió con {result.returncode}\n"
                f"stderr: {result.stderr[-3000:]}"
            )

    try:
        compose_previous("up", "-d", "--wait", "--wait-timeout", "180")
        assert service_health(upgrading)["api"] == "healthy"
        # El compose anterior no tiene volúmenes de secretos: es una instalación genuinamente previa.
        assert read_volume_names(upgrading.project, "dbsecret") == []
        # Sin esto, el rechazo posterior de la contraseña vieja no probaría nada: tiene que haber entrado antes.
        legacy_app_password = Secret(legacy_passwords["MELORA_DB_APP_PASSWORD"])
        previous_network = f"{upgrading.project}_default"
        legacy_login = run_psql(upgrading, legacy_app_password, network=previous_network)
        assert (legacy_login.returncode, legacy_login.stdout.strip()) == (0, APP_ROLE)
        compose_previous("down")

        # El mismo proyecto y sus volúmenes, ahora con el compose actual y el `.env` que aún lleva las viejas.
        # El compose actual no interpola el `.env`; la sobrescritura del arnés sí copiaría esas contraseñas a los
        # servicios, así que se regenera sin ellas para que sigan viniendo sólo del env-file, como en una subida real.
        current_values = {
            name: value for name, value in read_env_file(upgrading.env_file).items()
            if name not in legacy_passwords
        }
        write_stack_override(upgrading.override_file, current_values, upgrading.media_dir, upgrading.backups_dir)
        upgrading.up()

        health = service_health(upgrading)
        assert health["api"] == "healthy"
        assert health["worker"] == "running"
        assert aligned_count(upgrading) == len(ROLES)

        generated = read_passwords(upgrading)
        generated_has_expected_shape = bool(PASSWORD_PATTERN.fullmatch(generated["app"].value))
        assert generated_has_expected_shape
        app_password_was_replaced = generated["app"] != legacy_app_password
        assert app_password_was_replaced
        assert_app_login(upgrading, accepted=generated["app"], rejected=legacy_app_password)
    finally:
        # El compose anterior declara volúmenes (backups, media) que el actual no conoce, así que el `down -v`
        # del arnés no los retira. Se quitan aquí, y sólo los de este proyecto.
        upgrading.down()
        leftovers = read_volume_names(upgrading.project, "_")
        if leftovers:
            subprocess.run(
                ["docker", "volume", "rm", "-f", *leftovers],
                check=False, capture_output=True, text=True, timeout=60,
            )


def read_volume_names(project: str, fragment: str) -> list[str]:
    listing = subprocess.run(
        ["docker", "volume", "ls", "--filter", f"label=com.docker.compose.project={project}",
         "--format", "{{.Name}}"],
        check=True, capture_output=True, text=True, timeout=60,
    )
    return [name for name in listing.stdout.split() if fragment in name]


def test_no_database_password_appears_in_project_logs(stack, initial_passwords) -> None:
    logs = stack.compose("logs", "--no-color").stdout
    leaked = [role for role, secret in initial_passwords.items() if secret.value in logs]
    assert leaked == []
