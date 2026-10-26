"""`library/followed_external_artist_store.py` (M10 S15) sin base.

El orden real y el `ON CONFLICT` contra datos reales son de la integracion (T4).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from melora.library import followed_external_artist_store as store
from melora.platform.pagination import InvalidCursorError, encode_cursor

_USER = uuid.uuid4()
_BROWSE_ID = "UC" + "a" * 22
_DATE = datetime(2026, 10, 17, 9, 0, tzinfo=UTC)
_OTHER_DATE = datetime(2026, 10, 18, 9, 0, tzinfo=UTC)
_LOOKUP = {"user_id": _USER, "provider": "youtube_music", "browse_id": _BROWSE_ID}


class _Result:
    def __init__(self, scalar=None, rows=()) -> None:
        self._scalar = scalar
        self._rows = list(rows)

    def scalar_one_or_none(self):
        return self._scalar

    def scalar_one(self):
        assert self._scalar is not None, "scalar_one sobre un resultado vacio"
        return self._scalar

    def __iter__(self):
        return iter(self._rows)


class _Connection:
    def __init__(self, *results: _Result) -> None:
        self._results = list(results)
        self.executed: list[tuple[str, dict]] = []

    async def execute(self, statement, params=None):  # type: ignore[no-untyped-def]
        self.executed.append((str(statement), params))
        return self._results.pop(0)


async def test_seguir_nuevo_inserta_con_id_nombre_y_proveedor_sin_leer() -> None:
    connection = _Connection(_Result(scalar=_DATE))

    assert await store.put_external_follow(connection, _USER, _BROWSE_ID, "Nombre") == _DATE  # type: ignore[arg-type]

    (sql, params), = connection.executed
    assert "INSERT INTO followed_external_artist" in sql
    assert "ON CONFLICT (user_id, provider, browse_id) DO NOTHING" in sql
    assert {k: params[k] for k in _LOOKUP} == _LOOKUP
    assert params["name"] == "Nombre"
    assert isinstance(params["id"], uuid.UUID)


async def test_seguir_repetido_devuelve_la_fecha_original_leida() -> None:
    connection = _Connection(_Result(scalar=None), _Result(scalar=_DATE))

    assert await store.put_external_follow(connection, _USER, _BROWSE_ID, "Otro") == _DATE  # type: ignore[arg-type]
    assert "SELECT followed_at" in connection.executed[1][0]
    assert "UPDATE" not in connection.executed[1][0]
    assert connection.executed[1][1] == _LOOKUP


async def test_seguir_con_borrado_concurrente_reintenta_el_insert() -> None:
    connection = _Connection(
        _Result(scalar=None), _Result(scalar=None), _Result(scalar=_OTHER_DATE)
    )

    assert await store.put_external_follow(connection, _USER, _BROWSE_ID, "N") == _OTHER_DATE  # type: ignore[arg-type]
    assert len(connection.executed) == 3
    assert "INSERT INTO" in connection.executed[2][0]


async def test_seguir_con_carrera_triple_relee_la_fecha_en_vez_de_fallar() -> None:
    connection = _Connection(
        _Result(scalar=None), _Result(scalar=None), _Result(scalar=None), _Result(scalar=_DATE)
    )

    assert await store.put_external_follow(connection, _USER, _BROWSE_ID, "N") == _DATE  # type: ignore[arg-type]
    assert "SELECT followed_at" in connection.executed[3][0]


async def test_dejar_de_seguir_filtra_por_usuario_proveedor_y_browse_id() -> None:
    connection = _Connection(_Result())

    await store.delete_external_follow(connection, _USER, _BROWSE_ID)  # type: ignore[arg-type]

    (sql, params), = connection.executed
    assert sql.startswith("DELETE FROM followed_external_artist")
    assert sql.endswith("WHERE user_id = :user_id AND provider = :provider AND browse_id = :browse_id")
    assert params == _LOOKUP


async def test_fecha_de_seguimiento_ausente_es_none_y_filtra_por_usuario() -> None:
    connection = _Connection(_Result(scalar=None))

    assert await store.followed_at_of_external_artist(connection, _USER, _BROWSE_ID) is None  # type: ignore[arg-type]
    assert connection.executed[0][1] == _LOOKUP


async def test_contar_filtra_por_usuario() -> None:
    connection = _Connection(_Result(scalar=3))

    assert await store.count_followed_external_artists(connection, _USER) == 3  # type: ignore[arg-type]
    assert connection.executed[0][1] == {"user_id": _USER}
    assert connection.executed[0][0].endswith("WHERE user_id = :user_id")


async def test_cursor_ilegible_se_rechaza_antes_de_tocar_la_base() -> None:
    connection = _Connection()

    with pytest.raises(InvalidCursorError):
        await store.list_followed_external_artists(
            connection, _USER, cursor="no-es-un-cursor!!", limit=10  # type: ignore[arg-type]
        )

    assert connection.executed == []


async def test_orden_descendente_y_cursor_solo_en_la_segunda_pagina() -> None:
    entity = uuid.uuid4()
    connection = _Connection(_Result(rows=[]), _Result(rows=[]))
    await store.list_followed_external_artists(connection, _USER, cursor=None, limit=5)  # type: ignore[arg-type]
    await store.list_followed_external_artists(
        connection, _USER, cursor=encode_cursor(_DATE, entity), limit=5  # type: ignore[arg-type]
    )

    first, second = connection.executed
    for sql, params in (first, second):
        assert "ORDER BY followed_at DESC, id DESC" in sql
        assert "user_id = :user_id" in sql
        assert params["user_id"] == _USER
    assert "cursor_followed_at" not in first[1]
    assert "(followed_at, id) < (:cursor_followed_at, :cursor_id)" in second[0]
    assert second[1]["cursor_followed_at"] == _DATE
    assert second[1]["cursor_id"] == entity


async def test_el_listado_conserva_el_orden_y_trae_nombre_e_id() -> None:
    newer, older, artwork = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    rows = [
        SimpleNamespace(
            id=newer,
            provider="youtube_music",
            browse_id="UCnew",
            name="A",
            followed_at=_OTHER_DATE,
            artwork_id=artwork,
        ),
        SimpleNamespace(
            id=older,
            provider="youtube_music",
            browse_id="UCold",
            name="B",
            followed_at=_DATE,
            artwork_id=None,
        ),
    ]
    connection = _Connection(_Result(rows=rows))

    page = await store.list_followed_external_artists(connection, _USER, cursor=None, limit=10)  # type: ignore[arg-type]

    assert page == [
        store.FollowedExternalArtist(newer, "youtube_music", "UCnew", "A", _OTHER_DATE, artwork),
        store.FollowedExternalArtist(older, "youtube_music", "UCold", "B", _DATE, None),
    ]
