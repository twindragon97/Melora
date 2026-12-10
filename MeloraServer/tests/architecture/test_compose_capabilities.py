"""`api`, `worker` y `restore` arrancan sin privilegios nuevos y con las capacidades justas, en los dos composes.

La imagen arranca como root para ajustar PUID/PGID y el propietario de los volúmenes, y luego
baja de privilegios con `setpriv`. Cada capacidad de la lista se midió quitándola y viendo
fallar el arranque:

- CHOWN: reasignar el propietario de los volúmenes de datos.
- DAC_OVERRIDE: recorrer carpetas que ya pertenecen a otro usuario (el llavero es 0700).
- SETUID y SETGID: `setresuid` y `setresgid` al bajar de privilegios.
- SETPCAP: vaciar el conjunto de capacidades acotadas antes del `exec`.

También se comprueba que `security_opt` no admite nada más, que no hay `privileged` ni espacios de
nombres del anfitrión, y que el `exec setpriv` del entrypoint conserva sus tres cierres.

Ampliar la lista exige medirlo y cambiar esta prueba a propósito.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest
import yaml

from tests.architecture._source_tree import SRC_ROOT

_SERVER_ROOT = SRC_ROOT.parents[1]
# El publicado vive en la raíz del repositorio y `restore` en su fichero aparte. La variable permite
# apuntar la prueba a una copia modificada para comprobar que se pone en rojo.
_PUBLISHED_ROOT = Path(os.environ.get("MELORA_TEST_PUBLISHED_COMPOSE_DIR", _SERVER_ROOT.parent))
_COMPOSES = {
    "desarrollo": [_SERVER_ROOT / "docker-compose.yml"],
    "publicado": [
        _PUBLISHED_ROOT / "docker-compose.yml",
        _PUBLISHED_ROOT / "docker-compose.restore.yml",
    ],
}
_ENTRYPOINT = _SERVER_ROOT / "docker" / "melora-entrypoint.sh"
_REQUIRED_SETPRIV_ARGUMENTS = ("--no-new-privs", "--inh-caps=-all", "--bounding-set=-all")
_HARDENED_SERVICES = ("api", "worker", "restore")
_EXPECTED_CAP_ADD = ["CHOWN", "DAC_OVERRIDE", "SETGID", "SETPCAP", "SETUID"]
# El arranque oficial de postgres corrige como root el propietario (CHOWN) y el modo (FOWNER) de
# sus carpetas de datos; el envoltorio de la imagen del publicado necesita lo mismo para su directorio temporal.
_EXPECTED_POSTGRES_CAP_ADD = ["CHOWN", "DAC_OVERRIDE", "FOWNER", "SETGID", "SETUID"]


def _service(compose_paths: list[Path], name: str) -> dict[str, Any]:
    """Busca el servicio en los ficheros del compose, que pueden repartirse sus servicios."""
    for compose_path in compose_paths:
        services = yaml.safe_load(compose_path.read_text(encoding="utf-8"))["services"]
        if name in services:
            return services[name]
    raise KeyError(f"{name} no está en {[str(path) for path in compose_paths]}")


@pytest.mark.parametrize("compose_name", sorted(_COMPOSES))
def test_postgres_drops_all_capabilities_and_adds_only_the_measured_ones(compose_name: str) -> None:
    service = _service(_COMPOSES[compose_name], "postgres")
    assert service.get("security_opt") == ["no-new-privileges:true"]
    assert service.get("cap_drop") == ["ALL"]
    assert not service.get("privileged", False)
    for host_namespace in ("pid", "ipc", "network_mode"):
        assert service.get(host_namespace) != "host", host_namespace
    assert sorted(service.get("cap_add", [])) == _EXPECTED_POSTGRES_CAP_ADD


@pytest.mark.parametrize("compose_name", sorted(_COMPOSES))
@pytest.mark.parametrize("service_name", _HARDENED_SERVICES)
def test_service_drops_all_capabilities_and_forbids_new_privileges(
    compose_name: str, service_name: str
) -> None:
    service = _service(_COMPOSES[compose_name], service_name)
    assert service.get("security_opt") == ["no-new-privileges:true"]
    assert service.get("cap_drop") == ["ALL"]
    assert not service.get("privileged", False)
    for host_namespace in ("pid", "ipc", "network_mode"):
        assert service.get(host_namespace) != "host", host_namespace


@pytest.mark.parametrize("compose_name", sorted(_COMPOSES))
@pytest.mark.parametrize("service_name", _HARDENED_SERVICES)
def test_service_adds_only_the_measured_capabilities(
    compose_name: str, service_name: str
) -> None:
    service = _service(_COMPOSES[compose_name], service_name)
    assert sorted(service.get("cap_add", [])) == _EXPECTED_CAP_ADD


def test_entrypoint_drops_privileges_for_good_before_exec() -> None:
    """El compose no basta: el `exec setpriv` final es lo que cierra de verdad los privilegios."""
    script = _ENTRYPOINT.read_text(encoding="utf-8").replace("\\\n", " ")
    exec_lines = [line for line in script.splitlines() if line.lstrip().startswith("exec setpriv")]
    assert len(exec_lines) == 1
    arguments = exec_lines[0].split()
    for required in _REQUIRED_SETPRIV_ARGUMENTS:
        assert required in arguments, required
