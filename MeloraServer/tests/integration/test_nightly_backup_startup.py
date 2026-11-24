"""`create_app` y la copia nocturna (M25 P7): la puerta decide si el `lifespan` la arranca.

El bucle real se sustituye por uno falso antes de entrar al `lifespan`: aqui se prueba el enganche, no la copia.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

import pytest

from melora.data.migrate import apply_migrations
from melora.platform.config import Settings

_WAIT_SECONDS = 5


@pytest.fixture
async def migrated(test_db_env: Settings) -> AsyncIterator[Settings]:
    await apply_migrations()
    yield test_db_env


async def test_sin_la_puerta_create_app_no_monta_el_bucle_ni_el_lifespan_lo_arranca(
    migrated: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    from melora.interfaces.http.app import create_app

    monkeypatch.delenv("MELORA_NIGHTLY_BACKUP_ENABLED", raising=False)
    app = create_app(migrated)
    assert app.state.nightly_backup_loop is None
    async with app.router.lifespan_context(app):
        assert not [t for t in asyncio.all_tasks() if t.get_name() == "nightly-backup"]


async def test_con_la_puerta_abierta_el_lifespan_arranca_la_tarea_y_la_cancela_al_apagar(
    migrated: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    from melora.interfaces.http.app import create_app

    monkeypatch.setenv("MELORA_NIGHTLY_BACKUP_ENABLED", "true")
    app = create_app(migrated)
    assert app.state.nightly_backup_loop is not None
    started = asyncio.Event()

    async def fake_loop() -> None:
        started.set()
        await asyncio.sleep(3600)

    app.state.nightly_backup_loop = fake_loop
    async with app.router.lifespan_context(app):
        tasks = [t for t in asyncio.all_tasks() if t.get_name() == "nightly-backup"]
        assert len(tasks) == 1
        await asyncio.wait_for(started.wait(), timeout=_WAIT_SECONDS)
    assert tasks[0].cancelled()
