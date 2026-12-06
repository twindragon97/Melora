"""Genera un parche que quita paréntesis compuestos sólo de referencias internas.

No modifica el árbol: escribe únicamente el fichero indicado en `--out`.

Uso, desde la raíz del repositorio:

    python MeloraServer/tools/comment_cleanup/make_patch.py \\
        --inventory <ocurrencias.jsonl> [--inventory <otro.jsonl>] \\
        --prefix MeloraServer/src/melora/audit --out <fichero.patch>

Una única transformación: un `(...)` dentro de un comentario o docstring cuyo
contenido, una vez quitados los separadores, son sólo referencias, se borra
junto con el espacio que lo precede. Todo lo demás se deja intacto y queda
para la revisión a mano.

Las rutas del inventario de Python son relativas a MeloraServer y las del de
Dart a MeloraClient; el script las lleva a la raíz del repositorio.
"""

from __future__ import annotations

import argparse
import difflib
import json
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]

ROOT_BY_EXTENSION = {".py": "MeloraServer", ".dart": "MeloraClient"}
COMMENT_PLACES = {"comentario", "docstring", "doc"}
REMOVABLE_PATTERNS = ("SECCION", "DECISION", "ADR", "DOCS", "MILESTONE", "PIEZA", "HALLAZGO")
IGNORED_PATTERN = "FECHA"

REFERENCE_REGEXES = (
    re.compile(r"§\s?\d+[\w.\-]*"),
    re.compile(r"\bD-\d+\b"),
    re.compile(r"\bADR-?\d{3,4}\b"),
    re.compile(r"(?:docs|\.claude)/[\w./\-]+"),
    re.compile(r"\bM\d+[a-z]?(?:-\d+[a-z]?)+\b"),
    re.compile(r"\bM\d+[a-z]?\b"),
    re.compile(r"\bP\d+[a-z]?(?:\.\d+[a-z]?\d*)?\b"),
    re.compile(r"\b[A-Z]{1,2}\d+-[A-Z]\d+\b"),
    re.compile(r"\b[RBMHFE]\d+\b"),
)
ONLY_SEPARATORS = re.compile(r"(?:[\s,;§]|\by\b|\be\b)*")

DIRECTIVE_MARKERS = (
    "noqa",
    "type:",
    "pragma",
    "pylint",
    "fmt:",
    "isort",
    "nosec",
    "pyre-",
    "ignore:",
    "ignore_for_file",
    "coverage:",
    "dart format",
    "@dart=",
    "{@template",
    "{@macro",
    "{@endtemplate",
    "@nodoc",
    "@docImport",
)
EXCLUDED_PATH_PARTS = (
    "src/melora/migrations/",
    "third_party/",
    "tool/comment_cleanup/",
    "tools/comment_cleanup/",
)

BARE_COMMENT_LINE = re.compile(r"""\s*(?:#+|///?|/\*+|\*+/?|\"\"\"|''')?\s*""")
TEXT_START_MARKERS = ("#", "#:", "//", "/*", '"""', "'''", "*")


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--inventory", action="append", required=True, type=Path)
    parser.add_argument("--prefix", required=True)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--repo", type=Path, default=REPO_ROOT)
    return parser.parse_args(argv)


def repo_path_of(inventory_path: str) -> str | None:
    root = ROOT_BY_EXTENSION.get(Path(inventory_path).suffix)
    return None if root is None else f"{root}/{inventory_path}"


def is_under_prefix(path: str, prefix: str) -> bool:
    clean = prefix.strip("/")
    return path == clean or path.startswith(clean + "/")


def is_excluded_path(path: str) -> bool:
    return any(part in path for part in EXCLUDED_PATH_PARTS)


def load_occurrences(inventories: list[Path], prefix: str) -> dict[str, list[dict]]:
    """Ocurrencias en comentario/docstring bajo el prefijo, por ruta del repositorio."""
    seen: set[tuple] = set()
    by_path: dict[str, list[dict]] = {}
    for inventory in inventories:
        for raw in inventory.read_text(encoding="utf-8").splitlines():
            if not raw.strip():
                continue
            row = json.loads(raw)
            if row["lugar"] not in COMMENT_PLACES:
                continue
            path = repo_path_of(row["ruta"])
            if path is None or not is_under_prefix(path, prefix) or is_excluded_path(path):
                continue
            key = (path, row["linea"], row["columna"], row["patron"], row["texto"])
            if key in seen:
                continue
            seen.add(key)
            by_path.setdefault(path, []).append({**row, "repo_path": path})
    return by_path


