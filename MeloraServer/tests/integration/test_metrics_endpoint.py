"""Las métricas del `api` con la base real: el refresco lee `acquisition_job` con el rol `melora_app`.

La app se levanta con su `lifespan` real y un `ApiMetrics`; el puerto de métricas es el real
(`start_metrics_server` en un puerto libre) y se raspa con `urllib`. Se siembra con el rol propietario.
"""

from __future__ import annotations

import asyncio
import socket
import urllib.request
import uuid
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import text

from melora.acquisition.models import JobState
from melora.interfaces.http.app import create_app
from melora.observability.metrics import ApiMetrics, start_metrics_server
from tests.integration.seed_playback import insertar_pista, vaciar_catalogo
from tests.integration.test_me_password_end_to_end import (  # noqa: F401  (fixture: pytest la resuelve por nombre)
    _Env,
    env,
)
from tests.support.subject_digest import TEST_KEYRING

_WAIT_SECONDS = 10.0
_SCRAPE_TIMEOUT_SECONDS = 5.0
_REFRESH_TASK_NAME = "metrics-refresh"
_SEEDED_FAILED_CLASS = "rate_limited"
_SEEDED = {"failed": 2, "queued": 1, "requested": 3}


@pytest.fixture(autouse=True)
async def _clean(env: _Env) -> AsyncIterator[None]:
    await vaciar_catalogo(env.settings)
    yield
    await vaciar_catalogo(env.settings)


async def _seed_job(env: _Env, state: str) -> None:
    job_id = uuid.uuid4()
    terminal_at = datetime.now(UTC) if state == "failed" else None
    failure_class = _SEEDED_FAILED_CLASS if state == "failed" else None
    async with env.owner_engine.begin() as connection:
        track_id = await insertar_pista(connection)
        await connection.execute(
            text(
                "INSERT INTO acquisition_job (id, track_id, variant_key, state, failure_class, "
                "created_at, first_eligible_at, terminal_at) "
                "VALUES (:id, :t, :v, :s, :fc, now(), now(), :term)"
            ),
            {
                "id": job_id,
                "t": track_id,
                "v": f"v{job_id.hex}",
                "s": state,
                "fc": failure_class,
                "term": terminal_at,
            },
        )


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


async def _scrape(port: int) -> dict[str, float]:
    """Raspa el puerto en un hilo (el bucle de la prueba no puede bloquearse) y devuelve `serie -> valor`."""

    def fetch() -> str:
        url = f"http://127.0.0.1:{port}/metrics"
        with urllib.request.urlopen(url, timeout=_SCRAPE_TIMEOUT_SECONDS) as response:
            return response.read().decode("utf-8")

    body = await asyncio.to_thread(fetch)
    series: dict[str, float] = {}
    for line in body.splitlines():
        if line and not line.startswith("#"):
            name, _, value = line.rpartition(" ")
            series[name] = float(value)
    return series


def _refresh_tasks() -> list[asyncio.Task[None]]:
    return [task for task in asyncio.all_tasks() if task.get_name() == _REFRESH_TASK_NAME and not task.done()]


async def test_el_refresco_cuenta_los_jobs_sembrados_con_el_rol_de_la_aplicacion(
    env: _Env, tmp_path: Path
) -> None:
    for state, count in _SEEDED.items():
        for _ in range(count):
            await _seed_job(env, state)

    # La raíz de copias tiene que existir (vacía): sin ella la lectura de la última copia falla y el
    # refresco no se da por bueno.
    backup_root = tmp_path / "backups"
    backup_root.mkdir()
    settings = replace(env.settings, backup_dir=str(backup_root))
    metrics = ApiMetrics(version="integration")
    app = create_app(settings=settings, keyring=TEST_KEYRING, metrics=metrics)
    port = _free_port()
    server = start_metrics_server(metrics, host="127.0.0.1", port=port)
    try:
        async with app.router.lifespan_context(app):
            await app.state.metrics_refresher.refresh_once()
            series = await _scrape(port)
    finally:
        server.stop()

    for state in JobState:
        expected = _SEEDED.get(state.value, 0)
        assert series[f'melora_download_jobs{{state="{state.value}"}}'] == expected, state.value
    assert series["melora_metrics_refresh_success_timestamp_seconds"] > 0


async def test_al_parar_la_app_la_tarea_del_refresco_termina(env: _Env) -> None:
    metrics = ApiMetrics(version="integration")
    app = create_app(settings=env.settings, keyring=TEST_KEYRING, metrics=metrics)
    async with app.router.lifespan_context(app):
        assert len(_refresh_tasks()) == 1, "con métricas, el lifespan arranca la tarea"
    assert _refresh_tasks() == []


async def test_sin_metricas_no_hay_refresco_ni_puerto(env: _Env) -> None:
    port = _free_port()
    app = create_app(settings=env.settings, keyring=TEST_KEYRING)
    async with app.router.lifespan_context(app):
        assert app.state.metrics_refresher is None
        assert _refresh_tasks() == []
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.settimeout(1.0)
            assert probe.connect_ex(("127.0.0.1", port)) != 0, "nadie escucha el puerto de métricas"
