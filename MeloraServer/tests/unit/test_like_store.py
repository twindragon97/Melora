"""`library/like_store.py` (M10 S3) sin base: la lógica que no depende de Postgres.

El orden `(liked_at, track_id)`, `ON CONFLICT` y la consulta de `user_state`
contra datos reales son de `tests/integration/test_like_store.py`.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from melora.library import like_store
from melora.platform.pagination import InvalidCursorError

_USER = uuid.uuid4()
_TRACK = uuid.uuid4()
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


async def test_put_nuevo_devuelve_la_fecha_insertada_sin_leer() -> None:
    connection = _Connection(_Result(scalar=_DATE))

    assert await like_store.put_like(connection, _USER, _TRACK) == (_DATE, True)  # type: ignore[arg-type]
    assert len(connection.executed) == 1


async def test_put_repetido_devuelve_la_fecha_original_leida() -> None:
    # El INSERT ... DO NOTHING no devuelve fila; la fecha sale de la lectura.
    connection = _Connection(_Result(scalar=None), _Result(scalar=_DATE))

    assert await like_store.put_like(connection, _USER, _TRACK) == (_DATE, False)  # type: ignore[arg-type]
    assert "INSERT" in connection.executed[0][0]
    assert "SELECT liked_at" in connection.executed[1][0]
    assert connection.executed[1][1] == {"user_id": _USER, "track_id": _TRACK}


async def test_put_con_borrado_concurrente_entre_conflicto_y_lectura_reintenta() -> None:
    connection = _Connection(_Result(scalar=None), _Result(scalar=None), _Result(scalar=_OTHER_DATE))

    assert await like_store.put_like(connection, _USER, _TRACK) == (_OTHER_DATE, True)  # type: ignore[arg-type]
    assert len(connection.executed) == 3


async def test_put_con_carrera_triple_relee_la_fecha_en_vez_de_fallar() -> None:
    # DELETE y otro PUT concurrentes: el reintento tambien hace DO NOTHING, pero la
    # fila existe (la inserto el otro PUT) y se lee su fecha.
    connection = _Connection(
        _Result(scalar=None), _Result(scalar=None), _Result(scalar=None), _Result(scalar=_DATE)
    )

    assert await like_store.put_like(connection, _USER, _TRACK) == (_DATE, False)  # type: ignore[arg-type]
    assert "SELECT liked_at" in connection.executed[3][0]


async def test_cursor_ilegible_se_rechaza_antes_de_tocar_la_base() -> None:
    connection = _Connection()

    with pytest.raises(InvalidCursorError):
        await like_store.list_liked_tracks(
            connection, _USER, cursor="no-es-un-cursor!!", limit=10  # type: ignore[arg-type]
        )

    assert connection.executed == []


async def test_la_primera_pagina_no_lleva_cursor_y_la_segunda_si() -> None:
    from melora.platform.pagination import encode_cursor

    connection = _Connection(_Result(rows=[]), _Result(rows=[]))
    await like_store.list_liked_tracks(connection, _USER, cursor=None, limit=5)  # type: ignore[arg-type]
    await like_store.list_liked_tracks(
        connection, _USER, cursor=encode_cursor(_DATE, _TRACK), limit=5  # type: ignore[arg-type]
    )

    first, second = connection.executed
    assert "cursor_liked_at" not in first[1]
    assert second[1]["cursor_liked_at"] == _DATE
    assert second[1]["cursor_track_id"] == _TRACK
    assert first[1]["user_id"] == second[1]["user_id"] == _USER


async def test_sin_ids_no_se_consulta_nada() -> None:
    connection = _Connection()

    assert await like_store.liked_among(connection, _USER, []) == frozenset()  # type: ignore[arg-type]
    assert await like_store.load_user_states(connection, _USER, []) == {}  # type: ignore[arg-type]
    assert connection.executed == []


async def test_user_state_deduplica_ids_y_todo_sale_filtrado_por_usuario() -> None:
    connection = _Connection(_Result(rows=[]))

    await like_store.load_user_states(connection, _USER, [_TRACK, _TRACK])  # type: ignore[arg-type]

    (_, params), = connection.executed
    assert params == {"user_id": _USER, "track_ids": [_TRACK]}


async def test_in_library_es_el_like_o_una_playlist_viva() -> None:
    liked, in_playlist, neither, both = (uuid.uuid4() for _ in range(4))
    rows = [
        SimpleNamespace(track_id=liked, liked_at=_DATE, in_playlist=False),
        SimpleNamespace(track_id=in_playlist, liked_at=None, in_playlist=True),
        SimpleNamespace(track_id=neither, liked_at=None, in_playlist=False),
        SimpleNamespace(track_id=both, liked_at=_OTHER_DATE, in_playlist=True),
    ]
    connection = _Connection(_Result(rows=rows))

    states = await like_store.load_user_states(
        connection, _USER, [liked, in_playlist, neither, both]  # type: ignore[arg-type]
    )

    assert states == {
        liked: like_store.TrackUserState(is_liked=True, added_at=_DATE, in_library=True),
        in_playlist: like_store.TrackUserState(is_liked=False, added_at=None, in_library=True),
        neither: like_store.TrackUserState(is_liked=False, added_at=None, in_library=False),
        both: like_store.TrackUserState(is_liked=True, added_at=_OTHER_DATE, in_library=True),
    }


async def test_liked_among_devuelve_el_conjunto_de_likes() -> None:
    other = uuid.uuid4()
    connection = _Connection(_Result(rows=[SimpleNamespace(track_id=_TRACK)]))

    liked = await like_store.liked_among(connection, _USER, [_TRACK, other])  # type: ignore[arg-type]

    assert liked == frozenset({_TRACK})


@pytest.fixture(autouse=True)
def _lock_live_track_without_database(monkeypatch):
    # M24d S5: el `FOR KEY SHARE` se prueba contra la base real en integracion; aqui la conexion es de
    # mentira y el orden de sus resultados es lo que se mide.
    async def identity(connection, track_id):
        return track_id

    monkeypatch.setattr(like_store, "lock_live_track_id", identity)
