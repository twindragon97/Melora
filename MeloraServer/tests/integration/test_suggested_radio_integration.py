"""Artist mix y radio sugerida (`origin='system'`) de punta a punta contra PostgreSQL.

Siembra seis artistas con grafo (Seed0..Seed4 con 5 similares, `NoGraph` con 2) y pesos separados por 100 para que
las escuchas locales no reordenen las semillas:

- `NoGraph` pesa más que todos pero tiene < 5 similares: no es semilla de nada.
- Artist mix: Seed0, Seed1, Seed2 (los tres de más peso con grafo).
- Candidatas a radio: Seed3 y Seed4 (las únicas que no son semilla de Artist mix).
"""

from __future__ import annotations

import uuid

from melora.personalization.generation_snapshot_store import PostgresGenerationSnapshotStore
from melora.personalization.profile_store import PostgresProfileStore
from tests.integration.test_generation_turn_e2e import (  # noqa: F401  (fixture autouse `_clean`)
    _clean,
    _items,
    _mixes,
    _Provider,
    _runner,
    _seed_user,
    _state,
)
from tests.integration.test_readiness_evaluator import E, e  # noqa: F401  (fixture `e`)

_WEIGHTS = {0: 1000, 1: 900, 2: 800, 3: 700, 4: 600}
_SYSTEM_RADIO = "SELECT * FROM mix WHERE user_id = :u AND kind = 'radio' AND origin = 'system'"


async def _seed(e: E, *, with_history: bool = True):  # noqa: F811
    guard = await _seed_user(e, seeds_count=5, similars_per_seed=8, tracks_per_artist=20)
    for n, weight in _WEIGHTS.items():
        await e.x(
            "UPDATE personalization_signal SET playcount = :p "
            "WHERE user_id = :u AND kind = 'top_artist' AND artist_key = :k",
            p=weight,
            u=guard.user_id,
            k=e.key(f"Seed{n}"),
        )
    no_graph = e.key("NoGraph")
    await e.put_signals(guard, [("top_artist", "overall", no_graph, "", 5000)])
    await e.graph(no_graph, similars=0, tags=0)
    for index in range(2):
        other = f"{no_graph} sim{index}"
        await e.graph(other, similars=0, tags=0)
        await e.x(
            "INSERT INTO graph_similar_artist (artist_key, similar_key, similar_name, match) VALUES (:k, :s, :s, 0.9)",
            k=no_graph,
            s=other,
        )
    if not with_history:
        await e.x(
            "INSERT INTO personalization_settings (user_id, use_listening_history) VALUES (:u, false)", u=guard.user_id
        )
    return guard


async def _listens(e: E, user_id, label: str, count: int) -> None:  # noqa: F811
    """`count` escuchas de hace un día, de `user_id`, a una pista del artista `label` (se crea si falta)."""
    artist_id = await e.artist(e.name(label))
    track_id = await e.track(artist_id, f"{label} escuchada")
    for index in range(count):
        await e.x(
            "INSERT INTO listen (id, user_id, client_listen_id, track_id, started_at, played_ms, duration_ms, "
            "context_kind) VALUES (:id, :u, :c, :t, now() - interval '1 day' - make_interval(mins => :m), "
            "200000, 200000, 'other')",
            id=uuid.uuid4(),
            u=user_id,
            c=uuid.uuid4(),
            t=track_id,
            m=index,
        )


async def _run_until_settled(e: E, runner, guard, *, turns: int = 30) -> None:  # noqa: F811
    for _ in range(turns):
        await e.x(
            "UPDATE mix_generation_state SET not_before = now() - interval '1 minute' WHERE user_id = :u",
            u=guard.user_id,
        )
        assert await runner.run_once() is True
        if (await _state(e, guard))["demand"] == "none":
            return
    raise AssertionError(f"la demanda no se agotó en {turns} turnos: {await _state(e, guard)}")


async def _system_radios(e: E, guard) -> list[dict]:  # noqa: F811
    return [dict(r) for r in await e.q(_SYSTEM_RADIO, u=guard.user_id)]


async def _regenerate(e: E, runner, guard) -> None:  # noqa: F811
    await e.x(
        "UPDATE mix_generation_state SET demand = 'regeneration', cycle_turns = 0, "
        "not_before = now() - interval '1 minute' WHERE user_id = :u",
        u=guard.user_id,
    )
    await _run_until_settled_regeneration(e, runner, guard)


