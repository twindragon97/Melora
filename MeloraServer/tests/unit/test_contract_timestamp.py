"""`format_contract_timestamp`: el formato de fecha del contrato HTTP."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

from melora.platform.timestamps import format_contract_timestamp


def test_fecha_con_microsegundos_en_utc() -> None:
    value = datetime(2026, 10, 17, 9, 30, 15, 250000, tzinfo=UTC)

    assert format_contract_timestamp(value) == "2026-10-17T09:30:15.250000Z"


def test_fecha_sin_microsegundos_los_rellena_con_ceros() -> None:
    value = datetime(2026, 10, 17, 9, 30, 15, tzinfo=UTC)

    assert format_contract_timestamp(value) == "2026-10-17T09:30:15.000000Z"


def test_otra_zona_horaria_se_convierte_a_utc() -> None:
    value = datetime(2026, 10, 17, 11, 30, 15, 5, tzinfo=timezone(timedelta(hours=2)))

    assert format_contract_timestamp(value) == "2026-10-17T09:30:15.000005Z"
