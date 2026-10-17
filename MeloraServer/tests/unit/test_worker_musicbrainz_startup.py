"""Orden de arranque del worker respecto al contacto de MusicBrainz (M10 P2b)."""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError

import pytest

from melora.platform.errors import ConfigurationError
from melora.worker import main as worker_main


def test_sin_el_paquete_instalado_la_version_cae_a_un_valor_por_defecto(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def missing(name: str) -> str:
        raise PackageNotFoundError(name)

    monkeypatch.setattr(worker_main, "installed_version", missing)
    assert worker_main._package_version() == worker_main._FALLBACK_VERSION


async def test_un_contacto_invalido_falla_antes_de_crear_el_motor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def schema_ok(settings: object) -> None:
        return None

    def bad_contact() -> str:
        raise ConfigurationError("contacto invalido")

    def engine_must_not_exist(settings: object) -> object:
        raise AssertionError("el motor se creo antes de leer el contacto")

    monkeypatch.setattr(worker_main, "check_schema_or_raise", schema_ok)
    monkeypatch.setattr(worker_main, "load_musicbrainz_contact", bad_contact)
    monkeypatch.setattr(worker_main, "create_worker_engine", engine_must_not_exist)
    with pytest.raises(ConfigurationError):
        await worker_main.run(object())  # type: ignore[arg-type]
