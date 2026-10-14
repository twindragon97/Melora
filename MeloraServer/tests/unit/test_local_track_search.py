"""`interfaces/http/local_track_search.py`: lo que se puede fijar sin base (M7 S11).

Que el filtro y el orden den el resultado correcto contra datos reales lo prueban
las de integración (T1); aquí se fija la forma de la consulta y el manejo de la
entrada.
"""

from __future__ import annotations

import uuid

import pytest

from melora.interfaces.http import local_track_search
from melora.interfaces.http.local_track_search import (
    MAX_LOCAL_TRACK_LIMIT,
    search_local_tracks,
)

_SQL = str(local_track_search._LOCAL_TRACK_SEARCH_SQL)


class _EmptyResult:
    def all(self) -> list[object]:
        return []


class _RecordingConnection:
    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    async def execute(self, _statement: object, params: dict[str, object]) -> _EmptyResult:
        self.calls.append(params)
        return _EmptyResult()


def test_el_orden_es_solo_similitud_descendente_con_desempate_por_id() -> None:
    assert "ORDER BY best.score DESC, t.id ASC" in _SQL


@pytest.mark.parametrize("forbidden", ["created_at", "popular", "requested_at", "play"])
def test_el_orden_no_mira_actividad_de_nadie(forbidden: str) -> None:
    order_clause = _SQL.split("ORDER BY", 1)[1]

    assert forbidden not in order_clause


def test_quita_acentos_en_los_dos_lados_via_la_funcion_inmutable() -> None:
    for column in ("t.title_normalized", "a.name_normalized", "al.title_normalized"):
        assert f"immutable_unaccent(:q) <% immutable_unaccent({column})" in _SQL
        assert (
            f"word_similarity(immutable_unaccent(:q), immutable_unaccent({column}))" in _SQL
        )
    assert _SQL.count("unaccent(") == _SQL.count("immutable_unaccent(")
    assert " similarity(" not in _SQL
    assert "lower(" not in _SQL


def test_el_filtro_exige_audio_available_o_solicitud_propia_viva() -> None:
    assert "aas.state = 'available'" in _SQL
    assert "jr.user_id = :user_id" in _SQL
    assert "jr.state IN ('active', 'paused')" in _SQL
    assert "j.state NOT IN" in _SQL


def test_el_filtro_va_antes_del_limit() -> None:
    assert _SQL.index("aas.state = 'available'") < _SQL.index("LIMIT :limit")


async def test_una_consulta_que_normaliza_a_vacio_no_toca_la_base() -> None:
    connection = _RecordingConnection()

    hits = await search_local_tracks(
        connection, user_id=uuid.uuid4(), query="   ", limit=10  # type: ignore[arg-type]
    )

    assert hits == []
    assert connection.calls == []


@pytest.mark.parametrize(
    ("requested", "expected"),
    [(5, 5), (1000, MAX_LOCAL_TRACK_LIMIT), (0, 1), (-3, 1)],
)
async def test_el_limite_se_acota(requested: int, expected: int) -> None:
    connection = _RecordingConnection()

    await search_local_tracks(
        connection, user_id=uuid.uuid4(), query="queen", limit=requested  # type: ignore[arg-type]
    )

    assert connection.calls[0]["limit"] == expected


async def test_la_consulta_viaja_normalizada_con_normalize_v1() -> None:
    connection = _RecordingConnection()

    await search_local_tracks(
        connection, user_id=uuid.uuid4(), query="  BeyoncÉ  ", limit=5  # type: ignore[arg-type]
    )

    assert connection.calls[0]["q"] == "beyoncé"
