"""M24d I2a-1: la puerta de entrada de `public.catalog_undo_merge` (0072).

El undo exige su propia auditoria (`catalog.track.merge_undone`, `resource_type = 'catalog_merge'`), distinta de la
del merge, escrita en la misma transaccion. Reutiliza los helpers del esqueleto del merge.
"""

from __future__ import annotations

import json
import uuid

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

import pytest

from melora.platform.config import Settings
from tests.integration.test_catalog_merge_tracks_skeleton import (  # noqa: F401  (actor es una fixture)
    _assert_fails,
    _merge,
    _merged_into,
    _owner_rows,
    _sqlstate,
    _track,
    actor,
)

_INSERT_UNDO_AUDIT_SQL = text(
    "INSERT INTO audit_event (id, action, outcome, resource_type, resource_id, actor_kind, actor_user_id, "
    "actor_session_id, change_summary) VALUES (:id, 'catalog.track.merge_undone', 'succeeded', 'catalog_merge', "
    ":resource_id, 'user', :user_id, :session_id, CAST(:summary AS jsonb))"
)
_UNDO_SQL = text("SELECT public.catalog_undo_merge(CAST(:merge_id AS uuid))")


async def _write_undo_audit(connection, actor, audit_merge_id: uuid.UUID) -> None:
    user_id, session_id = actor
    await connection.execute(
        _INSERT_UNDO_AUDIT_SQL,
        {
            "id": uuid.uuid4(),
            "resource_id": str(audit_merge_id),
            "user_id": user_id,
            "session_id": session_id,
            "summary": json.dumps({"merge_id": str(audit_merge_id)}),
        },
    )


