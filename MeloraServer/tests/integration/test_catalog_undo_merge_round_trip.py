"""M24d I2d: instantanea antes/despues. Fusionar con todas las tablas sembradas y deshacer deja la base igual.

Las piezas anteriores prueban cada tabla por separado; esta caza lo que se haya olvidado en las doce tablas de
`_SNAPSHOT_TABLES` (una columna que no vuelve, una fila que sobra). La instantanea usa `to_jsonb(t)`: una columna
futura de ellas entra sola. NO cubre una tabla nueva que nadie anada a esa lista.

Quedan FUERA de la foto, porque antes y despues no pueden ser iguales, y se comprueban aparte en la misma prueba:

- Las descargas (`acquisition_job`, `job_requester`, `bulk_download_item`): la fusion las cancela y el undo no las
  relanza (§4.2). Siguen `cancelled` y el undo termino (`undone_at`, diario a cero).
- Las dos colas de Last.fm (`lastfm_love_queue`, `lastfm_love_sent`), por D-368: las filas que el merge BORRO (la forma
  `deleted`, el duplicado) no se reponen, porque la de B ya cubre ese tema y ninguna condicion sobre `lastfm_link`
  distingue un desvinculado de una re-autorizacion. Las movidas (`updated`) si vuelven. Tras el undo: lo de antes menos
  lo que el merge borro, y la fila de B intacta.
"""

from __future__ import annotations

import uuid

from melora.platform.config import Settings
from tests.integration.test_catalog_merge_tracks_audio import _asset, _bind, _recording, audio  # noqa: F401
from tests.integration.test_catalog_merge_tracks_cancel import (  # noqa: F401
    _bulk,
    _item,
    _job,
    _requester,
    cancel,
)
from tests.integration.test_catalog_merge_tracks_likes import (  # noqa: F401
    _NOW,
    _OLD,
    _OLDER,
    _like,
    _queue,
    _sent,
    users,
)
from tests.integration.test_catalog_merge_tracks_private import _loved, _playlist_item, _resolution
from tests.integration.test_catalog_merge_tracks_shared import _album, _album_track, _mix, shared  # noqa: F401
from tests.integration.test_catalog_merge_tracks_skeleton import (  # noqa: F401
    _assert_fails,
    _merge,
    _merged_into,
    _owner_rows,
    _track,
    actor,
)
from tests.integration.test_catalog_undo_merge_gate import _undo
from tests.integration.test_catalog_undo_merge_private import _link_lastfm
from tests.integration.test_catalog_undo_merge_track_rows import _journal_rows, _undone_at

# tabla -> (filtro sobre `t`, orden). `:ids` son las pistas implicadas y `:art` la caratula de A.
_IN_TRACKS = "t.track_id = ANY(:ids)"
_SNAPSHOT_TABLES: dict[str, tuple[str, str]] = {
    "track": ("t.id = ANY(:ids)", "t.id"),
    "artwork": ("t.id = :art", "t.id"),
    "track_like": (_IN_TRACKS, "t.user_id, t.track_id"),
    "playlist_item": (_IN_TRACKS, "t.id"),
    "lastfm_loved_item": (_IN_TRACKS, "t.user_id, t.artist_key, t.title_key"),
    "match_resolution": (_IN_TRACKS, "t.id"),
    "album_track": (_IN_TRACKS, "t.album_id, t.track_id"),
    "mix_candidate_resolution": (_IN_TRACKS, "t.artist_key, t.title_key"),
    "track_asset": (_IN_TRACKS, "t.track_id, t.asset_id"),
    "track_recording": (_IN_TRACKS, "t.id"),
}


async def _snapshot(settings: Settings, tracks: list[uuid.UUID], artwork: uuid.UUID) -> dict[str, list]:
    snapshot = {}
    for table, (where, order) in _SNAPSHOT_TABLES.items():
        rows = await _owner_rows(
            settings,
            f"SELECT to_jsonb(t) FROM {table} t WHERE {where} ORDER BY {order}",
            {"ids": tracks, "art": artwork},
        )
        snapshot[table] = [row[0] for row in rows]
    return snapshot


