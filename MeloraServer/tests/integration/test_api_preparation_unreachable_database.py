"""ADR-0010 §3.3.1: si PostgreSQL no está disponible, `api` no debe servir.

Apunta deliberadamente a un puerto local que nadie escucha (rechazo de
conexión inmediato) y comprueba que la fase de preparación de `melora api`
termina con código de salida distinto de cero **sin llegar a invocar
Uvicorn**. No depende de que `melora_ci` esté arriba o abajo: la base
"inalcanzable" aquí siempre es la misma, a propósito, así que esta prueba
nunca se omite.
"""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

from melora.entrypoints import api_entrypoint
from melora.platform.config import load_settings


def test_api_preparation_fails_closed_when_database_is_unreachable(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    # La comprobación de almacenamiento no debe ser lo que haga fallar a `run`.
    monkeypatch.setattr(api_entrypoint, "DEFAULT_MEDIA_ROOT", tmp_path)
    monkeypatch.setenv("MELORA_DB_HOST", "127.0.0.1")
    monkeypatch.setenv("MELORA_DB_PORT", "1")  # puerto sin nada escuchando: rechazo inmediato

    def _uvicorn_run_must_not_be_called(*_args: object, **_kwargs: object) -> None:
        raise AssertionError(
            "Uvicorn no debe arrancar si la fase de preparación no pudo migrar"
        )

    monkeypatch.setattr(
        api_entrypoint.ShutdownAwareServer, "run", _uvicorn_run_must_not_be_called
    )

    settings = load_settings()
    with caplog.at_level(logging.ERROR, logger=api_entrypoint.logger.name):
        exit_code = api_entrypoint.run(settings)

    assert exit_code != 0
    assert "PostgreSQL no está disponible" in caplog.text
