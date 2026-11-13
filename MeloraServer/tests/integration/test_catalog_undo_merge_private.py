"""M24d I2b-2: el undo de `playlist_item`, `lastfm_loved_item`, `match_resolution` y las dos colas de Last.fm.

Cada prueba siembra solo lo que necesita: si el diario llevara una tabla sin rama en `catalog_undo_merge` (0072),
la funcion revienta a proposito y la prueba lo ve.
"""

from __future__ import annotations

import os
import uuid

from melora.platform.config import Settings
from tests.integration.test_catalog_merge_tracks_likes import (  # noqa: F401  (users es una fixture)
    _OLD,
    _queue,
    _sent,
    users,
)
from tests.integration.test_catalog_merge_tracks_private import (
    _journal,
    _loved,
    _playlist_item,
    _resolution,
)
from tests.integration.test_catalog_merge_tracks_skeleton import (  # noqa: F401  (actor es una fixture)
    _merge,
    _owner,
    _owner_rows,
    _track,
    actor,
)
from tests.integration.test_catalog_undo_merge_gate import _undo
from tests.integration.test_catalog_undo_merge_track_rows import _journal_rows, _undone_at


async def _two_tracks(settings: Settings) -> tuple[uuid.UUID, uuid.UUID]:
    a = await _track(settings)
    b = await _track(settings)
    return a, b


async def _link_lastfm(settings: Settings, user: uuid.UUID) -> None:
    """Vinculo `linked` de un usuario: en produccion no hay cola de loves sin vinculo.

    El nombre sale del `user_id` (`uq_lastfm_link_username_key` exige uno distinto por usuario); el secreto es
    ruido aleatorio. Se va solo con `DELETE FROM app_user` (FK `ON DELETE CASCADE`).
    """
    name = f"m24d-{user.hex}"
    await _owner(
        settings,
        "INSERT INTO lastfm_link (user_id, lastfm_username, lastfm_username_key, session_key_ciphertext,"
        " session_key_key_version, status, linked_at, status_changed_at)"
        " VALUES (:u, :name, lower(:name), :ct, 1, 'linked', now(), now())",
        {"u": user, "name": name, "ct": os.urandom(32)},
    )


async def _item(settings: Settings, item_id: uuid.UUID) -> tuple | None:
    rows = await _owner_rows(
        settings, "SELECT track_id, position, added_at FROM playlist_item WHERE id = :id", {"id": item_id}
    )
    return tuple(rows[0]) if rows else None


async def _resolution_state(settings: Settings, resolution_id: uuid.UUID) -> tuple | None:
    rows = await _owner_rows(
        settings, "SELECT track_id, state FROM match_resolution WHERE id = :id", {"id": resolution_id}
    )
    return tuple(rows[0]) if rows else None


async def _rows_as_dicts(settings: Settings, table: str, user: uuid.UUID) -> dict[uuid.UUID, dict]:
    rows = await _owner_rows(settings, f"SELECT * FROM {table} WHERE user_id = :u", {"u": user})
    return {row._mapping["track_id"]: dict(row._mapping) for row in rows}


# ---- playlist_item ----


async def test_playlist_item_round_trips_keeping_id_position_and_added_at(test_db_env: Settings, actor, users) -> None:
    a, b = await _two_tracks(test_db_env)
    item_id = await _playlist_item(test_db_env, users[0], a)
    await _owner(
        test_db_env,
        "UPDATE playlist_item SET position = 7, added_at = :at WHERE id = :id",
        {"at": _OLD, "id": item_id},
    )
    before = await _item(test_db_env, item_id)
    assert before is not None and before[1:] == (7, _OLD)

    merge_id = await _merge(test_db_env, actor, a, b)
    moved = await _item(test_db_env, item_id)
    assert moved is not None and moved[0] == b

    await _undo(test_db_env, actor, merge_id)

    assert await _item(test_db_env, item_id) == (a, 7, _OLD)


