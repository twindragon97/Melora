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
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.platform.config import Settings, load_dotenv_into_environ, load_settings


_TEST_DATABASE_SUFFIXES = ("_ci", "_test")


def _test_database_name() -> str | None:
    load_dotenv_into_environ()
    return os.environ.get("MELORA_TEST_DB_NAME")


@pytest.fixture
def test_settings(tmp_path: Path) -> Settings:
    """`Settings` apuntando a la base de pruebas (`MELORA_TEST_DB_NAME`).

    Se omite si la variable no está definida: es opcional a propósito
    (README) porque ni `melora api` ni `melora worker` la usan nunca.

    `backup_dir` se redirige a un temporal: una prueba que arranque el bucle de copias
    o llame a un servicio de copia con estos ajustes escribiria una copia real en
    `/backups`, que es el volumen del owner (puede ser su disco externo). `backup_dir` es
    un valor por defecto del dataclass y no se lee del entorno, asi que solo se puede
    redirigir aqui. Quien construya `Settings` por otro camino debe hacerlo tambien.
    """
    test_db_name = _test_database_name()
    if not test_db_name:
        pytest.skip("MELORA_TEST_DB_NAME no está definida: se omiten las pruebas de integración")
    production_settings = load_settings()
    _refuse_production_database(test_db_name, production_settings.db_name)
    return dataclasses.replace(
        production_settings,
        db_name=test_db_name,
        backup_dir=str(tmp_path / "backups-volume"),
        nightly_backup_enabled=False,
    )


def _refuse_production_database(test_db_name: str, production_db_name: str) -> None:
    """Aborta si la base de pruebas es la de producción (A51) o no lleva sufijo de pruebas (R128).

    El sufijo `_ci`/`_test` se exige aunque `MELORA_DB_NAME` sea otra: así un
    `MELORA_DB_NAME` mal puesto no basta para que la comparación deje pasar la
    base real.

    Varias pruebas de integración hacen `TRUNCATE` globales; apuntadas a la base
    real borrarían los datos del owner. Se llama antes de que nadie parchee
    `MELORA_DB_NAME` (`test_db_env`), así que `production_db_name` es la real.
    """
    if test_db_name == production_db_name:
        pytest.fail(
            f"MELORA_TEST_DB_NAME ('{test_db_name}') es la misma base que MELORA_DB_NAME "
            "(la de producción). Las pruebas de integración hacen TRUNCATE globales: "
            "se aborta para no borrar datos reales. Usa una base distinta (p. ej. melora_ci)."
        )
    if not test_db_name.endswith(_TEST_DATABASE_SUFFIXES):
        pytest.fail(
            f"MELORA_TEST_DB_NAME ('{test_db_name}') no termina en _ci ni en _test. "
            "Las pruebas de integración hacen TRUNCATE globales y solo se ejecutan contra "
            "bases con ese sufijo (p. ej. melora_ci), aunque MELORA_DB_NAME sea otra."
        )


def _refuse_unexpected_database(actual_db_name: str, expected_db_name: str) -> None:
    """Aborta si la conexión no cae en la base que se creía (`current_database()`)."""
    if actual_db_name != expected_db_name:
        pytest.fail(
            f"La conexión de pruebas está en la base '{actual_db_name}', no en "
            f"'{expected_db_name}'. Se aborta antes de ejecutar TRUNCATE globales."
        )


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

    **Si la base está configurada y no responde, esto FALLA, no se omite.**
    La distinción importa y costó encontrarla: `test_settings` ya omite cuando
    `MELORA_TEST_DB_NAME` no está definida, que es el caso legítimo de "esta
    máquina no tiene base de pruebas". Llegar hasta aquí significa que alguien
    **sí** la configuró, así que no poder conectar es un entorno roto, no un
    entorno incompleto.

    El caso real que lo motivó (2026-09-25): el stack se levantó sin la
    superposición `docker-compose.dev.yml`, que es la que publica el puerto de
    PostgreSQL en el host. El contenedor estaba sano, la base era inalcanzable
    desde fuera, y **70 pruebas de integración se omitieron** mientras la
    batería informaba de "187 passed". Un verde que no probaba nada de lo que
    decía probar. Con esto, ese mismo error para la batería en rojo y nombra el
    comando que lo arregla.

    El mensaje incluye host, puerto y nombre de base (no son secretos) y nunca
    usuario ni contraseña.
    """
    if not await _can_connect(test_settings.owner_database_url):
        pytest.fail(
            "PostgreSQL no está alcanzable en "
            f"{test_settings.db_host}:{test_settings.db_port}/{test_settings.db_name}, "
            "pero MELORA_TEST_DB_NAME sí está configurada: el entorno está roto, "
            "no incompleto.\n"
            "Lo más probable es que el stack se haya levantado sin la superposición "
            "de desarrollo, que es la que publica el puerto de PostgreSQL. Desde "
            "`MeloraServer/`:\n"
            "  docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d"
        )
    actual_db_name = await _current_database(test_settings.owner_database_url)
    _refuse_unexpected_database(actual_db_name, test_settings.db_name)
    return test_settings


async def _current_database(url: str) -> str:
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            return (await connection.execute(text("SELECT current_database()"))).scalar_one()
    finally:
        await engine.dispose()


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


@pytest.fixture(autouse=True)
def _bulk_drainer_off(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ninguna prueba que monte `create_app` arranca el bucle del drenador (S5c).

    Con `enabled`, el `lifespan` (que ejecuta `TestClient` usado como contexto)
    lanzaría turnos reales contra la base de pruebas y el proveedor, en paralelo
    a lo que la prueba comprueba. Se hace por entorno y no por parámetro de
    `create_app` para no ensanchar su firma de producción; las pruebas del propio
    drenador construyen `BulkDrainer` directamente y accionan `run_turn`.
    """
    monkeypatch.setenv("MELORA_BULK_DRAIN_ENABLED", "false")
    monkeypatch.setenv("MELORA_SPOTIFY_IMPORT_RUNNER_ENABLED", "false")


