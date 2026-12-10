"""Arnés e2e: levanta el compose de despliegue con imágenes construidas en local.

Estas pruebas necesitan Docker y tardan; sólo corren con `MELORA_E2E=1`.
"""

from __future__ import annotations

import json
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
REPOSITORY_ROOT = SERVER_ROOT.parent
DEPLOY_COMPOSE = REPOSITORY_ROOT / "docker-compose.yml"
OVERRIDE_COMPOSE = Path(__file__).resolve().parent / "compose.override.yml"

IMAGE_TARGETS = {
    "melora-api": "melora-e2e/api:latest",
    "melora-worker": "melora-e2e/worker:latest",
}
POSTGRES_IMAGE = "melora-e2e/postgres:latest"
POSTGRES_DOCKERFILE = SERVER_ROOT / "docker" / "postgres" / "Dockerfile"
POSTGRES_BUILD_CONTEXT = SERVER_ROOT / "docker"

PUBLISHED_PORT_VARIABLE = "MELORA_API_PUBLISHED_PORT"
CONTAINER_API_PORT = 8000
# Variables que sólo lee `api`; el resto de las del env-file llega también a `worker`.
API_ONLY_VARIABLE_PREFIXES = (
    "MELORA_OWNER_",
    "MELORA_TRUSTED_PROXIES",
    "MELORA_NIGHTLY_BACKUP_ENABLED",
    "MELORA_BACKUP_TIMEZONE",
)
# El compose de la raíz lleva todos los valores literales: lo que antes entraba por el env-file
# se aplica ahora con una sobrescritura propia de cada pila.
MEDIA_TARGET = "/data/media"
BACKUPS_TARGET = "/backups"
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
        # Misma carpeta que el env-file; las pistas y las copias nunca son las del anfitrión.
        self.override_file = env_file.parent / "stack.override.yml"
        self.media_dir = env_file.parent / "media"
        self.backups_dir = env_file.parent / "backups"
        self.media_dir.mkdir(exist_ok=True)
        self.backups_dir.mkdir(exist_ok=True)
        # Sin servicios en la red por defecto, Compose no crea `PROYECTO_default`: la red es la propia.
        self.network = f"{project}_melora-net"
        values = read_env_file(env_file)
        self.owner_username = values["MELORA_OWNER_USERNAME"]
        self.owner_password = values["MELORA_OWNER_PASSWORD"]
        self.write_override()

    def write_override(self) -> None:
        """Genera la sobrescritura de la pila a partir del env-file y de sus carpetas temporales."""
        write_stack_override(self.override_file, read_env_file(self.env_file), self.media_dir, self.backups_dir)

    def rewrite_env(self, **changes: str | None) -> None:
        """Reescribe el env-file conservando el resto; un valor `None` quita la variable."""
        values = read_env_file(self.env_file)
        for name, value in changes.items():
            if value is None:
                values.pop(name, None)
            else:
                values[name] = value
        write_env_values(self.env_file, values)
        self.write_override()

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
            "-f", str(self.override_file),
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


def env_file_value(raw: str) -> str:
    """El valor que Compose entrega al contenedor para una línea del env-file.

    Las pruebas escriben el env-file con la sintaxis de Compose (comillas simples literales, dobles con
    escapes). La sobrescritura de la pila pone el valor directamente en `environment`, así que hay que
    quitarle antes esa capa de comillas; si no, al contenedor llegarían las comillas del env-file.
    """
    if len(raw) >= 2 and raw[0] == raw[-1] == "'":
        return raw[1:-1]
    if len(raw) >= 2 and raw[0] == raw[-1] == '"':
        return json.loads(raw)
    return raw


def yaml_scalar(value: str) -> str:
    """Un escalar YAML seguro: JSON entre comillas es YAML válido."""
    return json.dumps(value)


def write_stack_override(
    path: Path, values: Mapping[str, str], media_dir: Path, backups_dir: Path
) -> None:
    """Escribe la sobrescritura de una pila: puerto, variables y carpetas temporales de pistas y copias."""
    port = values[PUBLISHED_PORT_VARIABLE]
    variables = {name: env_file_value(value) for name, value in values.items() if name != PUBLISHED_PORT_VARIABLE}
    shared = {name: value for name, value in variables.items() if not name.startswith(API_ONLY_VARIABLE_PREFIXES)}

    def environment_block(entries: Mapping[str, str]) -> list[str]:
        if not entries:
            return []
        return ["    environment:", *[f"      {name}: {yaml_scalar(value)}" for name, value in entries.items()]]

    def bind_volume(source: Path, target: str, read_only: bool) -> list[str]:
        return [
            "      - type: bind",
            f"        source: {yaml_scalar(source.resolve().as_posix())}",
            f"        target: {target}",
            *(["        read_only: true"] if read_only else []),
        ]

    lines = [
        "services:",
        "  api:",
        "    ports: !override",
        f"      - {yaml_scalar(f'{port}:{CONTAINER_API_PORT}')}",
        *environment_block(variables),
        "    volumes:",
        *bind_volume(media_dir, MEDIA_TARGET, read_only=True),
        *bind_volume(backups_dir, BACKUPS_TARGET, read_only=False),
        "  worker:",
        *environment_block(shared),
        "    volumes:",
        *bind_volume(media_dir, MEDIA_TARGET, read_only=False),
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_env_file(path: Path, port: int, extra_env: Mapping[str, str] | None = None) -> None:
    # Las contraseñas de la base no se escriben: las genera postgres en sus volúmenes.
    values = {PUBLISHED_PORT_VARIABLE: str(port)}
    # Sin un Owner activo la api se niega a arrancar, así que el primer arranque lo necesita.
    values["MELORA_OWNER_USERNAME"] = "e2e-owner"
    values["MELORA_OWNER_EMAIL"] = "e2e-owner@example.test"
    values["MELORA_OWNER_PASSWORD"] = secrets.token_urlsafe(24)
    values.update(extra_env or {})
    write_env_values(path, values)


@pytest.fixture(scope="session")
def e2e_images() -> None:
    """Construye las imágenes de api, worker y postgres con etiquetas propias de las pruebas, para no pisar las publicadas."""
    for target, tag in IMAGE_TARGETS.items():
        subprocess.run(
            ["docker", "build", "--target", target, "-t", tag, str(SERVER_ROOT)],
            cwd=SERVER_ROOT,
            timeout=BUILD_TIMEOUT_SECONDS,
            check=True,
            env=compose_subprocess_environment(),
        )
    subprocess.run(
        ["docker", "build", "-f", str(POSTGRES_DOCKERFILE), "-t", POSTGRES_IMAGE, str(POSTGRES_BUILD_CONTEXT)],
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
