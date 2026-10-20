"""F5 R1c-M3: los cargadores de la ruta de Liked mandan UN parámetro array.

`IN :ids` con `expanding=True` manda un parámetro por id, y Liked pide la
proyección de *todos* los likes: con decenas de miles se topa con el límite de
asyncpg (~32 767 parámetros) y cuesta O(likes) parámetros por página.
`= ANY(:ids)` manda un solo array, como `library/like_store.py`.
"""

from __future__ import annotations

import pytest
from sqlalchemy.sql.elements import TextClause

from melora.acquisition import bulk_store
from melora.acquisition import store as acquisition_store
from melora.catalog import availability
from melora.matching import store as matching_store

_LOADER_STATEMENTS: list[tuple[str, TextClause, str]] = [
    ("availability", availability._AVAILABILITY_BY_TRACK_SQL, "track_ids"),
    ("playable", availability._PLAYABLE_ASSET_BY_TRACK_SQL, "track_ids"),
    ("job_states", acquisition_store._FIND_OWN_ACTIVE_JOB_STATES_SQL, "track_ids"),
    ("failures", acquisition_store._FIND_OWN_PREVIOUS_FAILURES_SQL, "track_ids"),
    ("pending_picks", matching_store._SELECT_PENDING_TRACK_IDS_SQL, "track_ids"),
    ("live_items", bulk_store._FIND_OWN_LIVE_ITEMS_SQL, "track_ids"),
    ("job_states_of_bulk", bulk_store._READ_JOB_STATES_SQL, "job_ids"),
]


@pytest.mark.parametrize(("name", "statement", "param"), _LOADER_STATEMENTS)
def test_el_cargador_manda_un_solo_parametro_array(
    name: str, statement: TextClause, param: str
) -> None:
    assert f"= ANY(:{param})" in statement.text, name
    assert f"IN :{param}" not in statement.text, name
    assert not any(bind.expanding for bind in statement._bindparams.values()), name
