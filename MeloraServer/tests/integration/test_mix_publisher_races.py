"""Carreras del publicador de mixes. Rol del worker para publicar; el propietario siembra y bloquea.

Sin `sleep` como sincronización: el orden lo fija una transacción del propietario que sujeta un bloqueo de fila, y
se espera (con sondeo acotado) a que los publicadores estén de verdad bloqueados en la base antes de soltarla.
"""

from __future__ import annotations

import asyncio
import uuid

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from melora.data.advisory_lock import acquire_personalization_user_lock
from melora.personalization.batch_plan import DAILY, DISCOVERY
from melora.personalization.mix_publisher_store import PostgresMixPublisherStore
from tests.integration.test_mix_publisher_store import items, mix_row, tracks
from tests.integration.test_readiness_evaluator import E, e  # noqa: F401  (fixture `e`)
from tests.integration.turn_state_fixture import with_turn_state  # noqa: F401  (fixture autouse)

WAIT_SECONDS = 10.0


async def wait_until_blocked(e: E, expected: int) -> None:
    """Espera a que `expected` sesiones del worker estén esperando un bloqueo de fila."""
    deadline = asyncio.get_running_loop().time() + WAIT_SECONDS
    while True:
        # `pg_locks` es visible para cualquier rol; `pg_stat_activity` oculta las sesiones de otros roles.
        rows = await e.q("SELECT count(*) AS n FROM pg_locks WHERE NOT granted")
        if rows[0]["n"] >= expected:
            return
        assert asyncio.get_running_loop().time() < deadline, "los publicadores no llegaron a bloquearse"
        await asyncio.sleep(0.02)


async def test_un_unlink_concurrente_no_descarta_la_publicacion(e: E) -> None:
    g = await e.user()
    store = PostgresMixPublisherStore(e.worker)
    pool = await tracks(e, 25)

    async with e.owner.connect() as unlinker:
        # Como el unlink real: bloquea el vínculo y lo borra (`_DELETE_LINK`) antes de confirmar.
        await unlinker.execute(
            text("SELECT 1 FROM lastfm_link WHERE user_id = :u FOR UPDATE"), {"u": g.user_id}
        )
        # El publicador ya no toma el vínculo: termina aunque el unlink siga abierto.
        result = await asyncio.wait_for(
            store.publish_initial(g, (DISCOVERY, 0), pool, jitter_fraction=0.0), WAIT_SECONDS
        )
        await unlinker.execute(text("DELETE FROM lastfm_link WHERE user_id = :u"), {"u": g.user_id})
        await unlinker.commit()

    assert result.published is True and result.mix_id is not None
    assert await e.count("mix", g) == 1
    assert len(await items(e, result.mix_id, 1)) == 25


async def test_dos_append_simultaneos_dejan_posiciones_consecutivas_y_como_mucho_25(e: E) -> None:
    g = await e.user()
    store = PostgresMixPublisherStore(e.worker)
    pool = await tracks(e, 35)
    first = await store.publish_initial(g, (DISCOVERY, 0), pool[:12], jitter_fraction=0.0)

    async with e.owner.connect() as holder:
        await holder.execute(text("SELECT 1 FROM mix WHERE id = :m FOR UPDATE"), {"m": first.mix_id})
        one = asyncio.create_task(store.append(g, (DISCOVERY, 0), pool[12:22]))
        two = asyncio.create_task(store.append(g, (DISCOVERY, 0), pool[22:32]))
        await wait_until_blocked(e, 2)
        await holder.commit()
    results = await asyncio.wait_for(asyncio.gather(one, two), WAIT_SECONDS)

    assert all(result.published for result in results)
    rows = await e.q("SELECT position, track_id FROM mix_item WHERE mix_id = :m ORDER BY position", m=first.mix_id)
    assert [row["position"] for row in rows] == list(range(25))
    assert len({row["track_id"] for row in rows}) == 25
    assert (await mix_row(e, first.mix_id))["is_filling"] is False


async def test_dos_publish_initial_simultaneos_crean_un_solo_mix(e: E) -> None:
    g = await e.user()
    store = PostgresMixPublisherStore(e.worker)
    pool = await tracks(e, 25)

    async with e.owner.connect() as holder:
        # Los dos se bloquean en la clave consultiva del usuario y arrancan a la vez al soltarla; el que entre
        # primero crea la fila y el otro ya la encuentra. Sólo se retiene la clave de ESTE usuario: nada global.
        await acquire_personalization_user_lock(holder, g.user_id)
        one = asyncio.create_task(store.publish_initial(g, (DISCOVERY, 0), pool[:12], jitter_fraction=0.0))
        two = asyncio.create_task(store.publish_initial(g, (DISCOVERY, 0), pool[:13], jitter_fraction=0.0))
        await wait_until_blocked(e, 2)
        await holder.commit()
    results = await asyncio.gather(one, two, return_exceptions=True)

    errors = [result for result in results if isinstance(result, BaseException)]
    assert not any(isinstance(error, IntegrityError) for error in errors), (
        f"uq_mix_user_kind_slot: el FOR UPDATE no cubre una fila inexistente: {errors!r}"
    )
    assert errors == []
    assert sorted(result.published for result in results) == [False, True]
    assert await e.count("mix", g) == 1


async def test_remove_surplus_daily_frente_a_append_deja_el_slot_borrado_y_sin_huerfanos(e: E) -> None:
    g = await e.user()
    store = PostgresMixPublisherStore(e.worker)
    pool = await tracks(e, 25)
    await store.publish_initial(g, (DAILY, 1), pool[:12], jitter_fraction=0.0)
    surplus = await store.publish_initial(g, (DAILY, 3), pool[:12], jitter_fraction=0.0)

    async with e.owner.connect() as holder:
        await holder.execute(text("SELECT 1 FROM mix WHERE id = :m FOR UPDATE"), {"m": surplus.mix_id})
        appending = asyncio.create_task(store.append(g, (DAILY, 3), pool))
        removing = asyncio.create_task(store.remove_surplus_daily(g, (1, 2)))
        await wait_until_blocked(e, 2)
        await holder.commit()
    appended, removed = await asyncio.wait_for(asyncio.gather(appending, removing), WAIT_SECONDS)

    assert removed == (surplus.mix_id,)
    assert await e.q("SELECT 1 FROM mix WHERE id = :m", m=surplus.mix_id) == []
    assert await items(e, surplus.mix_id, 1) == []
    assert await e.count("mix", g) == 1
    # Según quién gane el bloqueo, el append llegó a añadir antes del borrado o ya no encontró el mix.
    assert appended.mix_id in (surplus.mix_id, None)
