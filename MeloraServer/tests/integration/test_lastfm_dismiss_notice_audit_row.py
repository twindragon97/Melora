"""`melora lastfm dismiss-purge-notice` inserta de verdad su fila de auditoria con el rol de la APLICACION (D-399).

Las pruebas de `tests/unit/test_cli_lastfm_dismiss_purge_notice.py` usan un motor falso: demuestran que el
comando llama a `record`, no que `melora_app` tenga permiso para insertar en `audit_event`. Aqui no hay doble:
el comando abre la base de pruebas con `app_database_url` y se lee la fila con el rol dueno.

Dos pruebas que se necesitan la una a la otra:
- la positiva demuestra que la fila existe y que el DSN con el que se escribio era el del rol de la aplicacion;
- la negativa quita `INSERT` a ese rol (restaurado en `finally`) y exige que la misma lectura vea cero filas y
  que el comando lo diga. Si la lectura de la positiva fuese vacua, la negativa no podria distinguirse de ella.

ESTE MODULO NO ES NEUTRAL PARA SU BASE: mientras la ventana del `REVOKE` de la negativa esta abierta, cualquier
otra prueba de la MISMA base que inserte auditoria con el rol de la aplicacion se pondria roja en falso. Hoy no
ocurre (una base de pruebas por agente, sin ejecucion en paralelo sobre la misma), pero no se debe repartir esta
prueba junto a otras sobre una base compartida. Si una ejecucion muere entre el `REVOKE` y el `GRANT`, la base
queda sin el permiso y la precondicion de la negativa lo dice (ver `_missing_insert_message`).

Antes de invocar el comando, cada prueba comprueba que `load_settings()` (lo que el comando usara) apunta a la
base de pruebas: asi una variable de entorno perdida aborta la prueba en vez de escribir en la base del owner.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
import sqlalchemy.ext.asyncio as sqlalchemy_asyncio
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations
from melora.entrypoints import cli
from melora.lastfm.purge_pending_marker import PURGE_PENDING_MARKER_NAME, write_purge_pending_marker
from melora.platform import config
from melora.platform.config import Settings

_ACTION = "lastfm.purge_notice.dismissed"
_YES = SimpleNamespace(yes=True)
_NOW = datetime(2026, 11, 25, 10, 0, tzinfo=UTC)

_COUNT_ROWS_SQL = text("SELECT count(*) FROM audit_event WHERE action = :action")
_READ_ROWS_SQL = text("SELECT action, outcome, occurred_at FROM audit_event WHERE action = :action")


@pytest.fixture
async def instance_directory(test_db_env: Settings, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Base migrada, y un aviso confirmado en un directorio de instancia que es un temporal."""
    await apply_migrations()
    directory = tmp_path / "instance-for-dismissal"
    directory.mkdir()
    monkeypatch.setattr(config, "security_journal_directory", lambda: directory)
    write_purge_pending_marker(directory, backup_taken_at=_NOW, last_purge_at=_NOW, now=_NOW)
    assert (directory / PURGE_PENDING_MARKER_NAME).exists(), "la prueba necesita un aviso que retirar"
    return directory


