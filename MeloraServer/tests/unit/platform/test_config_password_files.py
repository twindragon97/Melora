"""La contraseña de cada rol sale de la variable o, si falta, de su fichero."""

from __future__ import annotations

from pathlib import Path

import pytest

from melora.platform import config
from melora.platform.config import (
    APP_PASSWORD_ENV,
    APP_PASSWORD_FILE_ENV,
    BACKUP_PASSWORD_ENV,
    BACKUP_PASSWORD_FILE_ENV,
    DEFAULT_APP_PASSWORD_FILE,
    DEFAULT_BACKUP_PASSWORD_FILE,
    DEFAULT_OWNER_PASSWORD_FILE,
    DEFAULT_WORKER_PASSWORD_FILE,
    OWNER_PASSWORD_ENV,
    OWNER_PASSWORD_FILE_ENV,
    WORKER_PASSWORD_ENV,
    WORKER_PASSWORD_FILE_ENV,
    load_settings,
)
from melora.platform.errors import ConfigurationError
from tests.conftest import isolate_from_real_dotenv

_SECRET = "s3cr3t-value-that-must-not-leak"

_ROLES = {
    "owner": (OWNER_PASSWORD_ENV, OWNER_PASSWORD_FILE_ENV),
    "app": (APP_PASSWORD_ENV, APP_PASSWORD_FILE_ENV),
    "worker": (WORKER_PASSWORD_ENV, WORKER_PASSWORD_FILE_ENV),
    "backup": (BACKUP_PASSWORD_ENV, BACKUP_PASSWORD_FILE_ENV),
}


@pytest.fixture(autouse=True)
def _hermetic_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    isolate_from_real_dotenv(monkeypatch, tmp_path)
    for password_env, file_env in _ROLES.values():
        monkeypatch.delenv(password_env, raising=False)
        monkeypatch.setenv(file_env, str(tmp_path / "missing" / file_env))


def _password_of(role: str):
    settings = load_settings()
    return {
        "owner": settings.db_owner,
        "app": settings.db_app,
        "worker": settings.db_worker,
        "backup": settings.db_backup,
    }[role].password


def test_default_paths_are_the_mounted_secret_of_each_role() -> None:
    assert DEFAULT_OWNER_PASSWORD_FILE == "/run/melora/db/owner/password"
    assert DEFAULT_APP_PASSWORD_FILE == "/run/melora/db/app/password"
    assert DEFAULT_WORKER_PASSWORD_FILE == "/run/melora/db/worker/password"
    assert DEFAULT_BACKUP_PASSWORD_FILE == "/run/melora/db/backup/password"
    assert OWNER_PASSWORD_FILE_ENV == f"{OWNER_PASSWORD_ENV}_FILE"


@pytest.mark.parametrize("role", sorted(_ROLES))
def test_file_is_read_when_the_variable_is_not_set(
    role: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    secret_file = tmp_path / f"{role}-password"
    secret_file.write_text(_SECRET, encoding="utf-8")
    monkeypatch.setenv(_ROLES[role][1], str(secret_file))

    assert _password_of(role) == _SECRET


@pytest.mark.parametrize("role", sorted(_ROLES))
def test_variable_wins_over_the_file(
    role: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    secret_file = tmp_path / f"{role}-password"
    secret_file.write_text("from-file", encoding="utf-8")
    monkeypatch.setenv(_ROLES[role][1], str(secret_file))
    monkeypatch.setenv(_ROLES[role][0], "from-variable")

    assert _password_of(role) == "from-variable"


@pytest.mark.parametrize("role", sorted(_ROLES))
def test_missing_file_leaves_the_password_unset(role: str) -> None:
    assert _password_of(role) is None


def test_empty_variable_falls_back_to_the_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    secret_file = tmp_path / "password"
    secret_file.write_text(_SECRET, encoding="utf-8")
    monkeypatch.setenv(OWNER_PASSWORD_FILE_ENV, str(secret_file))
    monkeypatch.setenv(OWNER_PASSWORD_ENV, "")

    assert _password_of("owner") == _SECRET


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (f"{_SECRET}\n", _SECRET),
        (f"{_SECRET}\r\n", _SECRET),
        (f"{_SECRET}\n\n", f"{_SECRET}\n"),
        (f"{_SECRET}\r\n\r\n", f"{_SECRET}\r\n"),
        (f"{_SECRET} ", f"{_SECRET} "),
    ],
)
def test_only_one_trailing_newline_is_removed(
    content: str, expected: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    secret_file = tmp_path / "password"
    secret_file.write_bytes(content.encode("utf-8"))
    monkeypatch.setenv(APP_PASSWORD_FILE_ENV, str(secret_file))

    assert _password_of("app") == expected


@pytest.mark.parametrize("content", ["", "\n", "\r\n"])
def test_empty_file_is_rejected_naming_role_variable_and_path(
    content: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    secret_file = tmp_path / "password"
    secret_file.write_bytes(content.encode("utf-8"))
    monkeypatch.setenv(WORKER_PASSWORD_FILE_ENV, str(secret_file))

    with pytest.raises(ConfigurationError, match="rol worker.*vacio") as excinfo:
        load_settings()

    assert WORKER_PASSWORD_FILE_ENV in str(excinfo.value)
    assert str(secret_file) in str(excinfo.value)


def test_unreadable_file_is_rejected_without_leaking_the_content(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    secret_file = tmp_path / "password"
    secret_file.write_text(_SECRET, encoding="utf-8")
    monkeypatch.setenv(BACKUP_PASSWORD_FILE_ENV, str(secret_file))
    real_read_bytes = Path.read_bytes

    def failing_read_bytes(self: Path) -> bytes:
        if self == secret_file:
            raise PermissionError(13, "Permission denied")
        return real_read_bytes(self)

    monkeypatch.setattr(config.Path, "read_bytes", failing_read_bytes)

    with pytest.raises(ConfigurationError, match="No se pudo leer.*rol backup") as excinfo:
        load_settings()

    message = str(excinfo.value)
    assert BACKUP_PASSWORD_FILE_ENV in message
    assert str(secret_file) in message
    assert isinstance(excinfo.value.__cause__, PermissionError)


def test_directory_in_place_of_the_file_is_rejected(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv(OWNER_PASSWORD_FILE_ENV, str(tmp_path))

    with pytest.raises(ConfigurationError, match="No se pudo leer.*rol owner"):
        load_settings()


def test_non_utf8_file_is_rejected_without_leaking_or_chaining_the_content(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    secret_file = tmp_path / "password"
    secret_file.write_bytes(b"abc\xffSECRETPASS")
    monkeypatch.setenv(OWNER_PASSWORD_FILE_ENV, str(secret_file))

    with pytest.raises(ConfigurationError, match="No se pudo leer.*rol owner") as excinfo:
        load_settings()

    assert excinfo.value.__cause__ is None
    assert excinfo.value.__suppress_context__
    assert "SECRETPASS" not in str(excinfo.value)
    assert "SECRETPASS" not in repr(excinfo.value)


def test_default_path_is_read_when_neither_variable_nor_file_variable_is_set(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    default_file = tmp_path / "default-password"
    default_file.write_text(_SECRET, encoding="utf-8")
    monkeypatch.delenv(WORKER_PASSWORD_FILE_ENV)
    monkeypatch.setattr(config, "DEFAULT_WORKER_PASSWORD_FILE", str(default_file))

    assert _password_of("worker") == _SECRET
