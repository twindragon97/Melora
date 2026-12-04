"""Los ajustes de conexión a la base tienen defecto y siguen siendo sobrescribibles."""

from __future__ import annotations

from pathlib import Path

import pytest

from melora.platform.config import ConfigurationError, load_settings
from tests.conftest import isolate_from_real_dotenv

_CONNECTION_VARIABLES = (
    "MELORA_DB_HOST",
    "MELORA_DB_PORT",
    "MELORA_DB_NAME",
    "MELORA_DB_OWNER_USER",
    "MELORA_DB_APP_USER",
    "MELORA_DB_WORKER_USER",
)


@pytest.fixture(autouse=True)
def no_connection_variables(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    isolate_from_real_dotenv(monkeypatch, tmp_path)
    for name in _CONNECTION_VARIABLES:
        monkeypatch.delenv(name, raising=False)


def test_without_variables_the_compose_defaults_apply() -> None:
    settings = load_settings()

    assert settings.db_host == "postgres"
    assert settings.db_port == 5432
    assert settings.db_name == "melora"
    assert settings.db_owner.user == "melora_owner"
    assert settings.db_app.user == "melora_app"
    assert settings.db_worker.user == "melora_worker"


def test_empty_variables_count_as_absent(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in _CONNECTION_VARIABLES:
        monkeypatch.setenv(name, "")

    settings = load_settings()

    assert settings.db_host == "postgres"
    assert settings.db_port == 5432


def test_variables_override_the_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MELORA_DB_HOST", "db.example")
    monkeypatch.setenv("MELORA_DB_PORT", "6543")
    monkeypatch.setenv("MELORA_DB_NAME", "otra")
    monkeypatch.setenv("MELORA_DB_OWNER_USER", "o")
    monkeypatch.setenv("MELORA_DB_APP_USER", "a")
    monkeypatch.setenv("MELORA_DB_WORKER_USER", "w")

    settings = load_settings()

    assert (settings.db_host, settings.db_port, settings.db_name) == ("db.example", 6543, "otra")
    assert (settings.db_owner.user, settings.db_app.user, settings.db_worker.user) == (
        "o",
        "a",
        "w",
    )


def test_invalid_port_still_raises_configuration_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MELORA_DB_PORT", "no-es-numero")

    with pytest.raises(ConfigurationError, match="MELORA_DB_PORT no es un entero válido"):
        load_settings()