async def _run_until_settled_regeneration(e: E, runner, guard) -> None:  # noqa: F811
    for _ in range(30):
        assert await runner.run_once() is True
        if (await _state(e, guard))["demand"] == "none":
            return
        await e.x(
            "UPDATE mix_generation_state SET not_before = now() - interval '1 minute' WHERE user_id = :u",
            u=guard.user_id,
        )
    raise AssertionError(f"la regeneración no se agotó: {await _state(e, guard)}")


async def test_artist_mix_tres_con_titulo_orden_por_peso_sin_repetir_y_salta_la_semilla_sin_grafo(e: E) -> None:  # noqa: F811
    guard = await _seed(e)
    runner = _runner(e, _Provider())

    await _run_until_settled(e, runner, guard)

    artist = sorted((m for m in await _mixes(e, guard) if m["kind"] == "artist"), key=lambda m: m["display_order"])
    assert artist, ([(m["kind"], m["title"]) for m in await _mixes(e, guard)], await _state(e, guard))
    assert [m["title"].lower() for m in artist] == [f"seed{n} {e.tag} mix" for n in (0, 1, 2)]
    assert [m["display_order"] for m in artist] == [0, 1, 2]
    assert {m["seed_kind"] for m in artist} == {"artist"}
    keys = [m["seed_key"] for m in artist]
    assert keys == [e.key(f"Seed{n}") for n in (0, 1, 2)]
    assert len(set(keys)) == 3
    assert e.key("NoGraph") not in keys, "la semilla sin grafo (< 5 similares) se debía saltar"
    for mix in artist:
        assert len(await _items(e, mix)) >= 12


async def test_radio_sugerida_es_una_de_un_artista_que_no_es_semilla_de_artist_mix(e: E) -> None:  # noqa: F811
    guard = await _seed(e)
    # Seed0 es el más escuchado pero es semilla de Artist mix: no puede ser la radio. Seed3 gana a Seed4.
    await _listens(e, guard.user_id, "Seed0", 10)
    await _listens(e, guard.user_id, "Seed3", 3)
    await _listens(e, guard.user_id, "Seed4", 2)
    runner = _runner(e, _Provider())

    await _run_until_settled(e, runner, guard)

    radios = await _system_radios(e, guard)
    assert len(radios) == 1, radios
    radio = radios[0]
    assert radio["seed_key"] == e.key("Seed3")
    assert radio["seed_kind"] == "artist"
    assert radio["title"].lower() == f"seed3 {e.tag} radio"
    assert len(await _items(e, radio)) >= 12
    artist_keys = {m["seed_key"] for m in await _mixes(e, guard) if m["kind"] == "artist"}
    assert radio["seed_key"] not in artist_keys
    assert e.key("Seed0") in artist_keys


async def test_la_radio_vigente_conserva_semilla_e_id_aunque_otro_artista_pase_a_ser_el_mas_escuchado(e: E) -> None:  # noqa: F811
    guard = await _seed(e)
    await _listens(e, guard.user_id, "Seed3", 3)
    await _listens(e, guard.user_id, "Seed4", 2)
    runner = _runner(e, _Provider())
    await _run_until_settled(e, runner, guard)
    (first,) = await _system_radios(e, guard)
    assert first["seed_key"] == e.key("Seed3")

    await _listens(e, guard.user_id, "Seed4", 20)  # ahora Seed4 es el más escuchado, pero la radio no ha vencido
    await _regenerate(e, runner, guard)
    await _regenerate(e, runner, guard)

    (after,) = await _system_radios(e, guard)
    assert (after["id"], after["seed_key"]) == (first["id"], first["seed_key"])


async def test_al_vencer_la_siguiente_radio_es_otra_semilla_en_fila_nueva_y_la_vieja_se_borra(e: E) -> None:  # noqa: F811
    guard = await _seed(e)
    await _listens(e, guard.user_id, "Seed3", 3)  # sigue siendo la más escuchada: sólo `previous` la aparta
    await _listens(e, guard.user_id, "Seed4", 2)
    runner = _runner(e, _Provider())
    await _run_until_settled(e, runner, guard)
    (first,) = await _system_radios(e, guard)
    assert first["seed_key"] == e.key("Seed3")

    # Caso real: con este grafo pequeño la radio se queda a medias (is_filling sigue verdadero) y solo se vence a mano.
    # Una radio a medias pero vencida debe rotar igual (radio_seed_state mira solo next_due_at).
    await e.x(
        "UPDATE mix SET next_due_at = now() - interval '1 minute' "
        "WHERE user_id = :u AND kind = 'radio' AND origin = 'system'",
        u=guard.user_id,
    )
    await _regenerate(e, runner, guard)

    (second,) = await _system_radios(e, guard)
    assert second["seed_key"] == e.key("Seed4")
    assert second["id"] != first["id"]
    gone = await e.q("SELECT id FROM mix WHERE id = :i", i=first["id"])
    assert gone == [], "la radio vencida con otra semilla debía borrarse (remove_departed_seeded)"


