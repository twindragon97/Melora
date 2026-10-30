"""`lastfm/scrobble_enqueue.py` (M22 S5, E-1 y E-2) con una conexión de pega.

El SQL no se ejecuta aquí: la prueba de integración contra PostgreSQL es de `test-verifier`.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from melora.lastfm.scrobble_enqueue import ScrobbleEnqueuer
from melora.playback.models import IncomingListen, ListenOutcome, ListenStatus

_NOW = datetime(2026, 10, 30, 12, 0, tzinfo=timezone.utc)
_USER = uuid.uuid4()
_LINKED_AT = _NOW - timedelta(days=3)
_PAUSE = _NOW + timedelta(hours=1)


class _Result:
    def __init__(self, row: object | None) -> None:
        self._row = row

    def first(self) -> object | None:
        return self._row

    def scalar(self) -> object | None:
        return self._row


class _Connection:
    """Contesta por el texto de la sentencia y guarda las que se ejecutan."""

    def __init__(self, *, linked_at: datetime | None = _LINKED_AT, pause_until=None) -> None:
        self.linked_at = linked_at
        self.pause_until = pause_until
        self.statements: list[tuple[str, dict]] = []

    async def execute(self, statement, params):  # type: ignore[no-untyped-def]
        sql = str(statement)
        self.statements.append((sql, params))
        if "FROM lastfm_link" in sql:
            return _Result(
                None if self.linked_at is None else SimpleNamespace(linked_at=self.linked_at)
            )
        if "FROM track t" in sql:
            return _Result(SimpleNamespace(title="Song", artist="Band", album="Record"))
        if "max(next_attempt_at)" in sql:
            return _Result(self.pause_until)
        return _Result(None)

    def inserts(self) -> list[dict]:
        return [p for sql, p in self.statements if sql.startswith("INSERT INTO scrobble_outbox")]

    def link_reads(self) -> int:
        return sum("FROM lastfm_link" in sql for sql, _ in self.statements)


def _listen(*, started_at: datetime | None = None, duration_ms: int = 190_500) -> IncomingListen:
    return IncomingListen(
        client_listen_id=uuid.uuid4(),
        track_id=uuid.uuid4(),
        started_at=started_at or _NOW - timedelta(hours=1),
        played_ms=95_000,
        duration_ms=duration_ms,
        context_kind="other",
    )


def _recorded(listen: IncomingListen) -> ListenOutcome:
    return ListenOutcome(listen.client_listen_id, ListenStatus.RECORDED, listen_id=uuid.uuid4())


def _enqueuer(connection: _Connection, window_days: int = 14) -> ScrobbleEnqueuer:
    return ScrobbleEnqueuer(connection, _USER, _NOW, window_days)  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_e1_recorded_enqueues_with_copied_names() -> None:
    connection = _Connection()
    listen = _listen()
    outcome = _recorded(listen)

    assert await _enqueuer(connection).enqueue(listen, outcome) is True

    (row,) = connection.inserts()
    assert row["listen_id"] == outcome.listen_id
    assert row["user_id"] == _USER
    assert (row["artist"], row["track"], row["album"]) == ("Band", "Song", "Record")
    assert row["duration_s"] == 190  # truncado, no redondeado
    assert row["timestamp_utc"] == listen.started_at


@pytest.mark.asyncio
async def test_e1_duplicate_and_other_statuses_do_not_enqueue() -> None:
    connection = _Connection()
    listen = _listen()
    for status in (ListenStatus.DUPLICATE, ListenStatus.NOT_COUNTED, ListenStatus.REJECTED):
        outcome = ListenOutcome(listen.client_listen_id, status, listen_id=uuid.uuid4())
        assert await _enqueuer(connection).enqueue(listen, outcome) is False
    assert connection.inserts() == []
    assert connection.statements == []  # ni siquiera se lee el vínculo


@pytest.mark.asyncio
async def test_e1_no_link_does_not_enqueue() -> None:
    connection = _Connection(linked_at=None)
    listen = _listen()
    assert await _enqueuer(connection).enqueue(listen, _recorded(listen)) is False
    assert connection.inserts() == []


@pytest.mark.asyncio
async def test_e1_started_at_border_against_linked_at() -> None:
    connection = _Connection()
    before = _listen(started_at=_LINKED_AT - timedelta(seconds=1))
    at_border = _listen(started_at=_LINKED_AT)
    enqueuer = _enqueuer(connection)

    assert await enqueuer.enqueue(before, _recorded(before)) is False
    assert await enqueuer.enqueue(at_border, _recorded(at_border)) is True
    assert len(connection.inserts()) == 1


@pytest.mark.asyncio
async def test_e1_window_border_counts_from_started_at() -> None:
    connection = _Connection(linked_at=_NOW - timedelta(days=100))
    border = _listen(started_at=_NOW - timedelta(days=14))
    too_old = _listen(started_at=_NOW - timedelta(days=14, seconds=1))
    enqueuer = _enqueuer(connection)

    assert await enqueuer.enqueue(too_old, _recorded(too_old)) is False
    assert await enqueuer.enqueue(border, _recorded(border)) is True


@pytest.mark.asyncio
async def test_e1_auth_error_link_still_enqueues_and_status_is_not_consulted() -> None:
    connection = _Connection()
    listen = _listen()
    await _enqueuer(connection).enqueue(listen, _recorded(listen))
    link_sql = next(sql for sql, _ in connection.statements if "FROM lastfm_link" in sql)
    assert "status" not in link_sql
    assert "FOR SHARE" in link_sql
    assert len(connection.inserts()) == 1


@pytest.mark.asyncio
async def test_e1_two_laps_are_two_rows_and_link_is_read_once() -> None:
    connection = _Connection()
    first, second = _listen(), _listen()
    enqueuer = _enqueuer(connection)

    await enqueuer.enqueue(first, _recorded(first))
    await enqueuer.enqueue(second, _recorded(second))

    rows = connection.inserts()
    assert len(rows) == 2
    assert rows[0]["listen_id"] != rows[1]["listen_id"]
    assert connection.link_reads() == 1


@pytest.mark.asyncio
async def test_e1_missing_link_result_is_remembered_for_the_batch() -> None:
    connection = _Connection(linked_at=None)
    enqueuer = _enqueuer(connection)
    for _ in range(2):
        listen = _listen()
        await enqueuer.enqueue(listen, _recorded(listen))
    # Dos lecturas, no cuatro: la primera y su único reintento (READ COMMITTED tras un revincular);
    # la segunda escucha del lote reutiliza el resultado.
    assert connection.link_reads() == 2


@pytest.mark.asyncio
async def test_e1_sub_second_duration_is_stored_as_unknown() -> None:
    connection = _Connection()
    listen = _listen(duration_ms=900)
    await _enqueuer(connection).enqueue(listen, _recorded(listen))
    assert connection.inserts()[0]["duration_s"] is None


@pytest.mark.asyncio
async def test_e2_enqueue_inherits_current_pause() -> None:
    connection = _Connection(pause_until=_PAUSE)
    listen = _listen()
    await _enqueuer(connection).enqueue(listen, _recorded(listen))
    assert connection.inserts()[0]["next_attempt_at"] == _PAUSE


@pytest.mark.asyncio
async def test_e2_without_pause_next_attempt_is_left_to_the_database_default() -> None:
    connection = _Connection(pause_until=None)
    listen = _listen()
    await _enqueuer(connection).enqueue(listen, _recorded(listen))
    assert connection.inserts()[0]["next_attempt_at"] is None


@pytest.mark.asyncio
async def test_database_failure_propagates() -> None:
    class _Broken(_Connection):
        async def execute(self, statement, params):  # type: ignore[no-untyped-def]
            if str(statement).startswith("INSERT INTO scrobble_outbox"):
                raise OSError("db down")
            return await super().execute(statement, params)

    listen = _listen()
    with pytest.raises(OSError):
        await _enqueuer(_Broken()).enqueue(listen, _recorded(listen))
