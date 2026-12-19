"""Mixes, recomendaciones y radio para un usuario sin `lastfm_link`.

Siembra a mano la fila de readiness (su creación automática es de otra pieza) y recorre la cadena entera: el
evaluador lo deja `ready`, un turno de generación reclamado con clave `None` publica mixes, el turno guarda las
Quick picks y la radio a petición no devuelve 409.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from tests.integration.test_generation_state_store import candidate
from tests.integration.test_generation_turn_e2e import (  # noqa: F401  (`_clean` es autouse)
    _clean,
    _mixes,
    _Provider,
    _runner,
    _seed_user,
    _state,
    _until_mix,
)
from tests.integration.test_readiness_evaluator import NOW, E, e, rdy_unlinked  # noqa: F401  (fixture `e`)
from tests.integration.test_artwork_ingest import app_engine, owner_engine, server  # noqa: F401
from tests.integration.test_artwork_route import _clean_catalog, make_client  # noqa: F401
from tests.integration.test_media_audio_endpoint import _cuenta_y_sesion
from tests.integration.test_radio_request_route import _artist, _demand, _post, _radios_of, _run
from tests.integration.test_radio_request_route import _state as _radio_state


async def _drop_link(e: E, guard) -> None:  # noqa: F811
    await e.x("DELETE FROM lastfm_link WHERE user_id = :u", u=guard.user_id)
    assert await e.count("lastfm_link", guard) == 0


async def test_el_evaluador_deja_ready_a_un_usuario_sin_vinculo_con_historial(e: E) -> None:  # noqa: F811
    guard = await rdy_unlinked(e)
    await e.full_account(guard)

    result = await e.ev.evaluate(guard.user_id, NOW)

    assert result is not None and result.engine_state == "ready"
    assert await e.count("lastfm_link", guard) == 0
    assert (await e.row(guard))["engine_state"] == "ready"


async def test_un_turno_sin_vinculo_publica_mixes_y_guarda_las_quick_picks(e: E) -> None:  # noqa: F811
    await e.x("DELETE FROM mix_generation_state")  # la base es compartida: ningún estado ajeno puede ser reclamado antes
    guard = await _seed_user(e)
    await _drop_link(e, guard)
    runner = _runner(e, _Provider(), with_recommendations=True)

    await _until_mix(e, runner, guard)

    mixes = await _mixes(e, guard)
    assert any(mix["kind"] == "daily" for mix in mixes)
    assert (await _state(e, guard))["last_outcome"] == "published"
    picks = await e.q(
        "SELECT track_id FROM recommendation_item WHERE user_id = :u AND surface = 'quick_picks'", u=guard.user_id
    )
    assert len(picks) >= 4


async def test_la_radio_a_peticion_sin_vinculo_no_da_409(  # noqa: F811
    make_client, test_db_env, owner_engine
) -> None:
    client = make_client()
    header, user, _ = await _cuenta_y_sesion(client, test_db_env)
    await _radio_state(owner_engine, user, "none")
    assert await _run(owner_engine, "SELECT 1 FROM lastfm_link WHERE user_id = :u", u=user) == []

    response = await _post(client, header, "artist", await _artist(owner_engine, "Rose Tattoo"))

    assert response.status_code == 202, response.text
    assert len(await _radios_of(owner_engine, user)) == 1
    assert (await _demand(owner_engine, user)).demand == "filling"


async def test_el_reclamo_entrega_al_usuario_sin_vinculo_con_clave_none(e: E) -> None:  # noqa: F811
    from melora.personalization.generation_state_store import PostgresGenerationStateStore

    await e.x("DELETE FROM mix_generation_state")
    user_id = await candidate(e, not_before=datetime.now(timezone.utc) - timedelta(minutes=1))
    await e.x("DELETE FROM lastfm_link WHERE user_id = :u", u=user_id)

    turn = await PostgresGenerationStateStore(e.worker).claim_next()

    assert turn is not None and (turn.user_id, turn.username_key) == (user_id, None)