async def test_con_el_interruptor_apagado_se_ignora_listen_y_se_usa_la_senal_recent(e: E) -> None:  # noqa: F811
    guard = await _seed(e, with_history=False)
    await _listens(e, guard.user_id, "Seed3", 30)  # local: ignorado
    await e.put_signals(guard, [("recent_artist", "", e.key("Seed4"), "", 5)])
    runner = _runner(e, _Provider())

    await _run_until_settled(e, runner, guard)

    (radio,) = await _system_radios(e, guard)
    assert radio["seed_key"] == e.key("Seed4")


async def test_las_escuchas_de_otro_usuario_no_cuentan_para_la_radio(e: E) -> None:  # noqa: F811
    guard = await _seed(e)
    other = await e.user()
    await _listens(e, guard.user_id, "Seed3", 1)
    await _listens(e, other.user_id, "Seed4", 50)

    profile = await PostgresProfileStore(e.worker).load_profile(guard.user_id)
    snapshot = await PostgresGenerationSnapshotStore(e.worker, lastfm_key_configured=True).load(guard.user_id, profile, use_listening_history=True)
    assert snapshot.radio_recent_plays == {e.key("Seed3"): 1}

    runner = _runner(e, _Provider())
    await _run_until_settled(e, runner, guard)
    (radio,) = await _system_radios(e, guard)
    assert radio["seed_key"] == e.key("Seed3")


async def test_un_artist_mix_vencido_cuya_semilla_salio_de_la_seleccion_se_borra(e: E) -> None:  # noqa: F811
    guard = await _seed(e)
    runner = _runner(e, _Provider())
    await _run_until_settled(e, runner, guard)
    artist = {m["seed_key"]: m for m in await _mixes(e, guard) if m["kind"] == "artist"}
    assert e.key("Seed2") in artist
    # Seed3 pasa a pesar más que Seed2: Seed2 sale del tope de 3 y su mix vence.
    await e.x(
        "UPDATE personalization_signal SET playcount = 5000 "
        "WHERE user_id = :u AND kind = 'top_artist' AND artist_key = :k",
        u=guard.user_id,
        k=e.key("Seed3"),
    )
    await e.x("UPDATE mix SET next_due_at = now() - interval '1 minute' WHERE id = :i", i=artist[e.key("Seed2")]["id"])

    await _regenerate(e, runner, guard)

    assert await e.q("SELECT id FROM mix WHERE id = :i", i=artist[e.key("Seed2")]["id"]) == []
    assert await e.q("SELECT id FROM mix WHERE id = :i", i=artist[e.key("Seed0")]["id"])


async def test_un_artist_mix_vencido_con_la_cache_de_su_semilla_vaciada_no_se_borra(e: E) -> None:  # noqa: F811
    guard = await _seed(e)
    runner = _runner(e, _Provider())
    await _run_until_settled(e, runner, guard)
    artist = {m["seed_key"]: m for m in await _mixes(e, guard) if m["kind"] == "artist"}
    seed2 = e.key("Seed2")
    assert seed2 in artist
    # Caché vencida o Last.fm caído: el grafo de Seed2 no está. La semilla sigue en el perfil, así que no se sabe
    # si dejó de bastar y su mix vencido se conserva (R-sG3).
    await e.x("DELETE FROM graph_similar_artist WHERE artist_key = :k", k=seed2)
    await e.x("UPDATE graph_artist SET similar_status = NULL WHERE artist_key = :k", k=seed2)
    await e.x("UPDATE mix SET next_due_at = now() - interval '1 minute' WHERE id = :i", i=artist[seed2]["id"])

    await _regenerate(e, runner, guard)

    assert await e.q("SELECT id FROM mix WHERE id = :i", i=artist[seed2]["id"]), "sin grafo leído no se borra"
