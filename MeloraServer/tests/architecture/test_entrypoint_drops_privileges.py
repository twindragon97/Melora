"""Todo proceso de Melora arranca por `melora-entrypoint`, que ajusta PUID/PGID y baja privilegios.

Si un servicio del compose o un `ENTRYPOINT` de la imagen llamara a `melora` directamente,
correria como root (la imagen ya no fija `USER`) o ignoraria PUID/PGID.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from tests.architecture._source_tree import SRC_ROOT

_SERVER_ROOT = SRC_ROOT.parents[1]
_DOCKERFILE = _SERVER_ROOT / "Dockerfile"
_DEPLOY_COMPOSE = _SERVER_ROOT.parent / "docker-compose.yml"
_RESTORE_COMPOSE = _SERVER_ROOT.parent / "docker-compose.restore.yml"

_WRAPPER = "melora-entrypoint"


def _service_block(name: str) -> str:
    compose = _RESTORE_COMPOSE if name == "restore" else _DEPLOY_COMPOSE
    text = compose.read_text(encoding="utf-8")
    match = re.search(rf"^  {name}:\n(.*?)(?=^  \S|^\S|\Z)", text, re.M | re.S)
    assert match, f"servicio {name} no encontrado en el compose de despliegue"
    return match.group(1)


def _active_lines(block: str) -> list[str]:
    return [line for line in block.splitlines() if not line.lstrip().startswith("#")]


def test_dockerfile_entrypoints_go_through_the_wrapper() -> None:
    entrypoints = re.findall(r"^ENTRYPOINT \[(.*)\]$", _DOCKERFILE.read_text("utf-8"), re.M)
    assert len(entrypoints) == 2, "se esperaban los ENTRYPOINT de api y worker"
    for entrypoint in entrypoints:
        assert entrypoint.startswith(f'"{_WRAPPER}", "melora", '), entrypoint


def test_dockerfile_does_not_pin_a_final_user() -> None:
    # Un `USER melora` final haria que el punto de entrada no pudiera ajustar ids.
    text = _DOCKERFILE.read_text("utf-8")
    assert not re.search(r"^USER melora\s*$", text, re.M)


@pytest.mark.parametrize("service", ["api", "worker", "restore"])
def test_compose_services_receive_puid_and_pgid(service: str) -> None:
    block = "\n".join(_active_lines(_service_block(service)))
    assert re.search(r"^\s+PUID:", block, re.M), f"{service} no recibe PUID"
    assert re.search(r"^\s+PGID:", block, re.M), f"{service} no recibe PGID"


@pytest.mark.parametrize("service", ["api", "worker"])
def test_compose_services_keep_the_image_entrypoint(service: str) -> None:
    block = "\n".join(_active_lines(_service_block(service)))
    assert "entrypoint:" not in block, f"{service} sustituye el ENTRYPOINT de la imagen"


def test_restore_goes_through_the_wrapper() -> None:
    block = "\n".join(_active_lines(_service_block("restore")))
    match = re.search(r"^\s+entrypoint: \[(.*)\]$", block, re.M)
    assert match, "restore debe declarar su entrypoint"
    assert match.group(1).startswith(f'"{_WRAPPER}", "melora", "restore"')


def test_dockerfile_does_not_define_owned_paths() -> None:
    # La lista de carpetas que se reasignan la fija el script segun el comando;
    # una variable de entorno de la imagen o del compose no puede ampliarla.
    assert "MELORA_OWNED_PATHS" not in _DOCKERFILE.read_text("utf-8")
    assert "MELORA_OWNED_PATHS" not in (_SERVER_ROOT / "docker" / "melora-entrypoint.sh").read_text("utf-8")


@pytest.mark.parametrize(
    ("command", "paths"),
    [
        ("melora api", "/data/artwork /data/cache /data/instance /keyring /backups"),
        ("melora worker", "/data/toolchain /data/cache /data/media"),
        ("melora restore", "/data/artwork /data/instance /data/media"),
    ],
)
def test_script_fixes_the_owned_paths_per_command(command: str, paths: str) -> None:
    script = (_SERVER_ROOT / "docker" / "melora-entrypoint.sh").read_text("utf-8")
    assert f'"{command}")\n        owned_paths="{paths}"' in script


def test_script_sets_home_before_dropping_privileges() -> None:
    script = (_SERVER_ROOT / "docker" / "melora-entrypoint.sh").read_text("utf-8")
    assert script.index("export HOME") < script.index("exec setpriv")


def test_wrapper_script_uses_unix_line_endings() -> None:
    script: Path = _SERVER_ROOT / "docker" / "melora-entrypoint.sh"
    assert b"\r" not in script.read_bytes()
