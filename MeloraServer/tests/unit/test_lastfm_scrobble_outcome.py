"""B-1 y la parte pura de B-4: transiciones del outbox tras `track.scrobble` (spec M22 §5, DM-7, DM-13).

Sin SQL ni red. Los cuerpos son los *fixtures* de §7.3 (M2 y M5), reconstruidos de lo medido.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from melora.lastfm.scrobble_outcome import (
    BatchRow,
    DropReason,
    OutboxState,
    ProbeResult,
    backoff_delay,
    next_utc_midnight,
    plan_scrobble_outcome,
)
from melora.providers.lastfm_client import Delivery, LastFmError, LastFmErrorKind, parse_scrobble_response

NOW = datetime(2026, 10, 30, 13, 45, 12, tzinfo=UTC)
MIDNIGHT = datetime(2026, 10, 31, 0, 0, 0, tzinfo=UTC)
MAX_ATTEMPTS = 10
ROWS = (BatchRow(1, "1761800003", 0), BatchRow(2, "1761800004", 0), BatchRow(3, "1761800005", 0))


def _plan(response: object, rows: tuple[BatchRow, ...] = ROWS, **kwargs: object):  # noqa: ANN202
    options: dict[str, object] = {"now": NOW, "scrobble_max_attempts": MAX_ATTEMPTS, "jitter_fraction": 0.0}
    options.update(kwargs)
    if not isinstance(response, LastFmError):
        # El cliente parsea una vez; el plan recibe esos resultados, no el cuerpo.
        response = parse_scrobble_response(response, [row.timestamp for row in rows])
    return plan_scrobble_outcome(rows, response, **options)  # type: ignore[arg-type]


def _entry(timestamp: str, code: str) -> dict[str, object]:
    return {
        "artist": {"corrected": "0", "#text": "Melora Prueba Ñandú"},
        "track": {"corrected": "0", "#text": "Canción de prueba"},
        "ignoredMessage": {"code": code, "#text": ""},
        "timestamp": timestamp,
    }


def _body(entries: list[dict[str, object]], accepted: int, ignored: int) -> dict[str, object]:
    return {"scrobbles": {"@attr": {"ignored": ignored, "accepted": accepted}, "scrobble": entries}}


M5_MIXED = _body([_entry("1761800003", "0"), _entry("1761800005", "0"), _entry("1761800004", "1")], 2, 1)


def _error(code: int | None, delivery: Delivery) -> LastFmError:
    return LastFmError(LastFmErrorKind.UNAVAILABLE, code, delivery)


def _states(plan) -> list[OutboxState]:  # noqa: ANN001
    return [row.state for row in plan.rows]


def test_m5_lote_mixto_fuera_de_orden_se_casa_por_timestamp() -> None:
    plan = _plan(M5_MIXED)
    assert _states(plan) == [OutboxState.ACCEPTED, OutboxState.IGNORED, OutboxState.ACCEPTED]
    assert [row.ignored_code for row in plan.rows] == [0, 1, 0]
    assert plan.logged_ignored_codes == (1,)
    assert plan.pause_pending_until is None and not plan.mark_auth_error


@pytest.mark.parametrize("code", ["1", "2", "3", "4", "7", "99"])
def test_ignored_code_1_a_4_o_desconocido_es_ignored_con_su_codigo(code: str) -> None:
    plan = _plan(_body([_entry("1761800003", code)], 0, 1), rows=ROWS[:1])
    assert plan.rows[0].state is OutboxState.IGNORED
    assert plan.rows[0].ignored_code == int(code)
    assert plan.pause_pending_until is None


def test_ignored_code_5_es_pending_sin_intento_y_pausa_todas_hasta_medianoche_utc() -> None:
    rows = (BatchRow(1, "1761800003", 3), BatchRow(2, "1761800004", 0))
    plan = _plan(_body([_entry("1761800003", "5"), _entry("1761800004", "0")], 1, 1), rows=rows)
    assert plan.rows[0].state is OutboxState.PENDING
    assert plan.rows[0].attempts == 3
    assert plan.rows[0].next_attempt_at == MIDNIGHT
    assert plan.rows[0].ignored_code is None
    assert plan.rows[1].state is OutboxState.ACCEPTED
    assert plan.pause_pending_until == MIDNIGHT


def test_medianoche_utc_es_la_del_dia_utc_aunque_now_traiga_otra_zona() -> None:
    from datetime import timezone

    late_in_madrid = datetime(2026, 10, 31, 0, 30, tzinfo=timezone(timedelta(hours=2)))  # 22:30 UTC del 30
    assert next_utc_midnight(late_in_madrid) == MIDNIGHT


@pytest.mark.parametrize("delivery_code", [None, 8, 11, 4, 9, 13, 26, 5, 6])
def test_maybe_delivered_siempre_es_unconfirmed_nunca_pending(delivery_code: int | None) -> None:
    plan = _plan(_error(delivery_code, Delivery.MAYBE_DELIVERED), probe=ProbeResult.SIGNATURE_INVALID)
    assert _states(plan) == [OutboxState.UNCONFIRMED] * 3
    assert all(row.next_attempt_at is None for row in plan.rows)
    assert [row.attempts for row in plan.rows] == [0, 0, 0]
    assert not plan.mark_auth_error and plan.pause_pending_until is None and plan.gate_error_code is None


def test_not_sent_son_60_s_fijos_sin_intento() -> None:
    plan = _plan(_error(None, Delivery.NOT_SENT), jitter_fraction=0.2)
    assert _states(plan) == [OutboxState.PENDING] * 3
    assert {row.next_attempt_at for row in plan.rows} == {NOW + timedelta(seconds=60)}
    assert [row.attempts for row in plan.rows] == [0, 0, 0]


@pytest.mark.parametrize("code", [11, 16])
def test_11_y_16_suman_intento_y_esperan_con_backoff(code: int) -> None:
    rows = (BatchRow(1, "1761800003", 0), BatchRow(2, "1761800004", 3))
    plan = _plan(_error(code, Delivery.REJECTED), rows=rows)
    assert [row.attempts for row in plan.rows] == [1, 4]
    assert [row.next_attempt_at for row in plan.rows] == [NOW + timedelta(seconds=60), NOW + timedelta(seconds=480)]
    assert _states(plan) == [OutboxState.PENDING] * 2
    assert plan.logged_error_code == code


@pytest.mark.parametrize("code", [11, 16])
def test_el_decimo_intento_de_11_o_16_es_retries_exhausted(code: int) -> None:
    rows = (BatchRow(1, "1761800003", 9), BatchRow(2, "1761800004", 8))
    plan = _plan(_error(code, Delivery.REJECTED), rows=rows)
    assert plan.rows[0].state is OutboxState.DROPPED
    assert plan.rows[0].drop_reason is DropReason.RETRIES_EXHAUSTED
    assert plan.rows[0].attempts == 10
    assert plan.rows[1].state is OutboxState.PENDING


def test_backoff_tiene_tope_de_una_hora_y_jitter_de_hasta_20_por_ciento() -> None:
    assert backoff_delay(1, 0.0) == timedelta(seconds=60)
    assert backoff_delay(7, 0.0) == timedelta(seconds=3600)
    assert backoff_delay(9, 0.0) == timedelta(hours=1)
    assert backoff_delay(2, 0.2) == timedelta(seconds=144)
    assert backoff_delay(500, 0.0) == timedelta(hours=1)
    with pytest.raises(ValueError):
        backoff_delay(1, 0.21)


def test_error_9_es_pending_sin_intento_y_marca_auth_error() -> None:
    plan = _plan(_error(9, Delivery.REJECTED))
    assert _states(plan) == [OutboxState.PENDING] * 3
    assert [row.attempts for row in plan.rows] == [0, 0, 0]
    assert plan.mark_auth_error
    assert plan.pause_pending_until is None


def test_error_4_es_pending_sin_intento_pausa_una_hora_y_no_marca() -> None:
    plan = _plan(_error(4, Delivery.REJECTED))
    until = NOW + timedelta(hours=1)
    assert _states(plan) == [OutboxState.PENDING] * 3
    assert {row.next_attempt_at for row in plan.rows} == {until}
    assert plan.pause_pending_until == until
    assert not plan.mark_auth_error


@pytest.mark.parametrize("code", [26, 29, 10])
def test_26_29_y_10_son_pending_sin_intento_y_actuan_sobre_la_puerta(code: int) -> None:
    plan = _plan(_error(code, Delivery.REJECTED))
    assert _states(plan) == [OutboxState.PENDING] * 3
    assert [row.attempts for row in plan.rows] == [0, 0, 0]
    assert plan.gate_error_code == code
    assert plan.logged_error_code == code
    assert not plan.mark_auth_error and plan.pause_pending_until is None


@pytest.mark.parametrize("code", [2, 3, 5, 6, 7, 15, 27, 99, None])
def test_errores_definitivos_son_dropped_rejected(code: int | None) -> None:
    plan = _plan(_error(code, Delivery.REJECTED))
    assert _states(plan) == [OutboxState.DROPPED] * 3
    assert {row.drop_reason for row in plan.rows} == {DropReason.REJECTED}
    assert plan.pause_pending_until is None, "error_code 5 no es el límite diario"
    assert plan.logged_error_code == code


def test_13_sin_sonda_pide_la_sonda_y_no_decide_filas() -> None:
    plan = _plan(_error(13, Delivery.REJECTED))
    assert plan.needs_signature_probe
    assert plan.rows == ()


def test_13_con_sonda_bien_es_dropped_rejected() -> None:
    plan = _plan(_error(13, Delivery.REJECTED), probe=ProbeResult.OK)
    assert _states(plan) == [OutboxState.DROPPED] * 3
    assert {row.drop_reason for row in plan.rows} == {DropReason.REJECTED}
    assert not plan.needs_signature_probe and plan.gate_error_code is None


def test_13_con_sonda_en_13_es_pending_sin_intento_y_senal_a_la_puerta() -> None:
    plan = _plan(_error(13, Delivery.REJECTED), probe=ProbeResult.SIGNATURE_INVALID)
    assert _states(plan) == [OutboxState.PENDING] * 3
    assert [row.attempts for row in plan.rows] == [0, 0, 0]
    assert plan.gate_error_code == 13


def test_13_con_sonda_inconcluyente_es_pending_sin_intento_con_backoff_de_not_sent() -> None:
    plan = _plan(_error(13, Delivery.REJECTED), probe=ProbeResult.INCONCLUSIVE)
    assert _states(plan) == [OutboxState.PENDING] * 3
    assert {row.next_attempt_at for row in plan.rows} == {NOW + timedelta(seconds=60)}
    assert plan.gate_error_code is None


@pytest.mark.parametrize(
    "body",
    [
        None,
        "texto",
        {},
        {"scrobbles": []},
        {"scrobbles": {"@attr": {"accepted": "x", "ignored": 0}, "scrobble": []}},
        _body([_entry("1761800003", "0")], 3, 0),  # @attr no suma lo enviado
        _body([_entry("1761800003", "1"), _entry("1761800004", "0"), _entry("1761800005", "0")], 3, 0),  # codes != @attr
        {"error": "no entero"},
    ],
)
def test_ok_ilegible_o_attr_incoherente_deja_el_lote_entero_unconfirmed(body: object) -> None:
    plan = _plan(body)
    assert _states(plan) == [OutboxState.UNCONFIRMED] * 3
    assert plan.pause_pending_until is None


def test_fila_sin_entrada_que_le_case_es_unconfirmed_y_las_demas_siguen() -> None:
    body = _body([_entry("1761800003", "0"), _entry("1761800004", "0"), _entry("1999999999", "0")], 3, 0)
    plan = _plan(body)
    assert _states(plan) == [OutboxState.ACCEPTED, OutboxState.ACCEPTED, OutboxState.UNCONFIRMED]


def test_excepcion_del_parser_es_unconfirmed() -> None:
    # `parse_scrobble_response` ya traga excepciones; aquí se prueba un cuerpo hostil real.
    class Hostile(dict):  # type: ignore[type-arg]
        def get(self, *_: object) -> object:
            raise RuntimeError("boom")

    plan = _plan(Hostile(scrobbles={}))
    assert _states(plan) == [OutboxState.UNCONFIRMED] * 3


def test_sin_filas_no_hay_plan() -> None:
    plan = _plan(M5_MIXED, rows=())
    assert plan.rows == ()


def test_now_sin_zona_se_rechaza() -> None:
    with pytest.raises(ValueError):
        _plan(M5_MIXED, now=datetime(2026, 10, 30, 12, 0))
