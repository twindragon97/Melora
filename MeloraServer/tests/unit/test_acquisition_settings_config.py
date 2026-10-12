"""La cuota de solicitudes activas, leída del entorno (ADR-0005 §5.7, D-57).

**La prueba que importa más es la ausencia.** El ADR es explícito: "no hay
ningún valor rígido en código". Si alguien, al calibrar otro ajuste, añadiera
sin querer un valor por defecto a `max_active_requests_per_user`, esta prueba
es la que lo nota -- sin ella, "sin cuota" y "cuota inventada por el código"
son indistinguibles desde fuera hasta que alguien choca contra el límite.
"""

from __future__ import annotations

import pytest

from melora.acquisition.settings import AcquisitionSettings, PreferredSourceFormat
from melora.platform.config import (
    MAX_ACTIVE_REQUESTS_PER_USER_ENV,
    PREFERRED_SOURCE_FORMAT_ENV,
    load_acquisition_settings,
)
from melora.platform.errors import ConfigurationError


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(MAX_ACTIVE_REQUESTS_PER_USER_ENV, raising=False)


def test_sin_configurar_no_hay_cuota() -> None:
    assert load_acquisition_settings() == AcquisitionSettings(
        max_active_requests_per_user=None
    )


def test_una_variable_vacia_cuenta_como_ausente(monkeypatch: pytest.MonkeyPatch) -> None:
    """La trampa de M6: `docker-compose.yml` pasa `${VAR:-}`, así que "sin
    configurar" llega como `""`, no como variable ausente.
    """
    monkeypatch.setenv(MAX_ACTIVE_REQUESTS_PER_USER_ENV, "")

    assert load_acquisition_settings().max_active_requests_per_user is None


def test_la_cuota_se_puede_fijar_sin_tocar_codigo(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(MAX_ACTIVE_REQUESTS_PER_USER_ENV, "5")

    assert load_acquisition_settings().max_active_requests_per_user == 5


def test_un_valor_no_entero_se_rechaza_con_contexto(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(MAX_ACTIVE_REQUESTS_PER_USER_ENV, "muchas")

    with pytest.raises(ConfigurationError, match="entero"):
        load_acquisition_settings()


def test_una_cuota_de_cero_se_rechaza(monkeypatch: pytest.MonkeyPatch) -> None:
    """Cero no es "sin cuota" -- eso es la ausencia de la variable -- es "nadie
    puede descargar nada", que nadie configura a propósito.
    """
    monkeypatch.setenv(MAX_ACTIVE_REQUESTS_PER_USER_ENV, "0")

    with pytest.raises(ConfigurationError):
        load_acquisition_settings()


# --- acquisition.preferred_source_format (ADR-0008 §4.4) --------------------


@pytest.fixture(autouse=True)
def _clean_format_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(PREFERRED_SOURCE_FORMAT_ENV, raising=False)


def test_sin_configurar_el_formato_preferido_es_aac() -> None:
    assert load_acquisition_settings().preferred_source_format is PreferredSourceFormat.AAC


def test_un_formato_vacio_cuenta_como_ausente(monkeypatch: pytest.MonkeyPatch) -> None:
    """Misma trampa de M6: compose pasa `${VAR:-}`, o sea `""`."""
    monkeypatch.setenv(PREFERRED_SOURCE_FORMAT_ENV, "")

    assert load_acquisition_settings().preferred_source_format is PreferredSourceFormat.AAC


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("auto", PreferredSourceFormat.AUTO),
        ("opus", PreferredSourceFormat.OPUS),
        ("aac", PreferredSourceFormat.AAC),
        ("AAC", PreferredSourceFormat.AAC),
        (" opus ", PreferredSourceFormat.OPUS),
    ],
)
def test_lee_el_formato_preferido_del_entorno(
    raw: str, expected: PreferredSourceFormat, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(PREFERRED_SOURCE_FORMAT_ENV, raw)

    assert load_acquisition_settings().preferred_source_format is expected


@pytest.mark.parametrize("raw", ["mp3", "flac", "aac-lc", "m4a"])
def test_un_formato_desconocido_no_cae_en_silencio_a_otro(
    raw: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Una errata que cayera a otro formato dejaría la pool mixta sin avisar."""
    monkeypatch.setenv(PREFERRED_SOURCE_FORMAT_ENV, raw)

    with pytest.raises(ConfigurationError, match=PREFERRED_SOURCE_FORMAT_ENV):
        load_acquisition_settings()


def test_el_formato_y_la_cuota_se_leen_a_la_vez(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(PREFERRED_SOURCE_FORMAT_ENV, "opus")
    monkeypatch.setenv(MAX_ACTIVE_REQUESTS_PER_USER_ENV, "7")

    assert load_acquisition_settings() == AcquisitionSettings(
        max_active_requests_per_user=7,
        preferred_source_format=PreferredSourceFormat.OPUS,
    )
