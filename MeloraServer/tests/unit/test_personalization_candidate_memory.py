"""Parte pura de la memoria de candidatos (M23b S9b): vigencia y estados de duración."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from melora.personalization.candidate_memory import (
    NoDuration,
    Seconds,
    Unqueried,
    classify_duration,
    is_current,
)

NOW = datetime(2026, 11, 2, 12, 0, tzinfo=timezone.utc)
VERSION = 3


def _current(*, version: int = VERSION, expires_at: datetime | None) -> bool:
    return is_current(
        normalizer_version=version, expires_at=expires_at, now=NOW, current_version=VERSION
    )


def test_fila_sin_caducidad_es_vigente() -> None:
    assert _current(expires_at=None)


def test_fila_con_caducidad_futura_es_vigente() -> None:
    assert _current(expires_at=NOW + timedelta(seconds=1))


def test_fila_caducada_no_es_vigente() -> None:
    assert not _current(expires_at=NOW - timedelta(seconds=1))


def test_caducidad_exactamente_ahora_no_es_vigente() -> None:
    assert not _current(expires_at=NOW)


def test_version_antigua_no_es_vigente_aunque_no_caduque() -> None:
    assert not _current(version=VERSION - 1, expires_at=None)


def _duration(duration_s: int | None, *, expires_at: datetime, version: int = VERSION):
    return classify_duration(
        duration_s=duration_s,
        normalizer_version=version,
        expires_at=expires_at,
        now=NOW,
        current_version=VERSION,
    )


def test_duracion_vigente_con_valor_son_segundos() -> None:
    assert _duration(215, expires_at=NOW + timedelta(days=1)) == Seconds(215)


def test_duracion_vigente_nula_es_last_fm_no_la_tiene() -> None:
    assert _duration(None, expires_at=NOW + timedelta(days=1)) == NoDuration()


def test_duracion_caducada_es_sin_consultar_aunque_tenga_valor() -> None:
    assert _duration(215, expires_at=NOW - timedelta(days=1)) == Unqueried()


def test_duracion_nula_caducada_es_sin_consultar() -> None:
    assert _duration(None, expires_at=NOW - timedelta(days=1)) == Unqueried()


def test_duracion_de_version_antigua_es_sin_consultar() -> None:
    assert _duration(215, expires_at=NOW + timedelta(days=1), version=VERSION - 1) == Unqueried()
