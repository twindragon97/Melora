"""El entrypoint prepara la raiz de una carpeta del anfitrion si esta vacia y es de root.

Usa contenedores efimeros de una imagen ya construida (no levanta el compose): una copia
ejecutable del script del arbol se monta sobre el de la imagen y un `melora` de mentira imprime los propietarios
que ve despues de que el script haya actuado. Las carpetas del anfitrion viven en el
sistema de ficheros del demonio de Docker, porque un `chown` sobre una carpeta de Windows
no se comporta como en Linux.
"""

from __future__ import annotations

import secrets
import shutil
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest

pytestmark = pytest.mark.e2e

IMAGE = "melora-e2e/api:latest"
SCRIPT = Path(__file__).resolve().parents[2] / "docker" / "melora-entrypoint.sh"
PUID = "1234"
PGID = "2345"
OTHER_UID = "4321"

# Imprime lo que el contenedor ve una vez que el entrypoint ha terminado su trabajo.
STUB = """#!/bin/sh
stat -c 'root %n %u:%g' /backups /data/media 2>/dev/null
stat -c 'file %n %u:%g' /backups/inside.txt /data/media/inside.txt 2>/dev/null
exit 0
"""

# Falla solo en la consulta de la primera entrada (`-quit`); el resto de usos de find sigue igual.
FAILING_FIND = """#!/bin/sh
for arg in "$@"; do
    [ "$arg" = "-quit" ] && exit 1
done
exec /usr/bin/find "$@"
"""


def _docker(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["docker", *args], capture_output=True, text=True, timeout=120, check=False)


@pytest.fixture(scope="module")
def image(e2e_images: None) -> str:
    # `e2e_images` construye las imágenes; así la prueba no depende de que otra las haya construido antes.
    if shutil.which("docker") is None or _docker("image", "inspect", IMAGE).returncode != 0:
        pytest.skip(f"hace falta docker y la imagen {IMAGE}")
    return IMAGE


@pytest.fixture
def stub(tmp_path: Path) -> Path:
    path = tmp_path / "melora"
    path.write_text(STUB, encoding="utf-8", newline="\n")
    # En un anfitrion Linux el bind conserva el modo del fichero: sin bit de ejecucion no corre.
    path.chmod(0o755)
    return path


@pytest.fixture
def host_dir(image: str) -> Iterator[str]:
    """Carpeta del anfitrion nueva; la retira al acabar."""
    path = f"/tmp/melora-entrypoint-{secrets.token_hex(4)}"
    yield path
    _docker("run", "--rm", "-v", "/tmp:/t", "--entrypoint", "rm", image, "-rf", "/t/" + path.rsplit("/", 1)[1])


def _seed(image: str, host_dir: str, owner: str, with_file: bool) -> None:
    script = f"mkdir -p /h && chown {owner} /h"
    if with_file:
        script += f" && echo x > /h/inside.txt && chown {OTHER_UID}:{OTHER_UID} /h/inside.txt"
    result = _docker("run", "--rm", "-v", f"{host_dir}:/h", "--entrypoint", "sh", image, "-c", script)
    assert result.returncode == 0, result.stderr


def _run(
    image: str, stub: Path, host_dir: str, command: str, target: str, mode: str = "", extra_mounts: tuple[str, ...] = ()
) -> dict[str, str]:
    """Arranca el entrypoint como root con `host_dir` montada en `target`; devuelve `{linea: salida}`."""
    mount = f"{host_dir}:{target}{mode}"
    extra = [arg for spec in extra_mounts for arg in ("-v", spec)]
    # El script del arbol es 0644 en git y se ejecuta directamente como entrypoint: se monta una copia ejecutable.
    entrypoint = stub.parent / "melora-entrypoint"
    shutil.copyfile(SCRIPT, entrypoint)
    entrypoint.chmod(0o755)
    result = _docker(
        "run", "--rm", "-e", f"PUID={PUID}", "-e", f"PGID={PGID}",
        "-v", f"{entrypoint}:/usr/local/bin/melora-entrypoint:ro",
        "-v", f"{stub}:/app/.venv/bin/melora:ro",
        *extra,
        "-v", mount, "--entrypoint", "melora-entrypoint", image, "melora", command,
    )
    assert result.returncode == 0, result.stderr
    seen = {" ".join(line.split()[:2]): line.split()[2] for line in result.stdout.splitlines() if line.strip()}
    seen["log"] = result.stderr
    return seen


def test_empty_root_owned_dir_goes_to_puid_pgid(image: str, stub: Path, host_dir: str) -> None:
    _seed(image, host_dir, "0:0", with_file=False)
    seen = _run(image, stub, host_dir, "api", "/backups")
    assert seen["root /backups"] == f"{PUID}:{PGID}"
    assert "carpeta vacia del anfitrion /backups" in seen["log"]


def test_root_dir_with_a_file_is_left_alone(image: str, stub: Path, host_dir: str) -> None:
    _seed(image, host_dir, "0:0", with_file=True)
    seen = _run(image, stub, host_dir, "api", "/backups")
    assert seen["root /backups"] == "0:0"
    assert "carpeta vacia del anfitrion" not in seen["log"]


def test_empty_dir_of_another_uid_is_left_alone(image: str, stub: Path, host_dir: str) -> None:
    _seed(image, host_dir, f"{OTHER_UID}:{OTHER_UID}", with_file=False)
    seen = _run(image, stub, host_dir, "worker", "/data/media")
    assert seen["root /data/media"] == f"{OTHER_UID}:{OTHER_UID}"
    assert "carpeta vacia del anfitrion" not in seen["log"]


def test_root_with_content_is_left_alone_in_restore(image: str, stub: Path, host_dir: str) -> None:
    # Una raiz que se reclama esta vacia por definicion, asi que la no recursividad no se puede
    # observar: lo que se comprueba es que, en restore, una raiz de root con contenido no se toca
    # y el fichero de otro uid conserva su dueno.
    _seed(image, host_dir, "0:0", with_file=True)
    seen = _run(image, stub, host_dir, "restore", "/data/media")
    assert seen["file /data/media/inside.txt"] == f"{OTHER_UID}:{OTHER_UID}"
    assert seen["root /data/media"] == "0:0"


def test_failing_find_does_not_claim_the_root(image: str, stub: Path, host_dir: str, tmp_path: Path) -> None:
    # Un `find` que falla sin imprimir nada no debe leerse como "carpeta vacia".
    fake_find = tmp_path / "find"
    fake_find.write_text(FAILING_FIND, encoding="utf-8", newline="\n")
    fake_find.chmod(0o755)
    _seed(image, host_dir, "0:0", with_file=False)
    seen = _run(image, stub, host_dir, "api", "/backups", extra_mounts=(f"{fake_find}:/usr/local/bin/find:ro",))
    assert seen["root /backups"] == "0:0"
    assert "no se puede leer la carpeta /backups; no se reclama" in seen["log"]
    assert "carpeta vacia del anfitrion" not in seen["log"]


def test_read_only_mount_is_not_attempted(image: str, stub: Path, host_dir: str) -> None:
    _seed(image, host_dir, "0:0", with_file=False)
    seen = _run(image, stub, host_dir, "worker", "/data/media", mode=":ro")
    assert seen["root /data/media"] == "0:0"
    assert "solo lectura: no se toca" in seen["log"]
    assert "carpeta vacia del anfitrion" not in seen["log"]
