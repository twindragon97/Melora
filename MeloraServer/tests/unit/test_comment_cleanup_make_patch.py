"""Pruebas del generador del parche de limpieza de referencias internas."""

from __future__ import annotations

import importlib.util
import json
import subprocess
from pathlib import Path

import pytest

_TOOLS = Path(__file__).resolve().parents[2] / "tools" / "comment_cleanup"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, _TOOLS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


inventory = _load("inventory_python")
make_patch = _load("make_patch")

_PREFIX = "MeloraServer/src/melora/audit"
_RUTA = "src/melora/audit/mod.py"
_REPO_PATH = f"MeloraServer/{_RUTA}"


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=repo,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def _make_repo(tmp_path: Path, files: dict[str, str], *, crlf_on_disk: bool = False) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    assert _git(repo, "init", "-q").returncode == 0
    _git(repo, "config", "core.autocrlf", "true" if crlf_on_disk else "false")
    for path, source in files.items():
        target = repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        text = source.replace("\n", "\r\n") if crlf_on_disk else source
        target.write_bytes(text.encode("utf-8"))
    assert _git(repo, "add", "-A").returncode == 0
    assert _git(repo, "commit", "-q", "-m", "base").returncode == 0
    return repo


def _generate(repo: Path, tmp_path: Path, files: dict[str, str], prefix: str = _PREFIX) -> str:
    rows = []
    for path, source in files.items():
        relative = path.removeprefix("MeloraServer/")
        rows.extend(inventory.scan_source(relative, source))
    inventory_file = tmp_path / "ocurrencias.jsonl"
    inventory_file.write_text("\n".join(json.dumps(row) for row in rows), encoding="utf-8")
    out = tmp_path / "salida.patch"
    code = make_patch.main(
        ["--inventory", str(inventory_file), "--prefix", prefix, "--out", str(out), "--repo", str(repo)]
    )
    assert code == 0
    return out.read_text(encoding="utf-8")


def _cleaned(tmp_path: Path, source: str, path: str = _REPO_PATH) -> str:
    """Genera el parche, comprueba que git lo acepta, lo aplica en el repo temporal y devuelve el texto."""
    files = {path: source}
    repo = _make_repo(tmp_path, files)
    patch = _generate(repo, tmp_path, files)
    if not patch:
        return source
    patch_file = tmp_path / "check.patch"
    patch_file.write_bytes(patch.encode("utf-8"))
    checked = _git(repo, "apply", "--check", str(patch_file))
    assert checked.returncode == 0, checked.stderr
    assert _git(repo, "apply", str(patch_file)).returncode == 0
    return (repo / path).read_bytes().decode("utf-8")


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("x = 1  # foo (D-123).\n", "x = 1  # foo.\n"),
        ("# bar (M25 P4, ADR-0044 §4)\n", "# bar\n"),
        ("# hecho (M24c-5) y sigue\n", "# hecho y sigue\n"),
        ("# (M24c-5) texto\n", "# texto\n"),
        ('"""Doc.\n\nTexto (D-9 y ADR-0001) fin.\n"""\n', '"""Doc.\n\nTexto fin.\n"""\n'),
        ('x = "(D-1)"  # nota (D-2)\n', 'x = "(D-1)"  # nota\n'),
        ("# dos (D-1) y (D-2) paréntesis\n", "# dos y paréntesis\n"),
    ],
)
def test_reference_only_parentheses_are_removed(tmp_path: Path, source: str, expected: str) -> None:
    assert _cleaned(tmp_path, source) == expected


@pytest.mark.parametrize(
    "source",
    [
        "# foo (ver D-1)\n",
        "# foo (según D-1)\n",
        "# foo (plan M20)\n",
        "# foo (D-1, m20-spotify-import.md)\n",
        "# foo (D-1, 2026-10-13)\n",
        "# nota del 2026-10-13 (sin referencias)\n",
        "# referencia suelta D-1 fuera de paréntesis\n",
        "# (M24c-5)\n",
        "#(D-1)\n",
        "x = 1  # (D-1)\n",
        "x = 1  # foo (D-1)  # noqa: E501\n",
        "x = f(D-1)  # nota\n",
        "# foo(D-1)bar\n",
        "# foo (D-1) , bar\n",
        'x = "(D-1)"\n',
        'x = f"hola (D-1) {y}"\n',
        '"""\n(D-1)\n"""\n',
    ],
)
def test_everything_else_is_left_untouched(tmp_path: Path, source: str) -> None:
    assert _cleaned(tmp_path, source) == source


