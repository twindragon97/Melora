"""El arranque distingue «PostgreSQL no responde» de «rechazó la credencial o la base»."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from sqlalchemy.exc import OperationalError

from melora.data.connection_failure import RoleCredential, classify_connection_failure
from melora.entrypoints import api_entrypoint, worker_entrypoint
from melora.platform.errors import DatabaseRejectedError, DatabaseUnavailableError

_ROLES = (RoleCredential("melora_owner", "MELORA_DB_OWNER_PASSWORD"),)
_SECRET = "s3cret-value"


class _DriverError(Exception):
    """Imita la excepción adaptada del controlador, que expone el SQLSTATE."""

    def __init__(self, message: str, sqlstate: str | None) -> None:
        super().__init__(message)
        self.sqlstate = sqlstate


def _wrapped(sqlstate: str | None, message: str = "mensaje en el idioma del servidor") -> OperationalError:
    return OperationalError("SELECT 1", {}, _DriverError(message, sqlstate))


def _classify(error: Exception):
    return classify_connection_failure(error, roles=_ROLES, database_name="melora_x")


@pytest.mark.parametrize("sqlstate", ["28P01", "28000"])
def test_rejected_credential_names_the_role_and_its_variable(sqlstate: str) -> None:
    result = _classify(_wrapped(sqlstate, f"password {_SECRET} rejected"))

    assert isinstance(result, DatabaseRejectedError)
    assert "melora_owner" in str(result)
    assert "MELORA_DB_OWNER_PASSWORD" in str(result)
    assert _SECRET not in str(result)


def test_missing_database_names_the_database_and_the_variable() -> None:
    result = _classify(_wrapped("3D000"))

    assert isinstance(result, DatabaseRejectedError)
    assert "melora_x" in str(result)
    assert "MELORA_DB_NAME" in str(result)


@pytest.mark.parametrize(
    "error",
    [
        ConnectionRefusedError("Connect call failed"),
        TimeoutError("timed out"),
        OSError("Name or service not known"),
        _wrapped(None, "connection refused"),
        _wrapped("57P03", "the database system is starting up"),
    ],
)
def test_unresponsive_server_stays_retryable(error: Exception) -> None:
    result = _classify(error)

    assert type(result) is DatabaseUnavailableError
    assert str(error) in str(result)


def test_classification_ignores_the_message_text() -> None:
    result = _classify(_wrapped("28P01", "la autenticación password falló"))

    assert isinstance(result, DatabaseRejectedError)


def _settings() -> SimpleNamespace:
    return SimpleNamespace(
        db_name="melora_x",
        db_owner=SimpleNamespace(user="melora_owner"),
        db_app=SimpleNamespace(user="melora_app"),
        db_worker=SimpleNamespace(user="melora_worker"),
    )


def _run_api_with_migration_failure(monkeypatch: pytest.MonkeyPatch, error: Exception):
    attempts: list[int] = []

    async def failing_migrations() -> None:
        attempts.append(1)
        raise error

    monkeypatch.setattr(api_entrypoint, "_storage_is_accessible", lambda: True)
    monkeypatch.setattr(api_entrypoint, "apply_migrations", failing_migrations)
    exit_code = api_entrypoint.run(_settings(), configuration_validated=True)  # type: ignore[arg-type]
    return exit_code, len(attempts)


def test_api_rejected_password_exits_with_the_rejection_code_without_retrying(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    exit_code, attempts = _run_api_with_migration_failure(monkeypatch, _wrapped("28P01"))

    assert exit_code == api_entrypoint.DATABASE_REJECTED_EXIT_CODE != 0
    assert attempts == 1
    assert "MELORA_DB_OWNER_PASSWORD" in caplog.text
    assert "MELORA_DB_APP_PASSWORD" in caplog.text


def test_api_missing_database_exits_with_the_rejection_code(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    exit_code, attempts = _run_api_with_migration_failure(monkeypatch, _wrapped("3D000"))

    assert exit_code == api_entrypoint.DATABASE_REJECTED_EXIT_CODE
    assert attempts == 1
    assert "MELORA_DB_NAME" in caplog.text


def test_api_unresponsive_server_keeps_the_usual_message_and_exit_code(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    exit_code, _ = _run_api_with_migration_failure(monkeypatch, ConnectionRefusedError("refused"))

    assert exit_code == 1
    assert "PostgreSQL no está disponible" in caplog.text


@pytest.mark.parametrize(
    ("error", "expected_exit_code", "expected_text"),
    [
        (_wrapped("28P01"), worker_entrypoint.DATABASE_REJECTED_EXIT_CODE, "MELORA_DB_WORKER_PASSWORD"),
        (_wrapped("3D000"), worker_entrypoint.DATABASE_REJECTED_EXIT_CODE, "MELORA_DB_NAME"),
        (ConnectionRefusedError("refused"), 1, "PostgreSQL no está disponible"),
    ],
)
def test_worker_classifies_the_schema_check_failure(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    error: Exception,
    expected_exit_code: int,
    expected_text: str,
) -> None:
    from melora.worker import main as worker_main

    async def failing_schema_version(settings: object) -> str:
        raise error

    monkeypatch.setattr(worker_entrypoint, "check_writable_dir", lambda path: None)
    monkeypatch.setattr(worker_main, "database_schema_version", failing_schema_version)
    monkeypatch.setattr(worker_main, "code_head_revision", lambda: "head")

    exit_code = worker_entrypoint.run(_settings(), configuration_validated=True)  # type: ignore[arg-type]

    assert exit_code == expected_exit_code
    assert expected_text in caplog.text
