"""`melora api` y `melora worker` informan juntos todos los errores de configuración."""

from __future__ import annotations

from pathlib import Path

import pytest

from melora.entrypoints import api_entrypoint, cli, worker_entrypoint
from melora.platform import config as platform_config
from melora.platform.config import LASTFM_API_KEY_ENV, LASTFM_SHARED_SECRET_ENV, PUBLIC_URL_ENV
from melora.platform.errors import ConfigurationError
from tests.conftest import isolate_from_real_dotenv

DATABASE_VARIABLE = "MELORA_DB_HOST"


@pytest.fixture
def three_invalid_settings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    isolate_from_real_dotenv(monkeypatch, tmp_path)

    def failing_load_settings() -> object:
        raise ConfigurationError(f"Falta la variable de entorno {DATABASE_VARIABLE}")

    monkeypatch.setattr(cli, "load_settings", failing_load_settings)
    # El conftest fija esta caché a «sin Last.fm»; hay que soltarla para que se lean las variables.
    monkeypatch.setattr(platform_config, "_lastfm_credentials_loaded", False)
    monkeypatch.setenv(PUBLIC_URL_ENV, "ftp://nas.local")
    monkeypatch.setenv(LASTFM_API_KEY_ENV, "clave-publica")
    monkeypatch.setenv(LASTFM_SHARED_SECRET_ENV, "")


@pytest.mark.parametrize("command", ["api", "worker"])
def test_all_three_errors_are_named_and_exit_code_is_2(
    command: str, three_invalid_settings: None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def refuse_to_run(*args: object, **kwargs: object) -> int:
        raise AssertionError("no debe arrancar con la configuración inválida")

    monkeypatch.setattr(api_entrypoint, "run", refuse_to_run)
    monkeypatch.setattr(worker_entrypoint, "run", refuse_to_run)

    exit_code = cli.main([command])

    stderr = capsys.readouterr().err
    assert exit_code == 2
    assert "Configuración inválida (3 errores):" in stderr
    assert DATABASE_VARIABLE in stderr
    assert PUBLIC_URL_ENV in stderr
    assert LASTFM_SHARED_SECRET_ENV in stderr


@pytest.mark.parametrize(("command", "entrypoint"), [("api", api_entrypoint), ("worker", worker_entrypoint)])
def test_valid_configuration_tells_run_not_to_validate_again(
    command: str, entrypoint: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    received: dict[str, object] = {}

    def fake_run(settings: object, **kwargs: object) -> int:
        received.update(kwargs)
        return 0

    monkeypatch.setattr(cli, "validate_configuration", lambda: [])
    monkeypatch.setattr(cli, "load_settings", lambda: type("S", (), {"log_level": "INFO"})())
    monkeypatch.setattr(entrypoint, "run", fake_run)

    assert cli.main([command]) == 0
    assert received == {"configuration_validated": True}
