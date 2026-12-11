"""AT: `merged_into_id IS NULL` solo aparece donde ocultar la absorbida es lo correcto.

Al fusionar, la pista absorbida (A) conserva sus filas de usuario (`listen`, `mix_item`, memoria de candidatos...)
y apunta a la superviviente (B). Un filtro `merged_into_id IS NULL` sobre **datos del usuario** descarta lo de A
en silencio: el historial pierde escuchas, la memoria de candidatos deja de casar, el perfil cuenta de menos.
Eso paso con dos consultas (`candidate_memory_store`, `loved_free_stages`) y se repetiria con la
siguiente que alguien escriba por copia de un listado.

La prueba falla si el texto aparece en un fichero que no esta en `_ALLOWED`, o aparece un numero distinto de
veces del anotado (un segundo filtro en un fichero ya permitido tambien hay que justificarlo).

Alcance, dicho: `src/melora` **sin** `migrations/` (una migracion usa el texto por motivos propios: un `CHECK`
contra el auto-apuntado en 0070, y es historia inmutable). Se leen literales de cadena (incluidas sumas con `+`
y f-strings) y las **referencias** a `NOT_MERGED_CONDITION_SQL`, la constante que lo compone en otro fichero
(es como `listen_visibility` lo usa sin escribir el literal). Se omiten los docstrings, que lo citan al explicar.
No distingue la tabla: el texto sobre `artwork` tambien cuenta y esta justificado abajo. Un filtro escrito con la
API de SQLAlchemy (`.is_(None)`) o partido en dos literales por una variable no se ve: la convencion del proyecto
es `text()` con SQL literal.
"""

from __future__ import annotations

import ast
import re
from collections import Counter
from pathlib import Path

from tests.architecture._source_tree import SRC_ROOT, iter_python_files

_MIGRATIONS_ROOT = SRC_ROOT / "migrations"
_FILTER = re.compile(r"merged_into_id\s+is\s+null", re.IGNORECASE)
# Nombres que componen el filtro en otro fichero: `NOT_MERGED_CONDITION_SQL` (pistas) y la funcion
# `artist_visible_sql` (artistas), cuyo resultado lleva `merged_into_id IS NULL`. Cada
# llamador es, de hecho, un sitio con filtro de fusion y tiene que justificarse como el resto.
_FILTER_NAMES = frozenset({"NOT_MERGED_CONDITION_SQL", "artist_visible_sql"})

# ruta relativa a `src/melora` -> (apariciones esperadas, motivo por el que ocultar la absorbida es correcto)
_ALLOWED: dict[str, tuple[int, str]] = {
    "catalog/duplicate_candidates.py": (
        5,
        "Listado de catalogo de administracion: los candidatos a duplicado son pares de pistas VIVAS (a y b) y de "
        "artistas VIVOS (a y b); una absorbida ya no es candidata a fusionarse. Ademas define "
        "`ARTIST_TRACK_COUNT_SQL` (1): el recuento de pistas del catalogo de un artista no cuenta las "
        "absorbidas, y lo comparten la lista y la vista previa. Sin datos del usuario.",
    ),
    "catalog/merge_preview.py": (
        2,
        "Vista previa de administracion: solo las pistas VIVAS, porque una ya fusionada responde 404 (1). "
        "Vista previa de artistas: solo los artistas VIVOS por el mismo motivo (1). El recuento de "
        "pistas se importa de `duplicate_candidates`. Sin datos del usuario.",
    ),
    "lastfm/love_reconcile.py": (
        2,
        "Escritura resuelta en el borde: encola love/unlove hacia Last.fm, uno por sentencia. La fusion ya "
        "mueve `track_like`, `lastfm_love_sent` y `lastfm_love_queue` de A a B, asi que una A solo puede "
        "aparecer en plena fusion; el filtro con `FOR KEY SHARE` la espera y la salta, como `lock_live_track_id` "
        "en el encolado normal. No agrupa ni cuenta datos del usuario.",
    ),
    "acquisition/visible_tracks.py": (
        1,
        "Listado de catalogo: de los `video_id` que se pintan como `en tu servidor`. Un listado no muestra A.",
    ),
    "catalog/artist_visibility.py": (
        1,
        "Tabla `artist`, no `track`: `artist_visible_sql` es un predicado de LISTADO (catalogo, busqueda, pagina "
        "de artista) y de validacion de escritura cuyo id ya se resolvio en el borde. Un artista "
        "fusionado no se lista (invariante, antes accidental). Sin datos del usuario.",
    ),
    "interfaces/http/artist_on_server.py": (
        3,
        "Listado de catalogo: las pistas de un artista en el servidor (1) y dos llamadas a `artist_visible_sql` "
        "(2): un artista fusionado no se lista. Un listado no muestra A. Sin datos del usuario.",
    ),
    "catalog/queries.py": (
        4,
        "Cuatro llamadas a `artist_visible_sql`: listado de artistas, de albumes por artista, ficha y resumen "
        "por ids. Son lecturas de CATALOGO: un artista fusionado no se lista y el id viejo se resolvio en el "
        "borde. Sin datos del usuario.",
    ),
    "interfaces/http/local_catalog_search.py": (
        1,
        "Una llamada a `artist_visible_sql`: la busqueda local de artistas no lista al fusionado. Es un "
        "listado de catalogo, sin datos del usuario.",
    ),
    "interfaces/http/local_track_search.py": (
        2,
        "Listado de catalogo: la busqueda local. Define `NOT_MERGED_CONDITION_SQL` (1) y la usa (1).",
    ),
    "interfaces/http/listen_visibility.py": (
        3,
        "Dos predicados que componen `NOT_MERGED_CONDITION_SQL` y una llamada a `artist_visible_sql` "
        "(`ARTIST_VISIBLE_SQL`). Lo usan escrituras y validaciones (aceptar una escucha, now-playing, playlist, "
        "like); el salto se resuelve en el borde de la ruta, no aqui.",
    ),
    "matching/target_source.py": (
        1,
        "Origen de un match: el id que llega de un cliente ya fue resuelto en el borde de la ruta; una "
        "absorbida no es un destino de descarga valido.",
    ),
    "lastfm/recent_accepted.py": (
        1,
        "Condicion de **parada** de la CTE recursiva que sigue `merged_into_id` hasta la superviviente: es la "
        "resolucion del salto, no un filtro que descarte filas.",
    ),
    "media/artwork_fetch_store.py": (
        8,
        "Tabla `artwork`, no `track`: la caratula absorbida (alias de otra) no se bloquea ni se actualiza. "
        "Otro merge, otra tabla; sin datos del usuario.",
    ),
    "media/artwork_janitor.py": (
        2,
        "Tabla `artwork`, no `track`: el barrendero no elige caratulas ya fusionadas. Sin datos del usuario.",
    ),
}


