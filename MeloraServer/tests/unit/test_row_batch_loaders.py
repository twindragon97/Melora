"""Los dos cargadores por lote de M14 S7a filtran por usuario en el SQL (D-83).

Sin base de datos: una conexión falsa captura la consulta y sus parámetros. La
prueba contra Postgres real (otro usuario, mismo track) es de S7-IT.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from melora.acquisition.bulk_store import find_own_live_items_by_track
from melora.matching.store import find_pending_track_ids


class _Result:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def all(self) -> list[Any]:
        return self._rows

    def __iter__(self):  # noqa: ANN204
        return iter(self._rows)


class _FakeConnection:
    def __init__(self) -> None:
        self.statements: list[tuple[str, dict[str, Any]]] = []

    async def execute(self, statement: Any, params: dict[str, Any]) -> _Result:
        self.statements.append((str(statement), params))
        return _Result([])


@pytest.mark.asyncio
async def test_items_de_lote_se_filtran_por_el_usuario_que_mira() -> None:
    connection = _FakeConnection()
    user_id, track_id = uuid.uuid4(), uuid.uuid4()
    result = await find_own_live_items_by_track(
        connection, user_id=user_id, track_ids=[track_id]  # type: ignore[arg-type]
    )
    sql, params = connection.statements[0]
    assert result == {}
    assert "b.user_id = :user_id" in sql
    assert "b.state <> 'cancelled'" in sql
    assert params["user_id"] == user_id


@pytest.mark.asyncio
async def test_pick_pendiente_se_filtra_por_quien_lo_pidio() -> None:
    connection = _FakeConnection()
    user_id, track_id = uuid.uuid4(), uuid.uuid4()
    result = await find_pending_track_ids(
        connection, user_id=user_id, track_ids=[track_id]  # type: ignore[arg-type]
    )
    sql, params = connection.statements[0]
    assert result == frozenset()
    assert "requested_by_user_id = :user_id" in sql
    assert params["user_id"] == user_id


@pytest.mark.asyncio
async def test_sin_pistas_no_hay_consulta() -> None:
    connection = _FakeConnection()
    user_id = uuid.uuid4()
    assert await find_own_live_items_by_track(connection, user_id=user_id, track_ids=[]) == {}  # type: ignore[arg-type]
    assert await find_pending_track_ids(connection, user_id=user_id, track_ids=[]) == frozenset()  # type: ignore[arg-type]
    assert connection.statements == []
