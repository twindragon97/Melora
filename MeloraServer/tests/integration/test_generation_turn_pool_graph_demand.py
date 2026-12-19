"""El turno de generación pide a ListenBrainz el grafo de los vecinos del pool, sin usuario."""

from __future__ import annotations

import uuid

from tests.integration.test_generation_turn_e2e import (  # noqa: F401  (`_clean` es autouse)
    _clean,
    _Provider,
    _runner,
    _seed_user,
)
from tests.integration.test_readiness_evaluator import E, e  # noqa: F401  (fixture `e`)
from melora.personalization.graph_demand_store import PostgresGraphDemandStore


def _with_demand(e: E, runner):  # noqa: F811
    runner._graph_demand_store = PostgresGraphDemandStore(e.worker)
    return runner


async def _teach_mbid(e: E, parent: str, neighbour: str, mbid: str) -> None:  # noqa: F811
    await e.x(
        "INSERT INTO graph_artist (provider, artist_key, artist_name, normalizer_version) "
        "VALUES ('listenbrainz', :p, :p, 1) ON CONFLICT (provider, artist_key) DO NOTHING",
        p=parent,
    )
    await e.x(
        "INSERT INTO graph_similar_artist (provider, artist_key, similar_key, similar_name, match, "
        "similar_external_id) VALUES ('listenbrainz', :p, :s, :s, 0.5, :m)",
        p=parent,
        s=neighbour,
        m=mbid,
    )


async def _lb_rows(e: E, key: str) -> list[dict]:  # noqa: F811
    rows = await e.q(
        "SELECT external_id, similar_status, last_used_at >= date_trunc('day', now()) AS used_today "
        "FROM graph_artist WHERE provider = 'listenbrainz' AND artist_key = :k",
        k=key,
    )
    return [dict(row) for row in rows]


async def test_el_turno_deja_pendientes_y_usados_hoy_a_los_vecinos_del_pool(e: E) -> None:  # noqa: F811
    await e.x("DELETE FROM mix_generation_state")
    guard = await _seed_user(e)
    seed = e.key("Seed0")
    fresh, existing = f"{seed} sim0", f"{seed} sim1"
    fresh_mbid, existing_mbid = str(uuid.uuid4()), str(uuid.uuid4())
    await _teach_mbid(e, seed, fresh, fresh_mbid)
    await _teach_mbid(e, seed, existing, existing_mbid)
    await e.x(
        "INSERT INTO graph_artist (provider, artist_key, artist_name, normalizer_version, external_id, "
        "similar_status, last_used_at) VALUES ('listenbrainz', :k, :k, 1, :m, 'ok', now() - interval '60 days')",
        k=existing,
        m=existing_mbid,
    )
    runner = _with_demand(e, _runner(e, _Provider()))

    await e.x("UPDATE mix_generation_state SET not_before = now() - interval '1 minute' WHERE user_id = :u", u=guard.user_id)
    assert await runner.run_once() is True

    created = await _lb_rows(e, fresh)
    assert len(created) == 1
    assert created[0]["external_id"] == fresh_mbid
    assert created[0]["similar_status"] is None
    assert created[0]["used_today"] is True
    touched = await _lb_rows(e, existing)
    assert touched[0]["similar_status"] == "ok"  # sólo cambia `last_used_at`
    assert touched[0]["used_today"] is True
    await e.x("DELETE FROM graph_similar_artist WHERE provider = 'listenbrainz' AND artist_key = :k", k=seed)
    await e.x("DELETE FROM graph_artist WHERE provider = 'listenbrainz' AND artist_key = ANY(:k)", k=[seed, fresh, existing])
