"""Los marcadores `<...>` de env.example en las variables del Owner se rechazan antes de migrar."""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

from melora.entrypoints import api_entrypoint
from melora.identity.bootstrap import (
    OWNER_ACCOUNT_EMAIL_ENV,
    OWNER_ACCOUNT_PASSWORD_ENV,
    OWNER_ACCOUNT_USERNAME_ENV,
    reject_unedited_owner_placeholders,
)
from melora.platform.config import SECRET_KEY_ENV
from melora.platform.errors import ConfigurationError
from melora.platform.config_validation import validate_configuration
from tests.conftest import isolate_from_real_dotenv

PLACEHOLDER_USERNAME = "<USUARIO_OWNER>"
PLACEHOLDER_EMAIL = "<EMAIL_OWNER>"


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    isolate_from_real_dotenv(monkeypatch, tmp_path)
    for name in (
        OWNER_ACCOUNT_USERNAME_ENV,
        OWNER_ACCOUNT_EMAIL_ENV,
        OWNER_ACCOUNT_PASSWORD_ENV,
        SECRET_KEY_ENV,
    ):
        monkeypatch.delenv(name, raising=False)


def test_placeholder_username_names_the_variable_without_the_value(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(OWNER_ACCOUNT_USERNAME_ENV, PLACEHOLDER_USERNAME)

    messages = [str(error) for error in validate_configuration()]

    assert len(messages) == 1
    assert OWNER_ACCOUNT_USERNAME_ENV in messages[0]
    assert "marcador" in messages[0]
    assert "USUARIO_OWNER" not in messages[0]


def test_placeholder_email_and_username_are_reported_together(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(OWNER_ACCOUNT_USERNAME_ENV, PLACEHOLDER_USERNAME)
    monkeypatch.setenv(OWNER_ACCOUNT_EMAIL_ENV, PLACEHOLDER_EMAIL)

    with pytest.raises(ConfigurationError, match="marcador") as excinfo:
        reject_unedited_owner_placeholders()

    message = str(excinfo.value)
    assert OWNER_ACCOUNT_USERNAME_ENV in message
    assert OWNER_ACCOUNT_EMAIL_ENV in message
    assert "EMAIL_OWNER" not in message


def test_placeholder_secret_key_is_rejected_without_the_value(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(SECRET_KEY_ENV, "<CLAVE>")

    with pytest.raises(ConfigurationError, match="marcador") as excinfo:
        reject_unedited_owner_placeholders()

    assert SECRET_KEY_ENV in str(excinfo.value)
    assert "CLAVE>" not in str(excinfo.value)


def test_owner_password_in_angle_brackets_is_not_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(OWNER_ACCOUNT_PASSWORD_ENV, "<frase de paso larga>")

    reject_unedited_owner_placeholders()


def test_real_values_are_accepted(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(OWNER_ACCOUNT_USERNAME_ENV, "joel")
    monkeypatch.setenv(OWNER_ACCOUNT_EMAIL_ENV, "joel@example.org")

    reject_unedited_owner_placeholders()


def test_absent_and_empty_variables_are_not_judged(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(OWNER_ACCOUNT_EMAIL_ENV, "")

    reject_unedited_owner_placeholders()


def test_api_stops_before_migrating_when_the_owner_username_is_a_placeholder(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    calls: list[str] = []

    async def fake_prepare(settings: object) -> None:
        calls.append("prepare")

    monkeypatch.setenv(OWNER_ACCOUNT_USERNAME_ENV, PLACEHOLDER_USERNAME)
    monkeypatch.setattr(api_entrypoint, "_prepare", fake_prepare)
    monkeypatch.setattr(api_entrypoint, "apply_migrations", lambda: calls.append("migrate"))
    monkeypatch.setattr(api_entrypoint, "_storage_is_accessible", lambda: calls.append("storage") or True)

    with caplog.at_level(logging.ERROR):
        exit_code = api_entrypoint.run(object())  # type: ignore[arg-type]

    assert exit_code == 1
    assert calls == []
    assert OWNER_ACCOUNT_USERNAME_ENV in caplog.text
    assert "USUARIO_OWNER" not in caplog.text