_LASTFM_TABLES = ("lastfm_love_queue", "lastfm_love_sent")


async def _lastfm_rows(settings: Settings, tracks: list[uuid.UUID]) -> dict[str, dict[tuple, dict]]:
    """Filas de las dos colas de Last.fm por (user_id, track_id), enteras (`to_jsonb`)."""
    rows = {}
    for table in _LASTFM_TABLES:
        found = await _owner_rows(
            settings, f"SELECT user_id, track_id, to_jsonb(t) FROM {table} t WHERE track_id = ANY(:ids)", {"ids": tracks}
        )
        rows[table] = {(row[0], row[1]): row[2] for row in found}
    return rows


def _differences(before: dict[str, list], after: dict[str, list]) -> dict[str, tuple]:
    return {table: (before[table], after[table]) for table in before if before[table] != after[table]}


async def _seed_everything(settings: Settings, actor, users):
    u1, u2, u3 = users
    a, b, c = await _track(settings, artwork=True), await _track(settings), await _track(settings)
    artwork = (await _owner_rows(settings, "SELECT artwork_id FROM track WHERE id = :t", {"t": a}))[0][0]
    # Cadena: C ya fusionada en A; al fusionar A en B, C se comprime hacia B.
    await _merge(settings, actor, c, a)

    await _like(settings, u1, a, _OLD)  # solo en A: inserted
    await _like(settings, u2, a, _OLDER)  # A mas antiguo: updated
    await _like(settings, u2, b, _OLD)
    await _like(settings, u3, a, _OLD)  # B mas antiguo: deleted
    await _like(settings, u3, b, _OLDER)
    await _playlist_item(settings, u1, a)
    await _loved(settings, u1, a)
    await _resolution(settings, a, u1)  # choca con la de B: descartada
    await _resolution(settings, b, u1)
    await _resolution(settings, a, u2)  # se mueve
    for user in (u1, u2):  # dueños de las filas de las dos colas de Last.fm
        await _link_lastfm(settings, user)
    await _queue(settings, u1, a, state="sending", attempts=2, version=3, claimed_at=_OLD)  # se mueve
    await _queue(settings, u2, a, state="sending", attempts=1, version=2, claimed_at=_OLDER)  # choca
    await _queue(settings, u2, b)
    await _sent(settings, u1, a)
    await _sent(settings, u2, a)
    await _sent(settings, u2, b)
    album1, album2 = await _album(settings), await _album(settings)
    await _album_track(settings, album1, a, 1, 3)  # choca
    await _album_track(settings, album1, b, 2, 7)
    await _album_track(settings, album2, a, 1, 5)  # se mueve
    await _mix(settings, "a", "resolved", a)
    primary, other, shared_asset = [await _asset(settings) for _ in range(3)]
    await _bind(settings, a, primary, True)
    await _bind(settings, a, other, False)
    await _bind(settings, a, shared_asset, False)
    await _bind(settings, b, shared_asset, False)  # choca por asset_id
    await _recording(settings, a)
    await _recording(settings, b)
    # Descarga viva de A: la fusion la cancela y el undo no la relanza (§4.2), asi que va fuera de la foto.
    job = await _job(settings, a, "queued")
    requester = await _requester(settings, job, u1, "active")
    item = await _item(settings, await _bulk(settings, u1), 1, a, "active", job_id=job)
    return a, b, c, artwork, (job, requester, item)


