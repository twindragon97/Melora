"""`MELORA_METRICS_PORT`: vacío apaga, y un valor inválido o igual al de la API es error de configuración."""

from __future__ import annotations

from pathlib import Path

import pytest

from melora.platform.config import (
    APP_PASSWORD_ENV,
    BACKUP_PASSWORD_ENV,
    OWNER_PASSWORD_ENV,
    WORKER_PASSWORD_ENV,
    load_settings,
    parse_metrics_port,
)
from melora.platform.errors import ConfigurationError
from tests.conftest import isolate_from_real_dotenv


def test_vacio_o_en_blanco_significa_apagado() -> None:
    assert parse_metrics_port("", api_port=8000) is None
    assert parse_metrics_port("   ", api_port=8000) is None


def test_un_puerto_valido_se_devuelve_como_entero() -> None:
    assert parse_metrics_port("9100", api_port=8000) == 9100
    assert parse_metrics_port("1", api_port=8000) == 1
    assert parse_metrics_port("65535", api_port=8000) == 65535


@pytest.mark.parametrize("raw", ["0", "-5", "65536", "99999"])
def test_un_puerto_fuera_de_rango_se_rechaza(raw: str) -> None:
    with pytest.raises(ConfigurationError, match="MELORA_METRICS_PORT"):
        parse_metrics_port(raw, api_port=8000)


@pytest.mark.parametrize("raw", ["abc", "91.5", "9100x"])
def test_un_valor_no_numerico_se_rechaza(raw: str) -> None:
    with pytest.raises(ConfigurationError, match="no es un entero válido"):
        parse_metrics_port(raw, api_port=8000)


def test_no_puede_coincidir_con_el_puerto_de_la_api() -> None:
    with pytest.raises(ConfigurationError, match="coincide con el puerto de la API"):
        parse_metrics_port("8000", api_port=8000)


def _set_required_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    isolate_from_real_dotenv(monkeypatch, tmp_path)
    for password_env in (OWNER_PASSWORD_ENV, APP_PASSWORD_ENV, WORKER_PASSWORD_ENV, BACKUP_PASSWORD_ENV):
        monkeypatch.setenv(password_env, "contrasena-de-prueba")


def test_load_settings_sin_la_variable_deja_las_metricas_apagadas(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _set_required_env(monkeypatch, tmp_path)
    monkeypatch.delenv("MELORA_METRICS_PORT", raising=False)

    assert load_settings().metrics_port is None


def test_load_settings_con_la_variable_vacia_las_deja_apagadas(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _set_required_env(monkeypatch, tmp_path)
    monkeypatch.setenv("MELORA_METRICS_PORT", "")

    assert load_settings().metrics_port is None


def test_load_settings_lee_el_puerto(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _set_required_env(monkeypatch, tmp_path)
    monkeypatch.setenv("MELORA_METRICS_PORT", "9100")

    assert load_settings().metrics_port == 9100


def test_load_settings_compara_con_el_puerto_de_la_api_configurado(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _set_required_env(monkeypatch, tmp_path)
    monkeypatch.setenv("MELORA_API_PORT", "8123")
    monkeypatch.setenv("MELORA_METRICS_PORT", "8123")

    with pytest.raises(ConfigurationError, match="coincide con el puerto de la API"):
        load_settings()