@pytest.mark.parametrize(
    "source",
    [
        "#: (D-1). Texto\n",
        "# (D-1): Texto\n",
        '"""Resumen.\n\n(D-1). Texto\n"""\n',
    ],
)
def test_leading_parenthesis_followed_by_punctuation_is_left_for_hand_editing(
    tmp_path: Path, source: str
) -> None:
    assert _cleaned(tmp_path, source) == source


@pytest.mark.parametrize(
    ("line", "place"),
    [("// (D-1). Texto", "comentario"), ("/// (D-1): Texto", "doc"), (" * (D-1). Texto", "comentario")],
)
def test_leading_parenthesis_followed_by_punctuation_in_dart_is_left_alone(
    tmp_path: Path, line: str, place: str
) -> None:
    path = "MeloraClient/lib/features/admin/x.dart"
    files = {path: line + "\nvoid f() {}\n"}
    repo = _make_repo(tmp_path, files)
    row = {
        "ruta": "lib/features/admin/x.dart",
        "linea": 1,
        "columna": line.index("D-1") + 1,
        "patron": "DECISION",
        "lugar": place,
        "texto": "D-1",
    }
    inventory_file = tmp_path / "dart.jsonl"
    inventory_file.write_text(json.dumps(row), encoding="utf-8")
    out = tmp_path / "dart.patch"
    args = ["--inventory", str(inventory_file), "--prefix", "MeloraClient/lib", "--out", str(out)]
    assert make_patch.main([*args, "--repo", str(repo)]) == 0
    assert out.read_text(encoding="utf-8") == ""


def test_a_literal_with_a_reference_is_not_touched_even_beside_a_comment(tmp_path: Path) -> None:
    source = 'a = "(D-1)"\nb = "(D-1)"  # texto (D-2)\n'
    assert _cleaned(tmp_path, source) == 'a = "(D-1)"\nb = "(D-1)"  # texto\n'


@pytest.mark.parametrize(
    "path",
    [
        "MeloraServer/src/melora/migrations/0001.py",
        "MeloraServer/tools/comment_cleanup/x.py",
        "MeloraServer/src/melora/audit/third_party/x.py",
    ],
)
def test_excluded_paths_are_never_patched(tmp_path: Path, path: str) -> None:
    files = {path: "# foo (D-1)\n"}
    repo = _make_repo(tmp_path, files)
    assert _generate(repo, tmp_path, files, prefix="MeloraServer") == ""


def test_files_outside_the_prefix_are_ignored(tmp_path: Path) -> None:
    files = {"MeloraServer/src/melora/otro/mod.py": "# foo (D-1)\n"}
    repo = _make_repo(tmp_path, files)
    assert _generate(repo, tmp_path, files) == ""


def test_patch_passes_git_apply_check_when_disk_is_crlf_and_blob_is_lf(tmp_path: Path) -> None:
    source = "# uno (D-1)\nx = 1\n# dos (ADR-0002)\n"
    files = {_REPO_PATH: source}
    repo = _make_repo(tmp_path, files, crlf_on_disk=True)
    patch = _generate(repo, tmp_path, files)
    assert patch.startswith(f"diff --git a/{_REPO_PATH} b/{_REPO_PATH}\n")
    patch_file = tmp_path / "check.patch"
    patch_file.write_bytes(patch.encode("utf-8"))
    checked = _git(repo, "apply", "--check", str(patch_file))
    assert checked.returncode == 0, checked.stderr


def test_file_without_final_newline_gets_a_valid_patch(tmp_path: Path) -> None:
    assert _cleaned(tmp_path, "x = 1\n# fin (D-1)") == "x = 1\n# fin"


def test_summary_counts_removed_and_remaining(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    files = {_REPO_PATH: "# a (D-1)\n# b (ver D-2)\n# c ADR-0003\n"}
    repo = _make_repo(tmp_path, files)
    _generate(repo, tmp_path, files)
    printed = capsys.readouterr().out
    assert "ficheros tocados: 1" in printed
    assert "lineas cambiadas: 1" in printed
    assert "'DECISION': 1" in printed
    assert "que quedan en comentario/docstring (sin FECHA): 2" in printed
