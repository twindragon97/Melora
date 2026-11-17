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


async def test_la_singular_resuelve_una_cadena_de_20_y_falla_con_21() -> None:
    first, last, merged = _chain(20)
    assert await lock_live_artist_id(_Connection(merged), first) == last
    first, _, merged = _chain(21)
    with pytest.raises(DatabaseUnavailableError):
        await lock_live_artist_id(_Connection(merged), first)


async def test_lote_mixto_20_junto_a_0_resuelve_los_dos() -> None:
    long_first, long_last, long_merged = _chain(20)
    free = uuid.uuid4()
    result = await lock_live_artist_ids(_Connection(long_merged), [long_first, free])
    assert result == {long_first: long_last, free: free}


async def test_lote_mixto_20_junto_a_21_lanza_e_identifica_el_origen() -> None:
    ok_first, _, ok_merged = _chain(20)
    bad_first, _, bad_merged = _chain(21)
    connection = _Connection({**ok_merged, **bad_merged})
    with pytest.raises(DatabaseUnavailableError) as raised:
        await lock_live_artist_ids(connection, [ok_first, bad_first])
    assert str(bad_first) in str(raised.value)
    assert str(ok_first) not in str(raised.value)


async def test_el_techo_de_saltos_repone_el_tope_antes_de_lanzar() -> None:
    first, _, merged = _chain(21)
    connection = _Connection(merged)
    with pytest.raises(DatabaseUnavailableError):
        await lock_live_artist_id(connection, first)
    assert connection.restored == ["0"]


async def test_el_vencimiento_no_intenta_reponer_el_tope() -> None:
    failure = DBAPIError("SELECT", {}, SimpleNamespace(sqlstate="55P03"))
    connection = _Connection({}, fail_with=failure)
    with pytest.raises(ArtistsBusyError):
        await lock_live_artist_id(connection, uuid.uuid4())
    assert connection.restored == []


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


async def test_el_interbloqueo_sale_como_artists_busy_error_con_su_propio_mensaje() -> None:
    failure = DBAPIError("SELECT", {}, SimpleNamespace(sqlstate="40P01"))
    with pytest.raises(ArtistsBusyError) as raised:
        await lock_live_artist_id(_Connection({}, fail_with=failure), uuid.uuid4())
    assert "interbloqueo" in str(raised.value)
    assert "siguen bloqueados" not in str(raised.value)


async def test_otro_error_de_base_no_se_traduce() -> None:
    failure = DBAPIError("SELECT", {}, SimpleNamespace(sqlstate="XX000"))
    with pytest.raises(DBAPIError):
        await lock_live_artist_id(_Connection({}, fail_with=failure), uuid.uuid4())
