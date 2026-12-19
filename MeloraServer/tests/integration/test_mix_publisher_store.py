"""`PostgresMixPublisherStore` contra PostgreSQL real. Rol del worker; el propietario siembra."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text

from melora.personalization import mix_publisher_store
from melora.personalization.batch_plan import DAILY, DEEP_CUTS, DISCOVERY
from melora.personalization.generation_state_store import TurnGuard
from melora.personalization.mix_publisher_store import PostgresMixPublisherStore
from tests.integration.test_readiness_evaluator import E, e  # noqa: F401  (fixture `e`)
from tests.integration.turn_state_fixture import with_turn_state  # noqa: F401  (fixture autouse)


async def tracks(e: E, count: int) -> list[uuid.UUID]:
    # Un artista por pista: `append` aplica el tope por artista y con uno solo recortaría estas listas.
    return [await e.track(await e.artist(e.name(f"Band {n}")), f"Song {n}") for n in range(count)]


async def tracks_of_one_artist(e: E, label: str, count: int) -> list[uuid.UUID]:
    artist = await e.artist(e.name(label))
    return [await e.track(artist, f"{label} song {n}") for n in range(count)]


async def mix_row(e: E, mix_id: uuid.UUID) -> dict:
    return (await e.q("SELECT * FROM mix WHERE id = :m", m=mix_id))[0]


async def items(e: E, mix_id: uuid.UUID, generation: int) -> list[uuid.UUID]:
    rows = await e.q(
        "SELECT track_id FROM mix_item WHERE mix_id = :m AND generation = :g ORDER BY position", m=mix_id, g=generation
    )
    return [row["track_id"] for row in rows]


async def generations(e: E, mix_id: uuid.UUID) -> list[int]:
    rows = await e.q("SELECT DISTINCT generation FROM mix_item WHERE mix_id = :m ORDER BY 1", m=mix_id)
    return [row["generation"] for row in rows]


async def test_primera_vez_con_12_publica_y_con_11_no(e: E) -> None:
    g = await e.user()
    store = PostgresMixPublisherStore(e.worker)
    pool = await tracks(e, 12)

    short = await store.publish_initial(g, (DISCOVERY, 0), pool[:11], jitter_fraction=0.0)
    assert short.published is False and short.mix_id is None
    assert await e.count("mix", g) == 0

    result = await store.publish_initial(g, (DISCOVERY, 0), pool, jitter_fraction=0.0)

    assert result.published is True and result.item_count == 12
    row = await mix_row(e, result.mix_id)
    assert (row["current_generation"], row["is_filling"]) == (1, True)
    assert await items(e, result.mix_id, 1) == pool


async def test_el_id_es_estable_entre_regeneraciones_y_la_limpieza_conserva_tres_generaciones(e: E) -> None:
    g = await e.user()
    store = PostgresMixPublisherStore(e.worker)
    pool = await tracks(e, 25)
    first = await store.publish_initial(g, (DEEP_CUTS, 0), pool[:12], jitter_fraction=0.0)

    for _ in range(4):
        again = await store.publish_regeneration(g, (DEEP_CUTS, 0), pool, jitter_fraction=0.0)
        assert again.published is True and again.mix_id == first.mix_id

    row = await mix_row(e, first.mix_id)
    assert row["current_generation"] == 5 and row["is_filling"] is False
    assert await generations(e, first.mix_id) == [3, 4, 5]
    assert await e.count("mix", g) == 1


async def test_el_llenado_anade_al_final_sin_tocar_generated_at_deduplica_y_cierra_en_25(e: E) -> None:
    g = await e.user()
    store = PostgresMixPublisherStore(e.worker)
    pool = await tracks(e, 30)
    first = await store.publish_initial(g, (DISCOVERY, 0), pool[:12], jitter_fraction=0.0)
    before = await mix_row(e, first.mix_id)

    partial = await store.append(g, (DISCOVERY, 0), pool[5:20])  # 5..11 ya estaban
    assert partial.published is True and partial.item_count == 20
    assert (await mix_row(e, first.mix_id))["is_filling"] is True

    full = await store.append(g, (DISCOVERY, 0), pool[20:] + pool[:3])
    assert full.item_count == 25

    after = await mix_row(e, first.mix_id)
    assert after["generated_at"] == before["generated_at"]
    assert after["next_due_at"] == before["next_due_at"]
    assert after["is_filling"] is False and after["current_generation"] == 1
    assert await items(e, first.mix_id, 1) == pool[:25]

    nothing = await store.append(g, (DISCOVERY, 0), pool[25:])
    assert nothing.published is False and nothing.item_count == 25


async def test_append_no_pasa_el_tope_del_artista_contando_lo_ya_publicado_en_un_daily(e: E) -> None:
    g = await e.user()
    store = PostgresMixPublisherStore(e.worker)
    others = await tracks(e, 9)
    band_a = await tracks_of_one_artist(e, "A", 5)
    band_b = await tracks_of_one_artist(e, "B", 1)
    first = await store.publish_initial(g, (DAILY, 1), band_a[:3] + others, jitter_fraction=0.0)  # 12 pistas

    result = await store.append(g, (DAILY, 1), band_a[3:] + band_b)

    assert result.published is True and result.item_count == 13
    assert await items(e, first.mix_id, 1) == band_a[:3] + others + band_b


async def test_append_no_pasa_el_tope_del_artista_en_discovery(e: E) -> None:
    g = await e.user()
    store = PostgresMixPublisherStore(e.worker)
    others = await tracks(e, 10)
    band_a = await tracks_of_one_artist(e, "A", 4)
    band_b = await tracks_of_one_artist(e, "B", 1)
    first = await store.publish_initial(g, (DISCOVERY, 0), band_a[:2] + others, jitter_fraction=0.0)  # 12 pistas

    result = await store.append(g, (DISCOVERY, 0), band_a[2:] + band_b)

    assert result.item_count == 13
    assert await items(e, first.mix_id, 1) == band_a[:2] + others + band_b


async def test_una_regeneracion_con_menos_de_12_conserva_la_anterior(e: E) -> None:
    g = await e.user()
    store = PostgresMixPublisherStore(e.worker)
    pool = await tracks(e, 14)
    first = await store.publish_initial(g, (DAILY, 1), pool[:12], jitter_fraction=0.0)
    before = await mix_row(e, first.mix_id)

    result = await store.publish_regeneration(g, (DAILY, 1), pool[:11], jitter_fraction=0.0)

    assert result.published is False and result.mix_id == first.mix_id and result.item_count == 12
    assert await mix_row(e, first.mix_id) == before
    assert await generations(e, first.mix_id) == [1]


async def test_la_regeneracion_cambia_la_fecha_y_el_plazo(e: E) -> None:
    g = await e.user()
    store = PostgresMixPublisherStore(e.worker)
    pool = await tracks(e, 12)
    first = await store.publish_initial(g, (DAILY, 1), pool, jitter_fraction=0.0)
    before = await mix_row(e, first.mix_id)

    await store.publish_regeneration(g, (DAILY, 1), list(reversed(pool)), jitter_fraction=0.5)

    after = await mix_row(e, first.mix_id)
    assert after["generated_at"] > before["generated_at"]
    assert after["next_due_at"] - after["generated_at"] > before["next_due_at"] - before["generated_at"]
    assert await items(e, first.mix_id, 2) == list(reversed(pool))


async def test_el_daily_sobrante_se_borra_con_sus_items(e: E) -> None:
    g = await e.user()
    store = PostgresMixPublisherStore(e.worker)
    pool = await tracks(e, 12)
    made = {slot: await store.publish_initial(g, (DAILY, slot), pool, jitter_fraction=0.0) for slot in (1, 2, 3)}
    other = await store.publish_initial(g, (DISCOVERY, 0), pool, jitter_fraction=0.0)

    removed = await store.remove_surplus_daily(g, (1, 2))

    assert removed == (made[3].mix_id,)
    assert await e.count("mix", g) == 3
    assert await items(e, made[3].mix_id, 1) == []
    assert await items(e, other.mix_id, 1) == pool


async def test_la_clave_de_lastfm_de_la_guarda_ya_no_condiciona_la_escritura_sino_la_cuenta(e: E) -> None:
    g = await e.user()
    store = PostgresMixPublisherStore(e.worker)
    pool = await tracks(e, 25)
    first = await store.publish_initial(g, (DAILY, 1), pool[:12], jitter_fraction=0.0)
    other_key = TurnGuard(g.user_id, g.purge_epoch)
    no_key = TurnGuard(g.user_id, g.purge_epoch)

    assert (await store.publish_initial(other_key, (DISCOVERY, 0), pool, jitter_fraction=0.0)).published is True
    assert (await store.publish_regeneration(no_key, (DAILY, 1), pool, jitter_fraction=0.0)).published is True

    assert await e.count("mix", g) == 2
    assert (await mix_row(e, first.mix_id))["current_generation"] == 2
    assert len(await items(e, first.mix_id, 2)) >= 12


async def test_una_guarda_vencida_no_publica_nada_aunque_los_mixes_existan(e: E) -> None:
    """Los mixes existen y hay un Daily sobrante: sólo la guarda (época distinta) puede impedir cada escritura."""
    g = await e.user()
    store = PostgresMixPublisherStore(e.worker)
    pool = await tracks(e, 30)
    assert (await store.publish_initial(g, (DISCOVERY, 0), pool[:12], jitter_fraction=0.0)).published is True
    assert (await store.publish_initial(g, (DAILY, 1), pool[:12], jitter_fraction=0.0)).published is True
    before = await e.q("SELECT id, current_generation FROM mix WHERE user_id = :u ORDER BY id", u=g.user_id)
    items_before = await e.q(
        "SELECT mix_id, generation, track_id FROM mix_item WHERE mix_id IN (SELECT id FROM mix WHERE user_id = :u) "
        "ORDER BY mix_id, generation, position",
        u=g.user_id,
    )
    assert len(before) == 2
    stale = TurnGuard(g.user_id, g.purge_epoch + 1)

    initial = await store.publish_initial(stale, (DISCOVERY, 0), pool, jitter_fraction=0.0)
    appended = await store.append(stale, (DISCOVERY, 0), pool)
    regenerated = await store.publish_regeneration(stale, (DISCOVERY, 0), pool, jitter_fraction=0.0)

    for result in (initial, appended, regenerated):
        assert result.published is False and result.link_lost is True
    assert await store.remove_surplus_daily(stale, ()) == ()
    assert await e.q("SELECT id, current_generation FROM mix WHERE user_id = :u ORDER BY id", u=g.user_id) == before
    assert (
        await e.q(
            "SELECT mix_id, generation, track_id FROM mix_item WHERE mix_id IN (SELECT id FROM mix WHERE user_id = :u) "
            "ORDER BY mix_id, generation, position",
            u=g.user_id,
        )
        == items_before
    )


async def test_la_cuenta_borrada_tras_la_lectura_cae_en_la_clave_foranea_y_no_se_publica(
    e: E, monkeypatch: pytest.MonkeyPatch
) -> None:
    gone = TurnGuard(uuid.uuid4(), 0)
    store = PostgresMixPublisherStore(e.worker)
    pool = await tracks(e, 12)

    async def guard_holds(_connection, _guard) -> bool:
        return True  # la guarda dice que sigue vigente y el `INSERT` descubre que la cuenta ya no está

    monkeypatch.setattr(mix_publisher_store, "hold_turn_guard", guard_holds)

    result = await store.publish_initial(gone, (DISCOVERY, 0), pool, jitter_fraction=0.0)

    assert result.published is False and result.link_lost is True
    assert await e.q("SELECT 1 FROM mix WHERE user_id = :u", u=gone.user_id) == []


async def test_dos_usuarios_no_se_mezclan(e: E) -> None:
    first, second = await e.user(), await e.user()
    store = PostgresMixPublisherStore(e.worker)
    pool = await tracks(e, 14)

    a = await store.publish_initial(first, (DISCOVERY, 0), pool[:12], jitter_fraction=0.0)
    b = await store.publish_initial(second, (DISCOVERY, 0), pool[2:], jitter_fraction=0.0)
    await store.append(first, (DISCOVERY, 0), pool)
    await store.remove_surplus_daily(second, ())

    assert a.mix_id != b.mix_id
    assert await items(e, a.mix_id, 1) == pool
    assert await items(e, b.mix_id, 1) == pool[2:]
    assert await e.count("mix", first) == 1 and await e.count("mix", second) == 1
