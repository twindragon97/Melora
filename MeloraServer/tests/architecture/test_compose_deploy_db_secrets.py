"""Las contraseñas de base del compose de despliegue viajan por volúmenes, no por el entorno.

Postgres es el único que escribe en los volúmenes `dbsecret-*` (los genera su envoltorio); cada servicio
monta en sólo lectura sólo los de los roles que usa. Si otro servicio pudiera escribir, plantaría un
fichero que la alineación de roles aplicaría como contraseña.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest
import yaml

from tests.architecture._source_tree import SRC_ROOT

# El compose publicado vive en la raíz del repositorio y `restore` en su fichero aparte. La variable
# permite apuntar la prueba a una copia modificada para comprobar que se pone en rojo.
_PUBLISHED_ROOT = Path(os.environ.get("MELORA_TEST_PUBLISHED_COMPOSE_DIR", SRC_ROOT.parents[2]))
_DEPLOY_COMPOSE = _PUBLISHED_ROOT / "docker-compose.yml"
_RESTORE_COMPOSE = _PUBLISHED_ROOT / "docker-compose.restore.yml"
_SECRETS_ROOT = "/run/melora/db"

_EXPECTED_MOUNTS: dict[str, dict[str, str]] = {
    "postgres": {
        "superuser": "rw",
        "owner": "rw",
        "app": "rw",
        "worker": "rw",
        "backup": "rw",
    },
    "api": {"owner": "ro", "app": "ro", "backup": "ro"},
    "restore": {"owner": "ro"},
    "worker": {"worker": "ro"},
}


def _services() -> dict:
    services: dict = {}
    for compose_path in (_DEPLOY_COMPOSE, _RESTORE_COMPOSE):
        services |= yaml.safe_load(compose_path.read_text(encoding="utf-8"))["services"]
    return services


def _normalized_mount(entry: str | dict) -> tuple[str, str, str]:
    """Devuelve (origen, destino, modo) de un montaje en formato corto o largo."""
    if isinstance(entry, dict):
        mode = "ro" if entry.get("read_only") else "rw"
        return str(entry.get("source", "")), str(entry["target"]), mode
    # Una interpolación con defecto (`${VAR:-x}`) lleva sus propios `:`; se sustituye antes de partir.
    parts = re.sub(r"\$\{[^}]*\}", "interpolado", str(entry)).split(":")
    if len(parts) == 1:
        return "", parts[0], "rw"
    return parts[0], parts[1], parts[2] if len(parts) > 2 else "rw"


def _is_secrets_path_or_parent(target: str) -> bool:
    """Un destino en o bajo el directorio de secretos, o un directorio que lo contiene."""
    path = target.rstrip("/")
    return (
        path == _SECRETS_ROOT
        or path.startswith(_SECRETS_ROOT + "/")
        or _SECRETS_ROOT.startswith(path + "/")
    )


def _secret_area_mounts(service: dict) -> set[tuple[str, str, str]]:
    """Montajes (origen, destino, modo) de un servicio que tocan el directorio de secretos."""
    mounts = (_normalized_mount(entry) for entry in service.get("volumes", []))
    return {mount for mount in mounts if _is_secrets_path_or_parent(mount[1])}


def _environment_keys(service: dict) -> list[str]:
    environment = service.get("environment", {})
    if isinstance(environment, dict):
        return [str(key) for key in environment]
    return [str(item).partition("=")[0] for item in environment]


def test_the_compose_declares_exactly_the_five_secret_volumes() -> None:
    compose = yaml.safe_load(_DEPLOY_COMPOSE.read_text(encoding="utf-8"))
    declared = {name for name in compose["volumes"] if name.startswith("dbsecret-")}
    assert declared == {f"dbsecret-{role}" for role in _EXPECTED_MOUNTS["postgres"]}


@pytest.mark.parametrize("service_name", sorted(_services()))
def test_each_service_mounts_only_its_secret_volumes_in_the_right_mode(service_name: str) -> None:
    expected = {
        (f"dbsecret-{role}", f"{_SECRETS_ROOT}/{role}", mode)
        for role, mode in _EXPECTED_MOUNTS.get(service_name, {}).items()
    }
    assert _secret_area_mounts(_services()[service_name]) == expected


def test_no_service_mounts_a_parent_of_the_secrets_directory() -> None:
    forbidden = {"/", "/run", "/run/melora", _SECRETS_ROOT}
    for name, service in _services().items():
        for _, target, _ in map(_normalized_mount, service.get("volumes", [])):
            assert (target.rstrip("/") or "/") not in forbidden, f"{name} monta {target}"


def test_no_service_puts_a_tmpfs_over_the_secrets_directory() -> None:
    for name, service in _services().items():
        tmpfs = service.get("tmpfs", [])
        targets = [tmpfs] if isinstance(tmpfs, str) else tmpfs
        for target in targets:
            path = str(target).partition(":")[0]
            assert not _is_secrets_path_or_parent(path), f"{name} pone un tmpfs en {path}"


def test_no_service_receives_a_database_password_in_its_environment() -> None:
    for name, service in _services().items():
        offending = [
            key
            for key in _environment_keys(service)
            if key == "POSTGRES_PASSWORD"
            or (key.startswith("MELORA_DB_") and key.endswith("_PASSWORD"))
        ]
        assert not offending, f"{name} lleva contraseñas de base en el entorno: {offending}"


def test_no_service_loads_an_env_file() -> None:
    for name, service in _services().items():
        assert "env_file" not in service, f"{name} declara env_file"


def test_postgres_uses_the_image_wrapper_without_overriding_entrypoint_or_command() -> None:
    """El envoltorio va dentro de la imagen; sobrescribirlo desde el compose lo saltaría o lo duplicaría."""
    compose = yaml.safe_load(_DEPLOY_COMPOSE.read_text(encoding="utf-8"))
    postgres = compose["services"]["postgres"]
    assert "melora-postgres:" in postgres["image"]
    for overridden in ("entrypoint", "command", "configs"):
        assert overridden not in postgres, overridden
    assert "configs" not in compose
