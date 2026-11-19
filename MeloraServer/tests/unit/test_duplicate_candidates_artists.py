"""Las partes de los candidatos de artista que no necesitan base (M24d S12-1, spec m24d-merge §2.1 y §5.3)."""

from __future__ import annotations

import uuid

import pytest

from melora.catalog import duplicate_candidates as candidates
from melora.catalog.duplicate_candidates import ArtistPair, ArtistSummary


def _pair(*, same_name: bool, same_mbid: bool) -> ArtistPair:
    low, high = sorted([uuid.uuid4(), uuid.uuid4()])
    return ArtistPair(ArtistSummary(low, "A", 0), ArtistSummary(high, "A", 0), same_name, same_mbid)


@pytest.mark.parametrize(
    ("same_name", "same_mbid", "expected"),
    [
        (True, False, ["same_name"]),
        (False, True, ["same_mbid"]),
        (True, True, ["same_name", "same_mbid"]),
    ],
)
def test_las_senales_salen_en_orden_fijo(same_name: bool, same_mbid: bool, expected: list[str]) -> None:
    assert _pair(same_name=same_name, same_mbid=same_mbid).signal_kinds == expected


def test_pair_key_es_bajo_dos_puntos_alto() -> None:
    pair = _pair(same_name=True, same_mbid=False)
    assert pair.pair_key == f"{pair.low.id}:{pair.high.id}"


def test_el_resumen_de_artista_lleva_el_recuento_de_pistas_y_nada_de_usuario() -> None:
    # La carátula la pone la ruta; el recuento es de catálogo (D-378), sin seguidores ni oyentes (D-363.4).
    assert [f for f in ArtistSummary.__slots__] == ["id", "name", "track_count"]


def test_la_lista_y_la_vista_previa_cuentan_las_pistas_con_la_misma_definicion() -> None:
    from melora.catalog import merge_preview

    assert candidates.ARTIST_TRACK_COUNT_SQL.format(artist="a.id") in str(merge_preview._ARTIST_DETAIL_SQL)
    assert candidates.ARTIST_TRACK_COUNT_SQL.format(artist="a.id") in str(candidates._ARTIST_SUMMARIES_SQL)
    assert "merged_into_id IS NULL" in candidates.ARTIST_TRACK_COUNT_SQL


def test_la_pagina_y_el_total_comparten_cte_y_filtros() -> None:
    # Si la pagina y el total no partieran del mismo fragmento podrian discrepar.
    assert "{dismissal}" in candidates._ARTIST_PAIRS_FROM_WHERE
    assert "d.kind = 'artist'" in candidates._ARTIST_PAIRS_FROM_WHERE
    assert "GROUP BY e.low_id, e.high_id" in candidates._ARTIST_CANDIDATES_CTE
