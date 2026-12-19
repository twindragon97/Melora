"""Claves 16 y 17: derivación del `objid`, forma de las sentencias y restauración del `lock_timeout`."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy.exc import DBAPIError

from melora.acquisition.store import _active_request_quota_lock_objid
from melora.data.advisory_lock import (
    acquire_personalization_instance_gate,
    acquire_personalization_user_lock,
    personalization_user_lock_objid,
)
from melora.platform.errors import PersonalizationLockTimeoutError


class _Result:
    def __init__(self, value: Any) -> None:
        self._value = value

    def scalar_one(self) -> Any:
        return self._value


class _LockTimeoutOrigin:
    sqlstate = "55P03"


class _DeadlockOrigin:
    sqlstate = "40P01"


class _FakeConnection:
    def __init__(self, *, previous_timeout: str = "30s", lock_error: BaseException | None = None) -> None:
        self._previous_timeout = previous_timeout
        self._lock_error = lock_error
        self.calls: list[tuple[str, Any]] = []

    async def execute(self, statement: Any, params: Any = None) -> _Result:
        sql = str(statement)
        self.calls.append((sql, params))
        if "pg_advisory" in sql and self._lock_error is not None:
            raise self._lock_error
        return _Result(self._previous_timeout)


def test_el_objid_del_usuario_es_el_mismo_que_el_de_la_clave_5() -> None:
    for _ in range(50):
        user_id = uuid.uuid4()
        assert personalization_user_lock_objid(user_id) == _active_request_quota_lock_objid(user_id)
        assert -(2**31) <= personalization_user_lock_objid(user_id) < 2**31


async def test_la_clave_16_toma_el_lock_por_usuario_y_restaura_el_timeout_previo() -> None:
    user_id = uuid.uuid4()
    connection = _FakeConnection(previous_timeout="45s")

    await acquire_personalization_user_lock(connection, user_id)  # type: ignore[arg-type]

    sqls = [sql for sql, _ in connection.calls]
    assert "current_setting('lock_timeout')" in sqls[0]
    assert "SET LOCAL lock_timeout" in sqls[1]
    assert "pg_advisory_xact_lock(" in sqls[2]
    assert connection.calls[2][1] == {"classid": 16, "objid": personalization_user_lock_objid(user_id)}
    assert "set_config('lock_timeout'" in sqls[3]
    assert connection.calls[3][1] == {"previous": "45s"}


@pytest.mark.parametrize(("exclusive", "function"), [(False, "_shared"), (True, "(")])
async def test_la_clave_17_es_compartida_o_exclusiva_y_restaura_el_timeout(
    exclusive: bool, function: str
) -> None:
    connection = _FakeConnection(previous_timeout="0")

    await acquire_personalization_instance_gate(connection, exclusive=exclusive)  # type: ignore[arg-type]

    lock_sql, lock_params = connection.calls[2]
    assert f"pg_advisory_xact_lock{function}" in lock_sql
    assert lock_params == {"classid": 17, "objid": 0}
    assert connection.calls[3][1] == {"previous": "0"}


async def test_si_el_lock_vence_sale_el_error_tipado_y_no_se_restaura() -> None:
    connection = _FakeConnection(lock_error=DBAPIError("SELECT", {}, _LockTimeoutOrigin()))

    with pytest.raises(PersonalizationLockTimeoutError, match="classid=16"):
        await acquire_personalization_user_lock(connection, uuid.uuid4())  # type: ignore[arg-type]

    assert not any("set_config" in sql for sql, _ in connection.calls)


async def test_otro_error_de_base_de_datos_no_se_disfraza_de_timeout() -> None:
    connection = _FakeConnection(lock_error=DBAPIError("SELECT", {}, _DeadlockOrigin()))

    with pytest.raises(DBAPIError):
        await acquire_personalization_instance_gate(connection, exclusive=True)  # type: ignore[arg-type]
