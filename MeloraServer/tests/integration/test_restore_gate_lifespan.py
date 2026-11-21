"""El `lifespan` de `api` no sirve con la compuerta de restauracion cerrada (M25 P4, ADR-0010 §3.3.1 p.6)."""

from __future__ import annotations

import logging
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.backup.restore_gate import RestoreGateClosed
from melora.data.migrate import apply_migrations
from melora.interfaces.http import app as app_module
from melora.interfaces.http.app import create_app
from melora.platform.config import Settings
from melora.platform.keyring import Keyring

pytestmark = pytest.mark.asyncio

_KEYRING = Keyring(active_version=1, keys_by_version={1: bytes(32)})


@pytest.fixture(autouse=True)
async def _migrated_with_empty_instance_directory(
    monkeypatch: pytest.MonkeyPatch, test_db_env: Settings, tmp_path: Path
):
    await apply_migrations()
    monkeypatch.setattr(app_module, "security_journal_directory", lambda: tmp_path)


async def _set_state(settings: Settings, assignment: str) -> None:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(text(f"UPDATE restore_reconciliation SET {assignment} WHERE id = 1"))
    finally:
        await engine.dispose()


async def test_con_la_compuerta_abierta_el_lifespan_completa(test_db_env: Settings):
    app = create_app(test_db_env, keyring=_KEYRING)
    async with app.router.lifespan_context(app):
        pass


async def test_con_la_compuerta_cerrada_el_lifespan_no_completa(test_db_env: Settings):
    await _set_state(test_db_env, "state = 'failed', failed_step = 1, error_code = 'test_failure'")
    try:
        app = create_app(test_db_env, keyring=_KEYRING)
        with pytest.raises(RestoreGateClosed):
            async with app.router.lifespan_context(app):
                pytest.fail("el lifespan no debia llegar a servir")
    finally:
        await _set_state(test_db_env, "state = 'idle', failed_step = NULL, error_code = NULL")


class _EngineWhoseConnectFails:
    def __init__(self, error: BaseException) -> None:
        self._error = error

    def connect(self):
        return self

    async def start(self):
        raise self._error


async def test_un_error_de_base_que_no_es_de_conexion_no_se_traga(test_db_env: Settings):
    # Credencial rechazada, tabla ausente, permiso: la base responde, asi que no es «inalcanzable».
    app = create_app(test_db_env, keyring=_KEYRING)
    app.state.restore_gate_engine = _EngineWhoseConnectFails(
        DBAPIError("SELECT 1", {}, Exception("password authentication failed"))
    )
    with pytest.raises(DBAPIError):
        async with app.router.lifespan_context(app):
            pytest.fail("el lifespan no debia llegar a servir")


async def test_un_fallo_al_evaluar_con_la_conexion_abierta_no_se_traga(
    test_db_env: Settings, monkeypatch: pytest.MonkeyPatch
):
    async def _fails(*_args, **_kwargs):
        raise OSError("conexion perdida a mitad de la lectura")

    monkeypatch.setattr(app_module, "evaluate_restore_gate", _fails)
    app = create_app(test_db_env, keyring=_KEYRING)
    with pytest.raises(OSError):
        async with app.router.lifespan_context(app):
            pytest.fail("el lifespan no debia llegar a servir")


async def test_base_inalcanzable_deja_seguir_y_registra_solo_el_tipo(
    test_db_env: Settings, caplog: pytest.LogCaptureFixture
):
    app = create_app(test_db_env, keyring=_KEYRING)
    app.state.restore_gate_engine = _EngineWhoseConnectFails(
        ConnectionRefusedError("host=secreto password=hunter2")
    )
    with caplog.at_level(logging.WARNING, logger=app_module.__name__):
        async with app.router.lifespan_context(app):
            pass
    assert "ConnectionRefusedError" in caplog.text
    assert "hunter2" not in caplog.text
