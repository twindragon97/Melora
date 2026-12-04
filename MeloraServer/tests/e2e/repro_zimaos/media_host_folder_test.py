"""Mide qué pasa al cambiar `/data/media` de volumen con nombre a una carpeta del anfitrión.

El origen del bind es una ruta POSIX dentro de la VM de Docker (ext4 con propietarios reales); una ruta
de Windows daría verdes falsos. Las carpetas se preparan y se borran con un contenedor auxiliar.
"""

from __future__ import annotations

import os
import secrets
import subprocess
from pathlib import Path

import pytest

from tests.e2e.conftest import free_tcp_port

pytestmark = pytest.mark.e2e

HOST_ROOT = "/var/lib/melora-repro"
HELPER_IMAGE = "alpine:3.20"
SHELL_TIMEOUT_SECONDS = 60


def _helper(script: str) -> str:
    """Ejecuta un script de shell como root con `/var/lib` de la VM montado en `/host`."""
    result = subprocess.run(
        ["docker", "run", "--rm", "-v", "/var/lib:/host", HELPER_IMAGE, "sh", "-c", script],
        capture_output=True, text=True, timeout=SHELL_TIMEOUT_SECONDS,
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


def _inspect(stack, up) -> dict[str, str]:
    observed: dict[str, str] = {}
    observed["up_returncode"] = str(up.returncode)
    observed["up_stderr"] = _tail(up.stderr)
    ps = stack.compose("ps", "-a", "--format", "{{.Service}}={{.State}}/{{.Health}}/{{.ExitCode}}", check=False)
    observed["ps"] = ",".join(sorted(ps.stdout.split()))
    for service in ("api", "worker"):
        logs = stack.compose("logs", "--no-color", "--tail", "6", service, check=False)
        observed[f"log_{service}"] = _tail(logs.stdout + logs.stderr, 500)
    for service, probe in (
        ("worker", "touch /data/media/.p && echo OK"),
        ("api", "ls -a /data/media | tr '\\n' ' '"),
        ("worker", "ls -a /data/media | tr '\\n' ' '"),
    ):
        out = stack.compose("exec", "-T", service, "sh", "-c", probe, timeout=60, check=False)
        observed[f"exec_{service}_{probe[:5]}"] = _tail(out.stdout + out.stderr, 200)
    return observed


def _run_case(compose_stack_factory, tmp_path, label, prepare, services, *, folder_exists=True,
              seed_volume_first=False):
    folder = f"{HOST_ROOT}/{label}-{secrets.token_hex(3)}"
    project = f"melora-e2e-media-{secrets.token_hex(3)}"
    stack = compose_stack_factory(project, free_tcp_port(), start=seed_volume_first)
    try:
        if folder_exists:
            _helper(f"mkdir -p /host/{folder[len('/var/lib/'):]} && {prepare.format(d='/host/' + folder[len('/var/lib/'):])}")
        if seed_volume_first:
            stack.compose("exec", "-T", "worker", "sh", "-c", "echo pista > /data/media/vieja.mp3")
        stack.extra_compose_files = (_override(tmp_path, folder, services),)
        up = stack.compose("up", "-d", check=False)
        return _inspect(stack, up)
    finally:
        stack.down()
        _helper(f"rm -rf /host/{HOST_ROOT[len('/var/lib/'):]}/{label}-*")


ALL = ("api", "worker", "restore")
ALL_RUNNING = "api=running/healthy/0,postgres=running/healthy/0,worker=running//0"
DENIED = "touch: cannot touch '/data/media/.p': Permission denied"


def _assert_all_start(observed: dict[str, str]) -> None:
    """El cambio de origen no impide arrancar: api sana y worker en marcha, sin error en `up`."""
    assert observed["up_returncode"] == "0"
    assert observed["ps"] == ALL_RUNNING


def _assert_worker_denied(observed: dict[str, str]) -> None:
    _assert_all_start(observed)
    assert observed["exec_worker_touch"] == DENIED


def _assert_worker_writes(observed: dict[str, str]) -> None:
    _assert_all_start(observed)
    assert observed["exec_worker_touch"] == "OK"


def test_case1_root_0755(compose_stack_factory, tmp_path):
    """Carpeta de root: arranca todo, pero el worker (UID 999) no puede escribir."""
    observed = _run_case(compose_stack_factory, tmp_path, "c1", "chown 0:0 {d} && chmod 755 {d}", ALL)
    _assert_worker_denied(observed)


def test_case2_uid1000_0755(compose_stack_factory, tmp_path):
    """Carpeta de UID 1000: arranca todo y el worker recibe `Permission denied` al escribir."""
    observed = _run_case(compose_stack_factory, tmp_path, "c2", "chown 1000:1000 {d} && chmod 755 {d}", ALL)
    _assert_worker_denied(observed)


def test_case3_uid999(compose_stack_factory, tmp_path):
    """Carpeta de UID 999: arranca y el worker escribe; la api lo ve."""
    observed = _run_case(compose_stack_factory, tmp_path, "c3", "chown 999:999 {d} && chmod 755 {d}", ALL)
    _assert_worker_writes(observed)
    assert ".p" in observed["exec_api_ls -a"]


def test_case4_nonexistent(compose_stack_factory, tmp_path):
    """Carpeta inexistente: Docker la crea como root, arranca todo y el worker no puede escribir."""
    observed = _run_case(compose_stack_factory, tmp_path, "c4", "true", ALL, folder_exists=False)
    _assert_worker_denied(observed)


def test_case5_empty_after_volume(compose_stack_factory, tmp_path):
    """Carpeta vacía tras tener una pista en el volumen: arranca sin error y la pista deja de verse."""
    observed = _run_case(compose_stack_factory, tmp_path, "c5", "chown 999:999 {d} && chmod 755 {d}", ALL,
                         seed_volume_first=True)
    _assert_worker_writes(observed)
    assert "vieja.mp3" not in observed["exec_worker_ls -a"]


def test_case6_only_worker(compose_stack_factory, tmp_path):
    """Sólo el worker en carpeta de UID 1000: arranca y el worker no puede escribir."""
    observed = _run_case(compose_stack_factory, tmp_path, "c6", "chown 1000:1000 {d} && chmod 755 {d}",
                         ("worker",))
    _assert_worker_denied(observed)


def test_case7_only_api(compose_stack_factory, tmp_path):
    """Sólo la api en carpeta: el worker escribe en el volumen y la api no ve lo que escribe."""
    observed = _run_case(compose_stack_factory, tmp_path, "c7", "chown 1000:1000 {d} && chmod 755 {d}",
                         ("api",))
    _assert_worker_writes(observed)
    assert ".p" in observed["exec_worker_ls -a"]
    assert ".p" not in observed["exec_api_ls -a"]
