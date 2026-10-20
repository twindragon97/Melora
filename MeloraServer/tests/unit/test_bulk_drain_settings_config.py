"""Ajustes del drenador de lotes, leídos del entorno (M14 S5c)."""

from __future__ import annotations

import pytest

from melora.acquisition.bulk_drainer import BulkDrainSettings
from melora.platform.config import (
    BULK_DRAIN_BATCH_ENV,
    BULK_DRAIN_ENABLED_ENV,
    BULK_DRAIN_INTERVAL_SECONDS_ENV,
    BULK_DRAIN_PROVIDER_CALL_TIMEOUT_SECONDS_ENV,
    BULK_DRAIN_PROVIDER_MIN_INTERVAL_SECONDS_ENV,
    BULK_DRAIN_PURGE_AFTER_DAYS_ENV,
    load_bulk_drain_settings,
)
from melora.platform.errors import ConfigurationError

_ALL = (
    BULK_DRAIN_BATCH_ENV,
    BULK_DRAIN_ENABLED_ENV,
    BULK_DRAIN_INTERVAL_SECONDS_ENV,
    BULK_DRAIN_PROVIDER_CALL_TIMEOUT_SECONDS_ENV,
    BULK_DRAIN_PROVIDER_MIN_INTERVAL_SECONDS_ENV,
    BULK_DRAIN_PURGE_AFTER_DAYS_ENV,
)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in _ALL:
        monkeypatch.delenv(name, raising=False)


def test_sin_configurar_son_los_defectos() -> None:
    assert load_bulk_drain_settings() == BulkDrainSettings()


def test_vacio_cuenta_como_ausente(monkeypatch: pytest.MonkeyPatch) -> None:
    """Compose pasa `${VAR:-}`: sin configurar llega como cadena vacía."""
    for name in _ALL:
        monkeypatch.setenv(name, "")

    assert load_bulk_drain_settings() == BulkDrainSettings()


def test_cada_campo_se_puede_fijar(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(BULK_DRAIN_ENABLED_ENV, "false")
    monkeypatch.setenv(BULK_DRAIN_INTERVAL_SECONDS_ENV, "2")
    monkeypatch.setenv(BULK_DRAIN_BATCH_ENV, "3")
    monkeypatch.setenv(BULK_DRAIN_PROVIDER_MIN_INTERVAL_SECONDS_ENV, "0")
    monkeypatch.setenv(BULK_DRAIN_PROVIDER_CALL_TIMEOUT_SECONDS_ENV, "20")
    monkeypatch.setenv(BULK_DRAIN_PURGE_AFTER_DAYS_ENV, "7")

    assert load_bulk_drain_settings() == BulkDrainSettings(
        enabled=False,
        interval_seconds=2,
        batch=3,
        provider_min_interval_seconds=0,
        provider_call_timeout_seconds=20,
        purge_after_days=7,
    )


def test_un_valor_no_entero_se_rechaza(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(BULK_DRAIN_BATCH_ENV, "muchos")

    with pytest.raises(ConfigurationError):
        load_bulk_drain_settings()


def test_un_intervalo_de_cero_se_rechaza(monkeypatch: pytest.MonkeyPatch) -> None:
    """Cero haría un bucle apretado contra la base de datos."""
    monkeypatch.setenv(BULK_DRAIN_INTERVAL_SECONDS_ENV, "0")

    with pytest.raises(ConfigurationError):
        load_bulk_drain_settings()


def test_un_booleano_invalido_se_rechaza(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(BULK_DRAIN_ENABLED_ENV, "quizas")

    with pytest.raises(ConfigurationError):
        load_bulk_drain_settings()
