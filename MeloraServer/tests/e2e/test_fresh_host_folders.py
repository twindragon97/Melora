"""Una instalación limpia con las carpetas de pistas y copias sin crear arranca sana.

Cuando la ruta del anfitrión no existe, Docker la crea de root al montarla. El arranque de `api`
(copias) y de `worker` (pistas) asigna esa raíz vacía al usuario elegido; sin ello, el worker se
niega a arrancar. Las rutas viven en el sistema de ficheros del demonio de Docker, porque un
`chown` sobre una carpeta de Windows no se comporta como en Linux.
"""

from __future__ import annotations

import secrets
from pathlib import Path

import pytest

from .conftest import BACKUPS_TARGET, MEDIA_TARGET, SERVER_ROOT, free_tcp_port, yaml_scalar
from .repro_zimaos.media_host_folder_test import (
    API_HEALTHY,
    HOST_ROOT,
    WORKER_RUNNING,
    FAILED_STATES,
    _helper,
    _inspect,
)

pytestmark = pytest.mark.e2e

ENTRYPOINT_SCRIPT = SERVER_ROOT / "docker" / "melora-entrypoint.sh"
ENTRYPOINT_TARGET = "/usr/local/bin/melora-entrypoint"
CLAIM_FUNCTION_HEADER = "claim_empty_root() {\n"


def _bind(source: str, target: str, read_only: bool = False) -> list[str]:
    return [
        "      - type: bind",
        f"        source: {yaml_scalar(source)}",
        f"        target: {target}",
        *(["        read_only: true"] if read_only else []),
    ]


def _override(tmp_path: Path, media: str, backups: str, worker_entrypoint: Path | None) -> Path:
    """Apunta las dos raíces a rutas del anfitrión; opcionalmente cambia el entrypoint del worker."""
    worker_volumes = _bind(media, MEDIA_TARGET)
    if worker_entrypoint is not None:
        worker_volumes += _bind(worker_entrypoint.resolve().as_posix(), ENTRYPOINT_TARGET, read_only=True)
    lines = [
        "services:",
        "  api:",
        "    volumes:",
        *_bind(media, MEDIA_TARGET, read_only=True),
        *_bind(backups, BACKUPS_TARGET),
        "  worker:",
        "    volumes:",
        *worker_volumes,
    ]
    path = tmp_path / "fresh-folders-override.yml"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _without_claim(tmp_path: Path) -> Path:
    """Copia del entrypoint con la preparación de la raíz vacía desactivada."""
    script = ENTRYPOINT_SCRIPT.read_text(encoding="utf-8")
    assert CLAIM_FUNCTION_HEADER in script
    path = tmp_path / "entrypoint-without-claim.sh"
    path.write_text(
        script.replace(CLAIM_FUNCTION_HEADER, CLAIM_FUNCTION_HEADER + "    return 0\n", 1),
        encoding="utf-8",
        newline="\n",
    )
    # El entrypoint se ejecuta directamente; en un anfitrion Linux el bind conserva el modo 0644 y daria EACCES.
    path.chmod(0o755)
    return path


def _start_with_missing_folders(compose_stack_factory, tmp_path: Path, *, worker_entrypoint: Path | None):
    suffix = secrets.token_hex(3)
    media = f"{HOST_ROOT}/fresh-media-{suffix}"
    backups = f"{HOST_ROOT}/fresh-backups-{suffix}"
    stack = compose_stack_factory(f"melora-e2e-fresh-{suffix}", free_tcp_port(), start=False)
    stack.extra_compose_files = (_override(tmp_path, media, backups, worker_entrypoint),)
    up = stack.compose("up", "-d", check=False)
    return stack, up, media, backups


def _owner(path: str) -> str:
    return _helper(f"stat -c %u:%g /host/{path[len('/var/lib/'):]}").strip()


def _cleanup(stack, *folders: str) -> None:
    """Retira la pila y solo las carpetas de esta prueba, para no pisar otra ejecución concurrente."""
    stack.down()
    for folder in folders:
        _helper(f"rm -rf /host/{folder[len('/var/lib/'):]}")


def test_missing_folders_are_created_by_docker_and_claimed_at_start(compose_stack_factory, tmp_path) -> None:
    stack = None
    folders: tuple[str, ...] = ()
    try:
        stack, up, media, backups = _start_with_missing_folders(
            compose_stack_factory, tmp_path, worker_entrypoint=None
        )
        folders = (media, backups)
        observed = _inspect(stack, up, worker_should_fail=False)
        assert observed["up_returncode"] == "0", observed["log_worker"]
        assert observed["api"] == API_HEALTHY
        assert observed["worker"] == WORKER_RUNNING
        assert observed["exec_worker_touch"] == "OK"
        assert _owner(media) == "1000:1000"
        assert _owner(backups) == "1000:1000"
    finally:
        if stack is not None:
            _cleanup(stack, *folders)


def test_without_the_claim_the_worker_refuses_the_root_owned_folder(compose_stack_factory, tmp_path) -> None:
    """Contraprueba: con la preparación desactivada, la misma instalación limpia deja caído al worker."""
    stack = None
    folders: tuple[str, ...] = ()
    try:
        stack, up, media, backups = _start_with_missing_folders(
            compose_stack_factory, tmp_path, worker_entrypoint=_without_claim(tmp_path)
        )
        folders = (media, backups)
        observed = _inspect(stack, up, worker_should_fail=True)
        assert observed["worker"].split("/")[0] in FAILED_STATES, observed
        assert "No se puede escribir en /data/media (Permission denied)" in observed["log_worker"]
        assert "carpeta vacia del anfitrion" not in observed["log_worker"]
        assert _owner(media) == "0:0"
    finally:
        if stack is not None:
            _cleanup(stack, *folders)
