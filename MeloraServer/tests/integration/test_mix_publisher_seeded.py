"""Publicador de mixes sembrados (integración). Identidad por semilla, presentación y borrado de salidos."""

from __future__ import annotations

import asyncio

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from melora.data.advisory_lock import acquire_personalization_user_lock
from melora.personalization.batch_plan import DAILY, DISCOVERY, seeded_ref
from melora.personalization.mix_publisher_store import MixPresentation, PostgresMixPublisherStore
from tests.integration.test_mix_publisher_races import WAIT_SECONDS, wait_until_blocked
from tests.integration.test_mix_publisher_store import items, mix_row, tracks
from tests.integration.test_readiness_evaluator import E, e  # noqa: F401  (fixture `e`)
from tests.integration.turn_state_fixture import with_turn_state  # noqa: F401  (fixture autouse)

PAST = "UPDATE mix SET next_due_at = now() - interval '1 minute' WHERE id = :m"


def artist_ref(seed_key: str):
    return seeded_ref("artist", "system", seed_key)


def shown(name: str, order: int = 0) -> MixPresentation:
    return MixPresentation(title=f"{name} Mix", display_order=order, seed_kind="artist", seed_name=name)


async def test_dos_artist_mix_con_semillas_distintas_coexisten_y_la_misma_semilla_conserva_el_id(e: E) -> None:
    g = await e.user()
    store = PostgresMixPublisherStore(e.worker)
    pool = await tracks(e, 14)

    a = await store.publish_initial(g, artist_ref("alpha"), pool[:12], jitter_fraction=0.0, presentation=shown("Alpha"))
    b = await store.publish_initial(g, artist_ref("beta"), pool[2:], jitter_fraction=0.0, presentation=shown("Beta", 1))
    again = await store.publish_regeneration(
        g, artist_ref("alpha"), list(reversed(pool)), jitter_fraction=0.0, presentation=shown("Alpha")
    )

    assert a.published and b.published and a.mix_id != b.mix_id
    assert again.published and again.mix_id == a.mix_id
    assert await e.count("mix", g) == 2
    assert (await mix_row(e, a.mix_id))["current_generation"] == 2
    assert (await mix_row(e, b.mix_id))["current_generation"] == 1
    assert await items(e, b.mix_id, 1) == pool[2:]


async def test_publicar_otra_vez_la_misma_semilla_no_crea_otra_fila(e: E) -> None:
    g = await e.user()
    store = PostgresMixPublisherStore(e.worker)
    pool = await tracks(e, 12)

    first = await store.publish_initial(g, artist_ref("alpha"), pool, jitter_fraction=0.0, presentation=shown("Alpha"))
    second = await store.publish_initial(g, artist_ref("alpha"), pool, jitter_fraction=0.0, presentation=shown("Alpha"))

    assert first.published and second.published is False and second.mix_id == first.mix_id
    assert await e.count("mix", g) == 1


async def test_un_sembrado_y_los_antiguos_coexisten(e: E) -> None:
    g = await e.user()
    store = PostgresMixPublisherStore(e.worker)
    pool = await tracks(e, 12)

    daily = await store.publish_initial(g, (DAILY, 1), pool, jitter_fraction=0.0)
    discovery = await store.publish_initial(g, (DISCOVERY, 0), pool, jitter_fraction=0.0)
    seeded = await store.publish_initial(g, artist_ref("alpha"), pool, jitter_fraction=0.0, presentation=shown("Alpha"))
    # Regenerar y llenar cada uno solo toca su fila.
    await store.publish_regeneration(g, (DAILY, 1), list(reversed(pool)), jitter_fraction=0.0)
    await store.publish_regeneration(
        g, artist_ref("alpha"), list(reversed(pool)), jitter_fraction=0.0, presentation=shown("Alpha")
    )

    ids = {daily.mix_id, discovery.mix_id, seeded.mix_id}
    assert len(ids) == 3 and None not in ids
    assert await e.count("mix", g) == 3
    assert (await mix_row(e, discovery.mix_id))["current_generation"] == 1
    assert (await mix_row(e, daily.mix_id))["current_generation"] == 2
    assert (await mix_row(e, seeded.mix_id))["current_generation"] == 2


async def test_dos_publish_initial_simultaneos_de_la_misma_semilla_dejan_una_fila(e: E) -> None:
    g = await e.user()
    store = PostgresMixPublisherStore(e.worker)
    pool = await tracks(e, 25)
    ref = artist_ref("alpha")

    async with e.owner.connect() as holder:
        # Los dos esperan la clave consultiva de este usuario; el que entre primero crea la fila y el otro la encuentra.
        await acquire_personalization_user_lock(holder, g.user_id)
        one = asyncio.create_task(
            store.publish_initial(g, ref, pool[:12], jitter_fraction=0.0, presentation=shown("Alpha"))
        )
        two = asyncio.create_task(
            store.publish_initial(g, ref, pool[:13], jitter_fraction=0.0, presentation=shown("Alpha"))
        )
        await wait_until_blocked(e, 2)
        await holder.commit()
    results = await asyncio.wait_for(asyncio.gather(one, two, return_exceptions=True), WAIT_SECONDS)

    errors = [result for result in results if isinstance(result, BaseException)]
    assert not any(isinstance(error, IntegrityError) for error in errors), errors
    assert errors == []
    assert sorted(result.published for result in results) == [False, True]
    assert results[0].mix_id == results[1].mix_id
    assert await e.count("mix", g) == 1


