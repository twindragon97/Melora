"""Una copia de seguridad real se restaura en una instancia nueva y las contraseñas de base de ésta siguen valiendo."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
import urllib.error
import urllib.request
import warnings
from pathlib import Path

import pytest

from .conftest import BACKUPS_TARGET, MEDIA_TARGET, REPOSITORY_ROOT, yaml_scalar
from .secret import Secret
from .test_db_secrets import POSTGRES_IMAGE, assert_app_login, read_passwords, service_health

pytestmark = pytest.mark.e2e

BACKUP_TIMEOUT_SECONDS = 240
RESTORE_TIMEOUT_SECONDS = 600


def http_json(url: str, *, method: str = "GET", body: dict | None = None, token: Secret | None = None):
    """Devuelve (código, cuerpo JSON o None); un 4xx/5xx no lanza."""
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token.value}"
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            raw = response.read()
            return response.status, json.loads(raw) if raw else None
    except urllib.error.HTTPError as error:
        raw = error.read()
        try:
            return error.code, json.loads(raw)
        except ValueError:
            return error.code, None


def owner_login(stack, username: str, password: Secret) -> tuple[int, Secret | None]:
    status, body = http_json(
        f"{stack.base_url}/api/v1/auth/login", method="POST",
        body={"username": username, "password": password.value},
    )
    access_token = (body or {}).get("access_token")
    return status, Secret(access_token) if access_token else None


def make_real_backup(stack) -> None:
    """Espera a que el estado del Owner dé por hecha una copia.

    `api` hace una copia al arrancar, y por eso la manual sale `too_recent`: no hace falta pedir otra.
    """
    status, token = owner_login(stack, stack.owner_username, Secret(stack.owner_password))
    assert status == 200 and token

    deadline = time.monotonic() + BACKUP_TIMEOUT_SECONDS
    state = None
    while time.monotonic() < deadline:
        _, state = http_json(f"{stack.base_url}/api/v1/admin/status/backup", token=token)
        if state and state.get("last_backup_at"):
            return
        time.sleep(2)
    raise AssertionError(f"api no dejó ninguna copia: {state}")


RESTORE_COMPOSE = REPOSITORY_ROOT / "docker-compose.restore.yml"


def restore_override(directory: Path, stack) -> Path:
    """Sobrescritura de `restore` para la pila de prueba: imagen local y las carpetas temporales de la pila."""
    lines = [
        "services:",
        "  restore:",
        "    image: melora-e2e/api:latest",
        "    pull_policy: never",
        # Sin perfil, el `up` de la pila arrancaría también `restore`; `run` lo levanta igualmente por su nombre.
        "    profiles: [restore]",
        "    volumes:",
        "      - type: bind",
        f"        source: {yaml_scalar(stack.media_dir.resolve().as_posix())}",
        f"        target: {MEDIA_TARGET}",
        "      - type: bind",
        f"        source: {yaml_scalar(stack.backups_dir.resolve().as_posix())}",
        f"        target: {BACKUPS_TARGET}",
        "        read_only: true",
    ]
    path = directory / "restore.override.yml"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def docker(*args: str, timeout: float = 120) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["docker", *args], capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=timeout, check=True, env={**os.environ, "MSYS_NO_PATHCONV": "1"},
    )


def volume_key_hash(volume: str, filename: str = "secret.key") -> str:
    """sha256 de un fichero de un volumen, calculado dentro de un contenedor para no sacar la clave al log."""
    output = docker(
        "run", "--rm", "-v", f"{volume}:/k:ro", POSTGRES_IMAGE, "sha256sum", f"/k/{filename}",
    ).stdout
    return output.split()[0]


def remove_key_volume(volume: str) -> None:
    """Retira el volumen con la copia de la clave; si no puede, lo dice en vez de dejarlo huérfano sin aviso.

    Un `compose run` cortado por tiempo deja vivo su contenedor con el volumen montado, y `down -v` de la pila
    no lo retira porque no es un volumen del proyecto.
    """
    # Nada de aquí puede lanzar: corre en un `finally`, y una excepción saltaría el aviso.
    def run(*args: str) -> subprocess.CompletedProcess[str] | None:
        try:
            return subprocess.run(
                ["docker", *args], capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=120, check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None

    listed = run("ps", "-aq", "--filter", f"volume={volume}")
    holders = listed.stdout.split() if listed else []
    if holders:
        run("rm", "-f", *holders)
    removed = run("volume", "rm", "-f", volume)
    if removed is None or removed.returncode != 0:
        detail = removed.stderr.strip() if removed else "docker no respondió"
        warnings.warn(f"No se pudo retirar el volumen {volume} con la clave de prueba: {detail}")


@pytest.fixture(scope="module")
def source(compose_stack_factory):
    stack = compose_stack_factory()
    make_real_backup(stack)
    return stack


def test_backup_of_one_instance_restores_into_a_fresh_one(source, compose_stack_factory, tmp_path: Path) -> None:
    exported = source.backups_dir
    assert any(exported.iterdir())

    # Paso 1 del procedimiento: B se instala y arranca una vez (genera su propia clave) y luego se paran
    # `api` y `worker`. Cada pila genera su propia contraseña de Owner: que la de A valga en B al final sólo
    # puede venir de la copia. Pasarle a B la contraseña de A dejaría vacía esa comprobación.
    fresh = compose_stack_factory(start=False)
    fresh.extra_compose_files = (RESTORE_COMPOSE, restore_override(tmp_path, fresh))
    fresh.up()
    fresh.compose("stop", "api", "worker", timeout=300)
    own_key_hash = volume_key_hash(f"{fresh.project}_keyring")
    source_key_hash = volume_key_hash(f"{source.project}_keyring")
    assert own_key_hash != source_key_hash

    # Paso 2: la copia queda en la carpeta de copias de B, que es la que `restore` monta en /backups.
    shutil.copytree(exported, fresh.backups_dir, dirs_exist_ok=True)

    # Paso 3, variante `--key-file`: la clave de A llega como fichero de sólo lectura, de PUID y con modo 600.
    # En Docker Desktop no se puede contar con que un bind-mount de un fichero del anfitrión llegue con ese dueño y
    # ese modo, así que se deja en un volumen con nombre (copiado del llavero de A sin pasar por el anfitrión).
    key_volume = f"{fresh.project}_keysrc"
    docker("volume", "create", key_volume)
    try:
        docker(
            "run", "--rm", "-v", f"{source.project}_keyring:/from:ro", "-v", f"{key_volume}:/to", POSTGRES_IMAGE,
            "sh", "-c",
            "cp /from/secret.key /to/secret.key && chown 1000:1000 /to /to/secret.key && chmod 600 /to/secret.key",
        )

        # Las copias cuelgan de un directorio con el identificador de la instancia de origen.
        newest = sorted(path for path in exported.glob("*/*") if path.is_dir())[-1]
        backup_path = f"/backups/{newest.parent.name}/{newest.name}"
        dry_run = fresh.compose("run", "--rm", "restore", backup_path, timeout=RESTORE_TIMEOUT_SECONDS)
        assert newest.name in dry_run.stdout + dry_run.stderr
        restored = fresh.compose(
            "run", "--rm", "-v", f"{key_volume}:/run/clave-de-a:ro",
            "restore", backup_path, "--yes", "--key-file", "/run/clave-de-a/secret.key",
            check=False, timeout=RESTORE_TIMEOUT_SECONDS,
        )
        assert restored.returncode == 0, (
            f"restore salió con {restored.returncode}\nstdout: {restored.stdout[-2000:]}\nstderr: {restored.stderr[-3000:]}"
        )
        # Un destino que no se reconoce como nuevo también sale 0, pero sin importar el diario y con la orden manual.
        assert "Diario importado:" in restored.stdout, restored.stdout[-2000:]
        assert "import-from-backup" not in restored.stdout + restored.stderr

        # La clave de A está instalada y la de B quedó apartada, no borrada.
        keyring_files = docker(
            "run", "--rm", "-v", f"{fresh.project}_keyring:/k:ro", POSTGRES_IMAGE, "ls", "-1", "/k",
        ).stdout.split()
        set_aside = [name for name in keyring_files if name.startswith("secret.key.set-aside-")]
        assert len(set_aside) == 1, keyring_files
        assert volume_key_hash(f"{fresh.project}_keyring") == source_key_hash
        assert volume_key_hash(f"{fresh.project}_keyring", set_aside[0]) == own_key_hash
    finally:
        remove_key_volume(key_volume)

    try:
        fresh.up()
    except RuntimeError:
        api_log = fresh.compose("logs", "--no-color", "api", check=False).stdout
        pytest.fail(f"la instancia restaurada no arrancó; log de api:\n{api_log[-3500:]}")
    health = service_health(fresh)
    assert health["api"] == "healthy"
    assert health["worker"] == "running"

    old_passwords = read_passwords(source)
    new_passwords = read_passwords(fresh)
    # Booleano fuera del assert: la introspección de pytest imprimiría las dos contraseñas si fallara.
    app_password_changed = new_passwords["app"] != old_passwords["app"]
    assert app_password_changed, "la contraseña de app no cambió tras restaurar en la instancia nueva"
    assert_app_login(fresh, accepted=new_passwords["app"], rejected=old_passwords["app"])

    status, token = owner_login(fresh, source.owner_username, Secret(source.owner_password))
    assert (status, bool(token)) == (200, True)
