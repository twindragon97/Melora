"""Fixtures compartidas por toda la suite (`unit`, `architecture`, `integration`)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from melora.platform import config as platform_config


@pytest.fixture(autouse=True)
def _isolate_process_wide_configuration_state() -> None:
    """Deja el entorno del proceso como estaba antes de cada prueba.

    Dos estados globales se escapan de una prueba a la siguiente, y los dos
    dan fallos que culpan a quien no es:

    - `platform_config._discarded_env_variables` es un registro de módulo, y
      varias pruebas llaman a `discard_env_variable` (directamente o a través
      de `_without_owner_credentials`). Se restaura, en vez de solo vaciarse,
      por si algún día una prueba lo espera no vacío al empezar.
    - `os.environ`. `discard_env_variable` saca una clave y no la repone, y
      `load_dotenv_into_environ` mete en el entorno lo que encuentre en el
      `.env` al que apunte `MELORA_ENV_FILE` —incluido el `.env` de mentira
      que escribe la prueba del descarte de credenciales—. Eso se quedaba
      pegado al proceso: con `MELORA_DB_HOST` apuntando al nombre de servicio
      de compose, las pruebas de integración posteriores no podían conectar y
      se **omitían** con el motivo equivocado ("PostgreSQL no está
      alcanzable"), que es la peor forma de fallar: en verde.

    `monkeypatch` no basta, porque solo revierte lo que se cambió a través de
    él, y estas escrituras son del código bajo prueba.
    """
    discarded_before = set(platform_config._discarded_env_variables)
    environ_before = dict(os.environ)
    yield
    platform_config._discarded_env_variables.clear()
    platform_config._discarded_env_variables.update(discarded_before)
    os.environ.clear()
    os.environ.update(environ_before)


@pytest.fixture(autouse=True)
def _no_real_lastfm_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ninguna prueba arranca con las credenciales de Last.fm del `.env` real.

    `load_lastfm_credentials` las guarda para todo el proceso, así que con el
    `.env` de una instancia configurada `create_app()` anunciaba
    `lastfm.link` en el handshake y una ruta mal aislada podría hablar con
    Last.fm de verdad. Quien prueba esa carga repone el `False` por su cuenta
    (`tests/unit/test_lastfm_settings.py`).
    """
    monkeypatch.setattr(platform_config, "_lastfm_credentials_loaded", None)


@pytest.fixture(autouse=True)
def _listenbrainz_token_is_read_afresh(monkeypatch: pytest.MonkeyPatch) -> None:
    """Cada prueba vuelve a leer el token de ListenBrainz en vez de heredar el memorizado."""
    monkeypatch.setattr(platform_config, "_listenbrainz_token_loaded", False)


@pytest.fixture(autouse=True)
def _instance_volume_is_never_the_real_one(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Ninguna prueba puede escribir en el volumen real de instancia (`/data/instance`).

    Varias funciones resuelven el directorio de instancia por omision con
    `platform/config.py::security_journal_directory()`, que devuelve `_INSTANCE_ROOT`.
    En Windows `/data/instance` no existe y el descuido es invisible; en Linux, dentro
    del contenedor, existe y es escribible, y una prueba podria escribir ahi un `backup-attempt`
    real en el servidor del operador. Se redirige la constante a un temporal
    durante TODA la bateria para que el accidente sea imposible, no detectado despues.

    ESTA GUARDA PROTEGE LOS DATOS REALES DEL OPERADOR; NO SUSTITUYE A INYECTAR EL DIRECTORIO.
    Si una funcion deberia recibir el directorio y no lo recibe, con la guarda la prueba
    pasa escribiendo en un temporal y el defecto de produccion sigue ahi. Quien escriba
    una prueba nueva sigue inyectando el directorio de forma explicita.

    Una prueba que necesite la ruta real (el contrato del volumen) la repone dentro de
    la propia prueba con `monkeypatch.setattr(config, "_INSTANCE_ROOT", Path("/data/instance"))`,
    sin escribir nada en ella; ver `tests/unit/test_artwork_root_config.py`.
    `tests/architecture/test_instance_root_is_redirected.py` falla si esta fixture desaparece.
    """
    monkeypatch.setattr(platform_config, "_INSTANCE_ROOT", tmp_path / "instance-volume")


@pytest.fixture(autouse=True)
def _backup_volume_is_never_the_real_one(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Ninguna prueba puede ver el volumen real de copias (`/backups`) por omision.

    Una prueba que llegue al camino de copia escribiria en el volumen real de copias (puede ser
    un disco externo).

    Simetrica a `_instance_volume_is_never_the_real_one`: el defecto de `Settings.backup_dir` se resuelve
    por `platform/config.py::backup_volume_directory()`, asi que redirigir esa funcion cubre
    `load_settings()`, `create_app()` sin ajustes y `Settings(...)` a mano sin `backup_dir`. La constante
    `BACKUP_DIR` se deja intacta: es el contrato del volumen real.

    Quien pase `backup_dir=` explicito (la fixture `test_settings` de integracion, las pruebas de
    unidad con un `tmp_path`) sigue mandando. No sustituye a inyectar el directorio.
    `tests/architecture/test_backup_dir_is_redirected.py` falla si esta fixture desaparece.
    """
    redirected = tmp_path / "backups-volume-default"
    monkeypatch.setattr(platform_config, "backup_volume_directory", lambda: redirected)


def isolate_from_real_dotenv(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Corta el acceso de `load_dotenv_into_environ()` a cualquier `.env` real.

    Es la dirección **contraria** de `_isolate_process_wide_configuration_state`
    de arriba: aquella evita que lo que una prueba escribe en `os.environ` se
    quede pegado a la siguiente; esta evita que lo que **ya está** en el
    `.env` real de quien ejecuta la suite se cuele **dentro** de una prueba
    que necesita afirmar "esta variable no está definida".

    El caso que lo exige: `identity/bootstrap.py:load_owner_bootstrap_config`
    llama a `load_dotenv_into_environ()`, que relee el `.env` del proyecto y
    reinyecta con `os.environ.setdefault(...)` cualquier `MELORA_OWNER_*` que
    encuentre en disco. Si `MeloraServer/.env` no tiene esas variables,
    `monkeypatch.delenv(OWNER_ACCOUNT_USERNAME_ENV)` bastaría; pero si ese
    `.env` sí las define, la siguiente llamada a `load_dotenv_into_environ()`
    dentro del código bajo prueba las trae de vuelta desde el fichero real, y
    la prueba validaría la configuración del operador en vez de la que ella
    misma construye -- un verde falso que dependería de cómo tenga montada su
    instancia quien ejecute la suite. Misma familia de fallo que el `.env`
    de mentira colándose *hacia fuera* de una prueba (arriba); esta es la fuga *hacia dentro*.

    Apuntar `MELORA_ENV_FILE` a una ruta que no existe hace que
    `_find_dotenv` no encuentre nada que leer (`platform/config.py`), así
    que `load_dotenv_into_environ()` se convierte en un no-op para el resto
    de la prueba, sea cual sea el `.env` real de la máquina. No borra nada
    de lo que ya haya en `os.environ`: los valores que otra fixture haya
    resuelto antes (por ejemplo, la configuración de base de datos de
    `test_db_env`) se quedan como están.
    """
    monkeypatch.setenv("MELORA_ENV_FILE", str(tmp_path / "no-existe.env"))
