"""Guarda A51: la batería de integración no corre contra la base de producción."""

from __future__ import annotations

import pytest

from tests.integration import conftest as integration_conftest

_FAILED = pytest.fail.Exception


def test_refuses_when_test_database_is_production() -> None:
    with pytest.raises(_FAILED, match="MELORA_DB_NAME"):
        integration_conftest._refuse_production_database("melora", "melora")


def test_accepts_distinct_test_database() -> None:
    integration_conftest._refuse_production_database("melora_ci", "melora")


def test_test_settings_fixture_fails_when_names_coincide(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MELORA_TEST_DB_NAME", "melora")
    monkeypatch.setenv("MELORA_DB_NAME", "melora")
    monkeypatch.setenv("MELORA_DB_HOST", "localhost")
    monkeypatch.setenv("MELORA_DB_PORT", "5432")
    monkeypatch.setenv("MELORA_DB_OWNER_USER", "o")
    monkeypatch.setenv("MELORA_DB_APP_USER", "a")
    monkeypatch.setenv("MELORA_DB_WORKER_USER", "w")
    with pytest.raises(_FAILED, match="producción"):
        integration_conftest.test_settings.__wrapped__()


def test_refuses_connection_to_unexpected_database() -> None:
    with pytest.raises(_FAILED, match="'melora'"):
        integration_conftest._refuse_unexpected_database("melora", "melora_ci")


def test_accepts_expected_database() -> None:
    integration_conftest._refuse_unexpected_database("melora_ci", "melora_ci")
