"""Tras migrar, el proceso que sirve no conserva la contraseña del propietario.

ADR-0010 §3.3.1 paso 1 lo exige. El log lo anunciaba antes de que fuera
cierto: la contraseña seguía en `os.environ` y dentro de `Settings` mientras
el proceso atendía peticiones. Esta prueba existe para que el mensaje y el
comportamiento no vuelvan a separarse.
"""

from __future__ import annotations

import os

from melora.entrypoints.api_entrypoint import _without_owner_credentials
from melora.platform.config import DatabaseRoleCredentials, Settings
from melora.platform.errors import ConfigurationError

import pytest


def _settings_with_owner_password() -> Settings:
    return Settings(
        db_host="postgres",
        db_port=5432,
        db_name="melora",
        db_owner=DatabaseRoleCredentials(user="melora_owner", password="secreta"),
        db_app=DatabaseRoleCredentials(user="melora_app", password="otra"),
        db_worker=DatabaseRoleCredentials(user="melora_worker", password=None),
        api_host="127.0.0.1",
        api_port=8000,
        log_level="INFO",
        migration_lock_timeout_ms=5000,
        worker_heartbeat_interval_seconds=15,
    )


def test_la_contraseña_del_owner_no_sobrevive_a_la_preparacion(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MELORA_DB_OWNER_PASSWORD", "secreta")

    serving = _without_owner_credentials(_settings_with_owner_password())

    assert "MELORA_DB_OWNER_PASSWORD" not in os.environ
    assert serving.db_owner.password is None
    with pytest.raises(ConfigurationError, match="melora_owner"):
        _ = serving.owner_database_url


def test_el_rol_de_servicio_sigue_intacto(monkeypatch: pytest.MonkeyPatch) -> None:
    # Descartar al propietario no puede dejar sin conexión al proceso que
    # sirve: `melora_app` tiene que seguir siendo utilizable.
    monkeypatch.setenv("MELORA_DB_OWNER_PASSWORD", "secreta")

    serving = _without_owner_credentials(_settings_with_owner_password())

    assert serving.app_database_url.startswith("postgresql+asyncpg://melora_app:")