@pytest.fixture
def opened_database_urls(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Anota cada DSN con que el comando abre un motor, y sigue usando el motor real."""
    urls: list[str] = []
    real_create_async_engine = sqlalchemy_asyncio.create_async_engine

    def recording(url, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003
        urls.append(str(url))
        return real_create_async_engine(url, *args, **kwargs)

    monkeypatch.setattr(sqlalchemy_asyncio, "create_async_engine", recording)
    return urls


def _assert_command_targets_test_database(test_settings: Settings) -> None:
    """Prevencion: se evalua ANTES de invocar el comando, que resuelve su conexion con `load_settings()`."""
    resolved = config.load_settings()
    assert resolved.db_name == test_settings.db_name and resolved.db_name.endswith(("_ci", "_test")), (
        f"el comando abriria la base '{resolved.db_name}' y no la de pruebas '{test_settings.db_name}': "
        "se aborta antes de escribir una fila de auditoria en una base que no es de pruebas"
    )


def _missing_insert_message(role: str, database: str) -> str:
    return (
        f"'{role}' no tiene INSERT sobre audit_event en '{database}'. Causa probable: una ejecucion anterior de "
        "ESTA prueba murio entre el REVOKE y el GRANT (pytest matado, base caida) y dejo el permiso quitado; "
        "las migraciones ya estan en la cabeza, asi que aplicarlas no lo repone. Remedio, con el rol dueno: "
        f'GRANT INSERT ON audit_event TO "{role}". Solo si el permiso esta puesto y aun asi falla, '
        "sospecha de la migracion."
    )


async def _owner_scalar_and_rows(settings: Settings, statement, params: dict[str, str]):  # noqa: ANN001
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            return list((await connection.execute(statement, params)).mappings())
    finally:
        await engine.dispose()


async def _count_dismissal_rows(settings: Settings) -> int:
    rows = await _owner_scalar_and_rows(settings, _COUNT_ROWS_SQL, {"action": _ACTION})
    return int(rows[0]["count"])


async def _owner_execute(settings: Settings, sql: str) -> None:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(text(sql))
    finally:
        await engine.dispose()


async def test_dismissing_the_notice_inserts_the_audit_row_as_the_application_role(
    instance_directory: Path, opened_database_urls: list[str], test_db_env: Settings, capsys
) -> None:
    rows_before = await _count_dismissal_rows(test_db_env)
    _assert_command_targets_test_database(test_db_env)

    exit_code = await asyncio.to_thread(cli._lastfm_dismiss_purge_notice, _YES)

    captured = capsys.readouterr()
    assert exit_code == 0, captured.err
    assert not (instance_directory / PURGE_PENDING_MARKER_NAME).exists()
    assert "NO ha quedado en la tabla de auditoría" not in captured.err, captured.err

    assert len(opened_database_urls) == 1, opened_database_urls
    opened = make_url(opened_database_urls[0])
    assert opened.username == test_db_env.db_app.user
    assert opened.username != test_db_env.db_owner.user
    assert opened.database == test_db_env.db_name

    rows = await _owner_scalar_and_rows(test_db_env, _READ_ROWS_SQL, {"action": _ACTION})
    assert len(rows) == rows_before + 1, "el comando dijo que escribio la fila y la base no la tiene"
    newest = max(rows, key=lambda row: row["occurred_at"])
    assert newest["action"] == _ACTION
    assert newest["outcome"] == "succeeded"
    assert newest["occurred_at"] is not None, "el disparador de sellado debe haber rellenado el instante"


async def test_if_the_application_role_could_not_insert_the_test_goes_red_legibly(
    instance_directory: Path, opened_database_urls: list[str], test_db_env: Settings, capsys
) -> None:
    """Contraprueba: sin `INSERT` para `melora_app` la fila NO aparece y el comando lo declara.

    Demuestra que la lectura de la prueba positiva distingue «hay fila» de «no hay fila». Los permisos se
    restauran en `finally`; la base es la asignada a esta prueba y ninguna otra.
    """
    app_role = test_db_env.db_app.user
    assert await _has_insert(test_db_env, app_role), _missing_insert_message(app_role, test_db_env.db_name)
    _assert_command_targets_test_database(test_db_env)
    rows_before = await _count_dismissal_rows(test_db_env)

    await _owner_execute(test_db_env, f'REVOKE INSERT ON audit_event FROM "{app_role}"')
    try:
        assert not await _has_insert(test_db_env, app_role), "el REVOKE no ha tenido efecto: la prueba no prueba nada"
        exit_code = await asyncio.to_thread(cli._lastfm_dismiss_purge_notice, _YES)
    finally:
        await _owner_execute(test_db_env, f'GRANT INSERT ON audit_event TO "{app_role}"')

    assert await _has_insert(test_db_env, app_role), "el GRANT de restauracion no ha quedado puesto"
    captured = capsys.readouterr()
    assert await _count_dismissal_rows(test_db_env) == rows_before
    assert "NO ha quedado en la tabla de auditoría" in captured.err
    assert exit_code == 0
    assert not (instance_directory / PURGE_PENDING_MARKER_NAME).exists()
    assert make_url(opened_database_urls[0]).username == app_role


async def _has_insert(settings: Settings, role: str) -> bool:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            result = await connection.execute(
                text("SELECT has_table_privilege(:role, 'audit_event', 'INSERT')"), {"role": role}
            )
            return bool(result.scalar_one())
    finally:
        await engine.dispose()