async def test_playlist_item_deleted_after_the_merge_does_not_come_back(test_db_env: Settings, actor, users) -> None:
    a, b = await _two_tracks(test_db_env)
    item_id = await _playlist_item(test_db_env, users[0], a)
    merge_id = await _merge(test_db_env, actor, a, b)
    await _owner(test_db_env, "DELETE FROM playlist_item WHERE id = :id", {"id": item_id})

    await _undo(test_db_env, actor, merge_id)

    assert await _item(test_db_env, item_id) is None


async def test_playlist_item_of_a_list_that_changed_owner_is_not_touched(test_db_env: Settings, actor, users) -> None:
    a, b = await _two_tracks(test_db_env)
    item_id = await _playlist_item(test_db_env, users[0], a)
    merge_id = await _merge(test_db_env, actor, a, b)
    await _owner(
        test_db_env,
        "UPDATE playlist SET user_id = :u2 WHERE id = (SELECT playlist_id FROM playlist_item WHERE id = :id)",
        {"u2": users[1], "id": item_id},
    )

    await _undo(test_db_env, actor, merge_id)

    moved = await _item(test_db_env, item_id)
    assert moved is not None and moved[0] == b


async def test_playlist_item_moved_to_a_third_track_after_the_merge_stays_there(
    test_db_env: Settings, actor, users
) -> None:
    a, b = await _two_tracks(test_db_env)
    c = await _track(test_db_env)
    item_id = await _playlist_item(test_db_env, users[0], a)
    merge_id = await _merge(test_db_env, actor, a, b)
    await _owner(test_db_env, "UPDATE playlist_item SET track_id = :c WHERE id = :id", {"c": c, "id": item_id})

    await _undo(test_db_env, actor, merge_id)

    moved = await _item(test_db_env, item_id)
    assert moved is not None and moved[0] == c


# ---- lastfm_loved_item ----


async def test_loved_item_round_trips_with_its_three_field_key(test_db_env: Settings, actor, users) -> None:
    u1 = users[0]
    a, b = await _two_tracks(test_db_env)
    await _loved(test_db_env, u1, a)
    sql = "SELECT user_id, artist_key, title_key, track_id FROM lastfm_loved_item WHERE user_id = :u"

    merge_id = await _merge(test_db_env, actor, a, b)
    assert [tuple(r) for r in await _owner_rows(test_db_env, sql, {"u": u1})] == [(u1, "a-k", "t-k", b)]

    await _undo(test_db_env, actor, merge_id)

    assert [tuple(r) for r in await _owner_rows(test_db_env, sql, {"u": u1})] == [(u1, "a-k", "t-k", a)]


# ---- match_resolution ----


async def test_moved_pending_resolution_returns_to_a_and_stays_pending(test_db_env: Settings, actor, users) -> None:
    a, b = await _two_tracks(test_db_env)
    resolution = await _resolution(test_db_env, a, users[0])
    merge_id = await _merge(test_db_env, actor, a, b)
    assert await _resolution_state(test_db_env, resolution) == (b, "needs_choice")

    await _undo(test_db_env, actor, merge_id)

    assert await _resolution_state(test_db_env, resolution) == (a, "needs_choice")


async def test_pending_dismissed_by_collision_is_pending_again_on_a(test_db_env: Settings, actor, users) -> None:
    a, b = await _two_tracks(test_db_env)
    on_a = await _resolution(test_db_env, a, users[0])
    on_b = await _resolution(test_db_env, b, users[0])
    merge_id = await _merge(test_db_env, actor, a, b)
    assert await _resolution_state(test_db_env, on_a) == (a, "dismissed")

    await _undo(test_db_env, actor, merge_id)

    assert await _resolution_state(test_db_env, on_a) == (a, "needs_choice")
    assert await _resolution_state(test_db_env, on_b) == (b, "needs_choice")