async def test_title_y_display_order_se_escriben_al_publicar_y_al_regenerar(e: E) -> None:
    g = await e.user()
    store = PostgresMixPublisherStore(e.worker)
    pool = await tracks(e, 12)

    made = await store.publish_initial(
        g, artist_ref("alpha"), pool, jitter_fraction=0.0, presentation=shown("Alpha", 3)
    )
    row = await mix_row(e, made.mix_id)
    assert (row["title"], row["display_order"], row["seed_kind"], row["seed_name"]) == ("Alpha Mix", 3, "artist", "Alpha")
    assert (row["seed_key"], row["origin"]) == ("alpha", "system")

    await store.publish_regeneration(
        g, artist_ref("alpha"), pool, jitter_fraction=0.0,
        presentation=MixPresentation(title="Alpha renamed", display_order=7, seed_kind="artist", seed_name="ALPHA"),
    )
    row = await mix_row(e, made.mix_id)
    assert (row["title"], row["display_order"], row["seed_name"]) == ("Alpha renamed", 7, "ALPHA")


async def test_los_antiguos_sin_presentacion_reciben_su_titulo_por_defecto(e: E) -> None:
    g = await e.user()
    store = PostgresMixPublisherStore(e.worker)
    pool = await tracks(e, 12)

    daily = await store.publish_initial(g, (DAILY, 2), pool, jitter_fraction=0.0)
    discovery = await store.publish_initial(g, (DISCOVERY, 0), pool, jitter_fraction=0.0)
    deep = await store.publish_initial(g, ("deep_cuts", 0), pool, jitter_fraction=0.0)

    assert (await mix_row(e, daily.mix_id))["title"] == "Daily Mix 2"
    assert (await mix_row(e, discovery.mix_id))["title"] == "Discovery Mix"
    assert (await mix_row(e, deep.mix_id))["title"] == "Deep Cuts"
    assert (await mix_row(e, daily.mix_id))["seed_key"] is None


async def test_remove_departed_seeded_borra_la_vencida_fuera_de_keep_con_sus_items(e: E) -> None:
    g = await e.user()
    store = PostgresMixPublisherStore(e.worker)
    pool = await tracks(e, 12)
    gone = await store.publish_initial(g, artist_ref("gone"), pool, jitter_fraction=0.0, presentation=shown("Gone"))
    await e.x(PAST, m=gone.mix_id)

    removed = await store.remove_departed_seeded(g, [("artist", "other")])

    assert removed == (gone.mix_id,)
    assert await e.q("SELECT 1 FROM mix WHERE id = :m", m=gone.mix_id) == []
    assert await items(e, gone.mix_id, 1) == []


async def test_remove_departed_seeded_respeta_keep_lo_no_vencido_y_los_antiguos(e: E) -> None:
    g = await e.user()
    store = PostgresMixPublisherStore(e.worker)
    pool = await tracks(e, 12)
    kept = await store.publish_initial(g, artist_ref("kept"), pool, jitter_fraction=0.0, presentation=shown("Kept"))
    fresh = await store.publish_initial(g, artist_ref("fresh"), pool, jitter_fraction=0.0, presentation=shown("Fresh"))
    classic = await store.publish_initial(g, (DISCOVERY, 0), pool, jitter_fraction=0.0)
    for mix in (kept, classic):
        await e.x(PAST, m=mix.mix_id)

    removed = await store.remove_departed_seeded(g, [("artist", "kept")])

    assert removed == ()
    assert await e.count("mix", g) == 3
    assert await items(e, fresh.mix_id, 1) == pool


async def test_remove_departed_seeded_no_toca_a_otro_usuario(e: E) -> None:
    first, second = await e.user(), await e.user()
    store = PostgresMixPublisherStore(e.worker)
    pool = await tracks(e, 12)
    mine = await store.publish_initial(first, artist_ref("gone"), pool, jitter_fraction=0.0, presentation=shown("Gone"))
    theirs = await store.publish_initial(
        second, artist_ref("gone"), pool, jitter_fraction=0.0, presentation=shown("Gone")
    )
    for mix in (mine, theirs):
        await e.x(PAST, m=mix.mix_id)

    removed = await store.remove_departed_seeded(first, [])

    assert removed == (mine.mix_id,)
    assert await e.count("mix", first) == 0
    assert await e.count("mix", second) == 1
    assert await items(e, theirs.mix_id, 1) == pool


async def test_dos_usuarios_con_la_misma_semilla_no_se_mezclan(e: E) -> None:
    first, second = await e.user(), await e.user()
    store = PostgresMixPublisherStore(e.worker)
    pool = await tracks(e, 14)

    a = await store.publish_initial(first, artist_ref("alpha"), pool[:12], jitter_fraction=0.0, presentation=shown("Alpha"))
    b = await store.publish_initial(second, artist_ref("alpha"), pool[2:], jitter_fraction=0.0, presentation=shown("Alpha"))
    await store.publish_regeneration(
        first, artist_ref("alpha"), list(reversed(pool)), jitter_fraction=0.0, presentation=shown("Alpha")
    )

    assert a.mix_id != b.mix_id
    assert await items(e, b.mix_id, 1) == pool[2:]
    assert (await mix_row(e, b.mix_id))["current_generation"] == 1
    assert await e.count("mix", first) == 1 and await e.count("mix", second) == 1
