"""Forma de cable de un mix (M23c S7, `m23c-mixes.md` §5.1): los cuatro campos siempre presentes."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from melora.interfaces.http.routes.mixes import mix_summary_body
from melora.personalization.mix_reading import _LIST_MIXES, MixSummary


def _summary(**overrides: object) -> MixSummary:
    fields: dict[str, object] = {
        "id": uuid.uuid4(),
        "kind": "artist",
        "slot": 0,
        "generated_at": datetime(2026, 11, 5, 10, 0, tzinfo=UTC),
        "item_count": 25,
        "artist_names": ("AC/DC", "Airbourne"),
        "title": "AC/DC Mix",
        "seed": ("artist", "AC/DC"),
        "origin": "system",
        "is_filling": False,
        "generation": 3,
    }
    fields.update(overrides)
    return MixSummary(**fields)  # type: ignore[arg-type]


def test_un_mix_de_artista_lleva_titulo_semilla_origen_y_is_filling() -> None:
    body = mix_summary_body(_summary(), None)

    assert body["title"] == "AC/DC Mix"
    assert body["seed"] == {"kind": "artist", "name": "AC/DC"}
    assert body["origin"] == "system"
    assert body["is_filling"] is False


def test_un_mix_de_genero_lleva_la_semilla_tag() -> None:
    body = mix_summary_body(_summary(kind="genre", title="Power Metal Mix", seed=("tag", "power metal")), None)

    assert body["seed"] == {"kind": "tag", "name": "power metal"}


def test_title_y_seed_nulos_siguen_presentes_en_los_tres_antiguos() -> None:
    body = mix_summary_body(_summary(kind="daily", title=None, seed=None), None)

    assert "title" in body and body["title"] is None
    assert "seed" in body and body["seed"] is None


def test_una_radio_on_demand_y_is_filling_salen_tal_cual() -> None:
    body = mix_summary_body(_summary(kind="radio", origin="on_demand", is_filling=True), None)

    assert body["origin"] == "on_demand"
    assert body["is_filling"] is True


def test_la_lista_solo_pide_origen_system_y_ordena_por_familia() -> None:
    sql = str(_LIST_MIXES)

    assert "m.origin = 'system'" in sql
    order = sql[sql.index("ORDER BY") :]
    positions = [order.index(f"'{kind}'") for kind in ("daily", "discovery", "deep_cuts", "artist", "genre")]
    assert positions == sorted(positions)
    assert order.index("m.slot") < order.index("m.display_order")