async def test_resolution_no_longer_pending_is_not_put_back(test_db_env: Settings, actor, users) -> None:
    a, b = await _two_tracks(test_db_env)
    resolution = await _resolution(test_db_env, a, users[0])
    merge_id = await _merge(test_db_env, actor, a, b)
    await _owner(test_db_env, "UPDATE match_resolution SET state = 'dismissed' WHERE id = :id", {"id": resolution})

    await _undo(test_db_env, actor, merge_id)

    assert await _resolution_state(test_db_env, resolution) == (b, "dismissed")


# ---- lastfm_love_sent ----


async def test_love_sent_updated_round_trips_with_its_values(test_db_env: Settings, actor, users) -> None:
    u1 = users[0]
    a, b = await _two_tracks(test_db_env)
    await _sent(test_db_env, u1, a)
    await _owner(
        test_db_env,
        "UPDATE lastfm_love_sent SET artist = 'ArA', track = 'TiA', sent_at = :at WHERE user_id = :u",
        {"at": _OLD, "u": u1},
    )
    merge_id = await _merge(test_db_env, actor, a, b)
    assert list(await _rows_as_dicts(test_db_env, "lastfm_love_sent", u1)) == [b]

    await _undo(test_db_env, actor, merge_id)

    rows = await _rows_as_dicts(test_db_env, "lastfm_love_sent", u1)
    assert list(rows) == [a]
    assert (rows[a]["artist"], rows[a]["track"], rows[a]["sent_at"]) == ("ArA", "TiA", _OLD)


async def test_love_sent_recreated_after_the_merge_is_not_relabelled_by_the_undo(
    test_db_env: Settings, actor, users
) -> None:
    """D-369: el row_key (user, track) no distingue la fila movida de una recreada; sent_at si."""
    u1 = users[0]
    a, b = await _two_tracks(test_db_env)
    await _sent(test_db_env, u1, a)  # sent_at = _NOW
    merge_id = await _merge(test_db_env, actor, a, b)
    await _owner(test_db_env, "DELETE FROM lastfm_love_sent WHERE user_id = :u", {"u": u1})
    await _owner(
        test_db_env,
        "INSERT INTO lastfm_love_sent (user_id, track_id, artist, track, sent_at) VALUES (:u, :t, 'New', 'New', :at)",
        {"u": u1, "t": b, "at": _OLD},
    )

    await _undo(test_db_env, actor, merge_id)

    assert await _undone_at(test_db_env, merge_id) is not None
    rows = await _rows_as_dicts(test_db_env, "lastfm_love_sent", u1)
    assert list(rows) == [b]
    assert (rows[b]["artist"], rows[b]["sent_at"]) == ("New", _OLD)


async def test_love_sent_deleted_is_not_restored_and_the_survivor_row_stays(
    test_db_env: Settings, actor, users
) -> None:
    """D-368: la forma `deleted` borro el duplicado; la fila de B ya cubre el tema y reponer seria un segundo love."""
    u1 = users[0]
    await _link_lastfm(test_db_env, u1)
    a, b = await _two_tracks(test_db_env)
    await _sent(test_db_env, u1, a)
    await _sent(test_db_env, u1, b)
    await _owner(
        test_db_env,
        "UPDATE lastfm_love_sent SET artist = 'ArA', track = 'TiA', sent_at = :at WHERE user_id = :u AND track_id = :t",
        {"at": _OLD, "u": u1, "t": a},
    )
    kept_b = (await _rows_as_dicts(test_db_env, "lastfm_love_sent", u1))[b]
    merge_id = await _merge(test_db_env, actor, a, b)
    assert list(await _rows_as_dicts(test_db_env, "lastfm_love_sent", u1)) == [b]
    assert [row[3] for row in await _journal(test_db_env, merge_id, "lastfm_love_sent")] == ["deleted"]

    await _undo(test_db_env, actor, merge_id)

    assert await _undone_at(test_db_env, merge_id) is not None
    rows = await _rows_as_dicts(test_db_env, "lastfm_love_sent", u1)
    assert list(rows) == [b]
    assert rows[b] == kept_b


