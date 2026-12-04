"""El arranque distingue «PostgreSQL no responde» de «rechazó la credencial o la base»."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import asyncpg
import pytest
from sqlalchemy.exc import IntegrityError, OperationalError, ProgrammingError

from melora.data.connection_failure import (
    DATABASE_REJECTED_EXIT_CODE,
    RoleCredential,
    classify_connection_failure,
    raise_classified_connection_failure,
)
from melora.entrypoints import api_entrypoint, worker_entrypoint
from melora.platform.errors import DatabaseRejectedError, DatabaseUnavailableError

_OWNER = RoleCredential("melora_owner", "MELORA_DB_OWNER_USER", "MELORA_DB_OWNER_PASSWORD")
_APP = RoleCredential("melora_app", "MELORA_DB_APP_USER", "MELORA_DB_APP_PASSWORD")
_ROLES = (_OWNER,)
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


def test_rejected_password_asks_to_review_the_user_and_the_password_variables() -> None:
    result = _classify(_wrapped("28P01", f"password {_SECRET} rejected"))

    assert isinstance(result, DatabaseRejectedError)
    assert "el rol «melora_owner»" in str(result)
    assert "revisa el usuario (MELORA_DB_OWNER_USER) y su contraseña (MELORA_DB_OWNER_PASSWORD)" in str(result)
    assert _SECRET not in str(result)


def test_rejected_password_with_several_roles_names_each_pair_of_variables() -> None:
    result = classify_connection_failure(
        _wrapped("28P01"), roles=(_OWNER, _APP), database_name="melora_x"
    )

    assert "alguno de los roles «melora_owner» o «melora_app»" in str(result)
    assert "revisa el usuario (MELORA_DB_OWNER_USER) y su contraseña (MELORA_DB_OWNER_PASSWORD)" in str(result)
    assert "revisa el usuario (MELORA_DB_APP_USER) y su contraseña (MELORA_DB_APP_PASSWORD)" in str(result)


def test_unauthorized_role_points_to_pg_hba_and_login_not_to_the_password() -> None:
    result = _classify(_wrapped("28000", f"no pg_hba.conf entry {_SECRET}"))

    assert isinstance(result, DatabaseRejectedError)
    assert "no autoriza conectar con el rol «melora_owner» desde este equipo" in str(result)
    assert "pg_hba.conf" in str(result)
    assert "LOGIN" in str(result)
    assert "contraseña" not in str(result)
    assert "MELORA_DB_OWNER_PASSWORD" not in str(result)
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
    assert getattr(error, "orig", error).args[0] in str(result)


def _raw_postgres_error(sqlstate: str, message: str, detail: str | None = None) -> asyncpg.PostgresError:
    """Construye el error como lo hace asyncpg al recibir la respuesta del servidor."""
    fields = {"C": sqlstate, "M": message}
    if detail is not None:
        fields["D"] = detail
    return asyncpg.PostgresError.new(fields)


@pytest.mark.parametrize(
    "error",
    [
        _raw_postgres_error("08006", "connection failure"),
        _raw_postgres_error("57P03", "the database system is starting up"),
        _raw_postgres_error("57P01", "terminating connection due to administrator command"),
        _raw_postgres_error("53300", "too many connections"),
        OperationalError("SELECT 1", {}, _DriverError("connection failure", "08006")),
    ],
)
def test_connection_level_sqlstate_is_unavailable(error: Exception) -> None:
    assert type(_classify(error)) is DatabaseUnavailableError


@pytest.mark.parametrize(
    "error",
    [
        _raw_postgres_error("42703", "column x does not exist"),
        _raw_postgres_error("23505", "duplicate key value"),
        ProgrammingError("SELECT 1", {}, _DriverError("column x does not exist", "42703")),
        IntegrityError("SELECT 1", {}, _DriverError("duplicate key value", "23505")),
    ],
)
def test_sql_error_is_not_a_connection_failure(error: Exception) -> None:
    assert _classify(error) is None
    with pytest.raises(type(error), match=r"column x|duplicate key"):
        raise_classified_connection_failure(error, roles=_ROLES, database_name="melora_x")


@pytest.mark.parametrize(
    "error",
    [
        _raw_postgres_error("42703", "column x does not exist"),
        ProgrammingError("SELECT 1", {}, _DriverError("column x does not exist", "42703")),
    ],
)
def test_api_sql_error_during_migrations_is_not_reported_as_unavailable(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, error: Exception
) -> None:
    exit_code = _run_api_failing_at(monkeypatch, "migrations", error)

    assert exit_code == 1
    assert "PostgreSQL no está disponible" not in caplog.text
    assert "SQLSTATE 42703" in caplog.text


@pytest.mark.parametrize(
    "error",
    [
        _raw_postgres_error("08006", "connection failure"),
        _raw_postgres_error("57P03", "the database system is starting up"),
    ],
)
def test_api_connection_level_sqlstate_is_reported_as_unavailable(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, error: Exception
) -> None:
    exit_code = _run_api_failing_at(monkeypatch, "migrations", error)

    assert exit_code == 1
    assert "PostgreSQL no está disponible" in caplog.text


def test_api_unexpected_postgres_error_does_not_log_the_detail(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    error = _raw_postgres_error("23505", "duplicate key value violates unique constraint", "Key (x)=(secreto)")
    assert "secreto" in str(error)

    exit_code = _run_api_failing_at(monkeypatch, "migrations", error)

    assert exit_code == 1
    assert "secreto" not in caplog.text
    assert "SQLSTATE 23505" in caplog.text
    assert "duplicate key value violates unique constraint" in caplog.text


def test_worker_sql_error_in_the_schema_check_is_not_classified(monkeypatch: pytest.MonkeyPatch) -> None:
    from melora.worker import main as worker_main

    error = _raw_postgres_error("42703", "column x does not exist")

    async def failing_schema_version(settings: object) -> str:
        raise error

    monkeypatch.setattr(worker_main, "database_schema_version", failing_schema_version)
    monkeypatch.setattr(worker_main, "code_head_revision", lambda: "head")

    with pytest.raises(asyncpg.PostgresError, match="column x does not exist"):
        asyncio.run(worker_main.check_schema_or_raise(_settings()))  # type: ignore[arg-type]


def test_classification_ignores_the_message_text() -> None:
    result = _classify(_wrapped("28P01", "la autenticación password falló"))

    assert isinstance(result, DatabaseRejectedError)


def _settings() -> SimpleNamespace:
    return SimpleNamespace(
        db_name="melora_x",
        owner_database_url="unused",
        db_owner=SimpleNamespace(user="melora_owner"),
        db_app=SimpleNamespace(user="melora_app"),
        db_worker=SimpleNamespace(user="melora_worker"),
    )


async def _noop_migrations() -> None:
    return None


def _run_api_failing_at(monkeypatch: pytest.MonkeyPatch, step: str, error: Exception) -> int:
    """Hace fallar `step` con `error`; los pasos anteriores a él pasan."""

    async def failing(*_args: object, **_kwargs: object) -> None:
        raise error

    async def fake_keyring(_settings: object) -> object:
        return object()

    monkeypatch.setattr(api_entrypoint, "_storage_is_accessible", lambda: True)
    if step == "migrations":
        monkeypatch.setattr(api_entrypoint, "apply_migrations", failing)
    elif step == "key_versions":
        monkeypatch.setattr(api_entrypoint, "apply_migrations", _noop_migrations)
        monkeypatch.setattr(api_entrypoint, "read_key_versions_in_use", failing)
    else:
        monkeypatch.setattr(api_entrypoint, "apply_migrations", _noop_migrations)
        monkeypatch.setattr(api_entrypoint, "_load_keyring_or_fail", fake_keyring)
        monkeypatch.setattr(api_entrypoint, step, failing)
    return api_entrypoint.run(_settings(), configuration_validated=True)  # type: ignore[arg-type]


def test_api_rejected_password_exits_with_the_rejection_code(monkeypatch: pytest.MonkeyPatch) -> None:
    exit_code = _run_api_failing_at(monkeypatch, "migrations", _wrapped("28P01"))

    assert exit_code == DATABASE_REJECTED_EXIT_CODE == 5
    assert api_entrypoint.DATABASE_REJECTED_EXIT_CODE == worker_entrypoint.DATABASE_REJECTED_EXIT_CODE


@pytest.mark.parametrize("step", ["migrations", "key_versions"])
def test_api_owner_only_steps_blame_only_the_owner_role(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, step: str
) -> None:
    _run_api_failing_at(monkeypatch, step, _wrapped("28P01"))

    assert "MELORA_DB_OWNER_USER" in caplog.text
    assert "MELORA_DB_OWNER_PASSWORD" in caplog.text
    assert "melora_app" not in caplog.text
    assert "MELORA_DB_APP_PASSWORD" not in caplog.text


def test_api_final_block_blames_the_owner_and_the_app_roles(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _run_api_failing_at(monkeypatch, "backfill_subject_digests", _wrapped("28P01"))

    assert "alguno de los roles «melora_owner» o «melora_app»" in caplog.text
    assert "MELORA_DB_OWNER_PASSWORD" in caplog.text
    assert "MELORA_DB_APP_USER" in caplog.text
    assert "MELORA_DB_APP_PASSWORD" in caplog.text


def test_api_unauthorized_role_exits_with_the_rejection_code_and_does_not_mention_the_password(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    exit_code = _run_api_failing_at(monkeypatch, "migrations", _wrapped("28000"))

    assert exit_code == DATABASE_REJECTED_EXIT_CODE
    assert "pg_hba.conf" in caplog.text
    assert "MELORA_DB_OWNER_PASSWORD" not in caplog.text


def test_api_missing_database_exits_with_the_rejection_code(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    exit_code = _run_api_failing_at(monkeypatch, "migrations", _wrapped("3D000"))

    assert exit_code == DATABASE_REJECTED_EXIT_CODE
    assert "MELORA_DB_NAME" in caplog.text


def test_api_prepare_classifies_the_raw_asyncpg_password_rejection_from_migrations(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    error = asyncpg.exceptions.InvalidPasswordError('password authentication failed for user "melora_owner"')
    assert error.sqlstate == "28P01"

    async def failing_migrations() -> None:
        raise error

    monkeypatch.setattr(api_entrypoint, "apply_migrations", failing_migrations)

    with pytest.raises(DatabaseRejectedError, match="revisa el usuario .*MELORA_DB_OWNER_PASSWORD"):
        asyncio.run(api_entrypoint._prepare(_settings()))  # type: ignore[arg-type]


def test_api_prepare_classifies_the_raw_asyncpg_missing_database_from_migrations(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    error = asyncpg.exceptions.InvalidCatalogNameError('database "melora_x" does not exist')
    assert error.sqlstate == "3D000"

    async def failing_migrations() -> None:
        raise error

    monkeypatch.setattr(api_entrypoint, "apply_migrations", failing_migrations)

    with pytest.raises(DatabaseRejectedError, match="MELORA_DB_NAME"):
        asyncio.run(api_entrypoint._prepare(_settings()))  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "error",
    [
        asyncpg.exceptions.InvalidPasswordError("password authentication failed"),
        asyncpg.exceptions.InvalidCatalogNameError("database does not exist"),
    ],
)
def test_api_raw_asyncpg_rejection_exits_with_the_rejection_code(
    monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    assert _run_api_failing_at(monkeypatch, "migrations", error) == DATABASE_REJECTED_EXIT_CODE


def test_api_unresponsive_server_keeps_the_usual_message_and_exit_code(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    exit_code = _run_api_failing_at(monkeypatch, "migrations", ConnectionRefusedError("refused"))

    assert exit_code == 1
    assert "PostgreSQL no está disponible" in caplog.text


@pytest.mark.parametrize(
    ("error", "expected_exit_code", "expected_text"),
    [
        (_wrapped("28P01"), DATABASE_REJECTED_EXIT_CODE, "MELORA_DB_WORKER_USER"),
        (_wrapped("28P01"), DATABASE_REJECTED_EXIT_CODE, "MELORA_DB_WORKER_PASSWORD"),
        (_wrapped("3D000"), DATABASE_REJECTED_EXIT_CODE, "MELORA_DB_NAME"),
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


def _run_worker_failing_in_schema_check(monkeypatch: pytest.MonkeyPatch, error: Exception) -> int:
    from melora.worker import main as worker_main

    async def failing_schema_version(settings: object) -> str:
        raise error

    monkeypatch.setattr(worker_entrypoint, "check_writable_dir", lambda path: None)
    monkeypatch.setattr(worker_main, "database_schema_version", failing_schema_version)
    monkeypatch.setattr(worker_main, "code_head_revision", lambda: "head")
    return worker_entrypoint.run(_settings(), configuration_validated=True)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("sqlstate", "message"),
    [("42501", "permission denied for table x"), ("42703", "column x does not exist")],
)
def test_worker_sql_error_exits_one_without_traceback_or_detail(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, sqlstate: str, message: str
) -> None:
    error = _raw_postgres_error(sqlstate, message, "Key (x)=(secreto)")

    exit_code = _run_worker_failing_in_schema_check(monkeypatch, error)

    assert exit_code == 1
    assert f"SQLSTATE {sqlstate}" in caplog.text
    assert message in caplog.text
    assert "secreto" not in caplog.text
    assert all(record.exc_info is None for record in caplog.records)


def test_worker_non_postgres_failure_keeps_its_traceback(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    exit_code = _run_worker_failing_in_schema_check(monkeypatch, RuntimeError("fallo propio"))

    assert exit_code == 1
    assert any(record.exc_info is not None for record in caplog.records)
    assert "Fallo de PostgreSQL" not in caplog.text


def test_unavailable_message_for_a_connection_sqlstate_omits_the_detail() -> None:
    error = _raw_postgres_error("08006", "connection failure", "Key (x)=(secreto)")

    result = _classify(error)

    assert isinstance(result, DatabaseUnavailableError)
    assert "secreto" not in str(result)
    assert "SQLSTATE 08006" in str(result)


def test_unavailable_message_for_a_sqlalchemy_error_without_sqlstate_omits_the_statement() -> None:
    error = OperationalError("SELECT secreto FROM t", {"p": "secreto"}, _DriverError("connection lost", None))

    result = _classify(error)

    assert isinstance(result, DatabaseUnavailableError)
    assert "OperationalError" in str(result)
    assert "secreto" not in str(result)
    assert "[SQL" not in str(result)


def test_unavailable_message_for_an_os_error_is_its_text() -> None:
    result = _classify(ConnectionRefusedError("refused"))

    assert isinstance(result, DatabaseUnavailableError)
    assert str(result) == "refused"


def test_wrapped_programming_error_logs_only_the_first_line_of_the_adapter_message(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    adapter_message = (
        "<class 'asyncpg.exceptions.UndefinedColumnError'>: column x does not exist\n"
        "DETAIL: Key (x)=(secreto)"
    )
    error = ProgrammingError("SELECT x FROM t", {}, _DriverError(adapter_message, "42703"))

    exit_code = _run_api_failing_at(monkeypatch, "migrations", error)

    assert exit_code == 1
    assert "column x does not exist" in caplog.text
    assert "secreto" not in caplog.text
    assert "SELECT x FROM t" not in caplog.text


@pytest.mark.parametrize(
    ("sqlstate", "message"),
    [
        ("22P02", 'invalid input syntax for type integer: "secreto"'),
        ("P0001", "valor rechazado: secreto"),
    ],
)
def test_data_exception_and_raise_exception_log_only_class_and_sqlstate(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, sqlstate: str, message: str
) -> None:
    exit_code = _run_api_failing_at(monkeypatch, "migrations", _raw_postgres_error(sqlstate, message))

    assert exit_code == 1
    assert f"SQLSTATE {sqlstate}" in caplog.text
    assert "secreto" not in caplog.text


def test_a_non_postgres_failure_raised_from_none_is_not_attributed_to_the_postgres_error(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    try:
        try:
            raise _raw_postgres_error("23505", "duplicate key", "Key (x)=(secreto)")
        except asyncpg.PostgresError:
            raise RuntimeError("otro fallo") from None
    except RuntimeError as error:
        raised = error
    assert raised.__context__ is not None

    exit_code = _run_api_failing_at(monkeypatch, "migrations", raised)

    assert exit_code == 1
    assert "Fallo de PostgreSQL" not in caplog.text
    assert any(record.exc_info is not None for record in caplog.records)
