"""Inventario de referencias internas (secciones, decisiones, hitos...) en los .py de MeloraServer.

Sólo mide: no modifica ningún fichero del repositorio.

Uso:

    python inventory_python.py --out <carpeta>

Escribe en la carpeta: resumen.md, ocurrencias.jsonl y literales.md.
Cada coincidencia se clasifica por lugar: comentario, docstring, literal
(cualquier otra cadena, f-strings incluidas) o identificador.
Los patrones se miden por separado, así que una misma cadena puede contar
para varios: M26 cuenta como MILESTONE y también como HALLAZGO, porque ese
patrón admite la letra M. Dentro de un mismo patrón no se duplican solapes
(A14-R1 cuenta una vez, no también como R1).
"""

from __future__ import annotations

import argparse
import ast
import io
import json
import keyword
import re
import subprocess
import sys
import tokenize
from collections import Counter, defaultdict
from pathlib import Path

SERVER_ROOT = Path(__file__).resolve().parents[2]
EXCLUDED_PREFIXES = ("src/melora/migrations/",)
SAMPLES_PER_CELL = 10
SNIPPET_WIDTH = 100

PLACES = ("comentario", "docstring", "literal", "identificador")

PATTERNS: dict[str, tuple[re.Pattern[str], ...]] = {
    "SECCION": (re.compile(r"§\s?\d+[\w.\-]*"),),
    "DECISION": (re.compile(r"\bD-\d+\b"),),
    "ADR": (re.compile(r"\bADR-?\d{3,4}\b"),),
    "DOCS": (re.compile(r"(?:docs|\.claude)/[\w./\-]+"),),
    "MILESTONE": (re.compile(r"\bM\d+[a-z]?\b"),),
    "PIEZA": (re.compile(r"\bP\d+[a-z]?(?:\.\d+)?\b"),),
    "HALLAZGO": (
        re.compile(r"\b[A-Z]{1,2}\d+-[A-Z]\d+\b"),
        re.compile(r"\b[RBMHFE]\d+\b"),
    ),
    "FECHA": (re.compile(r"\b20\d\d-\d\d-\d\d\b"),),
}

SUBTREES = (
    "tests/unit",
    "tests/integration",
    "tests/architecture",
    "tests/e2e",
    "tools",
    "scripts",
    "docker",
)

_FSTRING_START = getattr(tokenize, "FSTRING_START", None)
_FSTRING_MIDDLE = getattr(tokenize, "FSTRING_MIDDLE", None)
_FSTRING_END = getattr(tokenize, "FSTRING_END", None)
_DOCSTRING_OWNERS = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)


def tracked_python_files() -> list[str]:
    result = subprocess.run(
        ["git", "ls-files", "*.py"],
        cwd=SERVER_ROOT,
        capture_output=True,
        text=True,
        check=True,
        encoding="utf-8",
    )
    files = []
    for line in result.stdout.splitlines():
        path = line.strip()
        if not path or path.startswith(EXCLUDED_PREFIXES):
            continue
        if any(part.startswith(".venv") for part in path.split("/")):
            continue
        files.append(path)
    return files


def subtree_of(path: str) -> str:
    if path.startswith("src/melora/"):
        rest = path[len("src/melora/") :]
        head = rest.split("/", 1)[0]
        if "/" in rest:
            return f"src/melora/{head}"
        return "src/melora (raíz)"
    for subtree in SUBTREES:
        if path.startswith(subtree + "/"):
            return subtree
    return "otros"


def docstring_positions(tree: ast.AST) -> set[tuple[int, int]]:
    """Posición (línea, columna) de la cadena que `ast.get_docstring` devolvería."""
    positions: set[tuple[int, int]] = set()
    for node in ast.walk(tree):
        if isinstance(node, _DOCSTRING_OWNERS) and ast.get_docstring(node, clean=False) is not None:
            value = node.body[0].value
            positions.add((value.lineno, value.col_offset))
    return positions


def find_matches(text: str) -> list[tuple[str, int, str]]:
    """Devuelve (patrón, desplazamiento, texto) sin duplicar solapes dentro de un mismo patrón."""
    found: list[tuple[str, int, str]] = []
    for name, regexes in PATTERNS.items():
        taken: list[tuple[int, int]] = []
        for regex in regexes:
            for match in regex.finditer(text):
                span = match.span()
                if any(start <= span[0] and span[1] <= end for start, end in taken):
                    continue
                taken.append(span)
                found.append((name, span[0], match.group(0)))
    return found


def position_in_token(token_text: str, start: tuple[int, int], offset: int) -> tuple[int, int]:
    before = token_text[:offset]
    extra_lines = before.count("\n")
    if extra_lines == 0:
        return start[0], start[1] + offset
    return start[0] + extra_lines, len(before) - before.rfind("\n") - 1


