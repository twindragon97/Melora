"""`identity/bootstrap.py`: lectura y validación de `MELORA_OWNER_*` (M3 §4.3).

Sin base de datos: solo el tramo de configuración del bootstrap, igual que
`test_password_hashing.py` prueba el módulo de Argon2id sin HTTP.

**Aislada del `.env` real de la máquina** (fixture `_isolated_from_real_dotenv`
de este módulo, autouse): estas pruebas afirman "esta variable no está
definida" o "esta variable vale X", y si el proceso hereda un
`MELORA_OWNER_*` de un `.env` real -- por ejemplo, el del propio owner al
configurar su instancia -- `load_dotenv_into_environ()` lo reinyecta en
cuanto `monkeypatch.delenv(...)` lo borra. Ver el docstring de
`tests/conftest.py:isolate_from_real_dotenv` para la historia completa.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from melora.identity.bootstrap import (
    OWNER_ACCOUNT_EMAIL_ENV,
    OWNER_ACCOUNT_PASSWORD_ENV,
    OWNER_ACCOUNT_USERNAME_ENV,
    OwnerBootstrapConfig,
    load_owner_bootstrap_config,
)
from melora.platform.config import load_dotenv_into_environ
from melora.platform.errors import ConfigurationError
from tests.conftest import isolate_from_real_dotenv

_VALID_PASSWORD = "una-contraseña-valida-9"

_OWNER_ENV_NAMES = (
    OWNER_ACCOUNT_USERNAME_ENV,
    f"{OWNER_ACCOUNT_USERNAME_ENV}_FILE",
    OWNER_ACCOUNT_EMAIL_ENV,
    f"{OWNER_ACCOUNT_EMAIL_ENV}_FILE",
    OWNER_ACCOUNT_PASSWORD_ENV,
    f"{OWNER_ACCOUNT_PASSWORD_ENV}_FILE",
)


@pytest.fixture(autouse=True)
def _isolated_from_real_dotenv(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Cada prueba de este módulo parte de cero, nunca del `.env` de la máquina.

    Corta la relectura de `.env` (`isolate_from_real_dotenv`) y, además,
    borra cualquier `MELORA_OWNER_*` que ya estuviera en `os.environ` al
    empezar -- por ejemplo, si algo lo cargó antes en la misma sesión de
    pytest -- para que cada prueba construya su propio escenario desde
    `_set_valid_env` o sus variantes, sin nada heredado.
    """
    isolate_from_real_dotenv(monkeypatch, tmp_path)
    for name in _OWNER_ENV_NAMES:
        monkeypatch.delenv(name, raising=False)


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


def test_una_variable_vacia_cuenta_como_ausente_y_no_choca_con_su_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Compose pasa SIEMPRE lo que declara: sin definir, llega `""`.

    Es la trampa que dejo la API del owner en bucle de reinicio en M6 (un ajuste
    numerico opcional enviado como `""` se leia como presente). Desde que las
    tres variantes `_FILE` estan en `docker-compose.yml` (CR-F2), en un
    despliegue normal llegan vacias las seis, y el error de "estan definidas a la
    vez" no debe dispararse con dos cadenas vacias.
    """
    _set_valid_env(monkeypatch)
    # La contrasena, por la via del fichero; su variable directa, vacia.
    monkeypatch.setenv(OWNER_ACCOUNT_PASSWORD_ENV, "")
    secret_file = tmp_path / "owner-password"
    secret_file.write_text(_VALID_PASSWORD, encoding="utf-8")
    monkeypatch.setenv(f"{OWNER_ACCOUNT_PASSWORD_ENV}_FILE", str(secret_file))
    # Y las otras dos variantes `_FILE`, vacias, como las pasa compose.
    monkeypatch.setenv(f"{OWNER_ACCOUNT_USERNAME_ENV}_FILE", "")
    monkeypatch.setenv(f"{OWNER_ACCOUNT_EMAIL_ENV}_FILE", "")

    config = load_owner_bootstrap_config()

    assert config.password == _VALID_PASSWORD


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


def test_isolation_survives_a_real_looking_env_file_with_owner_variables(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Fija la propiedad que rompió con el `.env` real del owner (ver el
    docstring del módulo y el de `tests/conftest.py:isolate_from_real_dotenv`):
    un `.env` de disco con `MELORA_OWNER_*` -- como el que el owner añadió a
    `MeloraServer/.env` -- no debe resucitar una variable que la prueba
    acaba de borrar.

    Reproduce el escenario exacto que rompió las pruebas -- un `.env` real
    con las tres variables válidas, y `MELORA_ENV_FILE` apuntándolo, tal
    como lo tendría la máquina de quien ejecuta la suite -- y demuestra que
    `isolate_from_real_dotenv`, vuelta a aplicar después, sigue neutralizando
    esa relectura: `load_dotenv_into_environ()` no repone la variable
    borrada, y `load_owner_bootstrap_config()` la sigue viendo ausente.
    """
    real_dotenv = tmp_path / "un-env-real-del-owner.env"
    real_dotenv.write_text(
        f"{OWNER_ACCOUNT_USERNAME_ENV}=owner_de_verdad\n"
        f"{OWNER_ACCOUNT_EMAIL_ENV}=owner@example.test\n"
        f"{OWNER_ACCOUNT_PASSWORD_ENV}={_VALID_PASSWORD}\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("MELORA_ENV_FILE", str(real_dotenv))
    monkeypatch.setenv(OWNER_ACCOUNT_USERNAME_ENV, "owner_de_verdad")
    monkeypatch.setenv(OWNER_ACCOUNT_EMAIL_ENV, "owner@example.test")
    monkeypatch.setenv(OWNER_ACCOUNT_PASSWORD_ENV, _VALID_PASSWORD)

    # Lo que `_isolated_from_real_dotenv` hace por cada prueba del módulo,
    # aplicado aquí de nuevo a propósito, después de simular el `.env` real:
    isolate_from_real_dotenv(monkeypatch, tmp_path)
    monkeypatch.delenv(OWNER_ACCOUNT_USERNAME_ENV, raising=False)

    load_dotenv_into_environ()
    assert OWNER_ACCOUNT_USERNAME_ENV not in os.environ

    with pytest.raises(ConfigurationError, match=OWNER_ACCOUNT_USERNAME_ENV):
        load_owner_bootstrap_config()


def test_owner_bootstrap_config_no_expone_la_contraseña_en_su_repr() -> None:
    config = OwnerBootstrapConfig(
        username="test_user", email="owner@example.test", password="secreta-de-verdad"
    )

    assert "secreta-de-verdad" not in repr(config)
    assert "test_user" in repr(config)
