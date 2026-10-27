"""Validación de `MELORA_ARTWORK_ROOT` al arrancar (M27 F21, hallazgo C2)."""

from __future__ import annotations

from pathlib import Path

import pytest

from melora.platform.config import ARTWORK_ROOT_ENV, load_artwork_root
from melora.platform.errors import ConfigurationError


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(ARTWORK_ROOT_ENV, raising=False)


def test_el_defecto_se_acepta() -> None:
    assert load_artwork_root() == Path("/data/artwork")


def test_una_ruta_absoluta_ajena_se_acepta(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ARTWORK_ROOT_ENV, "/srv/artwork")
    assert load_artwork_root() == Path("/srv/artwork")


@pytest.mark.parametrize(
    "value",
    [
        "artwork",
        "./artwork",
        "/data/media",
        "/data/media/artwork",
        "/data/instance/x",
        "/keyring",
        "/",
        "/app/art",
        "/data",
        "/data/toolchain/x",
    ],
)
def test_las_rutas_peligrosas_se_rechazan(
    monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    monkeypatch.setenv(ARTWORK_ROOT_ENV, value)
    with pytest.raises(ConfigurationError) as raised:
        load_artwork_root()
    assert ARTWORK_ROOT_ENV in str(raised.value)
