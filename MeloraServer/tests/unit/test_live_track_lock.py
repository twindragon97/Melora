"""`lock_live_track_ids`: la traduccion de los errores de bloqueo de la base, sin base de datos."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy.exc import DBAPIError

from melora.platform.errors import DatabaseUnavailableError
from melora.platform.live_track import TracksBusyError, lock_live_track_id


class _Rows:
    def one(self) -> object:
        return SimpleNamespace(previous_value="0")

    def __iter__(self):
        return iter([])


class _Connection:
    def __init__(self, fail_with: Exception) -> None:
        self.fail_with = fail_with

    async def execute(self, statement: object, params: dict | None = None) -> _Rows:
        sql = str(statement)
        if "current_setting('lock_timeout')" in sql:
            return _Rows()
        raise self.fail_with


def _failure(sqlstate: str) -> DBAPIError:
    return DBAPIError("SELECT", {}, SimpleNamespace(sqlstate=sqlstate))


async def test_el_vencimiento_sale_como_tracks_busy_error() -> None:
    with pytest.raises(TracksBusyError) as raised:
        await lock_live_track_id(_Connection(_failure("55P03")), uuid.uuid4())
    assert "siguen bloqueadas" in str(raised.value)
    assert issubclass(TracksBusyError, DatabaseUnavailableError)


async def test_el_interbloqueo_sale_como_tracks_busy_error_con_su_propio_mensaje() -> None:
    with pytest.raises(TracksBusyError) as raised:
        await lock_live_track_id(_Connection(_failure("40P01")), uuid.uuid4())
    assert "interbloqueo" in str(raised.value)
    assert "siguen bloqueadas" not in str(raised.value)


async def test_otro_error_de_base_no_se_traduce() -> None:
    with pytest.raises(DBAPIError):
        await lock_live_track_id(_Connection(_failure("XX000")), uuid.uuid4())
