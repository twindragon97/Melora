"""Una fixture de ambito mayor que funcion no puede resolver la configuracion a pelo.

pytest construye las fixtures de ambito mayor ANTES que las autouse de funcion de
`tests/conftest.py` que redirigen `/backups` y `/data/instance`. Una fixture de sesion, modulo,
paquete o clase que llame a `load_settings()` ve entonces el volumen REAL del owner (puede ser su
disco externo) durante todo su ambito; ya ocurrio dos veces que una prueba escribiera ahi.

Regla que vigila esta prueba: toda fixture de ambito distinto de `function` bajo `tests/` que llame
a `load_settings()` debe pasar tambien `backup_dir=` en la misma funcion (la redireccion propia).
Se lee con `ast`, sin importar los conftest.
"""

from __future__ import annotations

import ast
from pathlib import Path

TESTS_ROOT = Path(__file__).resolve().parents[1]
WIDER_THAN_FUNCTION = {"session", "package", "module", "class"}


def _fixture_scope(function: ast.FunctionDef | ast.AsyncFunctionDef) -> str | None:
    """Ambito declarado de una fixture, o None si no es fixture o es de funcion."""
    for decorator in function.decorator_list:
        if not isinstance(decorator, ast.Call):
            continue
        target = decorator.func
        name = target.attr if isinstance(target, ast.Attribute) else getattr(target, "id", "")
        if name != "fixture":
            continue
        for keyword in decorator.keywords:
            if keyword.arg == "scope" and isinstance(keyword.value, ast.Constant):
                return keyword.value.value
    return None


def _calls_named(function: ast.AST, name: str) -> bool:
    return any(
        isinstance(node, ast.Call)
        and (getattr(node.func, "id", None) == name or getattr(node.func, "attr", None) == name)
        for node in ast.walk(function)
    )


def _passes_backup_dir(function: ast.AST) -> bool:
    return any(
        isinstance(node, ast.Call) and any(keyword.arg == "backup_dir" for keyword in node.keywords)
        for node in ast.walk(function)
    )


def _offending_fixtures(source: str) -> list[str]:
    offenders: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if _fixture_scope(node) not in WIDER_THAN_FUNCTION:
            continue
        if _calls_named(node, "load_settings") and not _passes_backup_dir(node):
            offenders.append(node.name)
    return offenders


def test_ninguna_fixture_de_ambito_mayor_resuelve_la_configuracion_sin_redirigir_copias() -> None:
    offenders = {
        str(path.relative_to(TESTS_ROOT)): found
        for path in TESTS_ROOT.rglob("*.py")
        if (found := _offending_fixtures(path.read_text(encoding="utf-8")))
    }

    assert offenders == {}, (
        "fixtures de ambito mayor que funcion llaman a load_settings() sin backup_dir=: "
        f"ven el volumen real de copias antes de que actue la guarda: {offenders}"
    )


def test_el_detector_distingue_una_fixture_de_sesion_sin_redireccion() -> None:
    bad = (
        "import pytest\n"
        "@pytest.fixture(scope='session')\n"
        "def settings():\n"
        "    return load_settings()\n"
    )
    good = (
        "import pytest\n"
        "@pytest.fixture(scope='session')\n"
        "def settings():\n"
        "    return dataclasses.replace(load_settings(), backup_dir='x')\n"
    )
    per_function = "@pytest.fixture\ndef settings():\n    return load_settings()\n"

    assert _offending_fixtures(bad) == ["settings"]
    assert _offending_fixtures(good) == []
    assert _offending_fixtures(per_function) == []
