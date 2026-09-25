"""`identity/bootstrap.py`: lectura y validación de `MELORA_OWNER_*` (M3 §4.3).

Sin base de datos: solo el tramo de configuración del bootstrap, igual que
`test_password_hashing.py` prueba el módulo de Argon2id sin HTTP.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from melora.identity.bootstrap import (
    OWNER_ACCOUNT_EMAIL_ENV,
    OWNER_ACCOUNT_PASSWORD_ENV,
    OWNER_ACCOUNT_USERNAME_ENV,
    OwnerBootstrapConfig,
    load_owner_bootstrap_config,
)
from melora.platform.errors import ConfigurationError

_VALID_PASSWORD = "una-contraseña-valida-9"


def _set_valid_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(OWNER_ACCOUNT_USERNAME_ENV, "test_user")
    monkeypatch.setenv(OWNER_ACCOUNT_EMAIL_ENV, "owner@example.test")
    monkeypatch.setenv(OWNER_ACCOUNT_PASSWORD_ENV, _VALID_PASSWORD)


def test_carga_y_recorta_las_tres_variables_validas(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(OWNER_ACCOUNT_USERNAME_ENV, "  test_user  ")
    monkeypatch.setenv(OWNER_ACCOUNT_EMAIL_ENV, "  owner@example.test  ")
    monkeypatch.setenv(OWNER_ACCOUNT_PASSWORD_ENV, f"  {_VALID_PASSWORD}  ")

    config = load_owner_bootstrap_config()

    assert config.username == "test_user"
    assert config.email == "owner@example.test"
    # La contraseña nunca se recorta (M3 §3.1): el espacio forma parte de ella.
    assert config.password == f"  {_VALID_PASSWORD}  "


@pytest.mark.parametrize(
    "missing_env",
    [OWNER_ACCOUNT_USERNAME_ENV, OWNER_ACCOUNT_EMAIL_ENV, OWNER_ACCOUNT_PASSWORD_ENV],
)
def test_falta_una_variable_obligatoria(
    monkeypatch: pytest.MonkeyPatch, missing_env: str
) -> None:
    _set_valid_env(monkeypatch)
    monkeypatch.delenv(missing_env, raising=False)

    with pytest.raises(ConfigurationError, match=missing_env):
        load_owner_bootstrap_config()


def test_definir_la_variable_y_su_file_a_la_vez_es_un_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _set_valid_env(monkeypatch)
    secret_file = tmp_path / "username"
    secret_file.write_text("otro_nombre\n", encoding="utf-8")
    monkeypatch.setenv(f"{OWNER_ACCOUNT_USERNAME_ENV}_FILE", str(secret_file))

    with pytest.raises(ConfigurationError, match=f"{OWNER_ACCOUNT_USERNAME_ENV}_FILE"):
        load_owner_bootstrap_config()


def test_la_variante_file_se_lee_y_se_recorta_el_salto_de_linea_final(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _set_valid_env(monkeypatch)
    monkeypatch.delenv(OWNER_ACCOUNT_PASSWORD_ENV, raising=False)
    secret_file = tmp_path / "owner-password"
    secret_file.write_text(f"{_VALID_PASSWORD}\n", encoding="utf-8")
    monkeypatch.setenv(f"{OWNER_ACCOUNT_PASSWORD_ENV}_FILE", str(secret_file))

    config = load_owner_bootstrap_config()

    assert config.password == _VALID_PASSWORD


@pytest.mark.parametrize(
    "invalid_username",
    ["", "a" * 65, "user name", "user!name", "123456"],
)
def test_username_invalido_es_rechazado(
    monkeypatch: pytest.MonkeyPatch, invalid_username: str
) -> None:
    _set_valid_env(monkeypatch)
    monkeypatch.setenv(OWNER_ACCOUNT_USERNAME_ENV, invalid_username or " ")
    if not invalid_username:
        monkeypatch.setenv(OWNER_ACCOUNT_USERNAME_ENV, "   ")

    with pytest.raises(ConfigurationError, match=OWNER_ACCOUNT_USERNAME_ENV):
        load_owner_bootstrap_config()


@pytest.mark.parametrize(
    "invalid_email",
    ["not-an-email", "a@b@c.test", "@example.test", "owner@", "a" * 260 + "@example.test"],
)
def test_email_invalido_es_rechazado(
    monkeypatch: pytest.MonkeyPatch, invalid_email: str
) -> None:
    _set_valid_env(monkeypatch)
    monkeypatch.setenv(OWNER_ACCOUNT_EMAIL_ENV, invalid_email)

    with pytest.raises(ConfigurationError, match=OWNER_ACCOUNT_EMAIL_ENV):
        load_owner_bootstrap_config()


def test_contraseña_debil_se_traduce_a_configuration_error_sin_incluirla(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set_valid_env(monkeypatch)
    weak_password = "corta"
    monkeypatch.setenv(OWNER_ACCOUNT_PASSWORD_ENV, weak_password)

    with pytest.raises(ConfigurationError) as excinfo:
        load_owner_bootstrap_config()

    assert weak_password not in str(excinfo.value)
    assert OWNER_ACCOUNT_PASSWORD_ENV in str(excinfo.value)


def test_contraseña_en_la_lista_de_denegacion_se_rechaza(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set_valid_env(monkeypatch)
    monkeypatch.setenv(OWNER_ACCOUNT_PASSWORD_ENV, "password123")

    with pytest.raises(ConfigurationError, match="triviales"):
        load_owner_bootstrap_config()


def test_owner_bootstrap_config_no_expone_la_contraseña_en_su_repr() -> None:
    config = OwnerBootstrapConfig(
        username="test_user", email="owner@example.test", password="secreta-de-verdad"
    )

    assert "secreta-de-verdad" not in repr(config)
    assert "test_user" in repr(config)
