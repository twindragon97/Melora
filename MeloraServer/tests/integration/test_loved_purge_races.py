"""Carreras de la purga de loved contra PostgreSQL real (M22b I8c), spec `m22b-s8-purge.md` §2.

Quien purga bloquea el vínculo (`FOR UPDATE`) y después ítems -> expedientes -> sync. `open_case` y `seed_user`
corren con el rol `api` y no deben dejar un expediente abierto sin ítem ni recrear `lastfm_loved_sync`.
La "purga" que se mantiene abierta es `purge_loved_data` sobre una conexión del propietario, la misma función
que llama `unlink`; así se puede lanzar la otra parte mientras la transacción sigue sin confirmar.
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

from sqlalchemy import text

from melora.lastfm.loved_case_store import LovedCaseStore
from melora.lastfm.loved_item_store import LovedItem, LovedItemStore
from melora.lastfm.signal_purge import purge_loved_data
from melora.lastfm.signal_store import LinkGuard
from melora.personalization.ytm_budget_store import ResolutionClass
from tests.integration.test_loved_purge_paths import lp  # noqa: F401  (fixture)
from tests.integration.test_signal_purge import P, p  # noqa: F401  (`p` es una fixture)

TASK_TIMEOUT = 20
SETTLE = 0.5


async def _seed_pending_item(p: P, guard: LinkGuard) -> LovedItem:
    """Sync e ítem pendiente sin expediente."""
    user = guard.user_id
    await p.x("INSERT INTO lastfm_loved_sync (user_id) VALUES (:u)", u=user)
    await p.x(
        "INSERT INTO lastfm_loved_item (user_id, artist_key, title_key, artist_name, title, normalizer_version, "
        "resolution_class, resolution_state) VALUES (:u, 'artist', 'song', 'Artist', 'song', 1, 'loved_bulk', "
        "'pending_resolution')",
        u=user,
    )
    return LovedItem(user, "artist", "song", "Artist", "song", None, 1, ResolutionClass.LOVED_BULK)


async def _open_cases_and_items(p: P, user_id) -> tuple[int, int]:
    cases = await p.q(
        "SELECT count(*) AS n FROM match_resolution WHERE requested_by_user_id = :u AND request_kind = 'loved_sync' "
        "AND state IN ('queued', 'needs_choice', 'transient_failure')",
        u=user_id,
    )
    items = await p.q("SELECT count(*) AS n FROM lastfm_loved_item WHERE user_id = :u", u=user_id)
    return cases[0]["n"], items[0]["n"]


@asynccontextmanager
async def _held_purge(p: P, user_id):
    """Transacción del propietario con el vínculo bloqueado y la purga de loved hecha, sin confirmar."""
    async with p.owner.connect() as connection:
        transaction = await connection.begin()
        try:
            await connection.execute(text("SELECT 1 FROM lastfm_link WHERE user_id = :u FOR UPDATE"), {"u": user_id})
            await purge_loved_data(connection, user_id)
            yield connection, transaction
        finally:
            if transaction.is_active:
                await transaction.rollback()


async def _cancel(*tasks: asyncio.Task) -> None:
    for task in tasks:
        if not task.done():
            task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


async def test_open_case_con_la_purga_abierta_espera_y_no_deja_expediente_huerfano(lp: P) -> None:
    guard = await lp.user()
    item = await _seed_pending_item(lp, guard)
    cases = LovedCaseStore(lp.api)

    async with _held_purge(lp, guard.user_id) as (_connection, transaction):
        task = asyncio.create_task(asyncio.wait_for(cases.open_case(item), TASK_TIMEOUT))
        try:
            await asyncio.sleep(SETTLE)
            assert not task.done(), "open_case no esperó al ítem que la purga tiene borrado sin confirmar"
            await transaction.commit()
            assert await task is None
        finally:
            await _cancel(task)

    assert await _open_cases_and_items(lp, guard.user_id) == (0, 0)


async def test_open_case_y_desvincular_a_la_vez_no_dejan_expediente_abierto_sin_item(lp: P) -> None:
    guard = await lp.user()
    item = await _seed_pending_item(lp, guard)
    cases = LovedCaseStore(lp.api)

    async with lp.owner.connect() as holder:
        holding = await holder.begin()
        opening = unlinking = None
        try:
            await holder.execute(
                text("SELECT 1 FROM lastfm_loved_item WHERE user_id = :u FOR UPDATE"), {"u": guard.user_id}
            )
            opening = asyncio.create_task(asyncio.wait_for(cases.open_case(item), TASK_TIMEOUT))
            await asyncio.sleep(SETTLE)
            unlinking = asyncio.create_task(asyncio.wait_for(lp.links.unlink(guard.user_id, None), TASK_TIMEOUT))
            await asyncio.sleep(SETTLE)
            assert not opening.done() and not unlinking.done(), "ninguno esperó al bloqueo del ítem"
            await holding.commit()
            await asyncio.gather(opening, unlinking)
        finally:
            await _cancel(*[task for task in (opening, unlinking) if task is not None])
            if holding.is_active:
                await holding.rollback()

    assert await _open_cases_and_items(lp, guard.user_id) == (0, 0)
    assert await lp.link_row(guard) is None


async def test_seed_user_con_el_vinculo_bloqueado_espera_y_no_recrea_el_sync(lp: P) -> None:
    guard = await lp.user()
    await lp.x(
        "INSERT INTO personalization_signal (user_id, kind, period, artist_key, title_key, artist_name, title, "
        "event_at, seen_pass, normalizer_version) "
        "VALUES (:u, 'loved', '', 'artist', 'song', 'Artist', 'song', now(), 0, 1)",
        u=guard.user_id,
    )
    await lp.x("INSERT INTO lastfm_loved_sync (user_id) VALUES (:u)", u=guard.user_id)
    items = LovedItemStore(lp.api)

    async with _held_purge(lp, guard.user_id) as (connection, transaction):
        await connection.execute(text("DELETE FROM lastfm_link WHERE user_id = :u"), {"u": guard.user_id})
        task = asyncio.create_task(asyncio.wait_for(items.seed_user(guard.user_id), TASK_TIMEOUT))
        try:
            await asyncio.sleep(SETTLE)
            assert not task.done(), "seed_user no esperó al bloqueo del vínculo"
            await transaction.commit()
            assert await task == 0
        finally:
            await _cancel(task)

    syncs = await lp.q("SELECT count(*) AS n FROM lastfm_loved_sync WHERE user_id = :u", u=guard.user_id)
    assert syncs[0]["n"] == 0, "seed_user recreó lastfm_loved_sync de un usuario desvinculado"
    assert (await _open_cases_and_items(lp, guard.user_id))[1] == 0
