"""M19 S8b: la diferencia entre dos fotos de «mis descargas» (función pura)."""

from __future__ import annotations

from melora.realtime.downloads_delta import ROW_STATE_WITHOUT_TRACK, compute_delta, gone_keys

TRACK_A = ("track", "a", "default")
TRACK_B = ("track", "b", "default")
EXTERNAL_V = ("external", "vid1")


def _row(
    track_id: str | None, *, video_id: str | None = None, bytes_done: int = 0, state: str = "queued"
) -> dict:
    return {
        "track_id": track_id,
        "variant_key": None if track_id is None else "default",
        "external_video_id": video_id,
        "row_state": state,
        "bytes_done": bytes_done,
    }


def test_sin_cambios_no_hay_nada() -> None:
    rows = {TRACK_A: _row("a"), EXTERNAL_V: _row(None, video_id="vid1")}
    delta = compute_delta(rows, dict(rows), {})
    assert delta.upserts == []
    assert delta.removed == []
    assert delta.is_empty


def test_fila_nueva_es_upsert() -> None:
    previous = {TRACK_A: _row("a")}
    current = {TRACK_A: _row("a"), TRACK_B: _row("b")}
    delta = compute_delta(previous, current, {})
    assert delta.upserts == [_row("b")]
    assert delta.removed == []


def test_fila_cambiada_es_upsert_y_la_igual_no() -> None:
    previous = {TRACK_A: _row("a", state="queued"), TRACK_B: _row("b")}
    current = {TRACK_A: _row("a", state="downloading"), TRACK_B: _row("b")}
    delta = compute_delta(previous, current, {})
    assert delta.upserts == [_row("a", state="downloading")]
    assert delta.removed == []


def test_fila_que_sale_es_removed_con_su_row_state() -> None:
    previous = {TRACK_A: _row("a", video_id="vid9"), TRACK_B: _row("b")}
    current = {TRACK_B: _row("b")}
    delta = compute_delta(previous, current, {TRACK_A: "available"})
    assert delta.upserts == []
    assert delta.removed == [
        {
            "track_id": "a",
            "external_video_id": "vid9",
            "variant_key": "default",
            "row_state": "available",
        }
    ]


def test_removed_sin_row_state_calculado_cae_en_not_available() -> None:
    delta = compute_delta({EXTERNAL_V: _row(None, video_id="vid1")}, {}, {})
    assert delta.removed == [
        {
            "track_id": None,
            "external_video_id": "vid1",
            "variant_key": None,
            "row_state": ROW_STATE_WITHOUT_TRACK,
        }
    ]


def test_identidad_que_cambia_sale_como_removed_de_la_clave_vieja_y_upsert_de_la_nueva() -> None:
    previous = {EXTERNAL_V: _row(None, video_id="vid1")}
    new_row = _row("a", video_id="vid1")
    current = {TRACK_A: new_row}
    delta = compute_delta(previous, current, {EXTERNAL_V: "queued"})
    assert delta.upserts == [new_row]
    assert [item["external_video_id"] for item in delta.removed] == ["vid1"]
    assert delta.removed[0]["track_id"] is None
    assert delta.removed[0]["row_state"] == "queued"


def test_las_dos_fotos_vacias_no_dan_nada() -> None:
    assert compute_delta({}, {}, {}).is_empty


def test_gone_keys_conserva_el_orden_de_la_foto_anterior() -> None:
    previous = {TRACK_B: _row("b"), TRACK_A: _row("a"), EXTERNAL_V: _row(None, video_id="vid1")}
    assert gone_keys(previous, {TRACK_A: _row("a")}) == [TRACK_B, EXTERNAL_V]


def test_upserts_en_el_orden_de_la_foto_nueva() -> None:
    current = {TRACK_B: _row("b"), TRACK_A: _row("a")}
    delta = compute_delta({}, current, {})
    assert [row["track_id"] for row in delta.upserts] == ["b", "a"]


def test_los_campos_de_progreso_no_cuentan_como_cambio() -> None:
    previous = {TRACK_A: {**_row("a", state="downloading"), "percent": 10.0, "progress_seq": 1}}
    current = {
        TRACK_A: {
            **_row("a", state="downloading", bytes_done=900),
            "percent": 90.0,
            "progress_seq": 9,
            "bytes_total": 1000,
            "speed_bps": 5,
            "eta_s": 2,
        }
    }
    assert compute_delta(previous, current, {}).is_empty


def test_un_cambio_de_fase_o_de_intento_si_es_upsert() -> None:
    base = _row("a", state="downloading")
    previous = {TRACK_A: {**base, "phase": "fetching", "attempt": 1}}

    phase_changed = {TRACK_A: {**base, "phase": "postprocessing", "attempt": 1}}
    attempt_changed = {TRACK_A: {**base, "phase": "fetching", "attempt": 2}}

    assert compute_delta(previous, phase_changed, {}).upserts == list(phase_changed.values())
    assert compute_delta(previous, attempt_changed, {}).upserts == list(attempt_changed.values())
