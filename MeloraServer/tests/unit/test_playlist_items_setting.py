"""Ajuste del tope de ítems por playlist y derivación de la clave 7 (M9)."""

from __future__ import annotations

import uuid
import zlib

import pytest

from melora.library.playlist_store import _create_lock_objid
from melora.library.rules import MAX_ITEMS_PER_PLAYLIST
from melora.platform.config import (
    PLAYLIST_ITEMS_MAX_ENV,
    ConfigurationError,
    load_max_items_per_playlist,
)


def test_tope_de_items_por_defecto(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(PLAYLIST_ITEMS_MAX_ENV, raising=False)
    assert load_max_items_per_playlist() == MAX_ITEMS_PER_PLAYLIST == 10_000


def test_tope_de_items_configurable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(PLAYLIST_ITEMS_MAX_ENV, "250")
    assert load_max_items_per_playlist() == 250


@pytest.mark.parametrize("valor", ["0", "-3", "20001", "abc"])
def test_tope_de_items_fuera_de_rango_se_rechaza(
    monkeypatch: pytest.MonkeyPatch, valor: str
) -> None:
    monkeypatch.setenv(PLAYLIST_ITEMS_MAX_ENV, valor)
    with pytest.raises(ConfigurationError):
        load_max_items_per_playlist()


def test_objid_de_la_clave_7_es_crc32_con_signo_y_estable() -> None:
    user_id = uuid.UUID("12345678-1234-5678-1234-567812345678")
    unsigned = zlib.crc32(user_id.bytes)
    esperado = unsigned - 2**32 if unsigned >= 2**31 else unsigned
    assert _create_lock_objid(user_id) == esperado
    assert -(2**31) <= _create_lock_objid(uuid.uuid4()) < 2**31


def test_ajuste_de_escrituras_de_biblioteca_defecto_y_rango(monkeypatch: pytest.MonkeyPatch) -> None:
    from melora.platform.config import (
        LIBRARY_WRITE_RATE_LIMIT_PER_MINUTE_ENV,
        load_library_write_rate_limit_per_minute,
    )

    monkeypatch.delenv(LIBRARY_WRITE_RATE_LIMIT_PER_MINUTE_ENV, raising=False)
    assert load_library_write_rate_limit_per_minute() == 120
    monkeypatch.setenv(LIBRARY_WRITE_RATE_LIMIT_PER_MINUTE_ENV, "0")
    with pytest.raises(ConfigurationError):
        load_library_write_rate_limit_per_minute()


def test_tope_de_fallos_por_invitacion_defecto_y_rango(monkeypatch: pytest.MonkeyPatch) -> None:
    from melora.platform.config import (
        INVITATION_MAX_FAILED_ATTEMPTS_ENV,
        load_invitation_max_failed_attempts,
    )

    monkeypatch.delenv(INVITATION_MAX_FAILED_ATTEMPTS_ENV, raising=False)
    assert load_invitation_max_failed_attempts() == 10
    monkeypatch.setenv(INVITATION_MAX_FAILED_ATTEMPTS_ENV, "3")
    assert load_invitation_max_failed_attempts() == 3
    for invalid in ("0", "-2", "1.5", "abc"):
        monkeypatch.setenv(INVITATION_MAX_FAILED_ATTEMPTS_ENV, invalid)
        with pytest.raises(ConfigurationError):
            load_invitation_max_failed_attempts()


def test_track_rows_lookup_rate_limit_defecto_y_limites(monkeypatch: pytest.MonkeyPatch) -> None:
    from melora.platform.config import (
        TRACK_ROWS_LOOKUP_RATE_LIMIT_PER_MINUTE_ENV,
        load_track_rows_lookup_rate_limit_per_minute,
    )

    monkeypatch.delenv(TRACK_ROWS_LOOKUP_RATE_LIMIT_PER_MINUTE_ENV, raising=False)
    assert load_track_rows_lookup_rate_limit_per_minute() == 60
    for invalid in ("0", "6001"):
        monkeypatch.setenv(TRACK_ROWS_LOOKUP_RATE_LIMIT_PER_MINUTE_ENV, invalid)
        with pytest.raises(ConfigurationError):
            load_track_rows_lookup_rate_limit_per_minute()
    monkeypatch.setenv(TRACK_ROWS_LOOKUP_RATE_LIMIT_PER_MINUTE_ENV, "5")
    assert load_track_rows_lookup_rate_limit_per_minute() == 5