async def test_merge_then_undo_leaves_every_table_exactly_as_it_was(
    test_db_env: Settings, actor, users, shared, audio, cancel
) -> None:
    a, b, c, artwork, (job, requester, item) = await _seed_everything(test_db_env, actor, users)
    tracks = [a, b, c]
    before = await _snapshot(test_db_env, tracks, artwork)
    assert all(before[table] for table in _SNAPSHOT_TABLES), {t: len(r) for t, r in before.items()}
    lastfm_before = await _lastfm_rows(test_db_env, tracks)
    assert all(len(rows) == 3 for rows in lastfm_before.values()), lastfm_before

    merge_id = await _merge(test_db_env, actor, a, b)
    merged = await _snapshot(test_db_env, tracks, artwork)
    # Sin esto la prueba seria vacua: el merge tiene que haber cambiado cada tabla sembrada.
    unchanged = [table for table in _SNAPSHOT_TABLES if merged[table] == before[table]]
    assert unchanged == ["artwork"] or unchanged == [], f"tablas que el merge no toco: {unchanged}"
    assert merged != before
    assert await _journal_rows(test_db_env, merge_id) > 0
    assert await _merged_into(test_db_env, a) == b
    assert await _merged_into(test_db_env, c) == b

    await _undo(test_db_env, actor, merge_id)

    after = await _snapshot(test_db_env, tracks, artwork)
    differences = _differences(before, after)
    assert after == before, f"tablas distintas tras el undo: {sorted(differences)}; detalle: {differences}"
    assert await _merged_into(test_db_env, a) is None
    assert await _merged_into(test_db_env, c) == a
    assert await _undone_at(test_db_env, merge_id) is not None
    assert await _journal_rows(test_db_env, merge_id) == 0

    # Last.fm, aparte de la foto (D-368): la fila de u2 sobre A (la `deleted`, choque con la suya sobre B) NO vuelve; la
    # de u1 (movida, `updated`) si, y la de u2 sobre B sigue como estaba.
    lastfm_after = await _lastfm_rows(test_db_env, tracks)
    for table in _LASTFM_TABLES:
        expected = {key: row for key, row in lastfm_before[table].items() if key != (users[1], a)}
        assert len(expected) == 2, table
        assert lastfm_after[table] == expected, table
        assert lastfm_after[table][(users[1], b)] == lastfm_before[table][(users[1], b)], table

    # Descargas, aparte de la foto: la fusion las cancelo y el undo NO las relanza. Sin ramas de `acquisition_job` y
    # `bulk_download_item` en el CASE del undo, aqui salia `case_not_found` y la transaccion entera se iba atras
    # (lo que la comprobacion de `undone_at` de arriba ya detecta; estas aserciones fijan ademas que no se revive nada).
    assert await _owner_rows(
        test_db_env, "SELECT state, terminal_at IS NOT NULL FROM acquisition_job WHERE id = :j", {"j": job}
    ) == [("cancelled", True)]
    assert await _owner_rows(
        test_db_env, "SELECT state FROM bulk_download_item WHERE id = :i", {"i": item}
    ) == [("cancelled",)]
    assert await _owner_rows(
        test_db_env, "SELECT state FROM job_requester WHERE id = :r", {"r": requester}
    ) == [("cancelled",)]


async def test_undo_deletes_only_its_own_journal(test_db_env: Settings, actor, users) -> None:
    u1, u2, _ = users
    a1, b1, a2, b2 = [await _track(test_db_env) for _ in range(4)]
    await _like(test_db_env, u1, a1, _OLD)
    await _like(test_db_env, u2, a2, _OLD)
    first = await _merge(test_db_env, actor, a1, b1)
    second = await _merge(test_db_env, actor, a2, b2)
    kept = await _journal_rows(test_db_env, second)
    assert await _journal_rows(test_db_env, first) > 0 and kept > 0

    await _undo(test_db_env, actor, first)

    assert await _journal_rows(test_db_env, first) == 0
    assert await _journal_rows(test_db_env, second) == kept
    assert await _undone_at(test_db_env, second) is None


async def test_a_blocked_undo_leaves_its_journal_whole(test_db_env: Settings, actor, users) -> None:
    u1, _, _ = users
    a, b, c = [await _track(test_db_env) for _ in range(3)]
    await _like(test_db_env, u1, a, _OLD)
    first = await _merge(test_db_env, actor, a, b)
    await _merge(test_db_env, actor, b, c)
    kept = await _journal_rows(test_db_env, first)
    assert kept > 0

    await _assert_fails("P0M01", _undo(test_db_env, actor, first))

    assert await _journal_rows(test_db_env, first) == kept
    assert await _undone_at(test_db_env, first) is None
