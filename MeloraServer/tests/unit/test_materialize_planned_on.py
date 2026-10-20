"""`materialize_planned_on` (M14 S4): el núcleo sobre la conexión del llamante. Conexión simulada."""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from melora.audit.search_result_audit import SearchResultDailyCapReachedError
from melora.catalog import search_result_materialization as module
from melora.catalog.materialization import plan_materialization
from melora.providers.catalog import SongDetails

_USER = uuid.uuid4()
_WINNER = uuid.uuid4()


class _Savepoint:
    def __init__(self, connection: _FakeConnection) -> None:
        self._connection = connection

    async def __aenter__(self) -> None:
        self._connection.events.append("savepoint")

    async def __aexit__(self, exc_type: Any, *_rest: Any) -> bool:
        self._connection.events.append("rollback_to_savepoint" if exc_type else "release")
        return False


class _FakeConnection:
    """`scalar` responde en orden: grabación existente, `RETURNING` de la inserción, ganadora."""

    def __init__(self, scalars: list[Any]) -> None:
        self._scalars = list(scalars)
        self.events: list[str] = []

    async def scalar(self, statement: Any, params: dict[str, Any] | None = None) -> Any:
        self.events.append("scalar")
        return self._scalars.pop(0)

    async def execute(self, statement: Any, params: dict[str, Any] | None = None) -> None:
        self.events.append("execute")

    def begin_nested(self) -> _Savepoint:
        return _Savepoint(self)

    def begin(self) -> Any:
        raise AssertionError("el núcleo no debe abrir ni cerrar la transacción del llamante")

    async def commit(self) -> None:
        raise AssertionError("el núcleo no debe hacer COMMIT")

    async def rollback(self) -> None:
        raise AssertionError("el núcleo no debe hacer ROLLBACK de la transacción del llamante")


class _Spy:
    def __init__(self, connection: _FakeConnection, *, cap_reached: bool = False) -> None:
        self.connection = connection
        self.cap_reached = cap_reached
        self.audits: list[tuple[str, uuid.UUID | None]] = []

    async def ensure_under_cap(self, _connection: Any, _user_id: Any, cap: int) -> None:
        self.connection.events.append("cap")
        if self.cap_reached:
            raise SearchResultDailyCapReachedError(limit=cap)

    async def resolve_artist(self, *_args: Any, **_kwargs: Any) -> uuid.UUID:
        self.connection.events.append("artist")
        return uuid.uuid4()

    async def confirmed(self, _connection: Any, *, session_id: uuid.UUID | None, **_rest: Any) -> None:
        self.connection.events.append("audit_confirmed")
        self.audits.append(("confirmed", session_id))

    async def reused(self, _connection: Any, *, session_id: uuid.UUID | None, **_rest: Any) -> None:
        self.connection.events.append("audit_reused")
        self.audits.append(("reused", session_id))

    async def live_track(self, _connection: Any, track_id: uuid.UUID) -> uuid.UUID:
        return track_id


def _rig(
    monkeypatch: pytest.MonkeyPatch, scalars: list[Any], *, cap_reached: bool = False
) -> tuple[_FakeConnection, _Spy]:
    connection = _FakeConnection(scalars)
    spy = _Spy(connection, cap_reached=cap_reached)
    monkeypatch.setattr(module, "_ensure_under_cap", spy.ensure_under_cap)
    monkeypatch.setattr(module, "resolve_artist_for_insert", spy.resolve_artist)
    monkeypatch.setattr(module, "record_search_result_confirmed", spy.confirmed)
    monkeypatch.setattr(module, "record_search_result_reused", spy.reused)
    monkeypatch.setattr(module, "resolve_live_track_id", spy.live_track)
    return connection, spy


def _plan() -> Any:
    return plan_materialization(
        SongDetails(
            video_id="dQw4w9WgXcQ",
            title="Shallow",
            author="Lady Gaga",
            duration_s=215,
            video_type="MUSIC_VIDEO_TYPE_ATV",
            playability_status="OK",
            channel_id=None,
        )
    )


async def _run(connection: _FakeConnection, session_id: uuid.UUID | None) -> Any:
    return await module.materialize_planned_on(
        connection,  # type: ignore[arg-type]
        _plan(),
        user_id=_USER,
        session_id=session_id,
        cap=100,
    )


async def test_alta_normal_libera_el_savepoint_y_audita_como_creada(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connection, spy = _rig(monkeypatch, [None, uuid.uuid4()])
    result = await _run(connection, None)
    assert result.kind == "created"
    assert "release" in connection.events
    assert spy.audits == [("confirmed", None)]


async def test_carrera_perdida_deshace_solo_el_savepoint_y_reutiliza_en_la_misma_conexion(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # grabación existente: no; INSERT ... RETURNING: nada (perdió); relectura: la ganadora.
    connection, spy = _rig(monkeypatch, [None, None, _WINNER])
    session_id = uuid.uuid4()
    result = await _run(connection, session_id)
    assert result.kind == "reused"
    assert result.track_id == _WINNER
    assert "rollback_to_savepoint" in connection.events
    assert "release" not in connection.events
    # El tope se repite tras deshacer, y la auditoría es la de reutilización.
    assert connection.events.count("cap") == 2
    assert spy.audits == [("reused", session_id)]
    # Y el alta de la creación no llegó a auditarse.
    assert connection.events.index("rollback_to_savepoint") < connection.events.index(
        "audit_reused"
    )


async def test_el_tope_diario_sale_tal_cual_y_no_se_escribe_nada(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connection, spy = _rig(monkeypatch, [], cap_reached=True)
    with pytest.raises(SearchResultDailyCapReachedError):
        await _run(connection, uuid.uuid4())
    assert connection.events == ["cap"]
    assert spy.audits == []


async def test_con_grabacion_existente_no_abre_savepoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connection, spy = _rig(monkeypatch, [_WINNER])
    result = await _run(connection, None)
    assert result.kind == "reused"
    assert "savepoint" not in connection.events
    assert spy.audits == [("reused", None)]
