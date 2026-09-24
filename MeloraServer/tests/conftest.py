"""Fixtures compartidas por toda la suite (`unit`, `architecture`, `integration`)."""

from __future__ import annotations

import os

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
