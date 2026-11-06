"""«Go to radio» (M23c S10): las reglas puras de `radio_request` (semilla, desalojo, demanda)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from melora.personalization.radio_request import (
    RADIO_ON_DEMAND_MAX_PER_USER,
    demand_for_request,
    radio_is_stale,
    radios_to_evict,
    seed_from_artist_name,
)

_T0 = datetime(2026, 11, 5, 12, 0, tzinfo=UTC)


def test_el_titulo_es_siempre_artista_radio_y_la_clave_es_la_normalizada() -> None:
    seed = seed_from_artist_name("  AC/DC ")
    assert seed is not None
    assert seed.title == "AC/DC Radio"
    assert seed.name == "AC/DC"
    lower = seed_from_artist_name("ac/dc")
    assert lower is not None and seed.key == lower.key


@pytest.mark.parametrize("name", [None, "", "   "])
def test_un_artista_sin_nombre_no_da_semilla(name: str | None) -> None:
    assert seed_from_artist_name(name) is None


def test_un_nombre_larguisimo_no_rompe_el_tope_de_200_del_titulo() -> None:
    seed = seed_from_artist_name("x" * 500)
    assert seed is not None
    assert len(seed.title) == 200 and seed.title.endswith(" Radio")
    assert len(seed.name) == 200


def test_se_desaloja_la_mas_antigua_al_pasar_del_tope() -> None:
    rows = [(uuid.UUID(int=i), _T0 + timedelta(minutes=i)) for i in range(RADIO_ON_DEMAND_MAX_PER_USER + 2)]
    assert radios_to_evict(rows) == [uuid.UUID(int=1), uuid.UUID(int=0)]


def test_no_se_desaloja_nada_con_el_tope_justo() -> None:
    rows = [(uuid.UUID(int=i), _T0 + timedelta(minutes=i)) for i in range(RADIO_ON_DEMAND_MAX_PER_USER)]
    assert radios_to_evict(rows) == []


def test_el_desalojo_no_depende_del_orden_de_las_filas() -> None:
    rows = [(uuid.UUID(int=i), _T0 + timedelta(minutes=i)) for i in range(4)]
    assert radios_to_evict(list(reversed(rows)), max_per_user=3) == [uuid.UUID(int=0)]


@pytest.mark.parametrize(
    ("current", "is_new", "expected"),
    [
        ("none", True, "filling"),
        ("none", False, "regeneration"),
        ("filling", True, None),
        ("filling", False, "regeneration"),
        ("initial", True, None),
        ("initial", False, None),
        ("regeneration", True, None),
        ("regeneration", False, None),
    ],
)
def test_la_demanda_nunca_baja_initial_ni_regeneration(current: str, is_new: bool, expected: str | None) -> None:
    assert demand_for_request(current, is_new=is_new) == expected


@pytest.mark.parametrize(
    ("due_in", "item_count", "is_filling", "expected"),
    [
        (timedelta(hours=1), 5, False, False),
        (timedelta(hours=1), 0, True, False),
        (timedelta(0), 5, False, True),
        (timedelta(minutes=-1), 5, False, True),
        (timedelta(hours=1), 0, False, True),
    ],
)
def test_vieja_es_vencida_o_cerrada_sin_material(
    due_in: timedelta, item_count: int, is_filling: bool, expected: bool
) -> None:
    assert radio_is_stale(_T0 + due_in, item_count=item_count, is_filling=is_filling, now=_T0) is expected
