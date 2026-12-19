"""Barrido de readiness del worker contra PostgreSQL real: usuarios que nunca vincularon Last.fm."""

from __future__ import annotations

import logging

from melora.lastfm.readiness_publish import publish_state
from melora.lastfm.signal_store import LinkGuard
from melora.worker.readiness_sweep import ReadinessSweep
from tests.integration.test_readiness_evaluator import NOW, E, e  # noqa: F401  (fixture `e`)

MAX_PASSES = 200


async def unlinked_without_row(e: E) -> LinkGuard:
    """Un usuario sin `lastfm_link` y sin fila de readiness: justo el que el lector de señales no conoce."""
    guard = await e.rdy(with_row=False)
    await e.x("DELETE FROM lastfm_link WHERE user_id = :u", u=guard.user_id)
    return guard


async def sweep_until_evaluated(e: E, guard: LinkGuard) -> dict:
    """Pasadas hasta que le toca a `guard`: la base compartida puede tener a otros usuarios vencidos delante."""
    sweep = ReadinessSweep(e.worker, e.ev, clock=lambda: NOW)
    for _ in range(MAX_PASSES):
        await sweep.run_pass()
        row = await e.row(guard)
        if row and row["evaluated_at"] is not None:
            return row
    return await e.row(guard)


async def test_el_barrido_crea_la_fila_y_evalua_a_quien_nunca_vinculo(e: E) -> None:
    g = await unlinked_without_row(e)
    artist = await e.artist(e.name("Local"))
    e.cache_keys.append(e.key("Local"))
    await e.listens(g, await e.track(artist, "Uno"), 7)
    assert await e.count("lastfm_link", g) == 0
    assert await e.count("personalization_readiness", g) == 0

    row = await sweep_until_evaluated(e, g)

    assert row, "el barrido crea la fila de quien no la tiene"
    assert row["evaluated_at"] == NOW
    assert row["reason_code"] == "insufficient_signals"


async def test_sin_vinculo_el_barrido_inicial_no_espera_a_last_fm(e: E) -> None:
    g = await unlinked_without_row(e)

    row = await sweep_until_evaluated(e, g)

    assert row["initial_sweep_done_at"] is not None


async def test_con_vinculo_y_sin_lecturas_el_barrido_inicial_sigue_pendiente(e: E) -> None:
    g = await e.rdy()

    await e.ev.evaluate(g.user_id, NOW)

    assert (await e.row(g))["initial_sweep_done_at"] is None


async def test_sin_vinculo_se_publica_el_estado_del_motor(e: E) -> None:
    g = await e.rdy(engine="warming", with_row=True)
    await e.x("DELETE FROM lastfm_link WHERE user_id = :u", u=g.user_id)

    async with e.worker.begin() as connection:
        pair = await publish_state(connection, g.user_id)

    assert pair == ("warming", "warming")
    assert (await e.row(g))["published_state"] == "warming"


async def test_con_el_vinculo_en_auth_error_se_conserva_lo_publicado(e: E) -> None:
    g = await e.rdy(status="auth_error", engine="warming")

    async with e.worker.begin() as connection:
        pair = await publish_state(connection, g.user_id)

    assert pair is None
    assert (await e.row(g))["published_state"] == "insufficient"


async def test_un_usuario_que_falla_no_deja_sin_evaluar_al_resto(e: E, caplog) -> None:
    g = await unlinked_without_row(e)

    class FailsForOne:
        def __init__(self, inner, broken) -> None:
            self._inner = inner
            self._broken = broken

        async def evaluate_if_due(self, user_id, now, **kwargs):
            if user_id == self._broken:
                raise RuntimeError("roto a propósito")
            return await self._inner.evaluate_if_due(user_id, now, **kwargs)

    other = await unlinked_without_row(e)
    sweep = ReadinessSweep(e.worker, FailsForOne(e.ev, g.user_id), clock=lambda: NOW)  # type: ignore[arg-type]
    caplog.set_level(logging.ERROR)
    for _ in range(MAX_PASSES):
        await sweep.run_pass()
        row = await e.row(other)
        if row and row["evaluated_at"] is not None:
            break

    assert (await e.row(other))["evaluated_at"] == NOW
    assert (await e.row(g))["evaluated_at"] is None
    assert any("readiness.sweep_failed" in record.getMessage() for record in caplog.records)
