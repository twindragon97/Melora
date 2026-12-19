"""El llenado de una mezcla compara identidades vigentes, no ids crudos.

`mix_item` no se reescribe al fusionar: una mezcla que ya lleva A sigue llevando A tras fusionarla
en B, y el relleno que recibe B como candidata metía las dos. Se fusiona a mano con el rol propietario.
"""

from __future__ import annotations

import uuid

from sqlalchemy import text

from melora.personalization.batch_plan import DISCOVERY
from melora.personalization.mix_publisher_store import PostgresMixPublisherStore
from tests.integration.test_mix_publisher_store import items, tracks
from tests.integration.turn_state_fixture import with_turn_state  # noqa: F401  (fixture autouse)
from tests.integration.test_readiness_evaluator import E, e  # noqa: F401  (fixture `e`)


async def _merge(e: E, absorbed: uuid.UUID, survivor: uuid.UUID) -> None:
    async with e.owner.begin() as connection:
        await connection.execute(
            text("UPDATE track SET merged_into_id = :b WHERE id = :a"), {"a": absorbed, "b": survivor}
        )


async def _published(e: E, count: int):
    guard = await e.user()
    store = PostgresMixPublisherStore(e.worker)
    pool = await tracks(e, count)
    first = await store.publish_initial(guard, (DISCOVERY, 0), pool[:12], jitter_fraction=0.0)
    assert first.published is True
    return guard, store, pool, first.mix_id


async def test_la_absorbida_esta_en_la_mezcla_y_llega_la_superviviente(e: E) -> None:
    guard, store, pool, mix_id = await _published(e, 14)
    survivor = pool[13]
    await _merge(e, pool[3], survivor)

    await store.append(guard, (DISCOVERY, 0), [survivor, pool[12]])

    rows = await items(e, mix_id, 1)
    assert survivor not in rows
    assert rows.count(pool[3]) == 1 and pool[12] in rows and len(rows) == 13


async def test_la_superviviente_esta_en_la_mezcla_y_llega_la_absorbida(e: E) -> None:
    guard, store, pool, mix_id = await _published(e, 14)
    absorbed = pool[13]
    await _merge(e, absorbed, pool[3])

    await store.append(guard, (DISCOVERY, 0), [absorbed, pool[12]])

    rows = await items(e, mix_id, 1)
    assert absorbed not in rows
    assert rows.count(pool[3]) == 1 and pool[12] in rows and len(rows) == 13


async def test_una_candidata_vieja_cuya_superviviente_no_esta_entra_como_superviviente(e: E) -> None:
    guard, store, pool, mix_id = await _published(e, 14)
    await _merge(e, pool[12], pool[13])

    await store.append(guard, (DISCOVERY, 0), [pool[12]])

    rows = await items(e, mix_id, 1)
    assert rows.count(pool[13]) == 1 and pool[12] not in rows


async def test_sin_fusion_las_dos_candidatas_distintas_entran(e: E) -> None:
    guard, store, pool, mix_id = await _published(e, 14)

    await store.append(guard, (DISCOVERY, 0), [pool[12], pool[13]])

    assert await items(e, mix_id, 1) == pool[:12] + [pool[12], pool[13]]
