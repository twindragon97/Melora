"""Mide qué pasa al cambiar `/data/media` de volumen con nombre a una carpeta del anfitrión.

El origen del bind es una ruta POSIX dentro de la VM de Docker (ext4 con propietarios reales); una ruta
de Windows daría verdes falsos. Las carpetas se preparan y se borran con un contenedor auxiliar.

El compose de despliegue arranca los procesos como UID/GID 1000 salvo que `PUID`/`PGID` digan otra cosa.
Si el proceso no puede usar la carpeta, el worker se niega a arrancar y explica qué hacer; una carpeta
vacía y de root, como la que crea Docker al montar una ruta inexistente, el arranque la asigna a ese usuario.
"""

from __future__ import annotations

import os
import secrets
import subprocess
import time
from pathlib import Path

import pytest

from tests.e2e.conftest import free_tcp_port

pytestmark = pytest.mark.e2e

HOST_ROOT = "/var/lib/melora-repro"
HELPER_IMAGE = "alpine:3.20"
SHELL_TIMEOUT_SECONDS = 60
WORKER_FAILURE_WAIT_SECONDS = 90
FAILED_STATES = ("restarting", "exited")


def _helper(script: str) -> str:
    """Ejecuta un script de shell como root con `/var/lib` de la VM montado en `/host`."""
    result = subprocess.run(
        ["docker", "run", "--rm", "-v", "/var/lib:/host", HELPER_IMAGE, "sh", "-c", script],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=SHELL_TIMEOUT_SECONDS,
        env={**os.environ, "MSYS_NO_PATHCONV": "1"},
    )
    assert result.returncode == 0, result.stderr
    return result.stdout


def _override(tmp_path: Path, folder: str, services: tuple[str, ...]) -> Path:
    lines = ["services:"]
    for service in services:
        suffix = ":ro" if service == "api" else ""
        lines += [f"  {service}:", "    volumes:", f"      - {folder}:/data/media{suffix}"]
    path = tmp_path / "media-override.yml"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _tail(text: str, limit: int = 400) -> str:
    return " ".join(text.split())[-limit:]


def _states(stack) -> dict[str, str]:
    ps = stack.compose("ps", "-a", "--format", "{{.Service}}={{.State}}/{{.Health}}/{{.ExitCode}}", check=False)
    return dict(item.split("=", 1) for item in ps.stdout.split())


def _wait_worker_failed(stack) -> str:
    """Devuelve el estado del worker con el que se dio por caído.

    Con `restart: unless-stopped` el worker vuelve a `running` entre reinicios, así que hay que
    conservar el estado visto en el momento de la caída y no consultarlo otra vez después.
    """
    deadline = time.monotonic() + WORKER_FAILURE_WAIT_SECONDS
    last = ""
    while time.monotonic() < deadline:
        last = _states(stack).get("worker", "")
        if last.split("/")[0] in FAILED_STATES:
            return last
        time.sleep(2)
    return last


def _inspect(stack, up, *, worker_should_fail: bool) -> dict[str, str]:
    observed: dict[str, str] = {"up_returncode": str(up.returncode)}
    failed_worker_state = _wait_worker_failed(stack) if worker_should_fail else None
    states = _states(stack)
    observed["api"] = states.get("api", "")
    observed["worker"] = failed_worker_state if failed_worker_state is not None else states.get("worker", "")
    for service in ("api", "worker"):
        logs = stack.compose("logs", "--no-color", "--tail", "40", service, check=False)
        observed[f"log_{service}"] = " ".join((logs.stdout + logs.stderr).split())
    if not worker_should_fail:
        for service, probe in (
            ("worker", "touch /data/media/.p && echo OK"),
            ("api", "ls -a /data/media | tr '\\n' ' '"),
            ("worker", "ls -a /data/media | tr '\\n' ' '"),
        ):
            out = stack.compose("exec", "-T", service, "sh", "-c", probe, timeout=60, check=False)
            observed[f"exec_{service}_{probe[:5]}"] = _tail(out.stdout + out.stderr, 200)
    return observed


def _run_case(compose_stack_factory, tmp_path, label, prepare, services, *, folder_exists=True,
              seed_volume_first=False, extra_env=None, worker_should_fail=False):
    folder = f"{HOST_ROOT}/{label}-{secrets.token_hex(3)}"
    inside = folder[len("/var/lib/"):]
    project = f"melora-e2e-media-{secrets.token_hex(3)}"
    stack = compose_stack_factory(project, free_tcp_port(), start=seed_volume_first, extra_env=extra_env)
    try:
        if folder_exists:
            _helper(f"mkdir -p /host/{inside} && {prepare.format(d='/host/' + inside)}")
        if seed_volume_first:
            stack.compose("exec", "-T", "worker", "sh", "-c", "echo pista > /data/media/vieja.mp3")
        stack.extra_compose_files = (_override(tmp_path, folder, services),)
        up = stack.compose("up", "-d", check=False)
        observed = _inspect(stack, up, worker_should_fail=worker_should_fail)
        observed["folder_owner"] = _helper(f"stat -c %u:%g /host/{inside}").strip()
        return observed
    finally:
        stack.down()
        # Con el compose ya cambiado a carpeta del anfitrión, `down -v` no conoce el volumen `media`
        # que se creó al arrancar con el compose original, así que se retira por su nombre exacto.
        subprocess.run(["docker", "volume", "rm", "-f", f"{project}_media"], capture_output=True,
                       timeout=SHELL_TIMEOUT_SECONDS, check=False)
        _helper(f"rm -rf /host/{HOST_ROOT[len('/var/lib/'):]}/{label}-*")


