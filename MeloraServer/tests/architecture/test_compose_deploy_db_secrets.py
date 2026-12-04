"""Las contraseñas de base del compose de despliegue viajan por volúmenes, no por el entorno.

Postgres es el único que escribe en los volúmenes `dbsecret-*` (los genera su envoltorio); cada servicio
monta en sólo lectura únicamente el del rol que usa. Si otro servicio pudiera escribir, plantaría un
fichero que la alineación de roles aplicaría como contraseña.
"""

from __future__ import annotations

import pytest
import yaml

from tests.architecture._source_tree import SRC_ROOT

_DEPLOY_COMPOSE = SRC_ROOT.parents[1] / "deploy" / "docker-compose.yml"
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
    return yaml.safe_load(_DEPLOY_COMPOSE.read_text(encoding="utf-8"))["services"]


def _secret_mounts(service: dict) -> dict[str, tuple[str, str]]:
    """Devuelve {volumen dbsecret-*: (ruta en el contenedor, modo)} de un servicio."""
    mounts: dict[str, tuple[str, str]] = {}
    for entry in service.get("volumes", []):
        source, _, rest = str(entry).partition(":")
        if not source.startswith("dbsecret-"):
            continue
        target, _, mode = rest.partition(":")
        mounts[source] = (target, mode or "rw")
    return mounts


def test_the_compose_declares_exactly_the_five_secret_volumes() -> None:
    compose = yaml.safe_load(_DEPLOY_COMPOSE.read_text(encoding="utf-8"))
    declared = {name for name in compose["volumes"] if name.startswith("dbsecret-")}
    assert declared == {f"dbsecret-{role}" for role in _EXPECTED_MOUNTS["postgres"]}


@pytest.mark.parametrize("service_name", sorted(_EXPECTED_MOUNTS))
def test_each_service_mounts_only_its_secret_volumes_in_the_right_mode(service_name: str) -> None:
    expected = {
        f"dbsecret-{role}": (f"{_SECRETS_ROOT}/{role}", mode)
        for role, mode in _EXPECTED_MOUNTS[service_name].items()
    }
    assert _secret_mounts(_services()[service_name]) == expected


def test_no_service_mounts_the_whole_secrets_directory() -> None:
    for name, service in _services().items():
        for entry in service.get("volumes", []):
            parts = str(entry).split(":")
            target = parts[1] if len(parts) > 1 else parts[0]
            assert target.rstrip("/") != _SECRETS_ROOT, f"{name} monta {_SECRETS_ROOT} entero"


def test_no_service_receives_a_database_password_in_its_environment() -> None:
    for name, service in _services().items():
        environment = service.get("environment", {})
        offending = [
            key
            for key in environment
            if key == "POSTGRES_PASSWORD"
            or (key.startswith("MELORA_DB_") and key.endswith("_PASSWORD"))
        ]
        assert not offending, f"{name} lleva contraseñas de base en el entorno: {offending}"


def test_postgres_starts_through_the_wrapper_and_runs_postgres() -> None:
    postgres = _services()["postgres"]
    assert postgres["entrypoint"] == ["bash", "/usr/local/bin/melora-postgres-entrypoint.sh"]
    assert postgres["command"] == ["postgres"]
    assert {
        "source": "postgres_entrypoint",
        "target": "/usr/local/bin/melora-postgres-entrypoint.sh",
        "mode": 0o555,
    } in postgres["configs"]
