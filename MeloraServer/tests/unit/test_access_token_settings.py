"""`platform/config.py:load_access_token_settings` (M3 §3.2): validación de `int`.

Revisión de código de M3, A4: antes era `int(os.environ[...])` crudo.
`MELORA_ACCESS_TOKEN_TTL_SECONDS=abc` reventaba con un `ValueError` pelado
dentro del factory de Uvicorn (`create_app()`, sin `try/except` alrededor), y
`=0` emitía sesiones ya caducadas sin decir nada. El resto de la
configuración del proyecto valida con `ConfigurationError`; esto la iguala.

**Aislada del `.env` real** (fixture `_isolated_from_real_dotenv`, autouse):
mismo motivo que `tests/unit/test_owner_bootstrap_config.py`.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from melora.platform.config import ACCESS_TOKEN_TTL_SECONDS_ENV, load_access_token_settings
from melora.platform.errors import ConfigurationError
from tests.conftest import isolate_from_real_dotenv


@pytest.fixture(autouse=True)
def _isolated_from_real_dotenv(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    isolate_from_real_dotenv(monkeypatch, tmp_path)
    monkeypatch.delenv(ACCESS_TOKEN_TTL_SECONDS_ENV, raising=False)


def test_usa_los_900_segundos_de_arranque_de_adr_0006_por_defecto() -> None:
    assert load_access_token_settings().ttl_seconds == 900


def test_acepta_un_ttl_valido(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ACCESS_TOKEN_TTL_SECONDS_ENV, "1800")

    assert load_access_token_settings().ttl_seconds == 1800


def test_rechaza_un_valor_no_numerico_con_configuration_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(ACCESS_TOKEN_TTL_SECONDS_ENV, "abc")

    with pytest.raises(ConfigurationError, match=ACCESS_TOKEN_TTL_SECONDS_ENV):
        load_access_token_settings()


def test_rechaza_cero_en_vez_de_emitir_sesiones_ya_caducadas(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(ACCESS_TOKEN_TTL_SECONDS_ENV, "0")

    with pytest.raises(ConfigurationError, match="mínimo"):
        load_access_token_settings()


def test_rechaza_un_valor_negativo(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ACCESS_TOKEN_TTL_SECONDS_ENV, "-1")

    with pytest.raises(ConfigurationError, match="mínimo"):
        load_access_token_settings()
