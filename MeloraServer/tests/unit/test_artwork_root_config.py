"""Validación de `MELORA_ARTWORK_ROOT` al arrancar (M27 F21, hallazgo C2)."""

from __future__ import annotations

from pathlib import Path

import pytest

from melora.platform.config import ARTWORK_ROOT_ENV, SECRET_KEY_FILE_ENV, load_artwork_root
from melora.platform.errors import ConfigurationError


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(ARTWORK_ROOT_ENV, raising=False)
    monkeypatch.delenv(SECRET_KEY_FILE_ENV, raising=False)


def test_el_defecto_se_acepta() -> None:
    assert load_artwork_root() == Path("/data/artwork").resolve()


def test_una_ruta_absoluta_ajena_se_acepta(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ARTWORK_ROOT_ENV, "/srv/artwork")
    assert load_artwork_root() == Path("/srv/artwork").resolve()


def test_se_devuelve_la_ruta_resuelta_que_se_ha_validado(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    (tmp_path / "real").mkdir()
    monkeypatch.setenv(ARTWORK_ROOT_ENV, str(tmp_path / "real" / ".." / "real" / "art"))
    returned = load_artwork_root()
    assert returned == (tmp_path / "real" / "art").resolve()
    assert ".." not in returned.parts


@pytest.mark.parametrize("value", ["/srv/keys/art", "/srv/keys"])
def test_la_carpeta_del_fichero_de_clave_configurado_se_reserva(
    monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    monkeypatch.setenv(SECRET_KEY_FILE_ENV, "/srv/keys/master.key")
    monkeypatch.setenv(ARTWORK_ROOT_ENV, value)
    with pytest.raises(ConfigurationError):
        load_artwork_root()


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