ALL = ("api", "worker")
API_HEALTHY = "running/healthy/0"
WORKER_RUNNING = "running//0"


def _assert_all_start(observed: dict[str, str]) -> None:
    assert observed["up_returncode"] == "0"
    assert observed["api"] == API_HEALTHY
    assert observed["worker"] == WORKER_RUNNING


def _assert_worker_writes(observed: dict[str, str]) -> None:
    _assert_all_start(observed)
    assert observed["exec_worker_touch"] == "OK"


def _assert_worker_refuses(observed: dict[str, str], *, folder_owner: str) -> None:
    """La api llega a estar sana, el worker no se queda en marcha y su log dice qué ocurre."""
    assert observed["api"] == API_HEALTHY
    assert observed["worker"].split("/")[0] in FAILED_STATES
    assert observed["folder_owner"] == folder_owner
    log = observed["log_worker"]
    assert "No se puede escribir en /data/media (Permission denied)" in log
    assert "propietario 0:0, modo 0755" in log
    assert "Usuario efectivo del proceso: 1000:1000" in log
    assert "Arreglo, en el anfitrión: chown 1000:1000" in log
    assert "PUID=0" not in log


def test_case1_root_0755(compose_stack_factory, tmp_path):
    """Carpeta de root con una pista dentro y el usuario por defecto (1000): el worker no arranca y no se cambia el propietario.

    Con la carpeta vacía el arranque la prepara; con contenido no la toca, y el aviso del worker es el único camino.
    """
    observed = _run_case(compose_stack_factory, tmp_path, "c1",
                         "chown 0:0 {d} && chmod 755 {d} && echo pista > {d}/pista.mp3", ALL,
                         worker_should_fail=True)
    _assert_worker_refuses(observed, folder_owner="0:0")


def test_case2_uid1000_0755(compose_stack_factory, tmp_path):
    """Carpeta de UID 1000 con el `PUID` por defecto: el worker escribe, la api lo ve y el propietario no cambia."""
    observed = _run_case(compose_stack_factory, tmp_path, "c2", "chown 1000:1000 {d} && chmod 755 {d}", ALL)
    _assert_worker_writes(observed)
    assert ".p" in observed["exec_api_ls -a"]
    assert observed["folder_owner"] == "1000:1000"


def test_case3_uid999_with_explicit_puid(compose_stack_factory, tmp_path):
    """Carpeta de UID 999 con `PUID=999` explícito: el worker escribe y la api lo ve."""
    observed = _run_case(compose_stack_factory, tmp_path, "c3", "chown 999:999 {d} && chmod 755 {d}", ALL,
                         extra_env={"PUID": "999", "PGID": "999"})
    _assert_worker_writes(observed)
    assert ".p" in observed["exec_api_ls -a"]
    assert observed["folder_owner"] == "999:999"


def test_case4_nonexistent(compose_stack_factory, tmp_path):
    """Carpeta inexistente: Docker la crea como root, vacía, y el arranque del worker se la asigna a 1000:1000."""
    observed = _run_case(compose_stack_factory, tmp_path, "c4", "true", ALL, folder_exists=False)
    _assert_worker_writes(observed)
    assert observed["folder_owner"] == "1000:1000"
    assert "carpeta vacia del anfitrion /data/media" in observed["log_worker"]


def test_case5_empty_after_volume(compose_stack_factory, tmp_path):
    """Carpeta vacía tras tener una pista en el volumen: arranca sin error y la pista deja de verse."""
    observed = _run_case(compose_stack_factory, tmp_path, "c5", "chown 1000:1000 {d} && chmod 755 {d}", ALL,
                         seed_volume_first=True)
    _assert_worker_writes(observed)
    assert "vieja.mp3" not in observed["exec_worker_ls -a"]


# Los dos casos parciales siguen describiendo la línea base: todavía no se detecta que la api y el
# worker miren carpetas distintas, así que arrancan sin avisar y no comparten ficheros.
def test_case6_only_worker(compose_stack_factory, tmp_path):
    """Sólo el worker en la carpeta: escribe en ella y la api, que sigue en el volumen, no lo ve."""
    observed = _run_case(compose_stack_factory, tmp_path, "c6", "chown 1000:1000 {d} && chmod 755 {d}",
                         ("worker",))
    _assert_worker_writes(observed)
    assert ".p" in observed["exec_worker_ls -a"]
    assert ".p" not in observed["exec_api_ls -a"]


def test_case7_only_api(compose_stack_factory, tmp_path):
    """Sólo la api en la carpeta: el worker escribe en el volumen y la api no ve lo que escribe."""
    observed = _run_case(compose_stack_factory, tmp_path, "c7", "chown 1000:1000 {d} && chmod 755 {d}",
                         ("api",))
    _assert_worker_writes(observed)
    assert ".p" in observed["exec_worker_ls -a"]
    assert ".p" not in observed["exec_api_ls -a"]
