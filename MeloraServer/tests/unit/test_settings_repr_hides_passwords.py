"""S5 (re-auditoría de seguridad): ni `Settings` ni `DatabaseRoleCredentials`
imprimen contraseñas en su `repr`.

`_without_owner_credentials` limpia una copia, pero el `Settings` original
sigue vivo como local de `api_entrypoint.run`/`cli.main` mientras Uvicorn
sirve tráfico: un volcado de locals (una excepción no capturada, un `repr()`
en un log de depuración) entregaba la contraseña en claro antes de este
arreglo. Ya ha ocurrido de verdad, truncado, en la salida de una prueba con
valores reales del `.env`.
"""

from __future__ import annotations

from melora.platform.config import DatabaseRoleCredentials, Settings


def _settings_with_passwords() -> Settings:
    return Settings(
        db_host="postgres",
        db_port=5432,
        db_name="melora",
        db_owner=DatabaseRoleCredentials(user="melora_owner", password="secreta-owner"),
        db_app=DatabaseRoleCredentials(user="melora_app", password="secreta-app"),
        db_worker=DatabaseRoleCredentials(user="melora_worker", password="secreta-worker"),
        db_backup=DatabaseRoleCredentials(user="melora_backup", password="secreta-backup"),
        api_host="127.0.0.1",
        api_port=8000,
        log_level="INFO",
        migration_lock_timeout_ms=5000,
        worker_heartbeat_interval_seconds=15,
    )


def test_el_repr_de_database_role_credentials_no_contiene_la_contraseña() -> None:
    credentials = DatabaseRoleCredentials(user="melora_owner", password="secreta-owner")

    assert "secreta-owner" not in repr(credentials)
    assert "melora_owner" in repr(credentials)


def test_el_repr_de_settings_no_contiene_ninguna_contraseña() -> None:
    settings = _settings_with_passwords()

    text = repr(settings)

    assert "secreta-owner" not in text
    assert "secreta-app" not in text
    assert "secreta-worker" not in text
    assert "secreta-backup" not in text
