"""`acquisition/bulk_store.py` (M14 S2) sin base.

El SQL contra datos reales (ON CONFLICT, CTE de cancelacion, EXISTS con el job)
es de la prueba de integracion. Aqui: que cada lectura y cambio filtre por
`user_id`, la conversion a enums y la forma de los parametros.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

from melora.acquisition import bulk_store
from melora.acquisition.bulk_store import NewBulkItem
from melora.acquisition.models import (
    TERMINAL_STATES,
    BulkDeferredReason,
    BulkFailureClass,
    BulkItemState,
    BulkSourceKind,
    BulkState,
)

_USER = uuid.uuid4()
_BULK = uuid.uuid4()
_JOB = uuid.uuid4()
_DATE = datetime(2026, 10, 19, 9, 0, tzinfo=UTC)


class _Result:
    def __init__(self, scalar=None, rows=()) -> None:
        self._scalar = scalar
        self._rows = list(rows)

    def scalar_one_or_none(self):
        return self._scalar

    def scalar_one(self):
        return self._scalar

    def first(self):
        return self._rows[0] if self._rows else None

    def all(self):
        return list(self._rows)

    def __iter__(self):
        return iter(self._rows)


class _Connection:
    def __init__(self, *results: _Result) -> None:
        self._results = list(results)
        self.executed: list[tuple[str, object]] = []

    async def execute(self, statement, params=None):  # type: ignore[no-untyped-def]
        self.executed.append((str(statement), params))
        return self._results.pop(0)


def _bulk_row(**overrides):  # type: ignore[no-untyped-def]
    values = dict(
        id=_BULK,
        user_id=_USER,
        source_kind="playlist",
        source_ref="abc",
        created_session_id=None,
        state="active",
        created_at=_DATE,
        finished_at=None,
        cancelled_at=None,
        item_count=3,
        revision=4,
    )
    values.update(overrides)
    return SimpleNamespace(**values)


def _item_row(**overrides):  # type: ignore[no-untyped-def]
    values = dict(
        id=uuid.uuid4(),
        bulk_id=_BULK,
        position=0,
        track_id=uuid.uuid4(),
        variant_key="v",
        external_video_id=None,
        display_snapshot={"title": "t"},
        job_id=None,
        resolution_id=None,
        state="deferred",
        deferred_reason="quota",
        failure_class=None,
        attempts=0,
        next_attempt_at=None,
        created_at=_DATE,
        resolved_at=None,
    )
    values.update(overrides)
    return SimpleNamespace(**values)


async def test_read_bulk_filtra_por_usuario_y_tipa_los_enums() -> None:
    connection = _Connection(_Result(rows=[_bulk_row()]))

    snapshot = await bulk_store.read_bulk(connection, user_id=_USER, bulk_id=_BULK)  # type: ignore[arg-type]

    assert snapshot is not None
    assert snapshot.source_kind is BulkSourceKind.PLAYLIST
    assert snapshot.state is BulkState.ACTIVE
    assert snapshot.revision == 4
    sql, params = connection.executed[0]
    assert "user_id = :user_id" in sql
    assert params == {"bulk_id": _BULK, "user_id": _USER}


async def test_read_bulk_ajeno_o_inexistente_es_none() -> None:
    connection = _Connection(_Result())

    assert await bulk_store.read_bulk(connection, user_id=_USER, bulk_id=_BULK) is None  # type: ignore[arg-type]


async def test_list_bulks_filtra_por_usuario() -> None:
    connection = _Connection(_Result(rows=[_bulk_row(), _bulk_row(state="finished")]))

    snapshots = await bulk_store.list_bulks(connection, user_id=_USER)  # type: ignore[arg-type]

    assert [s.state for s in snapshots] == [BulkState.ACTIVE, BulkState.FINISHED]
    assert "user_id = :user_id" in connection.executed[0][0]


async def test_find_active_bulk_filtra_por_usuario_lista_y_estado() -> None:
    connection = _Connection(_Result())

    found = await bulk_store.find_active_bulk(
        connection,  # type: ignore[arg-type]
        user_id=_USER,
        source_kind=BulkSourceKind.LIKED,
        source_ref="x",
    )

    assert found is None
    sql, params = connection.executed[0]
    assert "user_id = :user_id" in sql and "state = 'active'" in sql
    assert params == {"user_id": _USER, "source_kind": "liked", "source_ref": "x"}


async def test_insert_bulk_devuelve_el_id_o_none_si_ya_hay_activo() -> None:
    created = uuid.uuid4()
    connection = _Connection(_Result(scalar=created), _Result(scalar=None))
    kwargs = dict(
        user_id=_USER,
        source_kind=BulkSourceKind.ALBUM,
        source_ref="r",
        created_session_id=None,
        item_count=2,
    )

    assert await bulk_store.insert_bulk(connection, **kwargs) == created  # type: ignore[arg-type]
    assert await bulk_store.insert_bulk(connection, **kwargs) is None  # type: ignore[arg-type]
    assert "ON CONFLICT" in connection.executed[0][0]
    assert connection.executed[0][1]["source_kind"] == "album"  # type: ignore[index]


async def test_insert_items_sin_items_no_ejecuta_nada() -> None:
    connection = _Connection()

    await bulk_store.insert_items(connection, bulk_id=_BULK, items=[])  # type: ignore[arg-type]

    assert connection.executed == []


async def test_insert_items_serializa_snapshot_y_enums_en_un_solo_execute() -> None:
    connection = _Connection(_Result())
    items = [
        NewBulkItem(
            position=0,
            track_id=uuid.uuid4(),
            variant_key="v",
            external_video_id=None,
            display_snapshot={"title": "a"},
            state=BulkItemState.DEFERRED,
            deferred_reason=BulkDeferredReason.QUOTA,
        ),
        NewBulkItem(
            position=1,
            track_id=None,
            variant_key=None,
            external_video_id="vid",
            display_snapshot={},
            state=BulkItemState.ACTIVE,
        ),
    ]

    await bulk_store.insert_items(connection, bulk_id=_BULK, items=items)  # type: ignore[arg-type]

    assert len(connection.executed) == 1
    rows = connection.executed[0][1]
    assert [row["position"] for row in rows] == [0, 1]  # type: ignore[index,union-attr]
    assert rows[0]["display_snapshot"] == '{"title": "a"}'  # type: ignore[index]
    assert rows[0]["state"] == "deferred" and rows[0]["deferred_reason"] == "quota"  # type: ignore[index]
    assert rows[1]["deferred_reason"] is None  # type: ignore[index]
    assert all(row["bulk_id"] == _BULK for row in rows)  # type: ignore[index,union-attr]


async def test_list_bulk_items_filtra_por_usuario_y_tipa_enums() -> None:
    connection = _Connection(
        _Result(
            rows=[
                _item_row(),
                _item_row(state="failed", deferred_reason=None, failure_class="no_match"),
            ]
        )
    )

    items = await bulk_store.list_bulk_items(connection, user_id=_USER, bulk_id=_BULK)  # type: ignore[arg-type]

    assert items[0].deferred_reason is BulkDeferredReason.QUOTA
    assert items[1].failure_class is BulkFailureClass.NO_MATCH
    assert items[1].deferred_reason is None
    assert "bulk.user_id = :user_id" in connection.executed[0][0]


async def test_cancel_bulk_items_filtra_por_usuario_y_devuelve_los_jobs() -> None:
    connection = _Connection(_Result(rows=[SimpleNamespace(job_id=_JOB)]))

    jobs = await bulk_store.cancel_bulk_items(connection, user_id=_USER, bulk_id=_BULK)  # type: ignore[arg-type]

    assert jobs == [_JOB]
    sql, params = connection.executed[0]
    assert "bulk.user_id = :user_id" in sql
    assert "'deferred', 'active', 'needs_pick'" in sql
    assert params == {"bulk_id": _BULK, "user_id": _USER}


async def test_mark_bulk_cancelled_y_finished_informan_si_cambiaron_algo() -> None:
    connection = _Connection(
        _Result(scalar=_BULK), _Result(scalar=None), _Result(scalar=_BULK), _Result()
    )

    assert await bulk_store.mark_bulk_cancelled(connection, user_id=_USER, bulk_id=_BULK)  # type: ignore[arg-type]
    assert not await bulk_store.mark_bulk_cancelled(connection, user_id=_USER, bulk_id=_BULK)  # type: ignore[arg-type]
    assert await bulk_store.mark_bulk_finished(connection, bulk_id=_BULK)  # type: ignore[arg-type]
    assert "user_id = :user_id" in connection.executed[0][0]
    assert "state = 'active'" in connection.executed[2][0]


async def test_cancel_live_items_for_job_filtra_por_usuario_y_cuenta() -> None:
    connection = _Connection(_Result(rows=[SimpleNamespace(id=1), SimpleNamespace(id=2)]))

    count = await bulk_store.cancel_live_items_for_job(connection, user_id=_USER, job_id=_JOB)  # type: ignore[arg-type]

    assert count == 2
    sql, params = connection.executed[0]
    assert "bulk.user_id = :user_id" in sql
    assert params == {"user_id": _USER, "job_id": _JOB}


async def test_cancel_live_items_for_job_cancela_los_diferidos_de_la_misma_pista() -> None:
    """D-237: un diferido no tiene job_id; se busca por (track_id, variant_key)
    del job y siempre dentro de los lotes del usuario. El comportamiento contra
    datos (otro usuario y otra pista intactos) es de la prueba de integracion.
    """
    connection = _Connection(_Result(rows=[SimpleNamespace(id=1)]))

    await bulk_store.cancel_live_items_for_job(connection, user_id=_USER, job_id=_JOB)  # type: ignore[arg-type]

    sql, params = connection.executed[0]
    normalized = " ".join(sql.split())
    assert "item.state = 'deferred'" in normalized
    assert "(item.track_id, item.variant_key) = ( SELECT job.track_id, job.variant_key" in normalized
    assert "WHERE job.id = :job_id" in normalized
    # El filtro por usuario es comun a las dos ramas (va antes del OR).
    assert normalized.index("bulk.user_id = :user_id") < normalized.index("item.state = 'deferred'")
    assert "deferred_reason = NULL" in normalized
    assert params == {"user_id": _USER, "job_id": _JOB}


async def test_user_has_other_live_item_on_job_filtra_por_usuario() -> None:
    connection = _Connection(_Result(scalar=True), _Result(scalar=False))

    assert await bulk_store.user_has_other_live_item_on_job(connection, user_id=_USER, job_id=_JOB)  # type: ignore[arg-type]
    assert not await bulk_store.user_has_other_live_item_on_job(connection, user_id=_USER, job_id=_JOB)  # type: ignore[arg-type]
    assert "bulk.user_id = :user_id" in connection.executed[0][0]


async def test_bulk_is_in_progress_usa_los_estados_terminales_del_job() -> None:
    connection = _Connection(_Result(scalar=True))

    assert await bulk_store.bulk_is_in_progress(connection, bulk_id=_BULK)  # type: ignore[arg-type]
    sql = connection.executed[0][0]
    assert "'deferred'" in sql
    for state in TERMINAL_STATES:
        assert f"'{state.value}'" in sql


async def test_bulk_is_in_progress_cuenta_needs_pick_como_vivo() -> None:
    connection = _Connection(_Result(scalar=True))

    await bulk_store.bulk_is_in_progress(connection, bulk_id=_BULK)  # type: ignore[arg-type]
    assert "item.state IN ('deferred', 'needs_pick')" in connection.executed[0][0]


async def test_list_idle_active_bulk_ids_usa_la_misma_definicion_de_vivo() -> None:
    connection = _Connection(_Result(rows=[SimpleNamespace(id=_BULK)]))

    assert await bulk_store.list_idle_active_bulk_ids(connection) == [_BULK]  # type: ignore[arg-type]
    assert bulk_store._LIVE_BULK_ITEM_SQL in connection.executed[0][0]
    assert "needs_pick" in connection.executed[0][0]


async def test_mark_bulk_finished_asienta_items_activos_en_la_misma_conexion() -> None:
    connection = _Connection(_Result(scalar=_BULK), _Result())

    assert await bulk_store.mark_bulk_finished(connection, bulk_id=_BULK)  # type: ignore[arg-type]
    settle_sql, params = connection.executed[1]
    assert "'previous_failure'" in settle_sql
    assert "'fulfilled'" in settle_sql
    assert "job.id IS NULL" in settle_sql
    assert params == {"bulk_id": _BULK}


async def test_mark_bulk_finished_sin_cambio_no_asienta_nada() -> None:
    connection = _Connection(_Result(scalar=None))

    assert not await bulk_store.mark_bulk_finished(connection, bulk_id=_BULK)  # type: ignore[arg-type]
    assert len(connection.executed) == 1


async def test_list_settleable_items_mira_lotes_no_cancelados_y_jobs_purgados() -> None:
    connection = _Connection(_Result(rows=[SimpleNamespace(item_id=1, job_state=None)]))

    result = await bulk_store.list_settleable_items(connection, limit=5)  # type: ignore[arg-type]
    assert result[0].job_state is None
    sql = connection.executed[0][0]
    assert "bulk.state <> 'cancelled'" in sql
    assert "job.id IS NULL" in sql


async def test_list_needs_pick_items_tiene_tope_total_y_por_usuario() -> None:
    connection = _Connection(_Result())

    await bulk_store.list_needs_pick_items(connection, per_user_limit=3, limit=9)  # type: ignore[arg-type]
    sql, params = connection.executed[0]
    assert "row_number()" in sql
    assert params == {"per_user_limit": 3, "limit": 9}
