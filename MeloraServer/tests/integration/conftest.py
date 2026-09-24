"""Fixtures compartidas de las pruebas de integración contra `melora_ci`.

Estas pruebas hablan con una PostgreSQL real. El nombre de la base de
pruebas sale de `MELORA_TEST_DB_NAME` (leída de `.env`, que git ignora);
las credenciales nunca se imprimen ni se incluyen en mensajes de omisión.
Si la base no está configurada o no es alcanzable, las pruebas que la
necesitan se **omiten** con un motivo claro: nunca fallan en falso por un
entorno incompleto (`.claude/rules/testing.md`).
"""

from __future__ import annotations

import dataclasses
import os

import pytest
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.platform.config import Settings, load_dotenv_into_environ, load_settings


def _test_database_name() -> str | None:
    load_dotenv_into_environ()
    return os.environ.get("MELORA_TEST_DB_NAME")


@pytest.fixture
def test_settings() -> Settings:
    """`Settings` apuntando a la base de pruebas (`MELORA_TEST_DB_NAME`).

    Se omite si la variable no está definida: es opcional a propósito
    (README) porque ni `melora api` ni `melora worker` la usan nunca.
    """
    test_db_name = _test_database_name()
    if not test_db_name:
        pytest.skip("MELORA_TEST_DB_NAME no está definida: se omiten las pruebas de integración")
    return dataclasses.replace(load_settings(), db_name=test_db_name)


async def _can_connect(url: str) -> bool:
    """`True` si la base responde; `False` si no se puede llegar a ella.

    Solo se traga los fallos de **conexión**. Un `ConfigurationError` —falta
    una contraseña, el DSN no se puede construir— no es una base inalcanzable,
    y convertirlo en omisión hacía que la suite se pusiera verde ocultando un
    entorno roto. Que propague.
    """
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            await connection.execute(text("SELECT 1"))
        return True
    except (OSError, SQLAlchemyError):
        return False
    finally:
        await engine.dispose()


@pytest.fixture
async def require_test_database(test_settings: Settings) -> Settings:
    """Como `test_settings`, pero comprueba que la base responde de verdad.

    El motivo de omisión incluye host/puerto/nombre de base (no son
    secretos) y nunca usuario ni contraseña.
    """
    if not await _can_connect(test_settings.owner_database_url):
        pytest.skip(
            "PostgreSQL no está alcanzable en "
            f"{test_settings.db_host}:{test_settings.db_port}/{test_settings.db_name}: "
            "se omiten las pruebas de integración"
        )
    return test_settings


@pytest.fixture
def test_db_env(
    monkeypatch: pytest.MonkeyPatch, require_test_database: Settings
) -> Settings:
    """Fuerza `MELORA_DB_NAME` a la base de pruebas para el proceso actual.

    Necesario para el código que reconstruye `Settings` leyendo el entorno
    en el momento de usarlo, en vez de recibir un `Settings` ya construido
    (`migrations/env.py`, a través de `data/migrate.py:apply_migrations`).
    `monkeypatch` revierte el valor al terminar la prueba.
    """
    monkeypatch.setenv("MELORA_DB_NAME", require_test_database.db_name)
    return require_test_database
