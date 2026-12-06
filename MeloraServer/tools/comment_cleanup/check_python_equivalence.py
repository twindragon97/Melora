"""Comprueba que dos versiones de un .py sólo difieren en comentarios y docstrings.

Uso, desde cualquier directorio dentro del repositorio:

    python check_python_equivalence.py --base <rev git> <ruta.py> [...]

Las rutas se resuelven en este orden: absoluta, relativa al directorio actual,
relativa a la raíz del repositorio y relativa a MeloraServer/.

Código de salida: 0 todos idénticos, 1 alguno difiere, 2 error de uso, de git o de parseo.
"""

from __future__ import annotations

import argparse
import ast
import io
import re
import subprocess
import sys
import tokenize
from pathlib import Path

_TYPE_IGNORE_PATTERN = re.compile(r"\btype:\s*ignore(?:\[[^\]]*\])?")
_DIRECTIVE_PATTERNS = (
    re.compile(r"\bnoqa\b(?:\s*:\s*[A-Za-z0-9_]+(?:(?:\s*,\s*[A-Za-z0-9_]+)|(?:\s+[A-Za-z]+[0-9]+))*)?", re.IGNORECASE),
    re.compile(r"\bpyre-(?:ignore|fixme)\b(?:\[[^\]]*\])?"),
    _TYPE_IGNORE_PATTERN,
    re.compile(r"\bpragma\b[^#]*"),
    re.compile(r"\b(?:pylint|fmt|isort|pyright|mypy)\s*:[^#]*"),
    re.compile(r"\bnosec\b[^#]*"),
)
_CODING_PATTERN = re.compile(r"coding[:=]\s*[-\w.]+")
_DOCSTRING_NODES = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)


class EquivalenceError(Exception):
    """Fallo de uso, de git o de parseo (código de salida 2)."""


def _strip_docstrings(tree: ast.AST) -> ast.AST:
    for node in ast.walk(tree):
        if isinstance(node, _DOCSTRING_NODES) and ast.get_docstring(node, clean=False) is not None:
            node.body = node.body[1:]
    return tree


def _parse(source: str) -> ast.Module:
    # type_comments=True deja los comentarios de tipo PEP 484 como campo del AST.
    return ast.parse(source, type_comments=True)


def _character_column(lines: list[str], line_number: int, byte_offset: int) -> int:
    """El AST da columnas en bytes UTF-8 y tokenize en caracteres."""
    return len(lines[line_number - 1].encode("utf-8")[:byte_offset].decode("utf-8", errors="ignore"))


def _docstring_spans(source_lines: list[str], tree: ast.AST) -> list[tuple[tuple[int, int], tuple[int, int]]]:
    """Posición (línea, columna) de inicio y fin de cada docstring, para excluir sólo sus tokens."""
    spans = []
    for node in ast.walk(tree):
        if isinstance(node, _DOCSTRING_NODES) and ast.get_docstring(node, clean=False) is not None:
            statement = node.body[0]
            spans.append((
                (statement.lineno, _character_column(source_lines, statement.lineno, statement.col_offset)),
                (statement.end_lineno, _character_column(source_lines, statement.end_lineno, statement.end_col_offset)),
            ))
    return spans


def _first_statement_line(tree: ast.Module) -> int | None:
    """Línea de la primera sentencia del módulo, docstring incluido (decoradores incluidos)."""
    if not tree.body:
        return None
    first = tree.body[0]
    decorators = getattr(first, "decorator_list", [])
    return min([first.lineno, *(decorator.lineno for decorator in decorators)])


def _directives(source: str, tree: ast.Module) -> list[tuple[str, int, bool, bool, bool]]:
    """Directivas con su posición.

    Cada una es (texto, tokens de código previos, va tras código en su línea, va en la línea donde
    acaba un docstring, es un `type: ignore` anterior a la primera sentencia del módulo, docstring
    incluido, que lo hace valer para el fichero). Los docstrings no cuentan como código porque la
    limpieza puede borrarlos.
    """
    found: list[tuple[str, int, bool, bool, bool]] = []
    source_lines = source.split("\n")
    docstring_spans = _docstring_spans(source_lines, tree)
    first_statement_line = _first_statement_line(tree)
    non_code = {
        tokenize.COMMENT, tokenize.NL, tokenize.NEWLINE, tokenize.INDENT,
        tokenize.DEDENT, tokenize.ENCODING, tokenize.ENDMARKER,
    }
    code_tokens = 0
    code_lines: set[int] = set()
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        line_number = token.start[0]
        if token.type != tokenize.COMMENT:
            is_docstring = any(start <= token.start and token.end <= end for start, end in docstring_spans)
            if token.type not in non_code and not is_docstring:
                code_tokens += 1
                code_lines.update(range(token.start[0], token.end[0] + 1))
            continue
        text = token.string
        before_first_statement = first_statement_line is None or line_number < first_statement_line
        after_docstring = any(end[0] == line_number for _, end in docstring_spans)
        position = (code_tokens, line_number in code_lines, after_docstring)
        if line_number == 1 and text.startswith("#!"):
            found.append((text.rstrip(), *position, False))
            continue
        if line_number <= 2:
            coding = _CODING_PATTERN.search(text)
            if coding:
                found.append((re.sub(r"\s+", " ", coding.group(0)), *position, False))
        for pattern in _DIRECTIVE_PATTERNS:
            for match in pattern.finditer(text):
                directive = re.sub(r"\s+", " ", match.group(0)).strip()
                is_file_wide = before_first_statement and pattern is _TYPE_IGNORE_PATTERN
                found.append((directive, *position, is_file_wide))
    return found


