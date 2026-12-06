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
    reason = _compare(repo, _BASE_SOURCE.replace("def validar(", "def comprobar("))
    assert reason is not None and reason.startswith("AST")


def test_deleted_noqa_is_different(repo: Path) -> None:
    reason = _compare(repo, _BASE_SOURCE.replace("  # noqa: E501", ""))
    assert reason is not None and reason.startswith("directivas")


def test_changed_type_ignore_is_different(repo: Path) -> None:
    reason = _compare(repo, _BASE_SOURCE.replace("# type: ignore[import]", "# type: ignore[misc]"))
    assert reason is not None and reason.startswith("directivas")


def test_directive_with_extra_prose_is_identical(repo: Path) -> None:
    assert _compare(repo, _BASE_SOURCE.replace("# noqa: E501", "# noqa: E501 # texto añadido")) is None


@pytest.mark.parametrize(
    ("base", "moved"),
    [
        ("a = 1  # noqa: E501\nb = 2\n", "a = 1\nb = 2  # noqa: E501\n"),
        ("# type: ignore\nimport x\n", "import x\n# type: ignore\n"),
        ("# pylint: disable=foo\ndef f():\n    return 1\n", "def f():\n    # pylint: disable=foo\n    return 1\n"),
        ("# fmt: off\na = 1\nb = 2\n", "a = 1\nb = 2\n# fmt: off\n"),
        ("a = 1\n# noqa\nb = 2\n", "a = 1\nb = 2  # noqa\n"),
    ],
)
def test_moved_directive_is_different(base: str, moved: str) -> None:
    reason = checker.compare_sources(base, moved)
    assert reason is not None and reason.startswith("directivas")


@pytest.mark.parametrize(
    ("base", "work"),
    [
        # type: ignore de fichero: pasar de debajo a encima del docstring del módulo.
        ('"""Doc."""\n# type: ignore\nx = 1\n', '# type: ignore\n"""Doc."""\nx = 1\n'),
        # Lo mismo al borrar el docstring: el type: ignore pasaría a valer para todo el fichero.
        ('"""Doc."""\n# type: ignore\nx = 1\n', "# type: ignore\nx = 1\n"),
        # Directiva en la misma línea que un docstring, o junto a código de esa línea.
        ('def f():\n    """d"""; x = 1  # noqa\n', 'def f():\n    # noqa\n    """d"""; x = 1\n'),
        ('x = 1\n# noqa\ndef f(): """d"""; y = 2\n', 'x = 1\ndef f(): """d"""; y = 2  # noqa\n'),
        ('def f():\n    """d"""  # noqa: E501\n    x = 1\n', 'def f():\n    """d"""\n    # noqa: E501\n    x = 1\n'),
        # La última línea de una cadena de varias líneas también es código.
        ('x = """a\nb"""  # noqa\ny = 2\n', 'x = """a\nb"""\n# noqa\ny = 2\n'),
        # Directiva tras código en su línea o en línea propia.
        ("a = 1  # noqa\nb = 2\n", "a = 1\n# noqa\nb = 2\n"),
    ],
)
def test_directive_position_relative_to_docstrings_and_code_is_different(base: str, work: str) -> None:
    reason = checker.compare_sources(base, work)
    assert reason is not None and reason.startswith("directivas")


def test_directive_survives_deleted_comments_and_docstrings() -> None:
    base = '"""Doc."""\n# nota\nimport x  # noqa: F401\n\n\ndef f():\n    """Otra."""\n    # nota\n    return 1  # noqa\n'
    work = "import x  # noqa: F401\n\n\ndef f():\n    return 1  # noqa\n"
    assert checker.compare_sources(base, work) is None


def test_type_ignore_line_shift_from_deleted_comments_is_identical() -> None:
    assert checker.compare_sources("# a\n# b\nimport x  # type: ignore\n", "import x  # type: ignore\n") is None


@pytest.mark.parametrize(
    ("base", "work"),
    [
        ("x = []  # type: List[int]\n", "x = []\n"),
        ("def f(a):\n    # type: (int) -> int\n    return a\n", "def f(a):\n    return a\n"),
        ("x = []  # type: List[int]\n", "x = []  # type: List[str]\n"),
    ],
)
def test_pep_484_type_comment_change_is_different(base: str, work: str) -> None:
    assert checker.compare_sources(base, work) is not None


