"""Tras migrar, el proceso que sirve no conserva la contraseña del propietario.

ADR-0010 §3.3.1 paso 1 lo exige. El log lo anunciaba antes de que fuera
cierto: la contraseña seguía en `os.environ` y dentro de `Settings` mientras
el proceso atendía peticiones. Esta prueba existe para que el mensaje y el
comportamiento no vuelvan a separarse.
"""

from __future__ import annotations

import os
from pathlib import Path

from melora.entrypoints.api_entrypoint import _without_owner_credentials
from melora.platform.config import (
    OWNER_PASSWORD_ENV,
    DatabaseRoleCredentials,
    Settings,
    discard_env_variable,
    load_settings,
)
from melora.platform.errors import ConfigurationError
from tests.conftest import isolate_from_real_dotenv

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


def test_el_descarte_tambien_cubre_la_lectura_desde_fichero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner_file = tmp_path / "owner-password"
    owner_file.write_text("secreta-del-owner", encoding="utf-8")
    app_file = tmp_path / "app-password"
    app_file.write_text("secreta-de-app", encoding="utf-8")
    isolate_from_real_dotenv(monkeypatch, tmp_path)
    monkeypatch.delenv("MELORA_DB_OWNER_PASSWORD", raising=False)
    monkeypatch.delenv("MELORA_DB_APP_PASSWORD", raising=False)
    monkeypatch.setenv("MELORA_DB_OWNER_PASSWORD_FILE", str(owner_file))
    monkeypatch.setenv("MELORA_DB_APP_PASSWORD_FILE", str(app_file))

    before = load_settings()
    assert before.db_owner.password == "secreta-del-owner"

    _without_owner_credentials(before)
    after = load_settings()

    assert after.db_owner.password is None
    assert after.db_app.password == "secreta-de-app"


def test_el_descarte_sobrevive_a_una_recarga_desde_un_env_real_en_disco(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """F5: sin el registro de descarte, un `.env` en disco reinyecta la contraseña.

    `_without_owner_credentials`/`discard_env_variable` escriben en un
    registro de módulo (`_discarded_env_variables`) para que sea
    irreversible dentro del proceso. El descarte que hace esta prueba se
    restaura al terminar mediante la fixture `autouse` de
    `tests/conftest.py` (S6 de la re-auditoría de seguridad): sin ella, el
    descarte "de verdad" contaminaría cualquier prueba posterior en el mismo
    proceso de pytest que necesite `MELORA_DB_OWNER_PASSWORD` a través de
    `load_settings()`.
    """
    env_file = tmp_path / ".env"
    env_file.write_text(
        "MELORA_DB_HOST=postgres\n"
        "MELORA_DB_PORT=5432\n"
        "MELORA_DB_NAME=melora\n"
        "MELORA_DB_OWNER_USER=melora_owner\n"
        "MELORA_DB_OWNER_PASSWORD=secreta\n"
        "MELORA_DB_APP_USER=melora_app\n"
        "MELORA_DB_APP_PASSWORD=otra\n"
        "MELORA_DB_WORKER_USER=melora_worker\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("MELORA_ENV_FILE", str(env_file))
    for name in (
        "MELORA_DB_HOST",
        "MELORA_DB_PORT",
        "MELORA_DB_NAME",
        "MELORA_DB_OWNER_USER",
        "MELORA_DB_OWNER_PASSWORD",
        "MELORA_DB_APP_USER",
        "MELORA_DB_APP_PASSWORD",
        "MELORA_DB_WORKER_USER",
    ):
        monkeypatch.delenv(name, raising=False)

    discard_env_variable(OWNER_PASSWORD_ENV)
    settings = load_settings()

    assert OWNER_PASSWORD_ENV not in os.environ
    assert settings.db_owner.password is None
