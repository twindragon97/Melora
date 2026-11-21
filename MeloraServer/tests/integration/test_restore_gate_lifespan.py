"""El `lifespan` de `api` no sirve con la compuerta de restauracion cerrada (M25 P4, ADR-0010 §3.3.1 p.6)."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import text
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
async def _migrated_and_check_on(
    monkeypatch: pytest.MonkeyPatch, test_db_env: Settings, tmp_path: Path
):
    await apply_migrations()
    monkeypatch.setenv("MELORA_RESTORE_GATE_LIFESPAN_CHECK", "true")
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
