"""El compose de despliegue sólo define las variables imprescindibles; el resto va en la documentación.

Resuelve las anclas con `yaml.safe_load` y comprueba lo que cada servicio recibe de verdad.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from tests.architecture._source_tree import SRC_ROOT

_DEPLOY_COMPOSE = SRC_ROOT.parents[2] / "docker-compose.yml"

_DATABASE = {
    "MELORA_DB_HOST",
    "MELORA_DB_PORT",
    "MELORA_DB_NAME",
    "MELORA_DB_OWNER_USER",
    "MELORA_DB_APP_USER",
    "MELORA_DB_WORKER_USER",
}
_POSTGRES_ONLY = {"POSTGRES_DB", "POSTGRES_USER"}
_USER_IDS = {"PUID", "PGID"}
_APPLICATION = {
    "MELORA_SECRET_KEY_FILE",
    "MELORA_SECRET_KEY",
    "MELORA_LASTFM_API_KEY",
    "MELORA_LASTFM_SHARED_SECRET",
    "MELORA_LISTENBRAINZ_TOKEN",
    "MELORA_PUBLIC_URL",
}
_INITIAL_OWNER = {
    f"MELORA_OWNER_{field}{suffix}"
    for field in ("USERNAME", "EMAIL", "PASSWORD")
    for suffix in ("", "_FILE")
}
_ALLOWED = _DATABASE | _POSTGRES_ONLY | _USER_IDS | _APPLICATION | _INITIAL_OWNER
_COMMON_SETTINGS_BY_SERVICE = {
    "api": {"MELORA_TRUSTED_PROXIES", "MELORA_NIGHTLY_BACKUP_ENABLED", "MELORA_BACKUP_TIMEZONE"},
    "worker": {"MELORA_WORKER_SLOTS"},
}

_FORBIDDEN_IN_POSTGRES_PREFIXES = ("MELORA_SECRET_KEY", "MELORA_LASTFM_", "MELORA_LISTENBRAINZ_", "MELORA_PUBLIC_URL", "MELORA_OWNER_")


def _services() -> dict[str, dict]:
    compose = yaml.safe_load(_DEPLOY_COMPOSE.read_text(encoding="utf-8"))
    return compose["services"]


def _environment(service: dict) -> set[str]:
    environment = service.get("environment", {})
    if isinstance(environment, list):
        return {entry.split("=", 1)[0] for entry in environment}
    return set(environment)


@pytest.mark.parametrize("service_name", sorted(_services()))
def test_service_defines_only_allowed_variables(service_name: str) -> None:
    allowed = _ALLOWED | _COMMON_SETTINGS_BY_SERVICE.get(service_name, set())
    unexpected = _environment(_services()[service_name]) - allowed
    assert not unexpected, f"{service_name} define variables fuera de la lista: {sorted(unexpected)}"


@pytest.mark.parametrize("service_name", sorted(_services()))
def test_service_has_no_env_file(service_name: str) -> None:
    assert "env_file" not in _services()[service_name], f"{service_name} usa env_file: pasaría todo el .env"


def test_postgres_receives_nothing_from_the_application() -> None:
    received = _environment(_services()["postgres"])
    leaked = {name for name in received if name.startswith(_FORBIDDEN_IN_POSTGRES_PREFIXES)}
    assert not leaked, f"postgres recibe variables de la aplicación: {sorted(leaked)}"


def test_postgres_still_receives_the_database_names_it_needs() -> None:
    # El anfitrión y el puerto los usan los clientes de la base, no la base misma.
    needed = _DATABASE - {"MELORA_DB_HOST", "MELORA_DB_PORT"}
    assert needed <= _environment(_services()["postgres"])
