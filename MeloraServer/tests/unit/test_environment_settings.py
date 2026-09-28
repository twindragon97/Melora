"""`MELORA_ENVIRONMENT` (M6 §7 paso 1, `implementation-plan.md` §8 guarda 1).

La única propiedad que importa: el valor por defecto -- y el de cualquier
cosa que no sea literalmente `"development"` -- es `production`, que es el
que hace que `melora seed --demo-catalog` se niegue a escribir. Un `.env`
olvidado no puede convertirse en datos de demostración dentro de una
instancia real.
"""

from __future__ import annotations

import pytest

from melora.platform.config import Environment, parse_environment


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
