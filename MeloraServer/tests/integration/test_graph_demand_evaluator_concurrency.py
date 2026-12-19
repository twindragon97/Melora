"""La demanda del pool y el evaluador de readiness cruzan claves de `graph_artist` sin interbloquearse.

Coreografía con una conexión que retiene la fila de Last.fm de la clave: el evaluador se queda esperándola, la
demanda llega después y también espera. Al soltar, quien tome las filas en otro orden que el otro se cruza (40P01).
"""

from __future__ import annotations

import asyncio
import uuid

from sqlalchemy import text

from melora.catalog.normalization import normalize_name
from melora.personalization.graph_demand_store import PostgresGraphDemandStore
from tests.integration.test_readiness_evaluator import (  # noqa: F401  (fixture `e`)
    NOW,
    OLD,
    E,
    _artist_with_mbid,
    e,
)

_WAITERS = (
    "SELECT count(*) AS waiting FROM pg_stat_activity WHERE datname = current_database() "
    "AND pg_backend_pid() <> pid AND cardinality(pg_blocking_pids(pid)) > 0"
)


async def _wait_for_waiters(e: E, expected: int) -> None:  # noqa: F811
    """Espera a que `expected` sesiones de la base estén bloqueadas (la segunda espera a la primera de la cola)."""
    waiting = 0
    for _ in range(100):
        waiting = (await e.q(_WAITERS))[0]["waiting"]
        if waiting >= expected:
            return
        await asyncio.sleep(0.1)
    raise AssertionError(f"sólo {waiting} transacciones esperan al bloqueo; se esperaban {expected}")


async def test_la_demanda_del_pool_y_el_evaluador_sobre_la_misma_clave_no_se_interbloquean(e: E) -> None:  # noqa: F811
    g = await e.rdy()
    name = e.name("Cruce")
    key = normalize_name(name)
    mbid = str(uuid.uuid4())
    await _artist_with_mbid(e, name, mbid)
    e.cache_keys.append(key)
    # Las dos filas de la clave, obsoletas, con la de Last.fm primero en el orden físico.
    for provider, external_id in (("lastfm", None), ("listenbrainz", mbid)):
        await e.x(
            "INSERT INTO graph_artist (provider, artist_key, artist_name, normalizer_version, external_id, "
            "last_used_at) VALUES (:p, :k, :k, 1, :m, :old)",
            p=provider,
            k=key,
            m=external_id,
            old=OLD,
        )
    await e.top(g, key, 100)

    demand = PostgresGraphDemandStore(e.worker)
    async with e.owner.connect() as blocker:
        await blocker.execute(
            text("SELECT 1 FROM graph_artist WHERE provider = 'lastfm' AND artist_key = :k FOR UPDATE"), {"k": key}
        )
        evaluation = asyncio.create_task(e.ev.evaluate(g.user_id, NOW))
        await _wait_for_waiters(e, 1)
        requested = asyncio.create_task(demand.request_neighbours([(key, name)], now=NOW))
        await _wait_for_waiters(e, 2)
        await blocker.rollback()

    results = await asyncio.wait_for(asyncio.gather(evaluation, requested, return_exceptions=True), timeout=30)

    assert not [result for result in results if isinstance(result, BaseException)], results
    assert results[1] == 1
    row = (await e.q("SELECT evaluated_at FROM personalization_readiness WHERE user_id = :u", u=g.user_id))[0]
    assert row["evaluated_at"] is not None