def scan_source(path: str, source: str) -> list[dict]:
    tree = ast.parse(source)
    docstrings = docstring_positions(tree)
    occurrences: list[dict] = []

    def record(place: str, token_text: str, start: tuple[int, int]) -> None:
        for pattern, offset, matched in find_matches(token_text):
            line, column = position_in_token(token_text, start, offset)
            occurrences.append(
                {
                    "ruta": path,
                    "linea": line,
                    "columna": column,
                    "patron": pattern,
                    "lugar": place,
                    "texto": matched,
                    "contexto": context_line(source, line),
                }
            )

    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type == tokenize.COMMENT:
            record("comentario", token.string, token.start)
        elif token.type == tokenize.STRING:
            place = "docstring" if token.start in docstrings else "literal"
            record(place, token.string, token.start)
        elif _FSTRING_MIDDLE is not None and token.type == _FSTRING_MIDDLE:
            record("literal", token.string, token.start)
        elif token.type == tokenize.NAME and not keyword.iskeyword(token.string):
            record("identificador", token.string, token.start)
    return occurrences


def context_line(source: str, line: int) -> str:
    lines = source.splitlines()
    if 1 <= line <= len(lines):
        return lines[line - 1].strip()
    return ""


def clip(text: str) -> str:
    text = text.replace("|", "\\|")
    return text if len(text) <= SNIPPET_WIDTH else text[: SNIPPET_WIDTH - 3] + "..."


def build_summary(occurrences: list[dict], file_count: int) -> str:
    by_cell = Counter((o["patron"], o["lugar"]) for o in occurrences)
    out = [
        "# Inventario de referencias internas (Python)",
        "",
        f"Ficheros analizados: {file_count}. Coincidencias: {len(occurrences)}.",
        "",
        "## Patrón por lugar",
        "",
        "| patrón | " + " | ".join(PLACES) + " | total |",
        "|---|" + "---|" * (len(PLACES) + 1),
    ]
    for pattern in PATTERNS:
        counts = [by_cell[(pattern, place)] for place in PLACES]
        out.append(f"| {pattern} | " + " | ".join(map(str, counts)) + f" | {sum(counts)} |")
    totals = [sum(by_cell[(p, place)] for p in PATTERNS) for place in PLACES]
    out.append("| **total** | " + " | ".join(map(str, totals)) + f" | {sum(totals)} |")

    per_subtree: dict[str, Counter] = defaultdict(Counter)
    for o in occurrences:
        per_subtree[subtree_of(o["ruta"])][o["lugar"]] += 1
    out += [
        "",
        "## Por subárbol (comentario + docstring)",
        "",
        "| subárbol | comentario | docstring | comentario+docstring | literal | identificador |",
        "|---|---|---|---|---|---|",
    ]
    for subtree in sorted(per_subtree):
        c = per_subtree[subtree]
        out.append(
            f"| {subtree} | {c['comentario']} | {c['docstring']} | "
            f"{c['comentario'] + c['docstring']} | {c['literal']} | {c['identificador']} |"
        )

    out += ["", f"## Muestras ({SAMPLES_PER_CELL} por patrón y lugar)"]
    for pattern in PATTERNS:
        for place in PLACES:
            cell = [o for o in occurrences if o["patron"] == pattern and o["lugar"] == place]
            if not cell:
                continue
            out += ["", f"### {pattern} / {place} ({len(cell)})", ""]
            for o in cell[:SAMPLES_PER_CELL]:
                out.append(f"- `{o['ruta']}:{o['linea']}` [{o['texto']}] {clip(o['contexto'])}")
    return "\n".join(out) + "\n"


def build_literals(occurrences: list[dict]) -> str:
    literals = [o for o in occurrences if o["lugar"] == "literal"]
    out = [f"# Referencias dentro de literales ({len(literals)})", ""]
    for o in literals:
        out.append(f"- `{o['ruta']}:{o['linea']}` [{o['patron']}: {o['texto']}] {clip(o['contexto'])}")
    return "\n".join(out) + "\n"


def run(out_dir: Path) -> int:
    files = tracked_python_files()
    occurrences: list[dict] = []
    for path in files:
        source = (SERVER_ROOT / path).read_text(encoding="utf-8")
        try:
            occurrences.extend(scan_source(path, source))
        except (SyntaxError, tokenize.TokenError) as error:
            print(f"error de parseo en {path}: {error}", file=sys.stderr)
            return 2
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "resumen.md").write_text(build_summary(occurrences, len(files)), encoding="utf-8")
    (out_dir / "literales.md").write_text(build_literals(occurrences), encoding="utf-8")
    with (out_dir / "ocurrencias.jsonl").open("w", encoding="utf-8") as handle:
        for o in occurrences:
            row = {k: o[k] for k in ("ruta", "linea", "columna", "patron", "lugar", "texto")}
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(f"{len(files)} ficheros, {len(occurrences)} coincidencias -> {out_dir}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Inventario de comentarios y docstrings de ficheros .py")
    parser.add_argument("--out", required=True, type=Path, help="carpeta de salida (fuera del repositorio)")
    return run(parser.parse_args().out)


if __name__ == "__main__":
    sys.exit(main())
