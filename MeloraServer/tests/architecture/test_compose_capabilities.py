"""`api`, `worker` y `restore` arrancan sin privilegios nuevos y con las capacidades justas, en los dos composes.

La imagen arranca como root para ajustar PUID/PGID y el propietario de los volúmenes, y luego
baja de privilegios con `setpriv`. Cada capacidad de la lista se midió quitándola y viendo
fallar el arranque:

- CHOWN: reasignar el propietario de los volúmenes de datos.
- DAC_OVERRIDE: recorrer carpetas que ya pertenecen a otro usuario (el llavero es 0700).
- SETUID y SETGID: `setresuid` y `setresgid` al bajar de privilegios.
- SETPCAP: vaciar el conjunto de capacidades acotadas antes del `exec`.

Tambien se comprueba que `security_opt` no admite nada mas, que no hay `privileged` ni espacios de
nombres del anfitrion, y que el `exec setpriv` del entrypoint conserva sus tres cierres.

Ampliar la lista exige medirlo y cambiar esta prueba a propósito.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from tests.architecture._source_tree import SRC_ROOT

_SERVER_ROOT = SRC_ROOT.parents[1]
_COMPOSES = {
    "desarrollo": _SERVER_ROOT / "docker-compose.yml",
    "publicado": _SERVER_ROOT / "deploy" / "docker-compose.yml",
}
_ENTRYPOINT = _SERVER_ROOT / "docker" / "melora-entrypoint.sh"
_REQUIRED_SETPRIV_ARGUMENTS = ("--no-new-privs", "--inh-caps=-all", "--bounding-set=-all")
_HARDENED_SERVICES = ("api", "worker", "restore")
_EXPECTED_CAP_ADD = ["CHOWN", "DAC_OVERRIDE", "SETGID", "SETPCAP", "SETUID"]
# `postgres` difiere entre los dos composes: el publicado pasa por un envoltorio que, en cada
# rearranque, entrega a `postgres` un directorio temporal (CHOWN) y le cambia el modo (FOWNER).
_EXPECTED_POSTGRES_CAP_ADD = {
    "desarrollo": ["DAC_OVERRIDE", "SETGID", "SETUID"],
    "publicado": ["CHOWN", "DAC_OVERRIDE", "FOWNER", "SETGID", "SETUID"],
}


def _service(compose_path: Path, name: str) -> dict[str, Any]:
    document = yaml.safe_load(compose_path.read_text(encoding="utf-8"))
    return document["services"][name]


@pytest.mark.parametrize("compose_name", sorted(_COMPOSES))
def test_postgres_drops_all_capabilities_and_adds_only_the_measured_ones(compose_name: str) -> None:
    service = _service(_COMPOSES[compose_name], "postgres")
    assert service.get("security_opt") == ["no-new-privileges:true"]
    assert service.get("cap_drop") == ["ALL"]
    assert not service.get("privileged", False)
    for host_namespace in ("pid", "ipc", "network_mode"):
        assert service.get(host_namespace) != "host", host_namespace
    assert sorted(service.get("cap_add", [])) == _EXPECTED_POSTGRES_CAP_ADD[compose_name]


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