def _folded(node: ast.AST) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _folded(node.left), _folded(node.right)
        if left is not None and right is not None:
            return left + right
    return None


def _count_occurrences(source: str) -> int:
    tree = ast.parse(source)
    docstrings: set[int] = set()
    for container in ast.walk(tree):
        if isinstance(container, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = container.body
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                docstrings.add(id(body[0].value))

    total = 0

    def visit(node: ast.AST) -> None:
        nonlocal total
        if id(node) in docstrings:
            return
        text = _folded(node)
        if text is not None:  # un literal o una suma de literales: se cuenta una vez y no se baja
            total += len(_FILTER.findall(text))
            return
        if isinstance(node, ast.Name) and node.id in _FILTER_NAMES and isinstance(node.ctx, ast.Load):
            total += 1
        for child in ast.iter_child_nodes(node):
            visit(child)

    visit(tree)
    return total


def _occurrences_by_file() -> Counter[str]:
    found: Counter[str] = Counter()
    for path in iter_python_files(SRC_ROOT):
        if _MIGRATIONS_ROOT in path.parents:
            continue
        count = _count_occurrences(path.read_text(encoding="utf-8"))
        if count:
            found[path.relative_to(SRC_ROOT).as_posix()] = count
    return found


_WHAT_TO_DO = (
    "`merged_into_id IS NULL` oculta la pista absorbida (A). Eso es correcto en un LISTADO DE CATALOGO, y un "
    "error en cualquier lectura de DATOS DEL USUARIO (escuchas, mezclas, memoria, perfil), donde A tiene que "
    "contar como su superviviente (B). Dos salidas, y solo dos:\n"
    "  1. Es un listado de catalogo (o una escritura ya resuelta en el borde de la ruta): anade el fichero a "
    "`_ALLOWED` en este test con el numero de apariciones y el MOTIVO.\n"
    "  2. Son datos del usuario: no quites el filtro a secas, resuelve el salto "
    "(`COALESCE(t.merged_into_id, t.id)` en la consulta, o `resolve_live_track_ids` en `acquisition/store.py`) y "
    "SUMA las filas que resuelvan a la misma B si agrupas."
)


def test_merged_into_id_is_null_only_in_the_allow_list() -> None:
    found = _occurrences_by_file()
    unexpected = {path: count for path, count in found.items() if path not in _ALLOWED}
    assert not unexpected, f"Sitios nuevos con `merged_into_id IS NULL`: {unexpected}.\n{_WHAT_TO_DO}"


def test_allowed_files_have_exactly_the_annotated_occurrences() -> None:
    found = _occurrences_by_file()
    wrong = {
        path: {"anotadas": expected, "encontradas": found.get(path, 0)}
        for path, (expected, _reason) in _ALLOWED.items()
        if found.get(path, 0) != expected
    }
    assert not wrong, (
        f"La lista blanca no coincide con el codigo: {wrong}.\n"
        "Si hay MAS de las anotadas, es un filtro nuevo en un fichero ya permitido: justificalo o resuelve el "
        f"salto.\n{_WHAT_TO_DO}\nSi hay MENOS, la entrada esta obsoleta: actualizala o quitala."
    )


def test_every_allowed_entry_states_a_reason() -> None:
    assert all(len(reason.strip()) > 20 for _count, reason in _ALLOWED.values())
    assert all(Path(SRC_ROOT / path).is_file() for path in _ALLOWED)