async def _undo(settings: Settings, actor, merge_id: uuid.UUID | None, *, audit: str = "ok") -> None:
    """Una transaccion con la auditoria del undo (`ok`), sin ella (`none`), de otro merge (`other`) o la del merge."""
    engine = create_async_engine(settings.app_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            if audit == "ok":
                await _write_undo_audit(connection, actor, merge_id)
            elif audit == "other":
                await _write_undo_audit(connection, actor, uuid.uuid4())
            elif audit in ("merge_action", "wrong_action"):
                # `merge_action`: la fila tal como la escribe el merge (resource_type `track`).
                # `wrong_action`: todo igual que la del undo salvo `action`; es la que aisla esa condicion.
                resource_type = "track" if audit == "merge_action" else "catalog_merge"
                user_id, session_id = actor
                await connection.execute(
                    text(
                        "INSERT INTO audit_event (id, action, outcome, resource_type, resource_id, actor_kind, "
                        "actor_user_id, actor_session_id, change_summary) VALUES (:id, 'catalog.track.merged', "
                        "'succeeded', :resource_type, :resource_id, 'user', :user_id, :session_id, "
                        "CAST(:summary AS jsonb))"
                    ),
                    {
                        "id": uuid.uuid4(),
                        "resource_type": resource_type,
                        "resource_id": str(merge_id),
                        "user_id": user_id,
                        "session_id": session_id,
                        "summary": json.dumps({"merge_id": str(merge_id)}),
                    },
                )
            await connection.execute(_UNDO_SQL, {"merge_id": None if merge_id is None else str(merge_id)})
    finally:
        await engine.dispose()


async def _merged_pair(settings: Settings, actor):
    a, b = [await _track(settings) for _ in range(2)]
    merge_id = await _merge(settings, actor, a, b)
    return a, b, merge_id


async def _undone_at(settings: Settings, merge_id: uuid.UUID):
    return (await _owner_rows(settings, "SELECT undone_at FROM catalog_merge WHERE id = :id", {"id": merge_id}))[0][0]


async def test_undo_of_a_merge_without_journal_restores_the_track(test_db_env: Settings, actor) -> None:
    a, b, merge_id = await _merged_pair(test_db_env, actor)
    assert await _merged_into(test_db_env, a) == b

    await _undo(test_db_env, actor, merge_id)

    assert await _merged_into(test_db_env, a) is None
    rows = await _owner_rows(
        test_db_env, "SELECT undone_at, undone_by_user_id FROM catalog_merge WHERE id = :id", {"id": merge_id}
    )
    assert rows[0][0] is not None
    assert rows[0][1] == actor[0]
    moved = await _owner_rows(
        test_db_env, "SELECT count(*) FROM catalog_merge_moved_row WHERE merge_id = :id", {"id": merge_id}
    )
    assert moved[0][0] == 0


async def test_undoing_twice_is_already_undone(test_db_env: Settings, actor) -> None:
    _, _, merge_id = await _merged_pair(test_db_env, actor)
    await _undo(test_db_env, actor, merge_id)
    await _assert_fails("P0M03", _undo(test_db_env, actor, merge_id))


async def test_missing_audit_row_is_rejected(test_db_env: Settings, actor) -> None:
    a, b, merge_id = await _merged_pair(test_db_env, actor)
    await _assert_fails("P0M20", _undo(test_db_env, actor, merge_id, audit="none"))
    assert await _merged_into(test_db_env, a) == b
    assert await _undone_at(test_db_env, merge_id) is None


async def test_audit_row_with_another_merge_id_is_rejected(test_db_env: Settings, actor) -> None:
    a, b, merge_id = await _merged_pair(test_db_env, actor)
    await _assert_fails("P0M20", _undo(test_db_env, actor, merge_id, audit="other"))
    assert await _merged_into(test_db_env, a) == b
    assert await _undone_at(test_db_env, merge_id) is None


@pytest.mark.parametrize("audit", ["merge_action", "wrong_action"])
async def test_the_merge_audit_row_does_not_authorize_the_undo(
    test_db_env: Settings, actor, audit: str
) -> None:
    a, b, merge_id = await _merged_pair(test_db_env, actor)
    await _assert_fails("P0M20", _undo(test_db_env, actor, merge_id, audit=audit))
    assert await _merged_into(test_db_env, a) == b
    assert await _undone_at(test_db_env, merge_id) is None


async def test_audit_row_committed_in_an_earlier_transaction_is_rejected(
    test_db_env: Settings, actor
) -> None:
    a, b, merge_id = await _merged_pair(test_db_env, actor)
    engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await _write_undo_audit(connection, actor, merge_id)
        with pytest.raises(DBAPIError) as caught:
            async with engine.begin() as connection:
                await connection.execute(_UNDO_SQL, {"merge_id": str(merge_id)})
    finally:
        await engine.dispose()

    assert _sqlstate(caught.value) == "P0M20", str(caught.value)
    assert await _merged_into(test_db_env, a) == b
    assert await _undone_at(test_db_env, merge_id) is None


async def test_null_merge_id_is_invalid_arguments(test_db_env: Settings, actor) -> None:
    await _assert_fails("P0M21", _undo(test_db_env, actor, None, audit="none"))


async def test_unknown_merge_id_is_stale(test_db_env: Settings, actor) -> None:
    await _assert_fails("P0M10", _undo(test_db_env, actor, uuid.uuid4()))


async def _undo_with_audit_fields(
    settings: Settings, actor, merge_id: uuid.UUID, *, actor_kind: str = "user", with_session: bool = True,
    outcome: str = "succeeded",
) -> None:
    """Como `_undo(audit="ok")`, pero con una sola condicion de la auditoria rota: la que se pase."""
    user_id, session_id = actor
    engine = create_async_engine(settings.app_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO audit_event (id, action, outcome, resource_type, resource_id, actor_kind, "
                    "actor_user_id, actor_session_id, change_summary) VALUES (:id, 'catalog.track.merge_undone', "
                    ":outcome, 'catalog_merge', :resource_id, :actor_kind, :user_id, :session_id, "
                    "CAST(:summary AS jsonb))"
                ),
                {
                    "id": uuid.uuid4(),
                    "outcome": outcome,
                    "resource_id": str(merge_id),
                    "actor_kind": actor_kind,
                    "user_id": user_id,
                    "session_id": session_id if with_session else None,
                    "summary": json.dumps({"merge_id": str(merge_id)}),
                },
            )
            await connection.execute(_UNDO_SQL, {"merge_id": str(merge_id)})
    finally:
        await engine.dispose()


@pytest.mark.parametrize(
    "broken",
    [{"actor_kind": "system"}, {"with_session": False}, {"outcome": "failed"}],
    ids=["actor_kind_not_user", "no_session", "outcome_not_succeeded"],
)
async def test_audit_row_with_one_broken_condition_is_rejected(test_db_env: Settings, actor, broken: dict) -> None:
    a, b, merge_id = await _merged_pair(test_db_env, actor)
    await _assert_fails("P0M20", _undo_with_audit_fields(test_db_env, actor, merge_id, **broken))
    assert await _merged_into(test_db_env, a) == b
    assert await _undone_at(test_db_env, merge_id) is None


async def test_audit_row_of_the_helper_with_nothing_broken_is_accepted(test_db_env: Settings, actor) -> None:
    """Control positivo de la prueba de arriba: sin nada roto, la copia del INSERT autoriza el undo. Si esa copia
    derivara (otro `action`, otro `resource_type`), los tres negativos seguirian verdes por el motivo equivocado y
    esta caeria."""
    a, b, merge_id = await _merged_pair(test_db_env, actor)

    await _undo_with_audit_fields(test_db_env, actor, merge_id)

    assert await _merged_into(test_db_env, a) is None
    assert await _undone_at(test_db_env, merge_id) is not None
