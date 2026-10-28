"""El lifespan de la API arranca y para la escucha de avisos de verdad (M19 S6b)."""

from __future__ import annotations

import asyncio
import json
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.interfaces.http.app import create_app
from melora.platform.config import Settings

_DEADLINE_SECONDS = 10.0


def _payload(job_id: uuid.UUID, seq: int) -> str:
    return json.dumps(
        {"j": str(job_id), "a": 1, "s": seq, "b": seq * 10, "t": None, "p": "fetching", "v": None},
        separators=(",", ":"),
    )


async def _notify(settings: Settings, payload: str) -> None:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text("SELECT pg_notify('melora_progress', :payload)"), {"payload": payload}
            )
    finally:
        await engine.dispose()


async def test_el_aviso_llega_a_la_cache_y_al_apagar_la_escucha_se_cierra(
    monkeypatch: pytest.MonkeyPatch, require_test_database: Settings
) -> None:
    monkeypatch.setenv("MELORA_REALTIME_ENABLED", "true")
    app = create_app(require_test_database)
    cache = app.state.realtime.progress_cache
    job_id = uuid.uuid4()

    async with app.router.lifespan_context(app):

        async def wait_for_cache() -> None:
            # La conexión se abre en segundo plano: se publica hasta que llegue.
            while cache.get(job_id) is None:
                await _notify(require_test_database, _payload(job_id, 1))
                await asyncio.sleep(0.2)

        await asyncio.wait_for(wait_for_cache(), timeout=_DEADLINE_SECONDS)
        assert cache.get(job_id).bytes_done == 10  # type: ignore[union-attr]

    names = {task.get_name() for task in asyncio.all_tasks()}
    assert not names & {"realtime-listener", "realtime-queue-monitor"}

    # Parado el listener, un aviso posterior ya no llega.
    await _notify(require_test_database, _payload(job_id, 2))
    await asyncio.sleep(0.5)
    assert cache.get(job_id).seq == 1  # type: ignore[union-attr]


async def test_la_api_arranca_aunque_la_base_no_este(
    monkeypatch: pytest.MonkeyPatch, require_test_database: Settings
) -> None:
    import dataclasses

    monkeypatch.setenv("MELORA_REALTIME_ENABLED", "true")
    unreachable = dataclasses.replace(require_test_database, db_port=1)
    app = create_app(unreachable)

    async with asyncio.timeout(_DEADLINE_SECONDS):
        async with app.router.lifespan_context(app):
            await asyncio.sleep(0.3)

    names = {task.get_name() for task in asyncio.all_tasks()}
    assert not names & {"realtime-listener", "realtime-queue-monitor"}


async def test_en_las_pruebas_la_escucha_esta_desactivada_por_defecto(
    require_test_database: Settings,
) -> None:
    app = create_app(require_test_database)
    assert app.state.realtime.enabled is False
