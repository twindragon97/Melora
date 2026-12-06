"""La configuración se valida entera, y antes de migrar o reclamar trabajo."""

from __future__ import annotations

import logging
from pathlib import Path
from types import SimpleNamespace

import pytest

from melora.entrypoints import api_entrypoint, worker_entrypoint
from melora.identity.passwords import TIME_COST_ENV
from melora.platform.config import PUBLIC_URL_ENV, SEARCH_RESULT_DAILY_CAP_ENV
from melora.platform.config_validation import configuration_errors_header, validate_configuration
from tests.conftest import isolate_from_real_dotenv


@pytest.fixture
def two_invalid_variables(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    isolate_from_real_dotenv(monkeypatch, tmp_path)
    monkeypatch.setenv(PUBLIC_URL_ENV, "ftp://nas.local")
    monkeypatch.setenv(SEARCH_RESULT_DAILY_CAP_ENV, "muchos")


@pytest.mark.parametrize(
    ("count", "expected"),
    [(1, "Configuración inválida (1 error):"), (2, "Configuración inválida (2 errores):")],
)
def test_header_uses_singular_for_one_error(count: int, expected: str) -> None:
    assert configuration_errors_header(count) == expected


def test_both_invalid_variables_are_reported_together(two_invalid_variables: None) -> None:
    messages = [str(error) for error in validate_configuration()]

    assert any(PUBLIC_URL_ENV in message for message in messages)
    assert any(SEARCH_RESULT_DAILY_CAP_ENV in message for message in messages)
    assert len(messages) == 2


def test_api_does_not_migrate_or_touch_storage_when_configuration_is_invalid(
    two_invalid_variables: None, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    calls: list[str] = []

    async def fake_prepare(settings: object) -> None:
        calls.append("prepare")

    monkeypatch.setattr(api_entrypoint, "_prepare", fake_prepare)
    monkeypatch.setattr(api_entrypoint, "apply_migrations", lambda: calls.append("migrate"))
    monkeypatch.setattr(api_entrypoint, "_storage_is_accessible", lambda: calls.append("storage") or True)

    with caplog.at_level(logging.ERROR):
        exit_code = api_entrypoint.run(object())  # type: ignore[arg-type]

    assert exit_code == 1
    assert calls == []
    assert "Configuración inválida (2 errores):" in caplog.text
    assert PUBLIC_URL_ENV in caplog.text
    assert SEARCH_RESULT_DAILY_CAP_ENV in caplog.text


def test_invalid_argon2_variable_stops_the_api_before_migrating(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    isolate_from_real_dotenv(monkeypatch, tmp_path)
    calls: list[str] = []

    async def fake_prepare(settings: object) -> None:
        calls.append("prepare")

    monkeypatch.setenv(TIME_COST_ENV, "1")
    monkeypatch.setattr(api_entrypoint, "_prepare", fake_prepare)
    monkeypatch.setattr(api_entrypoint, "apply_migrations", lambda: calls.append("migrate"))
    monkeypatch.setattr(api_entrypoint, "_storage_is_accessible", lambda: calls.append("storage") or True)

    with caplog.at_level(logging.ERROR):
        exit_code = api_entrypoint.run(object())  # type: ignore[arg-type]

    assert exit_code == 1
    assert calls == []
    assert TIME_COST_ENV in caplog.text


def test_worker_does_not_claim_jobs_when_configuration_is_invalid(
    two_invalid_variables: None, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    calls: list[str] = []

    async def fake_loop(settings: object) -> None:
        calls.append("loop")

    monkeypatch.setattr(worker_entrypoint, "run_worker_loop", fake_loop)

    with caplog.at_level(logging.ERROR):
        exit_code = worker_entrypoint.run(object())  # type: ignore[arg-type]

    assert exit_code == 1
    assert calls == []
    assert PUBLIC_URL_ENV in caplog.text
    assert SEARCH_RESULT_DAILY_CAP_ENV in caplog.text


def test_api_with_valid_configuration_continues_to_prepare(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    async def fake_prepare(settings: object) -> None:
        calls.append("prepare")

    def refuse_to_build_app(**kwargs: object) -> None:
        raise RuntimeError("detiene el arranque tras la preparación")

    monkeypatch.setattr(api_entrypoint, "validate_configuration", lambda: [])
    monkeypatch.setattr(api_entrypoint, "_storage_is_accessible", lambda: True)
    monkeypatch.setattr(api_entrypoint, "_prepare", fake_prepare)
    monkeypatch.setattr(api_entrypoint, "_without_owner_credentials", lambda settings: settings)
    monkeypatch.setattr(api_entrypoint, "create_app", refuse_to_build_app)

    settings = SimpleNamespace(api_host="127.0.0.1", api_port=8000, log_level="INFO", metrics_port=None)
    exit_code = api_entrypoint.run(settings)  # type: ignore[arg-type]

    assert exit_code == 1
    assert calls == ["prepare"]
