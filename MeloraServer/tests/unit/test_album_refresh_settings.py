"""Ajustes del refresco de copias (D-257 S5): defectos, sobrescritura y mínimos."""

from __future__ import annotations

import pytest

from melora.platform import config
from melora.platform.config import (
    ALBUM_REFRESH_HOURLY_BUDGET_ENV,
    ALBUM_REFRESH_MAX_AGE_DAYS_ENV,
    ConfigurationError,
    load_album_refresh_hourly_budget,
    load_album_refresh_max_age_days,
)


@pytest.fixture(autouse=True)
def no_dotenv(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config, "load_dotenv_into_environ", lambda: None)
    monkeypatch.delenv(ALBUM_REFRESH_MAX_AGE_DAYS_ENV, raising=False)
    monkeypatch.delenv(ALBUM_REFRESH_HOURLY_BUDGET_ENV, raising=False)


def test_defectos() -> None:
    assert load_album_refresh_max_age_days() == 30
    assert load_album_refresh_hourly_budget() == 30


def test_sobrescritura_por_entorno(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ALBUM_REFRESH_MAX_AGE_DAYS_ENV, "7")
    monkeypatch.setenv(ALBUM_REFRESH_HOURLY_BUDGET_ENV, "5")
    assert load_album_refresh_max_age_days() == 7
    assert load_album_refresh_hourly_budget() == 5


def test_presupuesto_cero_es_valido_y_apaga_el_refresco(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ALBUM_REFRESH_HOURLY_BUDGET_ENV, "0")
    assert load_album_refresh_hourly_budget() == 0


def test_minimos(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ALBUM_REFRESH_MAX_AGE_DAYS_ENV, "0")
    with pytest.raises(ConfigurationError):
        load_album_refresh_max_age_days()
    monkeypatch.setenv(ALBUM_REFRESH_HOURLY_BUDGET_ENV, "-1")
    with pytest.raises(ConfigurationError):
        load_album_refresh_hourly_budget()


def test_no_entero_es_error_de_configuracion(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ALBUM_REFRESH_MAX_AGE_DAYS_ENV, "abc")
    with pytest.raises(ConfigurationError):
        load_album_refresh_max_age_days()