def index_eol_by_path(repo: Path, prefix: str) -> dict[str, str]:
    result = subprocess.run(
        ["git", "ls-files", "--eol", "--", prefix],
        cwd=repo,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    eol_by_path: dict[str, str] = {}
    for line in result.stdout.splitlines():
        info, _, path = line.partition("\t")
        eol_by_path[path] = info.split()[0].removeprefix("i/")
    return eol_by_path


def character_index(line: str, column: int, path: str) -> int:
    """Pasa la columna del inventario a un índice de la cadena de Python."""
    if path.endswith(".py"):
        return column
    units = 0
    for index, character in enumerate(line):
        if units >= column - 1:
            return index
        units += 2 if ord(character) > 0xFFFF else 1
    return len(line)


def paren_pairs(line: str) -> list[tuple[int, int]]:
    pairs: list[tuple[int, int]] = []
    stack: list[int] = []
    for index, character in enumerate(line):
        if character == "(":
            stack.append(index)
        elif character == ")" and stack:
            pairs.append((stack.pop(), index))
    return pairs


def innermost_pair(line: str, index: int) -> tuple[int, int] | None:
    containing = [(a, b) for a, b in paren_pairs(line) if a < index < b]
    return min(containing, key=lambda pair: pair[1] - pair[0]) if containing else None


def is_only_references(content: str) -> bool:
    remainder = content
    for regex in REFERENCE_REGEXES:
        remainder = regex.sub(" ", remainder)
    return ONLY_SEPARATORS.fullmatch(remainder) is not None and remainder != content


def has_directive(line: str) -> bool:
    return any(marker in line for marker in DIRECTIVE_MARKERS)


def opens_inside_comment(line: str, open_index: int, path: str, place: str) -> bool:
    if place == "docstring":
        return True
    before = line[:open_index]
    if path.endswith(".py"):
        return "#" in before
    return "//" in before or "/*" in before or before.lstrip().startswith("*")


def without_paren(line: str, open_index: int, close_index: int) -> str | None:
    """Línea sin el paréntesis, o None si el borrado no es seguro."""
    before = line[:open_index]
    after = line[close_index + 1 :]
    starts_text = before.rstrip().endswith(TEXT_START_MARKERS) or not before.strip()
    if not starts_text and not before[-1:].isspace():
        return None
    if after[:1].isalnum() or after[:1] == "_":
        return None
    hangs_punctuation = after.lstrip()[:1] in tuple(",;.:!?")
    if hangs_punctuation and (starts_text or after[:1].isspace()):
        return None
    if starts_text:
        return before + after.lstrip(" \t") if after.strip() else None
    return before.rstrip(" \t") + after


def is_bare_comment(line: str) -> bool:
    return BARE_COMMENT_LINE.fullmatch(line) is not None


def clean_line(line: str, anchors: list[tuple[int, str]], path: str) -> tuple[str, list[tuple[int, int]]]:
    """Aplica la transformación a una línea; devuelve la nueva y los rangos borrados."""
    if has_directive(line):
        return line, []
    pairs: set[tuple[int, int]] = set()
    for index, place in anchors:
        pair = innermost_pair(line, index)
        if pair is None or not opens_inside_comment(line, pair[0], path, place):
            continue
        if is_only_references(line[pair[0] + 1 : pair[1]]):
            pairs.add(pair)
    updated = line
    removed: list[tuple[int, int]] = []
    for open_index, close_index in sorted(pairs, reverse=True):
        candidate = without_paren(updated, open_index, close_index)
        if candidate is None:
            continue
        updated = candidate
        removed.append((open_index, close_index))
    if not removed or is_bare_comment(updated.rstrip("\n")):
        return line, []
    return updated, removed


def clean_file(path: str, text: str, occurrences: list[dict]) -> tuple[str, list[dict]]:
    """Texto limpio y ocurrencias que desaparecen."""
    lines = text.split("\n")
    anchors_by_line: dict[int, list[tuple[int, str]]] = {}
    for occurrence in occurrences:
        if occurrence["patron"] not in REMOVABLE_PATTERNS:
            continue
        number = occurrence["linea"]
        if not 1 <= number <= len(lines):
            continue
        index = character_index(lines[number - 1], occurrence["columna"], path)
        anchors_by_line.setdefault(number, []).append((index, occurrence["lugar"]))
    removed_occurrences: list[dict] = []
    for number, anchors in anchors_by_line.items():
        line = lines[number - 1]
        updated, removed = clean_line(line, anchors, path)
        if not removed:
            continue
        lines[number - 1] = updated
        for occurrence in occurrences:
            if occurrence["linea"] != number:
                continue
            index = character_index(line, occurrence["columna"], path)
            if any(start < index < end for start, end in removed):
                removed_occurrences.append(occurrence)
    return "\n".join(lines), removed_occurrences


def lines_with_endings(text: str) -> list[str]:
    """Divide sólo por salto de línea (splitlines también parte por \\x0c y similares)."""
    pieces = text.split("\n")
    lines = [piece + "\n" for piece in pieces[:-1]]
    if pieces[-1]:
        lines.append(pieces[-1])
    return lines


def unified_diff(path: str, before: str, after: str) -> str:
    out = [f"diff --git a/{path} b/{path}\n"]
    diff = difflib.unified_diff(
        lines_with_endings(before), lines_with_endings(after), f"a/{path}", f"b/{path}", n=3
    )
    for line in diff:
        out.append(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n")
    return "".join(out)


def run(args: argparse.Namespace) -> tuple[str, dict]:
    prefix = args.prefix.strip("/")
    occurrences_by_path = load_occurrences(args.inventory, prefix)
    eol_by_path = index_eol_by_path(args.repo, prefix)
    patch_parts: list[str] = []
    changed_files: Counter[str] = Counter()
    removed_by_pattern: Counter[str] = Counter()
    remaining: list[dict] = []
    skipped: list[str] = []
    changed_lines = 0

    for path in sorted(occurrences_by_path):
        occurrences = occurrences_by_path[path]
        index_eol = eol_by_path.get(path)
        if index_eol not in ("lf", "none"):
            skipped.append(f"{path} (eol del índice: {index_eol})")
            remaining.extend(o for o in occurrences if o["patron"] != IGNORED_PATTERN)
            continue
        try:
            raw = (args.repo / path).read_bytes().decode("utf-8")
        except (OSError, UnicodeDecodeError):
            skipped.append(f"{path} (no legible)")
            remaining.extend(o for o in occurrences if o["patron"] != IGNORED_PATTERN)
            continue
        before = raw.replace("\r\n", "\n")
        after, removed = clean_file(path, before, occurrences)
        removed_ids = {id(o) for o in removed}
        remaining.extend(
            o for o in occurrences if o["patron"] != IGNORED_PATTERN and id(o) not in removed_ids
        )
        if after == before:
            continue
        patch_parts.append(unified_diff(path, before, after))
        changed_files[path] = sum(1 for a, b in zip(before.split("\n"), after.split("\n")) if a != b)
        changed_lines += changed_files[path]
        removed_by_pattern.update(o["patron"] for o in removed)

    summary = {
        "files": len(changed_files),
        "changed_lines": changed_lines,
        "removed_by_pattern": dict(sorted(removed_by_pattern.items())),
        "remaining_by_pattern": dict(sorted(Counter(o["patron"] for o in remaining).items())),
        "remaining_total": len(remaining),
        "remaining_by_file": Counter(o["repo_path"] for o in remaining).most_common(15),
        "skipped": skipped,
    }
    return "".join(patch_parts), summary


def print_summary(summary: dict, out: Path) -> None:
    print(f"parche: {out}")
    print(f"ficheros tocados: {summary['files']}")
    print(f"lineas cambiadas: {summary['changed_lines']}")
    print(f"referencias quitadas por patron: {summary['removed_by_pattern']}")
    print(
        f"referencias que quedan en comentario/docstring (sin FECHA): {summary['remaining_total']}"
        f" {summary['remaining_by_pattern']}"
    )
    for path, count in summary["remaining_by_file"]:
        print(f"  {count:4d}  {path}")
    for entry in summary["skipped"]:
        print(f"omitido: {entry}")


def main(argv: list[str]) -> int:
    args = parse_args(argv)
    patch, summary = run(args)
    args.out.write_bytes(patch.encode("utf-8"))
    print_summary(summary, args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
