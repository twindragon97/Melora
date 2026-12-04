"""El script de roles incrustado en el compose de despliegue es el mismo que el del repositorio.

En ZimaOS sólo se importa el compose, así que `deploy/docker-compose.yml` lleva una copia de
`docker/postgres-init/01-init-roles.sh` en `configs.postgres_init_roles.content`. Compose interpola
`$VAR` en `content:`, por eso la copia escapa cada `$` como `$$`. Esta prueba mantiene una sola fuente
de verdad: des-escapada, la copia debe ser idéntica al fichero.
"""

from __future__ import annotations

from pathlib import Path

import yaml

from tests.architecture._source_tree import SRC_ROOT

_SERVER_ROOT = SRC_ROOT.parents[1]
_DEPLOY_COMPOSE = _SERVER_ROOT / "deploy" / "docker-compose.yml"
_INIT_SCRIPT = _SERVER_ROOT / "docker" / "postgres-init" / "01-init-roles.sh"
_ENTRYPOINT_WRAPPER = _SERVER_ROOT / "docker" / "postgres" / "melora-postgres-entrypoint.sh"


def _normalised(text: str) -> str:
    return text.replace("\r\n", "\n")


def test_embedded_init_script_matches_repository_script() -> None:
    compose = yaml.safe_load(_DEPLOY_COMPOSE.read_text(encoding="utf-8"))
    embedded = compose["configs"]["postgres_init_roles"]["content"].replace("$$", "$")
    repository = _INIT_SCRIPT.read_text(encoding="utf-8")
    assert _normalised(embedded) == _normalised(repository), (
        "deploy/docker-compose.yml y docker/postgres-init/01-init-roles.sh han divergido: "
        "cambia los dos a la vez"
    )


def test_embedded_entrypoint_wrapper_matches_repository_script() -> None:
    compose = yaml.safe_load(_DEPLOY_COMPOSE.read_text(encoding="utf-8"))
    embedded = compose["configs"]["postgres_entrypoint"]["content"].replace("$$", "$")
    repository = _ENTRYPOINT_WRAPPER.read_text(encoding="utf-8")
    assert _normalised(embedded) == _normalised(repository), (
        "deploy/docker-compose.yml y docker/postgres/melora-postgres-entrypoint.sh han divergido: "
        "cambia los dos a la vez"
    )


def test_postgres_service_mounts_the_embedded_script_executable() -> None:
    compose = yaml.safe_load(_DEPLOY_COMPOSE.read_text(encoding="utf-8"))
    mounts = compose["services"]["postgres"]["configs"]
    assert {
        "source": "postgres_init_roles",
        "target": "/docker-entrypoint-initdb.d/01-init-roles.sh",
        "mode": 0o555,
    } in mounts
    assert "MELORA_POSTGRES_INIT_DIR" not in _DEPLOY_COMPOSE.read_text(encoding="utf-8")
