"""Barrido de readiness del worker contra PostgreSQL real: usuarios que nunca vincularon Last.fm."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

from melora.lastfm.readiness_publish import publish_state
from melora.lastfm.signal_store import LinkGuard
from melora.worker.readiness_sweep import FAILURE_BACKOFF, ReadinessSweep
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


async def test_una_fila_de_lastfm_sin_responder_no_deja_al_usuario_en_quince_minutos_tras_el_barrido(e: E) -> None:
    g = await e.rdy()
    key = e.key("LastfmMuda")
    await e.top(g, key, 20)
    await e.graph(key, similars=0, tags=0, similar_status=None, tags_status=None)

    row = await sweep_until_evaluated(e, g)

    assert row["engine_state"] == "insufficient"
    assert row["next_eval_at"] == NOW + timedelta(hours=6)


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


async def test_los_que_siempre_fallan_se_aplazan_y_no_monopolizan_las_pasadas(e: E) -> None:
    batch = 2
    broken = [await unlinked_without_row(e) for _ in range(batch)]
    healthy = await unlinked_without_row(e)
    broken_ids = {guard.user_id for guard in broken}

    class FailsForBroken:
        async def evaluate_if_due(self, user_id, now, **kwargs):
            if user_id in broken_ids:
                raise RuntimeError("roto a propósito")
            return await e.ev.evaluate_if_due(user_id, now, **kwargs)

    sweep = ReadinessSweep(e.worker, FailsForBroken(), batch=batch, clock=lambda: NOW)  # type: ignore[arg-type]
    for _ in range(MAX_PASSES):
        await sweep.run_pass()
        rows = [await e.row(guard) for guard in (healthy, *broken)]
        if rows[0]["evaluated_at"] is not None and all(row["next_eval_at"] > NOW for row in rows[1:]):
            break

    assert (await e.row(healthy))["evaluated_at"] == NOW
    for guard in broken:
        assert (await e.row(guard))["next_eval_at"] == NOW + FAILURE_BACKOFF

    # Un lote lleno sólo de fallos no pide repetir sin esperar: queda un único vencido y falla.
    await e.x("UPDATE personalization_readiness SET next_eval_at = :n", n=NOW + FAILURE_BACKOFF * 3)
    await e.x("UPDATE personalization_readiness SET next_eval_at = :n WHERE user_id = :u", n=NOW, u=broken[0].user_id)
    only_broken = ReadinessSweep(e.worker, FailsForBroken(), batch=1, clock=lambda: NOW + FAILURE_BACKOFF)  # type: ignore[arg-type]
    assert await only_broken.run_pass() is False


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
        # Hasta que también se haya intentado (y aplazado) al roto: el orden entre ambos es arbitrario.
        if row and row["evaluated_at"] is not None and (await e.row(g))["next_eval_at"] > NOW:
            break

    assert (await e.row(other))["evaluated_at"] == NOW
    assert (await e.row(g))["evaluated_at"] is None
    assert any("readiness.sweep_failed" in record.getMessage() for record in caplog.records)


async def listener_evaluated_at_now(
    e: E,
    *,
    engine: str = "insufficient",
    next_eval_in: timedelta = timedelta(hours=6),
    listen_after: timedelta | None = timedelta(minutes=2),
    use_history: bool | None = None,
) -> LinkGuard:
    """Evaluado en `NOW`, con la próxima evaluación lejos y (si se pide) una escucha iniciada `listen_after` después."""
    g = await e.rdy(engine=engine, evaluated_at=NOW)
    await e.x("UPDATE personalization_readiness SET next_eval_at = :n WHERE user_id = :u", n=NOW + next_eval_in, u=g.user_id)
    if use_history is not None:
        await e.x(
            "INSERT INTO personalization_settings (user_id, use_listening_history) VALUES (:u, :h)",
            u=g.user_id,
            h=use_history,
        )
    if listen_after is not None:
        artist = await e.artist(e.name("Escucha"))
        e.cache_keys.append(e.key("Escucha"))
        await e.listens(g, await e.track(artist, "Uno"), 1)
        await e.x("UPDATE listen SET started_at = :r WHERE user_id = :u", r=NOW + listen_after, u=g.user_id)
    return g


async def one_pass_at(e: E, clock_now: datetime) -> None:
    await ReadinessSweep(e.worker, e.ev, clock=lambda: clock_now).run_pass()


async def test_una_escucha_nueva_adelanta_la_evaluacion_de_quien_sigue_insufficient(e: E) -> None:
    g = await listener_evaluated_at_now(e)

    await one_pass_at(e, NOW + timedelta(minutes=5))
    assert (await e.row(g))["next_eval_at"] == NOW + timedelta(hours=6), "dentro de los 15 minutos no se adelanta"

    later = NOW + timedelta(minutes=16)
    sweep = ReadinessSweep(e.worker, e.ev, clock=lambda: later)
    for _ in range(MAX_PASSES):
        await sweep.run_pass()
        if (await e.row(g))["evaluated_at"] != NOW:
            break

    assert (await e.row(g))["evaluated_at"] == later


async def evaluated_after_passes(e: E, g: LinkGuard, clock_now: datetime) -> bool:
    """Pasadas hasta que se evalúa a `g` (otros usuarios vencidos pueden ir delante); `False` si no llega a evaluarse."""
    sweep = ReadinessSweep(e.worker, e.ev, clock=lambda: clock_now)
    for _ in range(MAX_PASSES):
        await sweep.run_pass()
        if (await e.row(g))["evaluated_at"] != NOW:
            return True
        if (await e.row(g))["next_eval_at"] > clock_now:
            return False
    return False


async def test_una_escucha_nueva_adelanta_a_un_motor_warming(e: E) -> None:
    g = await listener_evaluated_at_now(e, engine="warming")

    assert await evaluated_after_passes(e, g, NOW + timedelta(minutes=16))


async def test_un_motor_warming_no_se_adelanta_dentro_de_los_quince_minutos(e: E) -> None:
    g = await listener_evaluated_at_now(e, engine="warming")

    await one_pass_at(e, NOW + timedelta(minutes=5))

    assert (await e.row(g))["next_eval_at"] == NOW + timedelta(hours=6)


async def test_un_motor_warming_sin_escucha_posterior_no_se_adelanta(e: E) -> None:
    g = await listener_evaluated_at_now(e, engine="warming", listen_after=timedelta(minutes=-2))

    await one_pass_at(e, NOW + timedelta(minutes=16))

    assert (await e.row(g))["next_eval_at"] == NOW + timedelta(hours=6)


async def test_un_motor_ready_con_escucha_nueva_no_se_adelanta(e: E) -> None:
    g = await listener_evaluated_at_now(e, engine="ready")

    await one_pass_at(e, NOW + timedelta(minutes=16))

    assert (await e.row(g))["next_eval_at"] == NOW + timedelta(hours=6)


async def test_un_warming_con_una_bajada_a_medias_no_se_adelanta_para_no_acelerarla(e: E) -> None:
    g = await listener_evaluated_at_now(e, engine="warming")
    await e.x("UPDATE personalization_readiness SET below_threshold_evals = 1 WHERE user_id = :u", u=g.user_id)

    await one_pass_at(e, NOW + timedelta(minutes=16))

    row = await e.row(g)
    assert (row["next_eval_at"], row["below_threshold_evals"]) == (NOW + timedelta(hours=6), 1)


async def test_sin_escucha_posterior_a_la_evaluacion_no_se_adelanta(e: E) -> None:
    g = await listener_evaluated_at_now(e, listen_after=timedelta(minutes=-2))

    await one_pass_at(e, NOW + timedelta(minutes=16))

    assert (await e.row(g))["next_eval_at"] == NOW + timedelta(hours=6)


async def test_un_aplazo_por_fallo_no_se_adelanta_con_una_escucha_nueva(e: E) -> None:
    deferred = NOW + timedelta(minutes=16) + FAILURE_BACKOFF
    g = await listener_evaluated_at_now(e, next_eval_in=deferred - NOW)

    await one_pass_at(e, NOW + timedelta(minutes=16))

    assert (await e.row(g))["next_eval_at"] == deferred


async def test_sin_usar_el_historial_una_escucha_nueva_no_adelanta(e: E) -> None:
    g = await listener_evaluated_at_now(e, use_history=False)

    await one_pass_at(e, NOW + timedelta(minutes=16))

    assert (await e.row(g))["next_eval_at"] == NOW + timedelta(hours=6)
