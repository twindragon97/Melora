"""`failing_capabilities`: fallo sostenido = suficientes fallos seguidos y durante suficiente tiempo."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from melora.listenbrainz.state_store import CapabilityHealth, failing_capabilities

NOW = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)


def _row(capability: str, failures: int, minutes_ago: int | None) -> CapabilityHealth:
    since = None if minutes_ago is None else NOW - timedelta(minutes=minutes_ago)
    return CapabilityHealth(capability, failures, since, None, "unavailable" if failures else None)


def test_por_debajo_de_los_dos_umbrales_no_es_sostenido() -> None:
    assert failing_capabilities([_row("tag_tracks", 2, 60), _row("artist_tags", 5, 14)], now=NOW) == frozenset()


def test_en_los_umbrales_exactos_es_sostenido() -> None:
    assert failing_capabilities([_row("tag_tracks", 3, 15)], now=NOW) == {"tag_tracks"}


def test_por_encima_solo_cuenta_la_capacidad_que_falla() -> None:
    rows = [_row("tag_tracks", 9, 120), _row("similar_artists", 0, None)]
    assert failing_capabilities(rows, now=NOW) == {"tag_tracks"}


def test_un_exito_reinicia_la_racha() -> None:
    assert failing_capabilities([_row("tag_tracks", 0, None)], now=NOW) == frozenset()


def test_sin_inicio_de_racha_no_se_decide() -> None:
    assert failing_capabilities([_row("tag_tracks", 7, None)], now=NOW) == frozenset()


def test_una_capacidad_desconocida_se_devuelve_tal_cual_sin_inventar() -> None:
    assert failing_capabilities([_row("otra", 4, 30)], now=NOW) == {"otra"}


def test_umbrales_propios() -> None:
    rows = [_row("tag_tracks", 2, 5)]
    assert failing_capabilities(rows, now=NOW, threshold_failures=2, threshold_duration=timedelta(minutes=5)) == {
        "tag_tracks"
    }