def _first_ast_difference(base_tree: ast.AST, work_tree: ast.AST) -> str:
    """Describe de forma corta el primer nodo distinto, recorriendo ambos árboles a la vez."""
    pending = [(base_tree, work_tree)]
    while pending:
        left, right = pending.pop(0)
        if type(left) is not type(right):
            return f"nodo {type(left).__name__} frente a {type(right).__name__}"
        if isinstance(left, ast.AST):
            for field in left._fields:
                left_value = getattr(left, field, None)
                right_value = getattr(right, field, None)
                if isinstance(left_value, list) and isinstance(right_value, list):
                    if len(left_value) != len(right_value):
                        return f"{type(left).__name__}.{field}: {len(left_value)} elementos frente a {len(right_value)}"
                    pending.extend(zip(left_value, right_value))
                elif isinstance(left_value, ast.AST) and isinstance(right_value, ast.AST):
                    pending.append((left_value, right_value))
                elif left_value != right_value:
                    where = f" (línea {left.lineno})" if hasattr(left, "lineno") else ""
                    return f"{type(left).__name__}.{field}{where}: {left_value!r:.60} frente a {right_value!r:.60}"
    return "AST distinto"


def compare_sources(base_source: str, work_source: str) -> str | None:
    """Devuelve None si son equivalentes o el motivo breve de la diferencia."""
    try:
        base_tree = _parse(base_source)
        work_tree = _parse(work_source)
        base_directives = _directives(base_source, base_tree)
        work_directives = _directives(work_source, work_tree)
        # Sus líneas cambian al borrar comentarios; la posición ya la comparan las directivas.
        base_tree.type_ignores = []
        work_tree.type_ignores = []
        _strip_docstrings(base_tree)
        _strip_docstrings(work_tree)
    except (SyntaxError, tokenize.TokenError) as error:
        raise EquivalenceError(f"no se puede parsear: {error}") from error
    if ast.dump(base_tree, include_attributes=False) != ast.dump(work_tree, include_attributes=False):
        return "AST: " + _first_ast_difference(base_tree, work_tree)
    if base_directives != work_directives:
        return f"directivas: {base_directives!r:.120} frente a {work_directives!r:.120}"
    return None


def _git(repo_root: Path, *arguments: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(["git", "-C", str(repo_root), *arguments], capture_output=True, check=False)


def find_repo_root(start: Path) -> Path:
    result = _git(start, "rev-parse", "--show-toplevel")
    if result.returncode != 0:
        raise EquivalenceError("no es un repositorio git")
    return Path(result.stdout.decode().strip())


def _resolve(repo_root: Path, raw: str) -> Path:
    candidate = Path(raw)
    options = [candidate] if candidate.is_absolute() else [
        Path.cwd() / candidate,
        repo_root / candidate,
        repo_root / "MeloraServer" / candidate,
    ]
    for option in options:
        if option.is_file():
            return option.resolve()
    raise EquivalenceError(f"{raw}: fichero no encontrado en el árbol de trabajo")


def check_file(repo_root: Path, base: str, raw_path: str) -> str | None:
    work_path = _resolve(repo_root, raw_path)
    try:
        relative = work_path.relative_to(repo_root.resolve()).as_posix()
    except ValueError as error:
        raise EquivalenceError("fuera del repositorio") from error
    shown = _git(repo_root, "show", f"{base}:{relative}")
    if shown.returncode != 0:
        raise EquivalenceError(f"{relative}: no existe en {base} (fichero nuevo)")
    base_source = shown.stdout.decode("utf-8")
    work_source = work_path.read_bytes().decode("utf-8")
    return compare_sources(base_source.replace("\r\n", "\n"), work_source.replace("\r\n", "\n"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Comprueba que dos versiones de un .py sólo difieren en comentarios y docstrings")
    parser.add_argument("--base", required=True, help="revisión git de referencia")
    parser.add_argument("paths", nargs="+", help="ficheros .py a comparar")
    arguments = parser.parse_args(argv)
    try:
        repo_root = find_repo_root(Path.cwd())
    except EquivalenceError as error:
        print(f"ERROR {error}", file=sys.stderr)
        return 2
    identical = different = 0
    failed = False
    for raw_path in arguments.paths:
        try:
            reason = check_file(repo_root, arguments.base, raw_path)
        except (EquivalenceError, UnicodeDecodeError) as error:
            print(f"ERROR {raw_path}: {error}", file=sys.stderr)
            failed = True
            continue
        if reason is None:
            identical += 1
            print(f"IDENTICO {raw_path}")
        else:
            different += 1
            print(f"DIFERENTE {raw_path}: {reason}")
    print(f"{identical} idénticos, {different} diferentes")
    if failed:
        return 2
    return 1 if different else 0


if __name__ == "__main__":
    sys.exit(main())
