"""`MELORA_BACKUP_TIMEZONE` (D-395): zona en que se interpreta la hora de la copia nocturna.

Ausente => UTC sin ruido (el servidor del owner no tiene la variable);
presente y mal escrita => `ConfigurationError`, para que la copia no quede
sin programar en silencio.
"""

from __future__ import annotations

from datetime import UTC
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import pytest

from melora.platform.config import (
    BACKUP_TIMEZONE_ENV,
    ConfigurationError,
    DatabaseRoleCredentials,
    Settings,
    parse_backup_timezone,
)


def _tzdata_disponible() -> bool:
    try:
        ZoneInfo("Europe/Madrid")
    except ZoneInfoNotFoundError:
        return False
    return True


requiere_tzdata = pytest.mark.skipif(
    not _tzdata_disponible(),
    reason="este sistema no trae tzdata (Windows sin el paquete); se verifica en el contenedor",
)


def _settings_sin_la_variable() -> Settings:
    return Settings(
        db_host="postgres",
        db_port=5432,
        db_name="melora",
        db_owner=DatabaseRoleCredentials(user="melora_owner", password=None),
        db_app=DatabaseRoleCredentials(user="melora_app", password=None),
        db_worker=DatabaseRoleCredentials(user="melora_worker", password=None),
        api_host="127.0.0.1",
        api_port=8000,
        log_level="INFO",
        migration_lock_timeout_ms=5000,
        worker_heartbeat_interval_seconds=15.0,
    )


def test_settings_se_construye_sin_la_variable_y_es_utc() -> None:
    assert _settings_sin_la_variable().backup_timezone is UTC


def test_utc_se_resuelve_sin_tzdata() -> None:
    assert parse_backup_timezone("UTC") is UTC


@requiere_tzdata
def test_una_zona_iana_valida_se_acepta_y_resuelve() -> None:
    zona = parse_backup_timezone("Europe/Madrid")

    assert isinstance(zona, ZoneInfo)
    assert zona.key == "Europe/Madrid"


@pytest.mark.parametrize("valor", ["Europe/Madrdi", "No/Existe", "madrid", "../etc/passwd"])
def test_una_zona_invalida_lanza_y_nombra_la_variable(valor: str) -> None:
    with pytest.raises(ConfigurationError) as excinfo:
        parse_backup_timezone(valor)

    assert BACKUP_TIMEZONE_ENV in str(excinfo.value)