# ---- lastfm_love_queue ----


async def test_love_queue_updated_keeps_the_worker_state(test_db_env: Settings, actor, users) -> None:
    u1 = users[0]
    a, b = await _two_tracks(test_db_env)
    await _queue(test_db_env, u1, a, state="sending", attempts=3, version=5, claimed_at=_OLD)
    await _owner(
        test_db_env,
        "UPDATE lastfm_love_queue SET next_attempt_at = :at WHERE user_id = :u",
        {"at": _OLD, "u": u1},
    )
    before = (await _rows_as_dicts(test_db_env, "lastfm_love_queue", u1))[a]
    merge_id = await _merge(test_db_env, actor, a, b)
    assert [row[3] for row in await _journal(test_db_env, merge_id, "lastfm_love_queue")] == ["updated"]

    await _undo(test_db_env, actor, merge_id)

    rows = await _rows_as_dicts(test_db_env, "lastfm_love_queue", u1)
    assert list(rows) == [a]
    assert rows[a] == before
    assert (rows[a]["state"], rows[a]["claimed_at"], rows[a]["attempts"], rows[a]["version"]) == (
        "sending",
        _OLD,
        3,
        5,
    )


async def test_love_queue_deleted_is_not_restored_and_the_survivor_row_stays(
    test_db_env: Settings, actor, users
) -> None:
    """D-368: la fila de A (reclamada) no vuelve; la de B queda intacta y el undo termina bien."""
    u1 = users[0]
    await _link_lastfm(test_db_env, u1)
    a, b = await _two_tracks(test_db_env)
    await _queue(test_db_env, u1, a, state="sending", attempts=2, version=4, claimed_at=_OLD)
    await _queue(test_db_env, u1, b)
    before = await _rows_as_dicts(test_db_env, "lastfm_love_queue", u1)
    assert len(before[a]) == 11
    merge_id = await _merge(test_db_env, actor, a, b)
    assert list(await _rows_as_dicts(test_db_env, "lastfm_love_queue", u1)) == [b]
    assert [row[3] for row in await _journal(test_db_env, merge_id, "lastfm_love_queue")] == ["deleted"]

    await _undo(test_db_env, actor, merge_id)

    assert await _undone_at(test_db_env, merge_id) is not None
    after = await _rows_as_dicts(test_db_env, "lastfm_love_queue", u1)
    assert list(after) == [b]
    assert after[b] == before[b]


# ---- lo que el usuario borro al desvincular ----


async def test_what_the_user_deleted_on_unlinking_does_not_come_back_on_undo(
    test_db_env: Settings, actor, users
) -> None:
    """Lo que el usuario borró al desvincular no resucita; un `love` resucitado podría salir a otra cuenta de Last.fm.

    Cubre también la purga de instancia (ToS 9.3): deja el mismo estado, colas vacías y sin `lastfm_link`.
    """
    u1 = users[0]
    await _link_lastfm(test_db_env, u1)
    a, b = await _two_tracks(test_db_env)
    for seed in (_queue, _sent):
        await seed(test_db_env, u1, a)
        await seed(test_db_env, u1, b)
    tables = ("lastfm_love_queue", "lastfm_love_sent")
    kept = {table: await _rows_as_dicts(test_db_env, table, u1) for table in tables}
    merge_id = await _merge(test_db_env, actor, a, b)
    for table in tables:
        assert [row[3] for row in await _journal(test_db_env, merge_id, table)] == ["deleted"]
    await _owner(test_db_env, "DELETE FROM lastfm_link WHERE user_id = :u", {"u": u1})

    await _undo(test_db_env, actor, merge_id)

    assert await _undone_at(test_db_env, merge_id) is not None
    assert await _journal_rows(test_db_env, merge_id) == 0
    for table in tables:
        rows = await _rows_as_dicts(test_db_env, table, u1)
        assert list(rows) == [b], table
        assert rows[b] == kept[table][b]


