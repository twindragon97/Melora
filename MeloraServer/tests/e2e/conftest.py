"""Arnés e2e: levanta el compose de despliegue con imágenes construidas en local.

Estas pruebas necesitan Docker y tardan; sólo corren con `MELORA_E2E=1`.
"""

from __future__ import annotations

import os
import secrets
import socket
import subprocess
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

SERVER_ROOT = Path(__file__).resolve().parents[2]
DEPLOY_COMPOSE = SERVER_ROOT / "deploy" / "docker-compose.yml"
OVERRIDE_COMPOSE = Path(__file__).resolve().parent / "compose.override.yml"

IMAGE_TARGETS = {
    "melora-api": "ghcr.io/twindragon97/melora-api:latest",
    "melora-worker": "ghcr.io/twindragon97/melora-worker:latest",
}
REQUIRED_PASSWORD_VARIABLES = (
    "MELORA_DB_SUPERUSER_PASSWORD",
    "MELORA_DB_OWNER_PASSWORD",
    "MELORA_DB_APP_PASSWORD",
    "MELORA_DB_WORKER_PASSWORD",
    "MELORA_DB_BACKUP_PASSWORD",
)
BUILD_TIMEOUT_SECONDS = 900
HEALTH_TIMEOUT_SECONDS = 180
COMPOSE_COMMAND_TIMEOUT_SECONDS = 300


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Saca de la recogida las pruebas e2e salvo que `MELORA_E2E=1`."""
    if os.environ.get("MELORA_E2E") == "1":
        return
    selected = [item for item in items if item.get_closest_marker("e2e") is None]
    deselected = [item for item in items if item.get_closest_marker("e2e") is not None]
    if deselected:
        config.hook.pytest_deselected(items=deselected)
        items[:] = selected


def free_tcp_port() -> int:
    """Pide al sistema operativo un puerto libre en el bucle local."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class ComposeStack:
    """Un proyecto de compose de despliegue aislado, con su env-file temporal."""

    def __init__(self, project: str, port: int, env_file: Path) -> None:
        self.project = project
        self.port = port
        self.env_file = env_file
        self.base_url = f"http://127.0.0.1:{port}"

    def compose(
        self, *args: str, timeout: float = COMPOSE_COMMAND_TIMEOUT_SECONDS, check: bool = True
    ) -> subprocess.CompletedProcess[str]:
        """Ejecuta `docker compose` sobre este proyecto con su env-file y los dos ficheros."""
        command = [
            "docker", "compose",
            "-p", self.project,
            "--env-file", str(self.env_file),
            "-f", str(DEPLOY_COMPOSE),
            "-f", str(OVERRIDE_COMPOSE),
            *args,
        ]
        result = subprocess.run(
            command,
            cwd=SERVER_ROOT,
            capture_output=True,
            text=True,
            timeout=timeout,
            env={**os.environ, "MSYS_NO_PATHCONV": "1"},
        )
        if check and result.returncode != 0:
            raise RuntimeError(
                f"docker compose {' '.join(args)} salió con {result.returncode}\n"
                f"stdout: {result.stdout[-2000:]}\nstderr: {result.stderr[-3000:]}"
            )
        return result

    def up(self) -> None:
        try:
            self.compose("up", "-d", "--wait", "--wait-timeout", str(HEALTH_TIMEOUT_SECONDS),
                         timeout=HEALTH_TIMEOUT_SECONDS + 120)
        except RuntimeError as error:
            logs = self.compose("logs", "--no-color", "--tail", "40", check=False).stdout
            raise RuntimeError(f"{error}\nlogs:\n{logs}") from error
        self._wait_for_healthz()

    def down(self) -> subprocess.CompletedProcess[str]:
        return self.compose("down", "-v", "--remove-orphans", check=False)

    def _wait_for_healthz(self) -> None:
        deadline = time.monotonic() + HEALTH_TIMEOUT_SECONDS
        while time.monotonic() < deadline:
            try:
                with urllib.request.urlopen(f"{self.base_url}/healthz", timeout=3) as response:
                    if response.status == 200:
                        return
            except (urllib.error.URLError, OSError):
                pass
            time.sleep(1)
        raise TimeoutError(f"{self.base_url}/healthz no respondió 200 en {HEALTH_TIMEOUT_SECONDS} s")


def write_env_file(path: Path, port: int) -> None:
    lines = [f"{name}={secrets.token_urlsafe(24)}" for name in REQUIRED_PASSWORD_VARIABLES]
    lines.append(f"MELORA_API_PUBLISHED_PORT={port}")
    # Sin un Owner activo la api se niega a arrancar, así que el primer arranque lo necesita.
    lines.append("MELORA_OWNER_USERNAME=e2e-owner")
    lines.append("MELORA_OWNER_EMAIL=e2e-owner@example.test")
    lines.append(f"MELORA_OWNER_PASSWORD={secrets.token_urlsafe(24)}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


@pytest.fixture(scope="session")
def e2e_images() -> None:
    """Construye las imágenes de api y worker con las etiquetas que usa el compose de despliegue."""
    for target, tag in IMAGE_TARGETS.items():
        subprocess.run(
            ["docker", "build", "--target", target, "-t", tag, str(SERVER_ROOT)],
            cwd=SERVER_ROOT,
            timeout=BUILD_TIMEOUT_SECONDS,
            check=True,
            env={**os.environ, "MSYS_NO_PATHCONV": "1"},
        )


@pytest.fixture(scope="session")
def compose_stack_factory(
    e2e_images: None, tmp_path_factory: pytest.TempPathFactory
) -> Iterator[Callable[..., ComposeStack]]:
    """Fábrica de pilas: `project` y `port` son parámetros; todo lo creado se desmonta al final."""
    created: list[ComposeStack] = []

    def create(project: str | None = None, port: int | None = None, *, start: bool = True) -> ComposeStack:
        project_name = project or f"melora-e2e-{secrets.token_hex(3)}"
        published_port = port or free_tcp_port()
        env_file = tmp_path_factory.mktemp("e2e-env") / "stack.env"
        write_env_file(env_file, published_port)
        stack = ComposeStack(project_name, published_port, env_file)
        created.append(stack)
        if start:
            stack.up()
        return stack

    try:
        yield create
    finally:
        for stack in created:
            stack.down()


@pytest.fixture(scope="module")
def compose_stack(compose_stack_factory: Callable[..., ComposeStack]) -> ComposeStack:
    """Una pila levantada y sana, con proyecto y puerto propios."""
    return compose_stack_factory()
