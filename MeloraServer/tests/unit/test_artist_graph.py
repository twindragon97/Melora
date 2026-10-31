"""S8: qué semillas tocan, cuándo vence su caché y qué se pide, sin base ni red."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from melora.lastfm.artist_graph import (
    EMPTY_REFRESH,
    FILLED_REFRESH,
    SIMILAR,
    STATUS_EMPTY,
    STATUS_OK,
    STATUS_UNKNOWN,
    TAGS,
    CachedArtist,
    GraphSeed,
    GraphWork,
    graph_request,
    is_unknown_artist,
    next_due_for,
    pick_graph_work,
    replaces_rows,
    status_for,
)
from melora.providers.lastfm_client import LastFmReadError, LastFmReadErrorKind

NOW = datetime(2026, 10, 31, 12, 0, 0, tzinfo=UTC)
PAST = NOW - timedelta(minutes=1)
FUTURE = NOW + timedelta(days=3)
A = GraphSeed("a", "Artista A")
B = GraphSeed("b", "Artista B")


def _pick(seeds, cached=None, deferred=None):  # noqa: ANN001, ANN202
    return pick_graph_work(seeds, cached or {}, deferred or {}, NOW)


@pytest.mark.parametrize(
    ("cached", "expected"),
    [
        ({}, GraphWork(A, SIMILAR)),
        ({"a": CachedArtist(None, None)}, GraphWork(A, SIMILAR)),
        ({"a": CachedArtist(PAST, FUTURE)}, GraphWork(A, SIMILAR)),
        ({"a": CachedArtist(NOW, FUTURE)}, GraphWork(A, SIMILAR)),  # vence justo ahora
        ({"a": CachedArtist(FUTURE, None)}, GraphWork(A, TAGS)),
        ({"a": CachedArtist(FUTURE, PAST)}, GraphWork(A, TAGS)),
        ({"a": CachedArtist(FUTURE, FUTURE)}, GraphWork(B, SIMILAR)),
        ({"a": CachedArtist(FUTURE, FUTURE), "b": CachedArtist(FUTURE, FUTURE)}, None),
    ],
    ids=["sin_fila", "fila_sin_plazos", "similar_vencido", "vence_ahora", "solo_tags", "tags_vencidas",
         "pasa_a_la_siguiente", "todo_vigente"],
)
def test_que_semilla_y_que_peticion_tocan(cached, expected) -> None:  # noqa: ANN001
    assert _pick([A, B], cached) == expected


def test_el_orden_de_las_semillas_manda() -> None:
    assert _pick([B, A]) == GraphWork(B, SIMILAR)


def test_sin_semillas_no_hay_trabajo() -> None:
    assert _pick([]) is None


def test_un_aplazamiento_en_memoria_salta_esa_peticion_hasta_su_plazo() -> None:
    assert _pick([A], deferred={("a", SIMILAR): FUTURE}) == GraphWork(A, TAGS)
    assert _pick([A], deferred={("a", SIMILAR): PAST}) == GraphWork(A, SIMILAR)
    both = {("a", SIMILAR): FUTURE, ("a", TAGS): FUTURE}
    assert _pick([A], deferred=both) is None


def test_la_caja_de_una_peticion_no_depende_de_quien_la_pide() -> None:
    """Nada de `GraphWork` ni `CachedArtist` lleva usuario: la caché es compartida."""
    assert set(GraphWork.__slots__) == {"seed", "kind"}
    assert set(CachedArtist.__slots__) == {
        "similar_next_due_at", "tags_next_due_at", "artist_name", "similar_status", "tags_status",
    }
    assert set(GraphSeed.__slots__) == {"artist_key", "artist_name"}


def test_las_peticiones_llevan_autocorrect_y_el_limite_de_similares() -> None:
    assert graph_request(GraphWork(A, SIMILAR)) == (
        "artist.getSimilar", {"artist": "Artista A", "autocorrect": "1", "limit": "20"},
    )
    assert graph_request(GraphWork(A, TAGS)) == (
        "artist.getTopTags", {"artist": "Artista A", "autocorrect": "1"},
    )


@pytest.mark.parametrize(
    ("status", "refresh"),
    [(STATUS_OK, FILLED_REFRESH), (STATUS_EMPTY, EMPTY_REFRESH), (STATUS_UNKNOWN, EMPTY_REFRESH)],
)
def test_plazo_de_la_cache_segun_el_resultado(status: str, refresh: timedelta) -> None:
    assert next_due_for(status, NOW, 0.0, 0.10) == NOW + refresh
    assert next_due_for(status, NOW, 0.5, 0.10) == NOW + refresh * 1.10  # el jitter se acota
    assert next_due_for(status, NOW, -1.0, 0.10) == NOW + refresh


def test_los_plazos_son_30_y_7_dias() -> None:
    assert (FILLED_REFRESH, EMPTY_REFRESH) == (timedelta(days=30), timedelta(days=7))


def test_estado_segun_el_numero_de_filas() -> None:
    assert (status_for(3), status_for(0)) == (STATUS_OK, STATUS_EMPTY)


def test_solo_el_error_6_de_artist_es_desconocido() -> None:
    assert is_unknown_artist(LastFmReadError(LastFmReadErrorKind.UNKNOWN_ENTITY, "artist.getSimilar", 6))
    for kind in (LastFmReadErrorKind.UNKNOWN_USER, LastFmReadErrorKind.UNREADABLE, LastFmReadErrorKind.TRANSIENT):
        assert not is_unknown_artist(LastFmReadError(kind, "artist.getSimilar"))


@pytest.mark.parametrize(
    ("new_status", "previous_status", "replaces"),
    [
        (STATUS_OK, None, True),
        (STATUS_OK, STATUS_OK, True),
        (STATUS_OK, STATUS_EMPTY, True),
        (STATUS_EMPTY, STATUS_OK, False),
        (STATUS_UNKNOWN, STATUS_OK, False),
        (STATUS_EMPTY, STATUS_EMPTY, True),
        (STATUS_EMPTY, STATUS_UNKNOWN, True),
        (STATUS_UNKNOWN, STATUS_EMPTY, True),
        (STATUS_UNKNOWN, STATUS_UNKNOWN, True),
        (STATUS_EMPTY, None, True),
    ],
)
def test_el_primer_vacio_sobre_datos_ok_los_conserva(new_status: str, previous_status: str | None, replaces: bool) -> None:
    assert replaces_rows(new_status, previous_status) is replaces


def test_pick_pide_con_el_nombre_canonico_de_la_cache_y_sin_cache_con_el_de_la_semilla() -> None:
    seeds = [GraphSeed("foo", "FOO!"), GraphSeed("bar", "Bar")]
    cached = {"foo": CachedArtist(None, None, "Foo", STATUS_OK, None)}
    work = pick_graph_work(seeds, cached, {}, NOW)
    assert work is not None and work.seed == GraphSeed("foo", "Foo")
    work = pick_graph_work(seeds[1:], {}, {}, NOW)
    assert work is not None and work.seed == GraphSeed("bar", "Bar")


@pytest.mark.parametrize(
    ("similar_status", "tags_status", "expected_name"),
    [
        (STATUS_OK, None, "Guardado"),
        (None, STATUS_OK, "Guardado"),
        (STATUS_UNKNOWN, STATUS_EMPTY, "Del usuario"),  # CF10: el nombre de una lectura vacía no vale
        (STATUS_UNKNOWN, None, "Del usuario"),
        (None, None, "Del usuario"),
    ],
)
def test_pick_solo_usa_el_nombre_guardado_si_viene_de_una_lectura_ok(
    similar_status: str | None, tags_status: str | None, expected_name: str
) -> None:
    cached = {"k": CachedArtist(None, None, "Guardado", similar_status, tags_status)}
    work = pick_graph_work([GraphSeed("k", "Del usuario")], cached, {}, NOW)
    assert work is not None and work.seed.artist_name == expected_name
