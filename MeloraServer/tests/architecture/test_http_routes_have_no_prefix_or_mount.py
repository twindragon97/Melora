"""Las métricas etiquetan por la plantilla de ruta que el enrutador deja en `scope["route"]`.

Con `include_router(..., prefix=...)` o un `mount`, esa plantilla pierde el prefijo y rutas distintas
acaban con la misma etiqueta. Mientras nada en la capa HTTP use ninguna de las dos cosas, la etiqueta
es la ruta completa; si alguna vez hace falta, el middleware de métricas debe cambiar primero.
"""

from __future__ import annotations

import ast
from pathlib import Path

HTTP_ROOT = Path(__file__).resolve().parents[2] / "src" / "melora" / "interfaces" / "http"


def _offending_calls(root: Path) -> list[str]:
    offenders: list[str] = []
    for path in sorted(root.rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                continue
            uses_prefix = node.func.attr == "include_router" and any(
                keyword.arg == "prefix" for keyword in node.keywords
            )
            if uses_prefix or node.func.attr == "mount":
                offenders.append(f"{path.name}:{node.lineno} {node.func.attr}(")
    return offenders


def test_la_capa_http_no_usa_prefijos_ni_mount() -> None:
    offenders = _offending_calls(HTTP_ROOT)

    assert offenders == [], (
        "include_router(prefix=...) o mount() en la capa HTTP: las métricas perderían el prefijo en "
        f"la etiqueta de ruta y rutas distintas colisionarían. Ajusta MetricsMiddleware antes. {offenders}"
    )


def test_el_detector_ve_un_prefijo_y_un_mount(tmp_path: Path) -> None:
    (tmp_path / "bad.py").write_text(
        "app.include_router(router, prefix='/x')\napp.mount('/y', other)\napp.include_router(router)\n",
        encoding="utf-8",
    )

    assert _offending_calls(tmp_path) == ["bad.py:1 include_router(", "bad.py:2 mount("]
