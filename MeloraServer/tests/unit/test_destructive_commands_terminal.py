"""`delete-user` y `break-glass` exigen un terminal interactivo (D-404), como las tres ordenes del diario.

Sin la guarda, `printf 'nombre' | melora delete-user ...` cumple la confirmacion tecleada sin que nadie teclee. Todo
con dobles: ninguna de las dos ordenes se ejecuta de verdad.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from melora.entrypoints import cli
from melora.platform.config import Settings

USERNAME = "alguien"
OWNER_NAME = "el-owner"
NEW_PASSWORD = "una-clave-larga-y-distinta-9931"


@pytest.fixture
def settings() -> Settings:
    return MagicMock(spec=Settings)


@pytest.fixture
def prompts(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Doble de `input`: registra cada pregunta y responde lo que `printf` metería por la tubería."""
    asked: list[str] = []

    def fake_input(prompt: str = "") -> str:
        asked.append(prompt)
        return USERNAME

    monkeypatch.setattr("builtins.input", fake_input)
    return asked


@pytest.fixture
def delete_double(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    deleted = SimpleNamespace(pseudonym="deleted-user:x", audit_rows_as_actor=1, audit_rows_as_target=2)
    delete = AsyncMock(return_value=deleted)
    monkeypatch.setattr("melora.identity.user_deletion.delete_user", delete)
    monkeypatch.setattr(cli, "_load_verified_keyring", MagicMock(return_value=object()))
    return delete


@pytest.fixture
def reset_double(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    reset = AsyncMock(return_value=SimpleNamespace(revoked_sessions=2))
    monkeypatch.setattr(
        "melora.identity.owner_break_glass.find_resettable_owner",
        AsyncMock(return_value=SimpleNamespace(username=OWNER_NAME)),
    )
    monkeypatch.setattr("melora.identity.owner_break_glass.reset_owner_password", reset)
    monkeypatch.setattr(cli, "_load_verified_keyring", MagicMock(return_value=object()))
    passwords_asked: list[str] = []
    monkeypatch.setattr("getpass.getpass", lambda prompt="": passwords_asked.append(prompt) or NEW_PASSWORD)
    reset.passwords_asked = passwords_asked  # type: ignore[attr-defined]
    return reset


def test_delete_user_sin_terminal_se_rechaza_sin_preguntar_ni_borrar(
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    prompts: list[str],
    delete_double: AsyncMock,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(cli, "_stdin_is_terminal", lambda: False)

    exit_code = cli._delete_user(settings, SimpleNamespace(username=USERNAME))

    assert exit_code == 2
    assert "terminal interactivo" in capsys.readouterr().err
    assert prompts == []  # la guarda va ANTES de la primera pregunta
    delete_double.assert_not_awaited()


def test_delete_user_con_terminal_pregunta_y_borra(
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    prompts: list[str],
    delete_double: AsyncMock,
) -> None:
    monkeypatch.setattr(cli, "_stdin_is_terminal", lambda: True)

    assert cli._delete_user(settings, SimpleNamespace(username=USERNAME)) == 0

    assert len(prompts) == 1
    delete_double.assert_awaited_once()


def test_break_glass_sin_terminal_se_rechaza_sin_preguntar_ni_restablecer(
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    prompts: list[str],
    reset_double: AsyncMock,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(cli, "_stdin_is_terminal", lambda: False)

    exit_code = cli._break_glass(settings)

    assert exit_code == 2
    assert "terminal interactivo" in capsys.readouterr().err
    assert prompts == []
    assert reset_double.passwords_asked == []  # type: ignore[attr-defined]
    reset_double.assert_not_awaited()


def test_break_glass_con_terminal_pregunta_y_restablece(
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    reset_double: AsyncMock,
) -> None:
    monkeypatch.setattr(cli, "_stdin_is_terminal", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _prompt="": OWNER_NAME)

    assert cli._break_glass(settings) == 0

    reset_double.assert_awaited_once()
