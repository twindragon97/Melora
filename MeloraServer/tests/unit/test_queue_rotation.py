"""Rotación de la cola (M15 S6b1), sin base real.

La función pura se prueba con datos; el servicio, con las funciones de SQL del
módulo sustituidas por dobles. Que el SQL haga lo que dice es de integración.
"""

from __future__ import annotations

import uuid
from collections import Counter
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest

from melora.acquisition import queue_rotation as module
from melora.acquisition import store
from melora.acquisition.bulk_service import BulkNotFoundError
from melora.acquisition.queue_rotation import (
    DownloadRequestNotFoundError,
    NotInBulkError,
    NotQueuedError,
    OwnRequester,
    QueueItem,
    QueueRotationService,
    rotate_positions,
)


def _item(position: int, *, is_loose: bool = False) -> QueueItem:
    return QueueItem(
        item_id=uuid.uuid4(), position=position, job_id=uuid.uuid4(), is_loose=is_loose
    )


def _apply(queue: list[QueueItem], changes: dict[uuid.UUID, int]) -> list[QueueItem]:
    """El orden resultante: cada item con su posición nueva, por posición."""
    moved = [
        QueueItem(item.item_id, changes.get(item.item_id, item.position), item.job_id, False)
        for item in queue
    ]
    return sorted(moved, key=lambda item: item.position)


def test_rotation_starts_at_tapped_and_sends_the_ones_above_to_the_end() -> None:
    a, b, x, c, d = (_item(position) for position in (0, 1, 2, 3, 4))
    changes = rotate_positions([a, b, x, c, d], x.item_id)
    order = [item.item_id for item in _apply([a, b, x, c, d], changes)]
    assert order == [x.item_id, c.item_id, d.item_id, a.item_id, b.item_id]


def test_rotation_keeps_the_multiset_of_positions_with_gaps() -> None:
    queue = [_item(position) for position in (3, 7, 7, 12, 40)]
    changes = rotate_positions(queue, queue[3].item_id)
    after = _apply(queue, changes)
    assert Counter(item.position for item in after) == Counter(item.position for item in queue)


def test_rotating_the_first_is_the_identity_and_writes_nothing() -> None:
    queue = [_item(position) for position in (0, 1, 2)]
    assert rotate_positions(queue, queue[0].item_id) == {}


def test_rotation_returns_only_the_items_that_move() -> None:
    queue = [_item(position) for position in (0, 1)]
    assert set(rotate_positions(queue, queue[1].item_id)) == {queue[0].item_id, queue[1].item_id}


def test_items_outside_the_queue_are_not_touched() -> None:
    # Q ocupa las posiciones 0, 2 y 4; un item pausado o matching tiene la 1 y la 3.
    queue = [_item(0), _item(2), _item(4)]
    outside = {uuid.uuid4(): 1, uuid.uuid4(): 3}
    changes = rotate_positions(queue, queue[2].item_id)
    assert set(changes).isdisjoint(outside)
    assert changes == {queue[2].item_id: 0, queue[0].item_id: 2, queue[1].item_id: 4}


def test_unknown_tapped_item_is_a_programming_error() -> None:
    with pytest.raises(ValueError):
        rotate_positions([_item(0)], uuid.uuid4())


class _Tx:
    def __init__(self, connection: Any, log: list[str]) -> None:
        self._connection = connection
        self._log = log

    async def __aenter__(self) -> Any:
        return self._connection

    async def __aexit__(self, *args: object) -> bool:
        self._log.append("exit")
        return False


class _Engine:
    def __init__(self, connection: Any, log: list[str]) -> None:
        self._connection = connection
        self._log = log

    def begin(self) -> _Tx:
        return _Tx(self._connection, self._log)

    def connect(self) -> _Tx:
        return _Tx(self._connection, self._log)