@pytest.mark.parametrize(
    ("base", "work"),
    [
        ("a = f(1)  # pyre-ignore[6]\n", "a = f(1)\n"),
        ("a = f(1)  # pyre-fixme[6]\n", "a = f(1)  # pyre-fixme[7]\n"),
        ("a = 1  # noqa: E501 W291\n", "a = 1  # noqa: E501\n"),
    ],
)
def test_unrecognised_directive_change_is_different(base: str, work: str) -> None:
    reason = checker.compare_sources(base, work)
    assert reason is not None and reason.startswith("directivas")


def test_docstring_moved_after_statement_is_different(repo: Path) -> None:
    moved = _BASE_SOURCE.replace(
        '    """Valida el valor."""\n    # comentario previo\n',
        "",
    ).replace(
        '        raise ValueError("valor negativo")\n',
        '        raise ValueError("valor negativo")\n    """Valida el valor."""\n',
    )
    assert moved.count('"""Valida el valor."""') == 1
    reason = _compare(repo, moved)
    assert reason is not None and reason.startswith("AST")


def test_module_docstring_moved_to_the_end_is_different(repo: Path) -> None:
    moved = _BASE_SOURCE.replace('"""Módulo de ejemplo."""\n\n\n', "", 1) + '\n"""Módulo de ejemplo."""\n'
    assert moved.count('"""Módulo de ejemplo."""') == 1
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


def test_file_outside_the_repository_is_a_usage_error(repo: Path, tmp_path_factory: pytest.TempPathFactory) -> None:
    outside = tmp_path_factory.mktemp("fuera") / "ajeno.py"
    outside.write_text("x = 1\n", encoding="utf-8")
    with pytest.raises(checker.EquivalenceError, match="fuera del repositorio"):
        checker.check_file(repo, "HEAD", str(outside))


@pytest.fixture
def two_file_repo(repo: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    (repo / "otro.py").write_text("y = 2\n", encoding="utf-8")
    _git(repo, "add", "otro.py")
    _git(repo, "commit", "-q", "-m", "otro")
    monkeypatch.chdir(repo)
    return repo


def test_main_exits_0_when_everything_is_identical(two_file_repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert checker.main(["--base", "HEAD", "modulo.py", "otro.py"]) == 0
    assert "2 idénticos, 0 diferentes" in capsys.readouterr().out


def test_main_exits_1_when_one_file_differs(two_file_repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (two_file_repo / "otro.py").write_text("y = 3\n", encoding="utf-8")
    assert checker.main(["--base", "HEAD", "modulo.py", "otro.py"]) == 1
    output = capsys.readouterr().out
    assert "IDENTICO modulo.py" in output and "DIFERENTE otro.py" in output


def test_main_exits_2_when_one_is_identical_and_one_fails(
    two_file_repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert checker.main(["--base", "HEAD", "modulo.py", "falta.py"]) == 2
    captured = capsys.readouterr()
    assert "IDENTICO modulo.py" in captured.out
    assert "ERROR falta.py" in captured.err


def test_main_exits_2_when_a_file_does_not_parse(two_file_repo: Path) -> None:
    (two_file_repo / "otro.py").write_text("def roto(:\n", encoding="utf-8")
    assert checker.main(["--base", "HEAD", "modulo.py", "otro.py"]) == 2


def test_main_exits_2_when_one_differs_and_one_fails(two_file_repo: Path) -> None:
    (two_file_repo / "otro.py").write_text("y = 3\n", encoding="utf-8")
    assert checker.main(["--base", "HEAD", "otro.py", "falta.py"]) == 2


def test_main_exits_2_for_a_file_outside_the_repository(
    two_file_repo: Path, tmp_path_factory: pytest.TempPathFactory, capsys: pytest.CaptureFixture[str]
) -> None:
    outside = tmp_path_factory.mktemp("fuera") / "ajeno.py"
    outside.write_text("x = 1\n", encoding="utf-8")
    assert checker.main(["--base", "HEAD", str(outside)]) == 2
    assert "fuera del repositorio" in capsys.readouterr().err
