"""La red propia del compose de la raíz aísla la base: sólo los contenedores de `melora-net` la alcanzan.

El compose se arranca tal cual, sin sobrescribir la red: es lo que hace ZimaOS con él. Se comprueba que el
servicio `worker` llega a la base por el nombre `postgres` sin `links`, que un contenedor ajeno de la red puente
por defecto no alcanza el puerto de la base, y que el mismo contenedor unido a `melora-net` sí (el control que
impide que la negativa sea vacía).

Para ver la negativa en rojo, `MELORA_E2E_NETWORK_EXTRA_COMPOSE` apunta a un compose adicional que ponga
`postgres` también en otra red, y `MELORA_E2E_NETWORK_OUTSIDER` nombra esa red; sin las variables la pila es
la del repositorio y el contenedor ajeno va en la red puente por defecto.
"""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest

pytestmark = pytest.mark.e2e

API_IMAGE = "melora-e2e/api:latest"
POSTGRES_PORT = 5432
CONNECT_TIMEOUT_SECONDS = 3
EXTRA_COMPOSE_VARIABLE = "MELORA_E2E_NETWORK_EXTRA_COMPOSE"
# Red del contenedor ajeno. La puente por defecto no admite alias de red, así que un compose adicional que
# ponga `postgres` en otra red compartida indica aquí el nombre de esa red para ver la negativa en rojo.
OUTSIDER_NETWORK = os.environ.get("MELORA_E2E_NETWORK_OUTSIDER", "bridge")

# Sale con 0 si abre TCP; si no, imprime la causa y sale con 1. Un tiempo de espera corto acota la negativa.
CONNECT_SCRIPT = f"""
import socket, sys
try:
    socket.create_connection((sys.argv[1], {POSTGRES_PORT}), timeout={CONNECT_TIMEOUT_SECONDS}).close()
except OSError as error:
    print(f"fallo: {{error!r}}")
    sys.exit(1)
print("conectado")
"""

# Dentro de `worker`: resuelve el nombre y abre TCP contra él.
RESOLVE_AND_CONNECT_SCRIPT = f"""
import json, socket
address = socket.gethostbyname("postgres")
socket.create_connection(("postgres", {POSTGRES_PORT}), timeout=10).close()
print(json.dumps({{"address": address}}))
"""


def docker(*args: str, check: bool = True, timeout: float = 120) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["docker", *args], capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=timeout, check=check, env={**os.environ, "MSYS_NO_PATHCONV": "1"},
    )


@pytest.fixture(scope="module")
def stack(compose_stack_factory):
    extra = os.environ.get(EXTRA_COMPOSE_VARIABLE)
    return compose_stack_factory(extra_compose_files=[Path(extra)] if extra else ())


def container_id(stack, service: str) -> str:
    identifier = stack.compose("ps", "-q", service).stdout.strip()
    assert identifier, f"el servicio {service} no tiene contenedor"
    return identifier


def addresses_by_network(container: str) -> dict[str, str]:
    template = "{{json .NetworkSettings.Networks}}"
    networks = json.loads(docker("inspect", "-f", template, container).stdout)
    return {name: settings["IPAddress"] for name, settings in networks.items() if settings["IPAddress"]}


def probe_from(network: str, address: str, name: str) -> subprocess.CompletedProcess[str]:
    """Lanza un contenedor desechable en `network` e intenta abrir TCP contra la base."""
    try:
        return docker(
            "run", "--rm", "--name", name, "--network", network,
            "--entrypoint", "python", API_IMAGE, "-c", CONNECT_SCRIPT, address,
            check=False, timeout=60,
        )
    finally:
        docker("rm", "-f", name, check=False)


@pytest.fixture(scope="module")
def database_addresses(stack) -> Iterator[dict[str, str]]:
    yield addresses_by_network(container_id(stack, "postgres"))


def test_worker_reaches_the_database_by_name_without_links(stack, database_addresses) -> None:
    worker = container_id(stack, "worker")
    state = json.loads(docker("inspect", "-f", "{{json .State}}", worker).stdout)
    assert state["Running"] and not state["Restarting"], state
    assert not json.loads(docker("inspect", "-f", "{{json .HostConfig.Links}}", worker).stdout)

    result = docker("exec", worker, "python", "-c", RESOLVE_AND_CONNECT_SCRIPT, check=False)
    assert result.returncode == 0, f"worker no alcanza postgres por nombre: {result.stderr[-500:]}"
    resolved = json.loads(result.stdout)["address"]
    assert resolved == database_addresses[stack.network], (resolved, database_addresses)


def test_container_on_the_default_bridge_cannot_reach_the_database(stack, database_addresses) -> None:
    # Todas las direcciones de postgres, no sólo la de melora-net: si estuviera también en la puente,
    # su dirección allí sería alcanzable y esta prueba debe ponerse roja.
    name = f"{stack.project}-outsider"
    for network_name, address in database_addresses.items():
        result = probe_from(OUTSIDER_NETWORK, address, name)
        assert result.returncode == 1 and result.stdout.startswith("fallo"), (
            f"un contenedor de la red puente alcanzó postgres en {network_name} ({address}): "
            f"{result.stdout!r} {result.stderr[-300:]!r}"
        )


def test_container_on_the_project_network_reaches_the_database(stack, database_addresses) -> None:
    result = probe_from(stack.network, database_addresses[stack.network], f"{stack.project}-insider")
    assert result.returncode == 0 and result.stdout.strip() == "conectado", (result.stdout, result.stderr[-500:])
