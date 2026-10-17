"""`library/saved_album_store.py` y `followed_artist_store.py` (M10 S8) sin base.

El orden real, `ON CONFLICT` y `album_count` contra datos reales son de
`tests/integration/test_saves_store.py`.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from melora.library import followed_artist_store as follows
from melora.library import saved_album_store as albums
from melora.platform.pagination import InvalidCursorError, encode_cursor

_USER = uuid.uuid4()
_ENTITY = uuid.uuid4()
_DATE = datetime(2026, 10, 17, 9, 0, tzinfo=UTC)
_OTHER_DATE = datetime(2026, 10, 18, 9, 0, tzinfo=UTC)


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
    """Devuelve resultados en orden y recuerda cada consulta ejecutada."""

    def __init__(self, *results: _Result) -> None:
        self._results = list(results)
        self.executed: list[tuple[str, dict]] = []

    async def execute(self, statement, params=None):  # type: ignore[no-untyped-def]
        self.executed.append((str(statement), params))
        return self._results.pop(0)


# --- álbumes guardados -------------------------------------------------------


async def test_guardar_nuevo_devuelve_la_fecha_insertada_sin_leer() -> None:
    connection = _Connection(_Result(scalar=_DATE))

    assert await albums.put_saved_album(connection, _USER, _ENTITY) == _DATE  # type: ignore[arg-type]
    assert len(connection.executed) == 1


async def test_guardar_repetido_devuelve_la_fecha_original_leida() -> None:
    connection = _Connection(_Result(scalar=None), _Result(scalar=_DATE))

    assert await albums.put_saved_album(connection, _USER, _ENTITY) == _DATE  # type: ignore[arg-type]
    assert "INSERT INTO saved_album" in connection.executed[0][0]
    assert "SELECT saved_at" in connection.executed[1][0]
    assert connection.executed[1][1] == {"user_id": _USER, "album_id": _ENTITY}


async def test_guardar_con_borrado_concurrente_reintenta_el_insert() -> None:
    connection = _Connection(
        _Result(scalar=None), _Result(scalar=None), _Result(scalar=_OTHER_DATE)
    )

    assert await albums.put_saved_album(connection, _USER, _ENTITY) == _OTHER_DATE  # type: ignore[arg-type]
    assert len(connection.executed) == 3


async def test_guardar_con_carrera_triple_relee_la_fecha_en_vez_de_fallar() -> None:
    connection = _Connection(
        _Result(scalar=None), _Result(scalar=None), _Result(scalar=None), _Result(scalar=_DATE)
    )

    assert await albums.put_saved_album(connection, _USER, _ENTITY) == _DATE  # type: ignore[arg-type]
    assert "SELECT saved_at" in connection.executed[3][0]


async def test_quitar_un_album_filtra_por_usuario_y_album() -> None:
    connection = _Connection(_Result())

    await albums.delete_saved_album(connection, _USER, _ENTITY)  # type: ignore[arg-type]

    (sql, params), = connection.executed
    assert sql.startswith("DELETE FROM saved_album")
    assert params == {"user_id": _USER, "album_id": _ENTITY}


async def test_fecha_de_guardado_ausente_es_none() -> None:
    connection = _Connection(_Result(scalar=None))

    assert await albums.saved_at_of_album(connection, _USER, _ENTITY) is None  # type: ignore[arg-type]


async def test_albumes_cursor_ilegible_se_rechaza_antes_de_tocar_la_base() -> None:
    connection = _Connection()

    with pytest.raises(InvalidCursorError):
        await albums.list_saved_albums(
            connection, _USER, cursor="no-es-un-cursor!!", limit=10  # type: ignore[arg-type]
        )

    assert connection.executed == []


async def test_albumes_orden_descendente_y_cursor_solo_en_la_segunda_pagina() -> None:
    connection = _Connection(_Result(rows=[]), _Result(rows=[]))
    await albums.list_saved_albums(connection, _USER, cursor=None, limit=5)  # type: ignore[arg-type]
    await albums.list_saved_albums(
        connection, _USER, cursor=encode_cursor(_DATE, _ENTITY), limit=5  # type: ignore[arg-type]
    )

    first, second = connection.executed
    for sql, _params in (first, second):
        assert "ORDER BY saved_at DESC, album_id DESC" in sql
        assert "user_id = :user_id" in sql
    assert "cursor_saved_at" not in first[1]
    assert "(saved_at, album_id) < (:cursor_saved_at, :cursor_album_id)" in second[0]
    assert second[1]["cursor_saved_at"] == _DATE
    assert second[1]["cursor_album_id"] == _ENTITY
    assert first[1]["user_id"] == second[1]["user_id"] == _USER


async def test_albumes_el_listado_conserva_el_orden_de_las_filas() -> None:
    newer, older = uuid.uuid4(), uuid.uuid4()
    rows = [
        SimpleNamespace(album_id=newer, saved_at=_OTHER_DATE),
        SimpleNamespace(album_id=older, saved_at=_DATE),
    ]
    connection = _Connection(_Result(rows=rows))

    page = await albums.list_saved_albums(connection, _USER, cursor=None, limit=10)  # type: ignore[arg-type]

    assert page == [albums.SavedAlbum(newer, _OTHER_DATE), albums.SavedAlbum(older, _DATE)]


# --- artistas seguidos -------------------------------------------------------


async def test_seguir_nuevo_devuelve_la_fecha_insertada_sin_leer() -> None:
    connection = _Connection(_Result(scalar=_DATE))

    assert await follows.put_follow(connection, _USER, _ENTITY) == _DATE  # type: ignore[arg-type]
    assert len(connection.executed) == 1


async def test_seguir_repetido_devuelve_la_fecha_original_leida() -> None:
    connection = _Connection(_Result(scalar=None), _Result(scalar=_DATE))

    assert await follows.put_follow(connection, _USER, _ENTITY) == _DATE  # type: ignore[arg-type]
    assert "INSERT INTO followed_artist" in connection.executed[0][0]
    assert "SELECT followed_at" in connection.executed[1][0]
    assert connection.executed[1][1] == {"user_id": _USER, "artist_id": _ENTITY}


async def test_seguir_con_borrado_concurrente_reintenta_el_insert() -> None:
    connection = _Connection(
        _Result(scalar=None), _Result(scalar=None), _Result(scalar=_OTHER_DATE)
    )

    assert await follows.put_follow(connection, _USER, _ENTITY) == _OTHER_DATE  # type: ignore[arg-type]
    assert len(connection.executed) == 3


async def test_seguir_con_carrera_triple_relee_la_fecha_en_vez_de_fallar() -> None:
    connection = _Connection(
        _Result(scalar=None), _Result(scalar=None), _Result(scalar=None), _Result(scalar=_DATE)
    )

    assert await follows.put_follow(connection, _USER, _ENTITY) == _DATE  # type: ignore[arg-type]
    assert "SELECT followed_at" in connection.executed[3][0]


async def test_dejar_de_seguir_filtra_por_usuario_y_artista() -> None:
    connection = _Connection(_Result())

    await follows.delete_follow(connection, _USER, _ENTITY)  # type: ignore[arg-type]

    (sql, params), = connection.executed
    assert sql.startswith("DELETE FROM followed_artist")
    assert params == {"user_id": _USER, "artist_id": _ENTITY}


async def test_artistas_cursor_ilegible_se_rechaza_antes_de_tocar_la_base() -> None:
    connection = _Connection()

    with pytest.raises(InvalidCursorError):
        await follows.list_followed_artists(
            connection, _USER, cursor="no-es-un-cursor!!", limit=10  # type: ignore[arg-type]
        )

    assert connection.executed == []


async def test_artistas_orden_descendente_y_cursor_solo_en_la_segunda_pagina() -> None:
    connection = _Connection(_Result(rows=[]), _Result(rows=[]))
    await follows.list_followed_artists(connection, _USER, cursor=None, limit=5)  # type: ignore[arg-type]
    await follows.list_followed_artists(
        connection, _USER, cursor=encode_cursor(_DATE, _ENTITY), limit=5  # type: ignore[arg-type]
    )

    first, second = connection.executed
    for sql, _params in (first, second):
        assert "ORDER BY fa.followed_at DESC, fa.artist_id DESC" in sql
        assert "fa.user_id = :user_id" in sql
    assert "cursor_followed_at" not in first[1]
    assert "(fa.followed_at, fa.artist_id) < (:cursor_followed_at, :cursor_artist_id)" in second[0]
    assert second[1]["cursor_followed_at"] == _DATE
    assert second[1]["cursor_artist_id"] == _ENTITY


async def test_album_count_viaja_en_la_misma_consulta_de_la_pagina() -> None:
    with_albums, without_albums = uuid.uuid4(), uuid.uuid4()
    rows = [
        SimpleNamespace(artist_id=with_albums, followed_at=_OTHER_DATE, album_count=4),
        SimpleNamespace(artist_id=without_albums, followed_at=_DATE, album_count=0),
    ]
    connection = _Connection(_Result(rows=rows))

    page = await follows.list_followed_artists(connection, _USER, cursor=None, limit=10)  # type: ignore[arg-type]

    assert len(connection.executed) == 1
    assert "primary_artist_id = fa.artist_id" in connection.executed[0][0]
    assert page == [
        follows.FollowedArtist(with_albums, _OTHER_DATE, 4),
        follows.FollowedArtist(without_albums, _DATE, 0),
    ]
