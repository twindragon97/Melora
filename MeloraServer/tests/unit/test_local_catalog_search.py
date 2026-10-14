"""`interfaces/http/local_catalog_search.py`: lo que se puede fijar sin base (M7 S12).

Que el predicado y el orden den el resultado correcto contra datos reales lo
prueban las de integración (T1).
"""

from __future__ import annotations

import pytest

from melora.catalog.artist_visibility import artist_visible_sql
from melora.interfaces.http import local_catalog_search
from melora.interfaces.http.local_catalog_search import (
    MAX_LOCAL_CATALOG_LIMIT,
    search_local_albums,
    search_local_artists,
)

_ARTIST_SQL = str(local_catalog_search._LOCAL_ARTIST_SEARCH_SQL)
_ALBUM_SQL = str(local_catalog_search._LOCAL_ALBUM_SEARCH_SQL)


class _EmptyResult:
    def all(self) -> list[object]:
        return []


class _RecordingConnection:
    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    async def execute(self, _statement: object, params: dict[str, object]) -> _EmptyResult:
        self.calls.append(params)
        return _EmptyResult()


def test_los_artistas_usan_el_predicado_unico_de_s10() -> None:
    assert artist_visible_sql("ar") in _ARTIST_SQL


def test_el_predicado_va_antes_del_limit() -> None:
    assert _ARTIST_SQL.index(artist_visible_sql("ar")) < _ARTIST_SQL.index("LIMIT :limit")


@pytest.mark.parametrize(
    ("sql", "column"),
    [(_ARTIST_SQL, "ar.name_normalized"), (_ALBUM_SQL, "al.title_normalized")],
)
def test_quita_acentos_en_los_dos_lados_via_la_funcion_inmutable(
    sql: str, column: str
) -> None:
    sides = f"immutable_unaccent(:q) <% immutable_unaccent({column})"
    assert sides in sql
    assert f"word_similarity(immutable_unaccent(:q), immutable_unaccent({column}))" in sql
    assert sql.count("unaccent(") == sql.count("immutable_unaccent(")
    assert "lower(" not in sql


@pytest.mark.parametrize(
    ("sql", "id_column"), [(_ARTIST_SQL, "ar.id"), (_ALBUM_SQL, "al.id")]
)
def test_el_orden_es_similitud_descendente_con_desempate_por_id(
    sql: str, id_column: str
) -> None:
    order_clause = sql.split("ORDER BY", 1)[1]

    assert order_clause.startswith(f" similarity DESC, {id_column} ASC")
    for forbidden in ("created_at", "popular", "requested_at", "play"):
        assert forbidden not in order_clause


def test_los_albumes_no_tienen_filtro_de_visibilidad() -> None:
    assert "EXISTS" not in _ALBUM_SQL


@pytest.mark.parametrize("search", [search_local_artists, search_local_albums])
async def test_una_consulta_que_normaliza_a_vacio_no_toca_la_base(search) -> None:  # type: ignore[no-untyped-def]
    connection = _RecordingConnection()

    assert await search(connection, query="   ", limit=10) == []
    assert connection.calls == []


@pytest.mark.parametrize("search", [search_local_artists, search_local_albums])
@pytest.mark.parametrize(
    ("requested", "expected"),
    [(5, 5), (1000, MAX_LOCAL_CATALOG_LIMIT), (0, 1), (-3, 1)],
)
async def test_el_limite_se_acota(search, requested: int, expected: int) -> None:  # type: ignore[no-untyped-def]
    connection = _RecordingConnection()

    await search(connection, query="queen", limit=requested)

    assert connection.calls[0]["limit"] == expected


async def test_la_consulta_viaja_normalizada_con_normalize_v1() -> None:
    connection = _RecordingConnection()

    await search_local_artists(connection, query="  BeyoncÉ  ", limit=5)  # type: ignore[arg-type]

    assert connection.calls[0]["q"] == "beyoncé"
