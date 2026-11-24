"""Guarda A51: la batería de integración no corre contra la base de producción."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.integration import conftest as integration_conftest

_FAILED = pytest.fail.Exception


def test_refuses_when_test_database_is_production() -> None:
    with pytest.raises(_FAILED, match="MELORA_DB_NAME"):
        integration_conftest._refuse_production_database("melora", "melora")


def test_accepts_distinct_test_database() -> None:
    integration_conftest._refuse_production_database("melora_ci", "melora")


def test_refuses_test_database_without_test_suffix_even_if_production_name_differs() -> None:
    # R128: MELORA_DB_NAME=melora_ci exportado y MELORA_TEST_DB_NAME=melora.
    with pytest.raises(_FAILED, match="_ci ni en _test"):
        integration_conftest._refuse_production_database("melora", "melora_ci")


def test_accepts_ci_and_test_suffixes() -> None:
    integration_conftest._refuse_production_database("melora_ci", "melora")
    integration_conftest._refuse_production_database("melora_test", "melora")


def test_test_settings_fixture_fails_when_names_coincide(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("MELORA_TEST_DB_NAME", "melora")
    monkeypatch.setenv("MELORA_DB_NAME", "melora")
    monkeypatch.setenv("MELORA_DB_HOST", "localhost")
    monkeypatch.setenv("MELORA_DB_PORT", "5432")
    monkeypatch.setenv("MELORA_DB_OWNER_USER", "o")
    monkeypatch.setenv("MELORA_DB_APP_USER", "a")
    monkeypatch.setenv("MELORA_DB_WORKER_USER", "w")
    with pytest.raises(_FAILED, match="producción"):
        integration_conftest.test_settings.__wrapped__(tmp_path)


def test_refuses_connection_to_unexpected_database() -> None:
    with pytest.raises(_FAILED, match="'melora'"):
        integration_conftest._refuse_unexpected_database("melora", "melora_ci")


def test_accepts_expected_database() -> None:
    integration_conftest._refuse_unexpected_database("melora_ci", "melora_ci")
