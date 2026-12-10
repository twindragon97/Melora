"""`load_settings` no deja pasar basura de entorno ni marcadores sin editar.

Cada error nombra la variable y no repite el valor recibido: el log lo ve
cualquiera con acceso al panel del equipo.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from melora.platform.config import ConfigurationError, load_settings
from tests.conftest import isolate_from_real_dotenv

_BASE_ENV = {
    "MELORA_DB_HOST": "localhost",
    "MELORA_DB_PORT": "5432",
    "MELORA_DB_NAME": "melora_ci",
    "MELORA_DB_OWNER_USER": "melora_owner",
    "MELORA_DB_APP_USER": "melora_app",
    "MELORA_DB_WORKER_USER": "melora_worker",
}
_SECRET = "s3cr3t-Valor"


@pytest.fixture(autouse=True)
def base_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    isolate_from_real_dotenv(monkeypatch, tmp_path)
    for name, value in _BASE_ENV.items():
        monkeypatch.setenv(name, value)
    for name in (
        "MELORA_API_PORT",
        "MELORA_LOG_LEVEL",
        "MELORA_MIGRATION_LOCK_TIMEOUT_MS",
        "MELORA_WORKER_HEARTBEAT_INTERVAL_SECONDS",
    ):
        monkeypatch.delenv(name, raising=False)


def test_valid_environment_loads(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MELORA_LOG_LEVEL", "debug")

    settings = load_settings()

    assert settings.log_level == "DEBUG"
    assert settings.db_port == 5432


@pytest.mark.parametrize(
    ("variable", "expected"),
    [
        ("MELORA_DB_PORT", "no es un entero válido"),
        ("MELORA_API_PORT", "no es un entero válido"),
        ("MELORA_MIGRATION_LOCK_TIMEOUT_MS", "no es un entero válido"),
        ("MELORA_WORKER_HEARTBEAT_INTERVAL_SECONDS", "no es un número válido"),
    ],
)
def test_raw_number_conversions_raise_configuration_error(
    monkeypatch: pytest.MonkeyPatch, variable: str, expected: str
) -> None:
    monkeypatch.setenv(variable, _SECRET)

    with pytest.raises(ConfigurationError, match=f"{variable} {expected}") as excinfo:
        load_settings()

    assert _SECRET not in str(excinfo.value)


def test_unknown_log_level_lists_admitted_values_without_echoing_the_value(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MELORA_LOG_LEVEL", _SECRET)

    with pytest.raises(
        ConfigurationError, match=r"MELORA_LOG_LEVEL no es un nivel de log válido.*CRITICAL"
    ) as excinfo:
        load_settings()

    assert _SECRET not in str(excinfo.value)


@pytest.mark.parametrize("variable", ["MELORA_DB_HOST", "MELORA_API_HOST"])
def test_unedited_placeholder_is_rejected(
    monkeypatch: pytest.MonkeyPatch, variable: str
) -> None:
    monkeypatch.setenv(variable, "  <cambia-esto> ")

    with pytest.raises(
        ConfigurationError,
        match=f"{variable} parece un marcador sin editar.*docker-compose.yml",
    ) as excinfo:
        load_settings()

    assert "cambia-esto" not in str(excinfo.value)
    assert "env.example" not in str(excinfo.value)
