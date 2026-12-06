"""Pruebas del inventario de referencias internas en Python."""

from __future__ import annotations

import importlib.util
from pathlib import Path

_INVENTORY_PATH = Path(__file__).resolve().parents[2] / "tools" / "comment_cleanup" / "inventory_python.py"
_spec = importlib.util.spec_from_file_location("inventory_python", _INVENTORY_PATH)
inventory = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(inventory)

_SOURCE = '''"""Docstring de modulo con D-12."""

# comentario con D-12
MENSAJE = "literal con D-12"
FORMATEADO = f"valor {MENSAJE} con D-12"
'''


def test_same_reference_is_classified_by_place(tmp_path):
    synthetic = tmp_path / "sintetico.py"
    synthetic.write_text(_SOURCE, encoding="utf-8")
    found = inventory.scan_source("sintetico.py", synthetic.read_text(encoding="utf-8"))
    places: dict[str, list[int]] = {}
    for occurrence in found:
        if occurrence["patron"] == "DECISION":
            places.setdefault(occurrence["lugar"], []).append(occurrence["linea"])
    assert places == {
        "docstring": [1],
        "comentario": [3],
        "literal": [4, 5],
    }


def test_identifier_is_its_own_place():
    found = inventory.scan_source("sintetico.py", "ADR0042 = 1\n")
    assert [(o["patron"], o["lugar"]) for o in found] == [("ADR", "identificador")]


def test_multiline_docstring_reports_the_matching_line():
    source = 'def f():\n    """Resumen.\n\n    Ver D-7 aqui.\n    """\n'
    found = inventory.scan_source("sintetico.py", source)
    assert [(o["linea"], o["lugar"]) for o in found] == [(4, "docstring")]


def test_hazard_code_is_not_counted_twice():
    found = inventory.scan_source("sintetico.py", "# hallazgo A14-R1\n")
    assert [o["texto"] for o in found if o["patron"] == "HALLAZGO"] == ["A14-R1"]
