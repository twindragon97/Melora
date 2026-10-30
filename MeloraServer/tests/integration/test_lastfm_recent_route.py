"""M22 S12b (spec `m22-scrobbling.md` §2.2; fila C-2): `GET .../scrobbles/recent` por HTTP real.

Rol de la aplicación, SQL real contra `melora_ci`. Las lápidas del outbox desaparecen con el usuario
(FK `ON DELETE CASCADE`); pistas y escuchas las limpia `World`.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import text

from tests.integration.test_lastfm_t2 import BASE, Stack, _migrated, stack  # noqa: F401

RECENT = BASE + "/scrobbles/recent"


async def _tombstone(
    stack: Stack,
    user_id: uuid.UUID,
    listen_id: uuid.UUID,
    state: str = "accepted",
    *,
    minutes_ago: int = 10,
) -> uuid.UUID:
    """Una fila del outbox con la forma que exigen los CHECK; sólo `accepted` lleva `timestamp_utc` útil."""
    live = state in ("pending", "sending", "unconfirmed")
    names = "'Artista', 'Pista', 'Disco', 200" if live else "NULL, NULL, NULL, NULL"
    resolved = "NULL" if live else "now()"
    code = "2" if state == "ignored" else "NULL"
    reason = "expired" if state == "dropped" else None
    row_id = uuid.uuid4()
    async with stack.engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO scrobble_outbox (id, user_id, listen_id, artist, track, album, duration_s, "
                "timestamp_utc, state, claimed_at, resolved_at, ignored_code, drop_reason, next_attempt_at, "
                "attempts) "
                f"VALUES (:id, :u, :l, {names}, now() - make_interval(mins => :m), :state, NULL, "
                f"{resolved}, {code}, :reason, now(), 1)"
            ),
            {"id": row_id, "u": user_id, "l": listen_id, "state": state, "reason": reason, "m": minutes_ago},
        )
    return row_id


async def _listened(stack: Stack, user_id: uuid.UUID, track_id: uuid.UUID, minutes_ago: int = 10) -> uuid.UUID:
    started = datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)
    return await stack.world.listen(user_id, track_id, started)


async def _linked(stack: Stack):
    user_id, header = await stack.login()
    await stack.seed_link(user_id, f"Cuenta{uuid.uuid4().hex[:8]}", "linked")
    return user_id, header


async def test_devuelve_filas_con_la_forma_de_track_list_item(stack: Stack) -> None:
    user_id, header = await _linked(stack)
    track = await stack.world.track()
    listen_id = await _listened(stack, user_id, track)
    await _tombstone(stack, user_id, listen_id)

    response = await stack.client.get(RECENT, headers=header)

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"items"}
    [item] = body["items"]
    assert set(item) == {"listen_id", "played_at", "row"}
    assert item["listen_id"] == str(listen_id)
    assert item["played_at"].endswith("Z")
    row = item["row"]
    assert row["item_id"] == str(listen_id) and row["position"] == 1
    assert row["track"]["id"] == str(track)
    assert {"user_state", "availability", "audio", "playback_state", "available_actions"} <= set(row)
    assert row["user_state"]["is_liked"] is False


async def test_como_mucho_tres_las_mas_recientes_primero(stack: Stack) -> None:
    user_id, header = await _linked(stack)
    track = await stack.world.track()
    listens = []
    for minutes_ago in (50, 40, 30, 20, 10):
        listen_id = await _listened(stack, user_id, track, minutes_ago)
        await _tombstone(stack, user_id, listen_id, minutes_ago=minutes_ago)
        listens.append(listen_id)

    items = (await stack.client.get(RECENT, headers=header)).json()["items"]

    assert [item["listen_id"] for item in items] == [str(listens[4]), str(listens[3]), str(listens[2])]
    assert [item["row"]["position"] for item in items] == [1, 2, 3]


async def test_ignored_pending_y_dropped_quedan_fuera(stack: Stack) -> None:
    user_id, header = await _linked(stack)
    track = await stack.world.track()
    for state in ("ignored", "pending", "dropped"):
        await _tombstone(stack, user_id, await _listened(stack, user_id, track, 1), state, minutes_ago=1)
    accepted = await _listened(stack, user_id, track, 30)
    await _tombstone(stack, user_id, accepted, minutes_ago=30)

    items = (await stack.client.get(RECENT, headers=header)).json()["items"]

    assert [item["listen_id"] for item in items] == [str(accepted)]


async def test_una_pista_fusionada_sigue_a_la_superviviente(stack: Stack) -> None:
    user_id, header = await _linked(stack)
    merged = await stack.world.track()
    survivor = await stack.world.track()
    listen_id = await _listened(stack, user_id, merged)
    await _tombstone(stack, user_id, listen_id)
    async with stack.engine.begin() as connection:
        await connection.execute(
            text("UPDATE track SET merged_into_id = :s WHERE id = :m"), {"s": survivor, "m": merged}
        )

    items = (await stack.client.get(RECENT, headers=header)).json()["items"]

    assert [item["row"]["track"]["id"] for item in items] == [str(survivor)]
    assert items[0]["listen_id"] == str(listen_id)


async def test_sin_vinculo_o_sin_ninguna_aceptada_es_200_con_lista_vacia(stack: Stack) -> None:
    user_id, header = await stack.login()
    track = await stack.world.track()
    # Aunque quede una lápida sembrada, sin vínculo no hay nada que mostrar.
    await _tombstone(stack, user_id, await _listened(stack, user_id, track))

    unlinked = await stack.client.get(RECENT, headers=header)
    assert unlinked.status_code == 200 and unlinked.json() == {"items": []}

    _, linked_header = await _linked(stack)
    empty = await stack.client.get(RECENT, headers=linked_header)
    assert empty.status_code == 200 and empty.json() == {"items": []}


async def test_aislamiento_entre_usuarios(stack: Stack) -> None:
    mine, my_header = await _linked(stack)
    other, other_header = await _linked(stack)
    track = await stack.world.track()
    my_listen = await _listened(stack, mine, track)
    await _tombstone(stack, mine, my_listen)
    other_listen = await _listened(stack, other, track)
    await _tombstone(stack, other, other_listen)
    # `listen_id` es único en el outbox: la lápida mía apunta a una escucha ajena sin lápida propia.
    # No debe resolver una pista que no es mía.
    foreign_listen = await _listened(stack, other, track, 2)
    await _tombstone(stack, mine, foreign_listen, minutes_ago=1)

    mine_items = (await stack.client.get(RECENT, headers=my_header)).json()["items"]
    other_items = (await stack.client.get(RECENT, headers=other_header)).json()["items"]

    assert [item["listen_id"] for item in mine_items] == [str(my_listen)]
    assert [item["listen_id"] for item in other_items] == [str(other_listen)]


async def test_una_escucha_inexistente_se_omite_sin_error(stack: Stack) -> None:
    user_id, header = await _linked(stack)
    track = await stack.world.track()
    kept = await _listened(stack, user_id, track, 30)
    await _tombstone(stack, user_id, kept, minutes_ago=30)
    await _tombstone(stack, user_id, uuid.uuid4(), minutes_ago=5)

    response = await stack.client.get(RECENT, headers=header)

    assert response.status_code == 200
    assert [item["listen_id"] for item in response.json()["items"]] == [str(kept)]