async def _merged_with_queue_and_sent_on_both(settings: Settings, actor, user: uuid.UUID) -> tuple:
    """`user` vinculado, con cola y enviado sobre A y B; fusiona A en B. Devuelve (merge_id, a, b, lo sembrado)."""
    await _link_lastfm(settings, user)
    a, b = await _two_tracks(settings)
    for seed in (_queue, _sent):
        await seed(settings, user, a)
        await seed(settings, user, b)
    kept = {table: await _rows_as_dicts(settings, table, user) for table in ("lastfm_love_queue", "lastfm_love_sent")}
    merge_id = await _merge(settings, actor, a, b)
    for table in kept:
        assert [row[3] for row in await _journal(settings, merge_id, table)] == ["deleted"]
    return merge_id, a, b, kept


async def test_unlinking_and_linking_again_does_not_resurrect_what_the_first_link_deleted(
    test_db_env: Settings, actor, users
) -> None:
    """Un vínculo nuevo no autoriza a resucitar lo que se borró con el anterior; un `love` resucitado saldría a la cuenta nueva.

    Desvincular y volver a vincular con OTRA cuenta de Last.fm (nombre distinto). Desde D-368 no hay ninguna
    condición sobre el vínculo: la forma `deleted` **no se repone nunca**, así que este caso está cubierto por
    construcción. La prueba se queda como regresión: si alguien volviera a reponerla, cae.
    """
    u1 = users[0]
    merge_id, _a, b, kept = await _merged_with_queue_and_sent_on_both(test_db_env, actor, u1)
    await _owner(test_db_env, "DELETE FROM lastfm_link WHERE user_id = :u", {"u": u1})
    await _owner(
        test_db_env,
        "INSERT INTO lastfm_link (user_id, lastfm_username, lastfm_username_key, session_key_ciphertext,"
        " session_key_key_version, status, linked_at, status_changed_at)"
        " VALUES (:u, :name, lower(:name), :ct, 1, 'linked', now(), now())",
        {"u": u1, "name": f"m24d-other-{u1.hex}", "ct": os.urandom(32)},
    )

    await _undo(test_db_env, actor, merge_id)

    assert await _undone_at(test_db_env, merge_id) is not None
    for table, before in kept.items():
        rows = await _rows_as_dicts(test_db_env, table, u1)
        assert list(rows) == [b], table
        assert rows[b] == before[b]


async def test_reauthorising_the_same_account_loses_nothing_silently_on_undo(
    test_db_env: Settings, actor, users
) -> None:
    """D-368. Re-autorizar la MISMA cuenta tras una sesion caducada (`link_store`: DELETE de la fila del vinculo e
    INSERT de otra con `linked_at = now()`, sin borrar ningun dato) dejaba un `linked_at` posterior al merge; la
    condicion `linked_at <= merged_at` saltaba entonces las filas en silencio y luego se borraba el diario: perdida
    permanente. Este era el caso que perdia datos. Ahora las ramas `deleted` no reponen nada, el undo termina bien, las
    filas de B siguen intactas y el diario queda a cero.
    """
    u1 = users[0]
    merge_id, _a, b, kept = await _merged_with_queue_and_sent_on_both(test_db_env, actor, u1)
    await _owner(test_db_env, "DELETE FROM lastfm_link WHERE user_id = :u", {"u": u1})
    await _link_lastfm(test_db_env, u1)  # mismo lastfm_username, linked_at = now()

    await _undo(test_db_env, actor, merge_id)

    assert await _undone_at(test_db_env, merge_id) is not None
    assert await _journal_rows(test_db_env, merge_id) == 0
    for table, before in kept.items():
        rows = await _rows_as_dicts(test_db_env, table, u1)
        assert list(rows) == [b], table
        assert rows[b] == before[b], table
