"""`melora seed` no existe fuera de development (M6 §5.1 guarda 4).

Puramente de parser: no toca base de datos. La guarda de contenido/entorno
en tiempo de ejecución vive en `tests/integration/test_demo_seed.py`, porque
esas sí necesitan una base real para comprobar "cero escrituras".
"""

from __future__ import annotations

from pathlib import Path

import pytest

from melora.entrypoints.cli import _build_parser, main
from melora.platform.config import Environment
from tests.conftest import isolate_from_real_dotenv


def test_produccion_no_registra_seed() -> None:
    parser = _build_parser(Environment.PRODUCTION)

    assert "seed" not in parser.format_help()
    with pytest.raises(SystemExit):
        parser.parse_args(["seed", "--demo-catalog"])


def test_desarrollo_registra_seed() -> None:
    parser = _build_parser(Environment.DEVELOPMENT)

    assert "seed" in parser.format_help()
    args = parser.parse_args(["seed", "--demo-catalog"])
    assert args.command == "seed"
    assert args.demo_catalog is True
    assert args.reset_demo_catalog is False


def test_seed_exige_exactamente_una_bandera() -> None:
    parser = _build_parser(Environment.DEVELOPMENT)

    with pytest.raises(SystemExit):
        parser.parse_args(["seed"])
    with pytest.raises(SystemExit):
        parser.parse_args(["seed", "--demo-catalog", "--reset-demo-catalog"])


def test_main_en_produccion_seed_falla_como_comando_desconocido(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """El `SystemExit` de argparse ocurre **antes** de `load_settings()`
    (`main` llama a `_build_parser` primero), así que esta prueba no
    necesita ninguna credencial de base de datos configurada.
    """
    isolate_from_real_dotenv(monkeypatch, tmp_path)
    monkeypatch.setenv("MELORA_ENVIRONMENT", "production")

    with pytest.raises(SystemExit) as excinfo:
        main(["seed", "--demo-catalog"])

    assert excinfo.value.code != 0
