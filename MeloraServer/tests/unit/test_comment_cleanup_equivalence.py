"""Pruebas del comprobador de equivalencia de la limpieza de comentarios."""

from __future__ import annotations

import importlib.util
import subprocess
from pathlib import Path

import pytest

_CHECKER_PATH = (
    Path(__file__).resolve().parents[2] / "tools" / "comment_cleanup" / "check_python_equivalence.py"
)
_spec = importlib.util.spec_from_file_location("check_python_equivalence", _CHECKER_PATH)
checker = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(checker)

_BASE_SOURCE = '''"""Módulo de ejemplo."""


def validar(valor):
    """Valida el valor."""
    # comentario previo
    if valor < 0:
        raise ValueError("valor negativo")
    return valor  # noqa: E501


def importar():
    import json  # type: ignore[import]

    return json
'''


def _git(repo: Path, *arguments: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *arguments],
        cwd=repo,
        check=True,
        capture_output=True,
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    _git(tmp_path, "init", "-q")
    (tmp_path / "modulo.py").write_text(_BASE_SOURCE, encoding="utf-8")
    _git(tmp_path, "add", "modulo.py")
    _git(tmp_path, "commit", "-q", "-m", "base")
    return tmp_path


def _compare(repo: Path, new_source: str) -> str | None:
    (repo / "modulo.py").write_text(new_source, encoding="utf-8")
    return checker.check_file(repo, "HEAD", "modulo.py")


def test_unchanged_file_is_identical(repo: Path) -> None:
    assert _compare(repo, _BASE_SOURCE) is None


def test_changed_docstrings_are_identical(repo: Path) -> None:
    new = _BASE_SOURCE.replace("Módulo de ejemplo.", "Otro texto.").replace("Valida el valor.", "Comprueba.")
    assert _compare(repo, new) is None


def test_changed_or_deleted_comments_are_identical(repo: Path) -> None:
    new = _BASE_SOURCE.replace("# comentario previo\n", "# otro comentario\n")
    assert _compare(repo, new) is None
    assert _compare(repo, _BASE_SOURCE.replace("    # comentario previo\n", "")) is None


def test_deleted_docstring_is_identical(repo: Path) -> None:
    assert _compare(repo, _BASE_SOURCE.replace('    """Valida el valor."""\n', "")) is None


def test_changed_string_literal_is_different(repo: Path) -> None:
    reason = _compare(repo, _BASE_SOURCE.replace("valor negativo", "valor menor que cero"))
    assert reason is not None and reason.startswith("AST")


def test_changed_identifier_is_different(repo: Path) -> None:
    reason = _compare(repo, _BASE_SOURCE.replace("def validar(valor)", "def validar(dato)").replace("valor", "dato"))
    assert reason is not None and reason.startswith("AST")


def test_deleted_noqa_is_different(repo: Path) -> None:
    reason = _compare(repo, _BASE_SOURCE.replace("  # noqa: E501", ""))
    assert reason is not None and reason.startswith("directivas")


def test_changed_type_ignore_is_different(repo: Path) -> None:
    reason = _compare(repo, _BASE_SOURCE.replace("# type: ignore[import]", "# type: ignore[misc]"))
    assert reason is not None and reason.startswith("directivas")


def test_directive_with_extra_prose_is_identical(repo: Path) -> None:
    assert _compare(repo, _BASE_SOURCE.replace("# noqa: E501", "# noqa: E501 # texto añadido")) is None


def test_docstring_moved_after_statement_is_different(repo: Path) -> None:
    moved = _BASE_SOURCE.replace(
        '    """Valida el valor."""\n    # comentario previo\n    if valor < 0:',
        '    # comentario previo\n    if valor < 0:\n        pass\n    """Valida el valor."""\n    if valor < 0:',
    )
    reason = _compare(repo, moved)
    assert reason is not None and reason.startswith("AST")


def test_docstring_turned_into_non_docstring_literal_is_different(repo: Path) -> None:
    moved = _BASE_SOURCE.replace(
        '    """Valida el valor."""\n',
        '    valor = valor\n    """Valida el valor."""\n',
    )
    reason = _compare(repo, moved)
    assert reason is not None and reason.startswith("AST")


def test_new_file_is_a_usage_error(repo: Path) -> None:
    (repo / "nuevo.py").write_text("x = 1\n", encoding="utf-8")
    with pytest.raises(checker.EquivalenceError, match="fichero nuevo"):
        checker.check_file(repo, "HEAD", "nuevo.py")


def test_deleted_file_is_a_usage_error(repo: Path) -> None:
    (repo / "modulo.py").unlink()
    with pytest.raises(checker.EquivalenceError, match="no encontrado"):
        checker.check_file(repo, "HEAD", "modulo.py")


def test_unparseable_file_is_a_usage_error(repo: Path) -> None:
    with pytest.raises(checker.EquivalenceError, match="no se puede parsear"):
        _compare(repo, "def roto(:\n")
