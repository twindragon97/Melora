"""`MELORA_ENVIRONMENT` (M6 §7 paso 1, `implementation-plan.md` §8 guarda 1).

La única propiedad que importa: el valor por defecto -- y el de cualquier
cosa que no sea literalmente `"development"` -- es `production`, que es el
que hace que `melora seed --demo-catalog` se niegue a escribir. Un `.env`
olvidado no puede convertirse en datos de demostración dentro de una
instancia real.
"""

from __future__ import annotations

import pytest

from melora.identity.passwords import load_password_hashing_settings
from melora.platform.config import Environment, _optional, parse_environment


def test_ausente_no_es_development() -> None:
    assert parse_environment(None) is Environment.PRODUCTION


def test_development_es_development() -> None:
    assert parse_environment("development") is Environment.DEVELOPMENT


def test_production_no_es_development() -> None:
    assert parse_environment("production") is Environment.PRODUCTION


@pytest.mark.parametrize(
    "valor",
    ["", "Development", "DEVELOPMENT", "dev", "production ", " production", "staging"],
)
def test_valores_desconocidos_o_mal_escritos_no_son_development(valor: str) -> None:
    assert parse_environment(valor) is Environment.PRODUCTION


def test_un_valor_no_reconocido_queda_registrado(caplog: pytest.LogCaptureFixture) -> None:
    """No lanza -- una errata de configuración no puede tumbar el arranque --
    pero el aviso nombra la variable, para que el olvido sea visible.
    """
    with caplog.at_level("WARNING"):
        parse_environment("Development")

    assert "MELORA_ENVIRONMENT" in caplog.text


def test_el_valor_reconocido_production_no_registra_ningun_aviso(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level("WARNING"):
        parse_environment("production")

    assert caplog.text == ""


def test_settings_is_development_es_el_predicado_legible() -> None:
    from melora.platform.config import DatabaseRoleCredentials, Settings

    desarrollo = Settings(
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
        worker_heartbeat_interval_seconds=15,
        environment=Environment.DEVELOPMENT,
    )
    produccion = Settings(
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
        worker_heartbeat_interval_seconds=15,
    )

    assert desarrollo.is_development is True
    assert produccion.is_development is False


def test_una_variable_vacia_cuenta_como_ausente(monkeypatch: pytest.MonkeyPatch) -> None:
    """Rompió el arranque en producción, así que tiene su regresión.

    `docker-compose.yml` pasa los ajustes opcionales como `${VAR:-}`: una
    plantilla no puede expresar "esta variable no existe", y lo más parecido es
    la cadena vacía. Con `os.environ.get(name, default)` esa cadena llegaba
    como **valor presente**, y `parse_int_env` la rechazaba con
    "MELORA_PASSWORD_ARGON2_MEMORY_KIB='' no es un entero válido": el
    contenedor `api` entró en bucle de reinicio en cuanto pasé los catorce
    ajustes que faltaban (2026-09-30).

    Es también lo que espera quien edita un `.env` a mano: una línea sin valor
    significa "usa el valor por defecto".
    """
    monkeypatch.setenv("MELORA_MIGRATION_LOCK_TIMEOUT_MS", "")

    assert _optional("MELORA_MIGRATION_LOCK_TIMEOUT_MS", "5000") == "5000"


def test_los_parametros_de_argon2_vacios_usan_su_valor_por_defecto(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """El mismo caso en el módulo que lo sufrió de verdad."""
    for name in (
        "MELORA_PASSWORD_ARGON2_MEMORY_KIB",
        "MELORA_PASSWORD_ARGON2_TIME_COST",
        "MELORA_PASSWORD_ARGON2_PARALLELISM",
        "MELORA_PASSWORD_HASH_MAX_CONCURRENCY",
    ):
        monkeypatch.setenv(name, "")

    ajustes = load_password_hashing_settings()

    assert ajustes.memory_kib > 0
    assert ajustes.time_cost > 0
    assert ajustes.parallelism > 0
    assert ajustes.max_concurrency >= 1
