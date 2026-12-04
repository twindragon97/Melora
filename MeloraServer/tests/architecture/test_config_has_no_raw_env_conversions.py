"""`config.py` no convierte valores de entorno con `int(...)`/`float(...)` crudos.

Un `int(os.environ[...])` con basura lanza un `ValueError` sin nombre de
variable; `parse_int_env`/`parse_float_env` lanzan `ConfigurationError`.
"""

from __future__ import annotations

import ast

from tests.architecture._source_tree import SRC_ROOT

_CONFIG = SRC_ROOT / "platform" / "config.py"
_ENV_READERS = {"_require", "_optional", "getenv"}


def _reads_environment(node: ast.AST) -> bool:
    for child in ast.walk(node):
        if isinstance(child, ast.Call):
            func = child.func
            name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", "")
            if name in _ENV_READERS:
                return True
        if isinstance(child, ast.Attribute) and child.attr == "environ":
            return True
    return False


def raw_conversions(source: str) -> list[int]:
    return [
        node.lineno
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id in {"int", "float"}
        and any(_reads_environment(argument) for argument in node.args)
    ]


def test_config_converts_environment_values_through_the_parsers() -> None:
    assert raw_conversions(_CONFIG.read_text(encoding="utf-8")) == []


def test_the_detector_sees_a_raw_conversion() -> None:
    assert raw_conversions('x = int(_optional("A", "1"))') == [1]
    assert raw_conversions('x = float(os.environ["A"])') == [1]
