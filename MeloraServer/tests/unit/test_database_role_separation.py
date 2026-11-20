"""Cada proceso solo recibe la contraseña del rol que le toca (ADR-0004 §7.1).

El worker no debe poder conectarse como `melora_owner` ni aunque alguien se
equivoque al escribir el compose: si no tiene la contraseña, no hay DSN que
construir. Es defensa en profundidad frente a un yt-dlp comprometido, no
disciplina de código.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from melora.platform.config import DatabaseRoleCredentials, Settings, load_settings
from melora.platform.errors import ConfigurationError


def _settings(
    *,
    owner_password: str | None,
    app_password: str | None,
    worker_password: str | None,
) -> Settings:
    return Settings(
        db_host="postgres",
        db_port=5432,
        db_name="melora",
        db_owner=DatabaseRoleCredentials(user="melora_owner", password=owner_password),
        db_app=DatabaseRoleCredentials(user="melora_app", password=app_password),
        db_worker=DatabaseRoleCredentials(user="melora_worker", password=worker_password),
        api_host="127.0.0.1",
        api_port=8000,
        log_level="INFO",
        migration_lock_timeout_ms=5000,
        worker_heartbeat_interval_seconds=15,
    )


def test_el_worker_no_puede_construir_el_dsn_del_owner() -> None:
    settings = _settings(owner_password=None, app_password=None, worker_password="x")

    assert settings.worker_database_url.startswith("postgresql+asyncpg://melora_worker:")

    with pytest.raises(ConfigurationError, match="melora_owner"):
        _ = settings.owner_database_url
    with pytest.raises(ConfigurationError, match="melora_app"):
        _ = settings.app_database_url


def test_api_construye_los_dsn_de_owner_y_app_pero_no_el_del_worker() -> None:
    settings = _settings(owner_password="x", app_password="y", worker_password=None)

    assert settings.owner_database_url.startswith("postgresql+asyncpg://melora_owner:")
    assert settings.app_database_url.startswith("postgresql+asyncpg://melora_app:")

    with pytest.raises(ConfigurationError, match="melora_worker"):
        _ = settings.worker_database_url


def test_el_nombre_del_rol_se_conoce_aunque_no_haya_contraseña() -> None:
    # Las migraciones conceden permisos por nombre: necesitan conocerlos sin
    # tener sus credenciales.
    settings = _settings(owner_password="x", app_password=None, worker_password=None)

    assert settings.db_app.user == "melora_app"
    assert settings.db_worker.user == "melora_worker"
    assert settings.db_backup.user == "melora_backup"


def test_el_nombre_del_rol_de_copia_no_se_configura_por_entorno(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # La migración 0076 escribe `melora_backup` literal: si el nombre pudiera
    # cambiar por entorno, los GRANT aterrizarían en otro rol.
    for name, value in {
        "MELORA_DB_HOST": "postgres",
        "MELORA_DB_PORT": "5432",
        "MELORA_DB_NAME": "melora",
        "MELORA_DB_OWNER_USER": "melora_owner",
        "MELORA_DB_APP_USER": "melora_app",
        "MELORA_DB_WORKER_USER": "melora_worker",
        "MELORA_DB_BACKUP_USER": "otro_rol",
    }.items():
        monkeypatch.setenv(name, value)

    assert load_settings().db_backup.user == "melora_backup"


def test_backup_database_url_se_construye_por_componentes() -> None:
    # Una contraseña con `@` o `%` no debe desviar el host ni cambiar el secreto.
    settings = replace(_settings(owner_password=None, app_password=None, worker_password=None),
                       db_backup=DatabaseRoleCredentials(user="melora_backup", password="p@ss%40"))

    url = settings.backup_database_url

    assert url == "postgresql+asyncpg://melora_backup:p%40ss%2540@postgres:5432/melora"


def test_sin_la_contrasena_de_backup_no_hay_dsn_y_el_error_nombra_el_reparto() -> None:
    settings = _settings(owner_password="x", app_password="y", worker_password=None)

    with pytest.raises(ConfigurationError, match="melora_backup") as excinfo:
        _ = settings.backup_database_url

    assert "no recibe melora_backup" in str(excinfo.value)