@pytest.fixture(autouse=True)
def _realtime_off(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ninguna prueba que monte `create_app` deja viva una conexión `LISTEN` (S6b).

    El `lifespan` arrancaría el listener contra la base de pruebas; las pruebas
    que lo comprueban lo activan a propósito con `monkeypatch.setenv`.
    """
    monkeypatch.setenv("MELORA_REALTIME_ENABLED", "false")


@pytest.fixture(autouse=True)
def _restore_watch_off(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ninguna prueba que monte `create_app` deja viva la defensa `LISTEN` de restauración (M25 P4).

    Las pruebas de la defensa la activan a propósito con `monkeypatch.setenv`.
    """
    monkeypatch.setenv("MELORA_RESTORE_WATCH_ENABLED", "false")


@pytest.fixture(autouse=True)
def _nightly_backup_off(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ninguna prueba que entre al `lifespan` arranca la copia nocturna (M25 P7).

    Una prueba que arranque el bucle escribiria una copia real en el volumen del owner:
    `docker-compose.yml` pasa `MELORA_NIGHTLY_BACKUP_ENABLED=true` al servicio `api`, la
    primera vuelta hace un `pg_dump` si no hay ninguna copia buena (en una base de pruebas
    nunca la hay), toma la clave 15 y compite con la nocturna real. No quitar por limpieza.
    La prueba de `tests/integration/test_backup_volume_is_never_the_real_one.py` falla
    si esta fixture o la redireccion de `backup_dir` de `test_settings` desaparecen.
    Las pruebas del enganche la activan a proposito con `replace(..., nightly_backup_enabled=True)`.
    """
    monkeypatch.setenv("MELORA_NIGHTLY_BACKUP_ENABLED", "false")


@pytest.fixture(autouse=True)
async def _dispose_app_engines(monkeypatch: pytest.MonkeyPatch):
    """Cierra al terminar cada prueba los motores que `create_app_engine` creó.

    `create_app_engine` usa el pool por defecto de SQLAlchemy (hasta 5 + 10
    conexiones), y las pruebas que montan `create_app(...)` sirven con
    `httpx.ASGITransport`, que **no ejecuta el `lifespan`**: nadie llamaba a
    `dispose()` y cada app dejaba sus conexiones abiertas hasta que el recolector
    de basura se acordaba. Con ~700 pruebas la batería llegó a `max_connections`
    (`TooManyConnectionsError`). En producción hay un único motor por proceso,
    así que no es una fuga del código de producción, sino de las pruebas.
    """
    from melora.data import engine as engine_module

    created = []
    real_create_async_engine = engine_module.create_async_engine

    def recording_create_async_engine(*args, **kwargs):
        engine = real_create_async_engine(*args, **kwargs)
        created.append(engine)
        return engine

    monkeypatch.setattr(engine_module, "create_async_engine", recording_create_async_engine)
    yield
    for engine in created:
        await engine.dispose()


_UNPACED_SCHEDULER_COLUMNS = {
    "max_parallel_jobs": 4,
    "per_user_slot_share": 0.5,
    "start_interval_ms": 0,
    "start_jitter": 0,
    "admin_priority_max_share": 0.5,
    "max_queue_wait_s": 3600,
    "claim_scan_limit": 16,
}


@pytest.fixture
async def unpaced_scheduler(test_db_env: Settings):
    """Quita el ritmo y el freno del planificador mientras dura la prueba (S3a).

    Desde que el worker reclama con `melora_claim_jobs`, el ritmo por defecto
    (20 s entre arranques) y el estado que dejó la prueba anterior hacen que una
    reclamación devuelva la centinela en vez del job. Las pruebas del worker que
    quieren «reclamar ya» piden esta fixture; restaura los ajustes al terminar.
    """
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    names = list(_UNPACED_SCHEDULER_COLUMNS)
    reset_state = (
        "UPDATE acquisition_scheduler SET next_start_not_before = NULL, brake_level = 0, "
        "brake_until = NULL, brake_reason = NULL, clean_since_brake = 0, last_signal_at = NULL, "
        "brake_signal_jobs = '{}', unavailable_streak_jobs = '{}', admin_paused_at = NULL, "
        "admin_paused_by = NULL "
        "WHERE id = 1"
    )
    try:
        async with engine.begin() as connection:
            original = (
                await connection.execute(
                    text("SELECT " + ", ".join(names) + " FROM acquisition_scheduler WHERE id = 1")
                )
            ).one()
            await connection.execute(text(reset_state))
            await connection.execute(
                text(
                    "UPDATE acquisition_scheduler SET "
                    + ", ".join(f"{name} = :{name}" for name in names)
                    + " WHERE id = 1"
                ),
                _UNPACED_SCHEDULER_COLUMNS,
            )
        yield
        async with engine.begin() as connection:
            await connection.execute(text(reset_state))
            await connection.execute(
                text(
                    "UPDATE acquisition_scheduler SET "
                    + ", ".join(f"{name} = :{name}" for name in names)
                    + " WHERE id = 1"
                ),
                dict(zip(names, original, strict=True)),
            )
    finally:
        await engine.dispose()
