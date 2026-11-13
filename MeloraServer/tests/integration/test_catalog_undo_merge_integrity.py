"""M24d H8: el manejador `P0M23` de `catalog_undo_merge` (0072) contra `melora_ci`.

El manejador es el unico sitio que garantiza que un error de integridad sale sin su `DETAIL` (`Key (user_id,
track_id)=(...)`, `Failing row contains (...)`), que lleva datos privados. Cada prueba provoca el choque por un camino
que las ramas `deleted` de la funcion no cubren con su `ON CONFLICT`, y comprueba el SQLSTATE **y** que el texto, con
toda la cadena de causas, no trae ni el detalle ni los ids de nadie.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy.exc import DBAPIError

from melora.platform.config import Settings
from tests.integration.test_catalog_merge_tracks_audio import _asset, _bind, _recording, audio  # noqa: F401
from tests.integration.test_catalog_merge_tracks_shared import _album, _album_track, shared  # noqa: F401
from tests.integration.test_catalog_merge_tracks_skeleton import (  # noqa: F401  (actor es una fixture)
    _merge,
    _merged_into,
    _owner,
    _owner_rows,
    _sqlstate,
    _track,
    actor,
)
from tests.integration.test_catalog_undo_merge_gate import _undo
from tests.integration.test_catalog_undo_merge_audio import _undone_and_journal


def _whole_error_text(error: BaseException) -> str:
    """El mensaje de todos los eslabones de la cadena (`orig`, `__cause__`, `__context__`), no solo `str(error)`."""
    seen: list[BaseException] = []
    pending: list[BaseException | None] = [error]
    while pending:
        current = pending.pop()
        if current is None or any(current is s for s in seen):
            continue
        seen.append(current)
        pending.extend([getattr(current, "orig", None), current.__cause__, current.__context__])
    parts = []
    for item in seen:
        parts.append(str(item))
        parts.append(repr(item))
        for attribute in ("detail", "message_detail", "message_primary", "message"):
            value = getattr(item, attribute, None)
            if value:
                parts.append(str(value))
    return "\n".join(parts)


async def _assert_integrity_error_without_detail(awaitable, forbidden_ids: list) -> None:
    with pytest.raises(DBAPIError) as caught:
        await awaitable
    assert _sqlstate(caught.value) == "P0M23", str(caught.value)
    text = _whole_error_text(caught.value)
    assert "Key (" not in text, text
    assert "Failing row contains" not in text, text
    for identifier in forbidden_ids:
        assert str(identifier) not in text, text


async def test_album_position_taken_after_the_merge_is_integrity_error_without_detail(
    test_db_env: Settings, actor, shared
) -> None:
    a, b, c = [await _track(test_db_env) for _ in range(3)]
    album = await _album(test_db_env)
    await _album_track(test_db_env, album, a, 1, 3)
    await _album_track(test_db_env, album, b, 2, 7)
    merge_id = await _merge(test_db_env, actor, a, b)
    state_before = await _undone_and_journal(test_db_env, merge_id)
    assert state_before[0] is None and state_before[1] > 0
    # La posicion que tenia A, ocupada por otra pista: reinsertar la fila de A choca con ux_album_track_position.
    await _album_track(test_db_env, album, c, 1, 3)

    await _assert_integrity_error_without_detail(_undo(test_db_env, actor, merge_id), [actor[0], a, b, c, album])

    assert await _undone_and_journal(test_db_env, merge_id) == state_before
    assert await _merged_into(test_db_env, a) == b


async def test_recording_given_to_the_survivor_after_the_merge_is_integrity_error_without_detail(
    test_db_env: Settings, actor, audio
) -> None:
    a, b, c = [await _track(test_db_env) for _ in range(3)]
    await _bind(test_db_env, a, await _asset(test_db_env), True)
    await _recording(test_db_env, a)
    await _recording(test_db_env, b)
    merge_id = await _merge(test_db_env, actor, a, b)
    state_before = await _undone_and_journal(test_db_env, merge_id)
    assert state_before[0] is None and state_before[1] > 0
    # Tras el cruce, B tiene la grabacion original de A. Se la quita y se le da una nueva: la rama `deleted` del undo
    # reinserta la original de B en B y choca con ux_track_recording_one_per_track, que su ON CONFLICT (id) no cubre.
    await _owner(test_db_env, "DELETE FROM track_recording WHERE track_id = :b", {"b": b})
    await _recording(test_db_env, b)

    await _assert_integrity_error_without_detail(_undo(test_db_env, actor, merge_id), [actor[0], a, b, c])

    assert await _undone_and_journal(test_db_env, merge_id) == state_before
    assert await _merged_into(test_db_env, a) == b