class _World:
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.user_id = uuid.uuid4()
        self.bulk_id = uuid.uuid4()
        self.log: list[str] = []
        self.connection = SimpleNamespace()
        self.service = QueueRotationService(engine=_Engine(self.connection, self.log))
        self.queue: list[QueueItem] = []
        self.calls: dict[str, AsyncMock] = {}

        def patch(owner: Any, name: str, value: Any) -> None:
            async def recorded(*args: Any, **kwargs: Any) -> Any:
                self.log.append(name)
                if callable(value):
                    return value(*args, **kwargs)
                return value

            mock = AsyncMock(side_effect=recorded)
            self.calls[name] = mock
            monkeypatch.setattr(owner, name, mock)

        self.patch = patch
        patch(store, "lock_active_request_quota", None)
        patch(store, "recompute_effective_rank", None)
        patch(module, "read_active_bulk_revision", 4)
        patch(module, "read_item_ids_of_track", [])
        patch(module, "read_item_ids_of_external", [])
        patch(module, "lock_bulk_rows", None)
        patch(module, "read_queue", lambda *a, **k: self.queue)
        patch(module, "write_positions", None)
        patch(module, "bump_revision", 5)
        patch(module, "read_own_requester", None)
        patch(module, "read_governing_item_id", None)
        patch(module, "read_download_version", 9)


