"""`lock_live_artist_ids` (M24d-2 S10b-1) sin base de datos: cadenas, tope y vencimiento del bloqueo."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy.exc import DBAPIError

from melora.platform.errors import DatabaseUnavailableError
from melora.platform.live_artist import (
    ArtistsBusyError,
    lock_live_artist_id,
    lock_live_artist_ids,
)


class _Rows:
    def __init__(self, rows: list) -> None:
        self._rows = rows

    def one(self) -> object:
        return SimpleNamespace(previous_value="0")

    def __iter__(self):
        return iter(self._rows)


class _Connection:
    def __init__(self, merged_into: dict, *, fail_with: Exception | None = None) -> None:
        self.merged_into = merged_into
        self.fail_with = fail_with
        self.restored: list[str] = []

    async def execute(self, statement: object, params: dict | None = None) -> _Rows:
        sql = str(statement)
        if "current_setting('lock_timeout')" in sql:
            return _Rows([])
        if "set_config('lock_timeout', :previous" in sql:
            self.restored.append(params["previous"])
            return _Rows([])
        if self.fail_with is not None:
            raise self.fail_with
        assert "FOR KEY SHARE" in sql and "ORDER BY id" in sql
        return _Rows([SimpleNamespace(id=i, merged_into_id=self.merged_into.get(i)) for i in params["ids"]])


def _chain(length: int) -> tuple[uuid.UUID, uuid.UUID, dict]:
    ids = [uuid.uuid4() for _ in range(length + 1)]
    return ids[0], ids[-1], {ids[i]: ids[i + 1] for i in range(length)}


async def test_sin_fusion_devuelve_el_mismo_y_repone_el_tope() -> None:
    artist = uuid.uuid4()
    connection = _Connection({})
    assert await lock_live_artist_id(connection, artist) == artist
    assert connection.restored == ["0"]


async def test_sigue_una_cadena() -> None:
    first, last, merged = _chain(2)
    assert await lock_live_artist_id(_Connection(merged), first) == last


async def test_el_lote_resuelve_cada_uno() -> None:
    first, last, merged = _chain(1)
    free = uuid.uuid4()
    assert await lock_live_artist_ids(_Connection(merged), [first, free]) == {first: last, free: free}


async def test_lote_vacio_no_toca_la_base() -> None:
    assert await lock_live_artist_ids(_Connection({}), []) == {}


async def test_el_tope_es_el_mismo_en_singular_y_en_lote() -> None:
    first, last, merged = _chain(20)
    assert await lock_live_artist_id(_Connection(merged), first) == last
    assert (await lock_live_artist_ids(_Connection(merged), [first]))[first] == last
    first, _, merged = _chain(21)
    with pytest.raises(DatabaseUnavailableError):
        await lock_live_artist_id(_Connection(merged), first)
    with pytest.raises(DatabaseUnavailableError):
        await lock_live_artist_ids(_Connection(merged), [first])


async def test_un_ciclo_lanza() -> None:
    a, b = uuid.uuid4(), uuid.uuid4()
    with pytest.raises(DatabaseUnavailableError):
        await lock_live_artist_id(_Connection({a: b, b: a}), a)


async def test_el_vencimiento_sale_como_artists_busy_error() -> None:
    orig = SimpleNamespace(sqlstate="55P03")
    failure = DBAPIError("SELECT", {}, orig)
    with pytest.raises(ArtistsBusyError):
        await lock_live_artist_id(_Connection({}, fail_with=failure), uuid.uuid4())
    assert issubclass(ArtistsBusyError, DatabaseUnavailableError)


async def test_otro_error_de_base_no_se_traduce() -> None:
    failure = DBAPIError("SELECT", {}, SimpleNamespace(sqlstate="XX000"))
    with pytest.raises(DBAPIError):
        await lock_live_artist_id(_Connection({}, fail_with=failure), uuid.uuid4())
