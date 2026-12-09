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
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path

import pytest

SERVER_ROOT = Path(__file__).resolve().parents[2]
DEPLOY_COMPOSE = SERVER_ROOT / "deploy" / "docker-compose.yml"
OVERRIDE_COMPOSE = Path(__file__).resolve().parent / "compose.override.yml"

IMAGE_TARGETS = {
    "melora-api": "melora-e2e/api:latest",
    "melora-worker": "melora-e2e/worker:latest",
}
BUILD_TIMEOUT_SECONDS = 900
HEALTH_TIMEOUT_SECONDS = 180
COMPOSE_COMMAND_TIMEOUT_SECONDS = 300


def pytest_configure(config: pytest.Config) -> None:
    """Traza corta por defecto en las e2e, salvo que se pida otra con `--tb`.

    Con `--tb=auto` pytest imprime los argumentos de cada marco, y varios helpers reciben valores de
    prueba en claro; los marcos de la biblioteca estándar llevan además el cuerpo de la petición.
    """
    if os.environ.get("MELORA_E2E") == "1" and config.option.tbstyle == "auto":
        config.option.tbstyle = "short"


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Saca de la recogida las pruebas e2e salvo que `MELORA_E2E=1`."""
    if os.environ.get("MELORA_E2E") == "1":
        return
    selected = [item for item in items if item.get_closest_marker("e2e") is None]
    deselected = [item for item in items if item.get_closest_marker("e2e") is not None]
    if deselected:
        config.hook.pytest_deselected(items=deselected)
        items[:] = selected


SHELL_VARIABLE_PREFIXES = ("MELORA_", "COMPOSE_")
SHELL_VARIABLE_NAMES = ("PUID", "PGID")


def compose_subprocess_environment(
    base: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Entorno para docker/compose sin variables de la aplicación ni de compose.

    Una variable exportada en el shell gana sobre `--env-file`, así que se colaría en las pilas
    desechables y las pruebas medirían la configuración del desarrollador, no la que escriben ellas.
    """
    source = os.environ if base is None else base
    inherited = {
        name: value
        for name, value in source.items()
        if not name.upper().startswith(SHELL_VARIABLE_PREFIXES)
        and name.upper() not in SHELL_VARIABLE_NAMES
    }
    return {**inherited, "MSYS_NO_PATHCONV": "1"}


def free_tcp_port() -> int:
    """Pide al sistema operativo un puerto libre en el bucle local."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class ComposeStack:
    """Un proyecto de compose de despliegue aislado, con su env-file temporal."""

    def __init__(
        self,
        project: str,
        port: int,
        env_file: Path,
        extra_compose_files: Sequence[Path] = (),
    ) -> None:
        self.project = project
        self.port = port
        self.env_file = env_file
        self.extra_compose_files = tuple(extra_compose_files)
        self.base_url = f"http://127.0.0.1:{port}"
        values = read_env_file(env_file)
        self.owner_username = values["MELORA_OWNER_USERNAME"]
        self.owner_password = values["MELORA_OWNER_PASSWORD"]

    def rewrite_env(self, **changes: str | None) -> None:
        """Reescribe el env-file conservando el resto; un valor `None` quita la variable."""
        values = read_env_file(self.env_file)
        for name, value in changes.items():
            if value is None:
                values.pop(name, None)
            else:
                values[name] = value
        write_env_values(self.env_file, values)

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
            *[part for extra in self.extra_compose_files for part in ("-f", str(extra))],
            *args,
        ]
        result = subprocess.run(
            command,
            cwd=SERVER_ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=compose_subprocess_environment(),
        )
        if check and result.returncode != 0:
            raise RuntimeError(
                f"docker compose {' '.join(args)} salió con {result.returncode}\n"
                f"stdout: {result.stdout[-2000:]}\nstderr: {result.stderr[-3000:]}"
            )
        return result

    def up(self, wait_healthy: bool = True) -> None:
        """Levanta la pila; con `wait_healthy=False` sólo hace `up -d`, sin esperar salud."""
        if not wait_healthy:
            self.compose("up", "-d")
            return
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


def read_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            name, _, value = line.partition("=")
            values[name] = value
    return values


def write_env_values(path: Path, values: Mapping[str, str]) -> None:
    path.write_text("".join(f"{name}={value}\n" for name, value in values.items()), encoding="utf-8")


def write_env_file(path: Path, port: int, extra_env: Mapping[str, str] | None = None) -> None:
    # Las contraseñas de la base no se escriben: las genera postgres en sus volúmenes.
    values = {"MELORA_API_PUBLISHED_PORT": str(port)}
    # Sin un Owner activo la api se niega a arrancar, así que el primer arranque lo necesita.
    values["MELORA_OWNER_USERNAME"] = "e2e-owner"
    values["MELORA_OWNER_EMAIL"] = "e2e-owner@example.test"
    values["MELORA_OWNER_PASSWORD"] = secrets.token_urlsafe(24)
    values.update(extra_env or {})
    write_env_values(path, values)


@pytest.fixture(scope="session")
def e2e_images() -> None:
    """Construye las imágenes de api y worker con etiquetas propias de las pruebas, para no pisar la imagen publicada."""
    for target, tag in IMAGE_TARGETS.items():
        subprocess.run(
            ["docker", "build", "--target", target, "-t", tag, str(SERVER_ROOT)],
            cwd=SERVER_ROOT,
            timeout=BUILD_TIMEOUT_SECONDS,
            check=True,
            env=compose_subprocess_environment(),
        )


@pytest.fixture(scope="session")
def compose_stack_factory(
    e2e_images: None, tmp_path_factory: pytest.TempPathFactory
) -> Iterator[Callable[..., ComposeStack]]:
    """Fábrica de pilas: `project` y `port` son parámetros; todo lo creado se desmonta al final."""
    created: list[ComposeStack] = []

    def create(
        project: str | None = None,
        port: int | None = None,
        *,
        start: bool = True,
        extra_compose_files: Sequence[Path] = (),
        extra_env: Mapping[str, str] | None = None,
    ) -> ComposeStack:
        project_name = project or f"melora-e2e-{secrets.token_hex(3)}"
        published_port = port or free_tcp_port()
        env_file = tmp_path_factory.mktemp("e2e-env") / "stack.env"
        write_env_file(env_file, published_port, extra_env)
        stack = ComposeStack(project_name, published_port, env_file, extra_compose_files)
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
