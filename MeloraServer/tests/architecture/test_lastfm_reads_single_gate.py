"""Las lecturas de Last.fm sólo salen del módulo de señales, y siempre dentro de un permiso del pacer.

Se lee el texto con `ast`, no se importa (mismo método que `test_lastfm_confinement.py`).
"""

from __future__ import annotations

import ast
from pathlib import Path

from tests.architecture._source_tree import SRC_ROOT, iter_python_files

PROVIDER = SRC_ROOT / "providers" / "lastfm_client.py"
#: Módulos de señales autorizados a llamar a `LastFmClient.read`. El grafo (S8) lee desde `signal_reader.py`.
SIGNAL_MODULES = (SRC_ROOT / "worker" / "signal_reader.py",)


def _read_references(tree: ast.AST) -> list[ast.Attribute]:
    """Referencias `<algo>client.read`, llamadas o pasadas como argumento (p. ej. a `to_thread`)."""
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr == "read":
            receiver = node.value
            name = receiver.attr if isinstance(receiver, ast.Attribute) else getattr(receiver, "id", "")
            if name.lstrip("_").lower().endswith("client"):
                found.append(node)
    return found


def _outside_signal_modules() -> list[str]:
    offenders = []
    for path in iter_python_files(SRC_ROOT):
        if path == PROVIDER or path in SIGNAL_MODULES:
            continue
        if _read_references(ast.parse(path.read_text(encoding="utf-8"))):
            offenders.append(path.relative_to(SRC_ROOT).as_posix())
    return offenders


#: `exclusive` es el cerrojo del pacer sin ficha ni tasa. Sólo lo admite la sonda de Pro, cuyo ritmo (una
#: llamada cada varias horas) lo pone una reserva en base; en cualquier otra función leería sin límite.
_EXCLUSIVE_ALLOWED_IN = frozenset({"_probe_pro_required"})


def _gate_name(item: ast.withitem) -> str | None:
    call = item.context_expr
    if isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute):
        return call.func.attr
    return None


def _is_pacer_gate(item: ast.withitem, function_name: str) -> bool:
    name = _gate_name(item)
    return name == "permit" or (name == "exclusive" and function_name in _EXCLUSIVE_ALLOWED_IN)


def _unguarded_reads(tree: ast.AST) -> list[int]:
    inside: set[int] = set()
    for function in ast.walk(tree):
        if not isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        for node in ast.walk(function):
            if isinstance(node, ast.AsyncWith) and any(_is_pacer_gate(i, function.name) for i in node.items):
                inside.update(id(child) for body in node.body for child in ast.walk(body))
    return sorted(ref.lineno for ref in _read_references(tree) if id(ref) not in inside)


def _reads_outside_a_permit(path: Path) -> list[int]:
    return _unguarded_reads(ast.parse(path.read_text(encoding="utf-8")))


def test_las_lecturas_solo_salen_del_modulo_de_senales() -> None:
    assert _outside_signal_modules() == [], "`LastFmClient.read` fuera del módulo de señales"


def test_toda_lectura_del_modulo_de_senales_esta_dentro_de_un_permiso_del_pacer() -> None:
    for module in SIGNAL_MODULES:
        assert _reads_outside_a_permit(module) == [], f"{module.name}: lectura sin `async with ...permit(...)`"


def test_la_comprobacion_ve_las_lecturas() -> None:
    """Sin esto las dos de arriba pasan igual si renombran el cliente y deja de haber referencias."""
    for module in SIGNAL_MODULES:
        assert module.is_file()
        assert _read_references(ast.parse(module.read_text(encoding="utf-8")))
    assert "def read(" in PROVIDER.read_text(encoding="utf-8")


def test_la_comprobacion_detecta_un_intruso_y_una_lectura_sin_permiso() -> None:
    intruder = ast.parse("async def f(self):\n    return await asyncio.to_thread(self._client.read, 'm', {})\n")
    assert len(_read_references(intruder)) == 1
    unguarded = ast.parse(
        "async def f(self):\n    async with self._lock:\n        self._client.read('m', {})\n"
    )
    permitted = ast.parse(
        "async def f(self):\n    async with self._pacer.permit(P) as ok:\n        self._client.read('m', {})\n"
    )
    exclusive_in_probe = ast.parse(
        "async def _probe_pro_required(self):\n"
        "    async with self._pacer.exclusive() as ok:\n        self._client.read('m', {})\n"
    )
    exclusive_elsewhere = ast.parse(
        "async def f(self):\n    async with self._pacer.exclusive() as ok:\n        self._client.read('m', {})\n"
    )
    cases = ((unguarded, 1), (permitted, 0), (exclusive_in_probe, 0), (exclusive_elsewhere, 1))
    for tree, expected in cases:
        assert len(_unguarded_reads(tree)) == expected
