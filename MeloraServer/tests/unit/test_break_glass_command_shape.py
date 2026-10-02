"""La forma del subcomando `melora break-glass` (D-101).

Lo que un parser puede garantizar sin base de datos: que la contraseña no
viaja por la línea de comandos y que no existe un `--yes` que salte la
confirmación.
"""

from __future__ import annotations

import pytest

from melora.entrypoints import cli
from melora.platform.config import Environment


def _parser():
    return cli._build_parser(Environment.PRODUCTION)


def test_break_glass_existe_y_no_lleva_argumentos() -> None:
    args = _parser().parse_args(["break-glass"])

    assert args.command == "break-glass"
    assert vars(args) == {"command": "break-glass"}


@pytest.mark.parametrize("extra", ["--password", "--yes", "--username"])
def test_break_glass_rechaza_la_contrasena_y_el_atajo_de_confirmacion(
    extra: str, capsys: pytest.CaptureFixture[str]
) -> None:
    # La contraseña por argumento acabaría en el historial del terminal y en la
    # lista de procesos; `--yes` haría de la confirmación un trámite.
    with pytest.raises(SystemExit) as exit_info:
        _parser().parse_args(["break-glass", extra, "valor"])

    assert exit_info.value.code == 2
    assert "unrecognized arguments" in capsys.readouterr().err
