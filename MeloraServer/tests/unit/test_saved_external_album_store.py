"""`library/saved_external_album_store.py` (M10 S18 prima) sin base.

El orden real y el `ON CONFLICT` contra datos reales son de la integracion (T5).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from melora.library import saved_external_album_store as store
from melora.platform.pagination import InvalidCursorError, encode_cursor

_USER = uuid.uuid4()
_BROWSE_ID = "MPREb_" + "a" * 11
_DATE = datetime(2026, 10, 17, 9, 0, tzinfo=UTC)
_OTHER_DATE = datetime(2026, 10, 18, 9, 0, tzinfo=UTC)
_LOOKUP = {"user_id": _USER, "provider": "youtube_music", "browse_id": _BROWSE_ID}
_FULL_WHERE = "WHERE user_id = :user_id AND provider = :provider AND browse_id = :browse_id"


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


async def test_guardar_nuevo_inserta_con_id_titulo_artista_y_proveedor_sin_leer() -> None:
    connection = _Connection(_Result(scalar=_DATE))

    saved_at = await store.put_external_save(connection, _USER, _BROWSE_ID, "Titulo", "Artista")  # type: ignore[arg-type]

    assert saved_at == _DATE
    (sql, params), = connection.executed
    assert "INSERT INTO saved_external_album" in sql
    assert "ON CONFLICT (user_id, provider, browse_id) DO NOTHING" in sql
    assert {k: params[k] for k in _LOOKUP} == _LOOKUP
    assert params["title"] == "Titulo"
    assert params["artist_name"] == "Artista"
    assert isinstance(params["id"], uuid.UUID)


async def test_guardar_sin_artista_pasa_none() -> None:
    connection = _Connection(_Result(scalar=_DATE))

    await store.put_external_save(connection, _USER, _BROWSE_ID, "Titulo", None)  # type: ignore[arg-type]

    assert connection.executed[0][1]["artist_name"] is None


async def test_guardar_repetido_devuelve_la_fecha_original_leida() -> None:
    connection = _Connection(_Result(scalar=None), _Result(scalar=_DATE))

    saved_at = await store.put_external_save(connection, _USER, _BROWSE_ID, "Otro", "Otro")  # type: ignore[arg-type]

    assert saved_at == _DATE
    assert "SELECT saved_at" in connection.executed[1][0]
    assert "UPDATE" not in connection.executed[1][0]
    assert connection.executed[1][1] == _LOOKUP


async def test_guardar_con_borrado_concurrente_reintenta_el_insert() -> None:
    connection = _Connection(
        _Result(scalar=None), _Result(scalar=None), _Result(scalar=_OTHER_DATE)
    )

    saved_at = await store.put_external_save(connection, _USER, _BROWSE_ID, "T", None)  # type: ignore[arg-type]

    assert saved_at == _OTHER_DATE
    assert len(connection.executed) == 3
    assert "INSERT INTO" in connection.executed[2][0]


async def test_guardar_con_carrera_triple_relee_la_fecha_en_vez_de_fallar() -> None:
    connection = _Connection(
        _Result(scalar=None), _Result(scalar=None), _Result(scalar=None), _Result(scalar=_DATE)
    )

    saved_at = await store.put_external_save(connection, _USER, _BROWSE_ID, "T", None)  # type: ignore[arg-type]

    assert saved_at == _DATE
    assert "SELECT saved_at" in connection.executed[3][0]


async def test_quitar_filtra_por_usuario_proveedor_y_browse_id() -> None:
    connection = _Connection(_Result())

    await store.delete_external_save(connection, _USER, _BROWSE_ID)  # type: ignore[arg-type]

    (sql, params), = connection.executed
    assert sql.startswith("DELETE FROM saved_external_album")
    assert sql.endswith(_FULL_WHERE)
    assert params == _LOOKUP


async def test_fecha_de_guardado_ausente_es_none_y_filtra_por_usuario() -> None:
    connection = _Connection(_Result(scalar=None))

    assert await store.saved_at_of_external_album(connection, _USER, _BROWSE_ID) is None  # type: ignore[arg-type]
    assert connection.executed[0][0].endswith(_FULL_WHERE)
    assert connection.executed[0][1] == _LOOKUP


async def test_contar_filtra_por_usuario() -> None:
    connection = _Connection(_Result(scalar=3))

    assert await store.count_saved_external_albums(connection, _USER) == 3  # type: ignore[arg-type]
    assert connection.executed[0][1] == {"user_id": _USER}
    assert connection.executed[0][0].endswith("WHERE user_id = :user_id")


async def test_cursor_ilegible_se_rechaza_antes_de_tocar_la_base() -> None:
    connection = _Connection()

    with pytest.raises(InvalidCursorError):
        await store.list_saved_external_albums(
            connection, _USER, cursor="no-es-un-cursor!!", limit=10  # type: ignore[arg-type]
        )

    assert connection.executed == []


async def test_orden_descendente_y_cursor_solo_en_la_segunda_pagina() -> None:
    entity = uuid.uuid4()
    connection = _Connection(_Result(rows=[]), _Result(rows=[]))
    await store.list_saved_external_albums(connection, _USER, cursor=None, limit=5)  # type: ignore[arg-type]
    await store.list_saved_external_albums(
        connection, _USER, cursor=encode_cursor(_DATE, entity), limit=5  # type: ignore[arg-type]
    )

    first, second = connection.executed
    for sql, params in (first, second):
        assert "ORDER BY saved_at DESC, id DESC" in sql
        assert "WHERE user_id = :user_id" in sql
        assert params["user_id"] == _USER
    assert "cursor_saved_at" not in first[1]
    assert "(saved_at, id) < (:cursor_saved_at, :cursor_id)" in second[0]
    assert second[1]["cursor_saved_at"] == _DATE
    assert second[1]["cursor_id"] == entity


async def test_el_listado_conserva_el_orden_y_trae_titulo_artista_e_id() -> None:
    newer, older, artwork = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    rows = [
        SimpleNamespace(
            id=newer,
            provider="youtube_music",
            browse_id="MPREb_new",
            title="A",
            artist_name="X",
            saved_at=_OTHER_DATE,
            artwork_id=artwork,
        ),
        SimpleNamespace(
            id=older,
            provider="youtube_music",
            browse_id="MPREb_old",
            title="B",
            artist_name=None,
            saved_at=_DATE,
            artwork_id=None,
        ),
    ]
    connection = _Connection(_Result(rows=rows))

    page = await store.list_saved_external_albums(connection, _USER, cursor=None, limit=10)  # type: ignore[arg-type]

    assert page == [
        store.SavedExternalAlbum(
            newer, "youtube_music", "MPREb_new", "A", "X", _OTHER_DATE, artwork
        ),
        store.SavedExternalAlbum(older, "youtube_music", "MPREb_old", "B", None, _DATE, None),
    ]