async def test_bulk_rotation_writes_positions_eff_revision_and_reports_version(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = _World(monkeypatch)
    queue = [_item(0), _item(1), _item(2)]
    world.queue = queue
    track_id = uuid.uuid4()
    world.patch(module, "read_item_ids_of_track", [queue[2].item_id])

    result = await world.service.rotate_bulk_item(
        user_id=world.user_id, bulk_id=world.bulk_id, track_id=track_id
    )

    assert (result.revision, result.version) == (5, 9)
    written = world.calls["write_positions"].await_args.kwargs["new_positions"]
    assert written[queue[2].item_id] == 0
    assert world.calls["recompute_effective_rank"].await_count == 1
    # Orden de §2.5: clave 5, luego filas; la versión se lee tras cerrar la transacción.
    assert world.log.index("lock_active_request_quota") < world.log.index("lock_bulk_rows")
    assert world.log.index("write_positions") < world.log.index("bump_revision")
    assert world.log.index("exit") < world.log.index("read_download_version")


async def test_rotating_the_first_item_writes_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    world = _World(monkeypatch)
    queue = [_item(0), _item(1)]
    world.queue = queue
    world.patch(module, "read_item_ids_of_track", [queue[0].item_id])

    result = await world.service.rotate_bulk_item(
        user_id=world.user_id, bulk_id=world.bulk_id, track_id=uuid.uuid4()
    )

    assert (result.revision, result.version) == (4, 9)
    for name in ("write_positions", "bump_revision", "recompute_effective_rank"):
        assert world.calls[name].await_count == 0


async def test_bulk_rotation_error_order(monkeypatch: pytest.MonkeyPatch) -> None:
    world = _World(monkeypatch)
    kwargs = {"user_id": world.user_id, "bulk_id": world.bulk_id, "track_id": uuid.uuid4()}

    world.patch(module, "read_active_bulk_revision", None)
    with pytest.raises(BulkNotFoundError):  # lote ajeno o no activo, aunque el track exista
        await world.service.rotate_bulk_item(**kwargs)

    world.patch(module, "read_active_bulk_revision", 4)
    world.patch(module, "read_item_ids_of_track", [])
    with pytest.raises(BulkNotFoundError):  # track que no es del lote
        await world.service.rotate_bulk_item(**kwargs)

    outside = _item(0)
    world.patch(module, "read_item_ids_of_track", [outside.item_id])
    world.queue = [_item(1)]
    with pytest.raises(NotQueuedError):  # está en el lote pero no en Q
        await world.service.rotate_bulk_item(**kwargs)


async def test_a_loose_item_in_the_queue_cannot_be_tapped_but_still_counts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = _World(monkeypatch)
    loose, other, tapped = _item(0, is_loose=True), _item(1), _item(2)
    world.queue = [loose, other, tapped]

    world.patch(module, "read_item_ids_of_track", [loose.item_id])
    with pytest.raises(NotQueuedError):
        await world.service.rotate_bulk_item(
            user_id=world.user_id, bulk_id=world.bulk_id, track_id=uuid.uuid4()
        )

    world.patch(module, "read_item_ids_of_track", [tapped.item_id])
    await world.service.rotate_bulk_item(
        user_id=world.user_id, bulk_id=world.bulk_id, track_id=uuid.uuid4()
    )
    written = world.calls["write_positions"].await_args.kwargs["new_positions"]
    assert written[loose.item_id] == 1  # la suelta cuenta en Q para las posiciones


async def test_row_rotation_error_order(monkeypatch: pytest.MonkeyPatch) -> None:
    world = _World(monkeypatch)
    kwargs = {"user_id": world.user_id, "job_id": uuid.uuid4()}

    with pytest.raises(DownloadRequestNotFoundError):  # ajena o inexistente
        await world.service.rotate_download_row(**kwargs)

    # Suelta Y pausada: not_in_bulk gana a not_queued.
    world.patch(module, "read_governing_item_id", uuid.uuid4())
    world.patch(module, "read_own_requester", OwnRequester(is_paused=True, governing_bulk_id=None))
    with pytest.raises(NotInBulkError):
        await world.service.rotate_download_row(**kwargs)

    world.patch(
        module, "read_own_requester", OwnRequester(is_paused=True, governing_bulk_id=world.bulk_id)
    )
    world.patch(module, "read_governing_item_id", uuid.uuid4())
    with pytest.raises(NotQueuedError):  # pausada, sin mirar el job
        await world.service.rotate_download_row(**kwargs)

    world.patch(
        module, "read_own_requester", OwnRequester(is_paused=False, governing_bulk_id=world.bulk_id)
    )
    world.queue = [_item(0)]
    with pytest.raises(NotQueuedError):  # la fila no está en Q
        await world.service.rotate_download_row(**kwargs)


async def test_row_rotation_rotates_the_governing_bulk(monkeypatch: pytest.MonkeyPatch) -> None:
    world = _World(monkeypatch)
    queue = [_item(0), _item(1)]
    world.queue = queue
    world.patch(
        module, "read_own_requester", OwnRequester(is_paused=False, governing_bulk_id=world.bulk_id)
    )
    world.patch(module, "read_governing_item_id", queue[1].item_id)

    result = await world.service.rotate_download_row(user_id=world.user_id, job_id=uuid.uuid4())

    assert (result.revision, result.version) == (5, 9)
    assert world.calls["write_positions"].await_args.kwargs["bulk_id"] == world.bulk_id


async def test_rotating_the_first_item_takes_no_key_and_no_row_locks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = _World(monkeypatch)
    queue = [_item(0), _item(1)]
    world.queue = queue
    world.patch(module, "read_item_ids_of_track", [queue[0].item_id])

    await world.service.rotate_bulk_item(
        user_id=world.user_id, bulk_id=world.bulk_id, track_id=uuid.uuid4()
    )

    # `lock_bulk_rows` es lo único que ejecuta FOR UPDATE.
    for name in ("lock_active_request_quota", "lock_bulk_rows"):
        assert world.calls[name].await_count == 0

    world.log.clear()
    world.patch(
        module, "read_own_requester", OwnRequester(is_paused=False, governing_bulk_id=world.bulk_id)
    )
    world.patch(module, "read_governing_item_id", queue[0].item_id)
    result = await world.service.rotate_download_row(user_id=world.user_id, job_id=uuid.uuid4())

    assert (result.revision, result.version) == (4, 9)
    assert "lock_active_request_quota" not in world.log
    assert "lock_bulk_rows" not in world.log
    assert "write_positions" not in world.log


async def test_rotating_the_second_item_takes_the_key_and_writes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = _World(monkeypatch)
    queue = [_item(0), _item(1)]
    world.queue = queue
    world.patch(module, "read_item_ids_of_track", [queue[1].item_id])

    await world.service.rotate_bulk_item(
        user_id=world.user_id, bulk_id=world.bulk_id, track_id=uuid.uuid4()
    )

    assert world.calls["lock_active_request_quota"].await_count == 1
    assert world.calls["lock_bulk_rows"].await_count == 1
    assert world.calls["write_positions"].await_count == 1


async def test_if_the_tapped_item_becomes_first_under_the_key_nothing_is_written(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = _World(monkeypatch)
    tapped, other = _item(1), _item(0)
    reads = iter([[other, tapped], [tapped, other]])
    world.patch(module, "read_queue", lambda *a, **k: next(reads))
    world.patch(module, "read_item_ids_of_track", [tapped.item_id])

    result = await world.service.rotate_bulk_item(
        user_id=world.user_id, bulk_id=world.bulk_id, track_id=uuid.uuid4()
    )

    assert (result.revision, result.version) == (4, 9)
    assert world.calls["lock_active_request_quota"].await_count == 1
    for name in ("write_positions", "bump_revision", "recompute_effective_rank"):
        assert world.calls[name].await_count == 0


# --- D-243: «Matching…» entra en Q y se rota por external_video_id -----------------


async def test_q_query_does_not_exclude_matching_deferred_items() -> None:
    """`Q` incluye los diferidos de «Matching…» (identity, materialization): la
    consulta no filtra por `deferred_reason` ni recibe la lista de motivos.
    """
    captured: dict[str, Any] = {}

    class _Connection:
        async def execute(self, statement: Any, params: dict[str, Any]) -> list[Any]:
            captured["sql"] = str(statement)
            captured["params"] = params
            return []

    await module.read_queue(_Connection(), user_id=uuid.uuid4(), bulk_id=uuid.uuid4())  # type: ignore[arg-type]

    assert "deferred_reason" not in captured["sql"]
    assert set(captured["params"]) == {"bulk_id", "user_id"}
    assert "item.state = 'deferred'" in captured["sql"]


async def test_external_rotation_finds_the_item_by_external_video_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = _World(monkeypatch)
    queue = [_item(0), _item(1), _item(2)]
    world.queue = queue
    world.patch(module, "read_item_ids_of_external", [queue[2].item_id])

    result = await world.service.rotate_bulk_item(
        user_id=world.user_id, bulk_id=world.bulk_id, external_video_id="abcdefghijk"
    )

    assert (result.revision, result.version) == (5, 9)
    assert world.calls["read_item_ids_of_external"].await_args.kwargs["external_video_id"] == (
        "abcdefghijk"
    )
    assert world.calls["read_item_ids_of_track"].await_count == 0
    written = world.calls["write_positions"].await_args.kwargs["new_positions"]
    assert written[queue[2].item_id] == 0


async def test_external_rotation_error_order(monkeypatch: pytest.MonkeyPatch) -> None:
    world = _World(monkeypatch)
    kwargs = {"user_id": world.user_id, "bulk_id": world.bulk_id, "external_video_id": "abc"}

    world.patch(module, "read_active_bulk_revision", None)
    with pytest.raises(BulkNotFoundError):  # lote ajeno o no activo
        await world.service.rotate_bulk_item(**kwargs)

    world.patch(module, "read_active_bulk_revision", 4)
    with pytest.raises(BulkNotFoundError):  # la externa no es del lote
        await world.service.rotate_bulk_item(**kwargs)

    world.patch(module, "read_item_ids_of_external", [_item(0).item_id])
    world.queue = [_item(1)]
    with pytest.raises(NotQueuedError):  # es del lote pero no está en Q
        await world.service.rotate_bulk_item(**kwargs)


async def test_bulk_rotation_requires_exactly_one_reference(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = _World(monkeypatch)
    base = {"user_id": world.user_id, "bulk_id": world.bulk_id}
    with pytest.raises(ValueError):
        await world.service.rotate_bulk_item(**base)
    with pytest.raises(ValueError):
        await world.service.rotate_bulk_item(
            **base, track_id=uuid.uuid4(), external_video_id="abc"
        )
