"""AT-M24d-S10b: solo los escritores conocidos de las columnas de artista que el merge reescribe (spec m24d §4.4).

El merge de artistas reescribe `artist_provider_ref.artist_id`, `track.primary_artist_id`, `track_artist.artist_id`,
`album.primary_artist_id`, `followed_artist.artist_id` y `artist.merged_into_id`. Son tablas de **catalogo
compartido** (salvo `followed_artist`), no datos privados, y por eso el dano de la carrera es otro que el de las
pistas:

- un escritor que resuelve el artista con un `SELECT` normal puede dejar, tras el merge, un **MBID colgado del
  artista absorbido**: deshacer la fusion choca entonces contra `ux_artist_provider_ref_one_mbid` y el merge deja de
  ser reversible;
- o un **follow sobre un artista muerto**: el usuario sigue a A, que ya no se lista, y ve que la accion no hizo nada.

Todo escritor tiene que obtener el id del artista vivo CON bloqueo (`catalog.artist_identity`:
`resolve_artist_for_insert`, `record_ref_for_artist`; o `lock_live_artist_ids` en lote) en la misma transaccion.

**Por que lista con cuenta y no «exigir el bloqueo en el fichero».** Cuatro de los seis ficheros escriben estas
columnas y legitimamente no bloquean ellos: reciben el id de una fuente que bloquea (`resolve_artist_for_insert`, o la
ruta HTTP en el caso del follow). Exigir el bloqueo por fichero pondria en rojo codigo correcto y la lista de
permitidos se rellenaria sin pensar. Asi que `_ALLOWED` anota por fichero **cuantas** sentencias escriben y **de
donde sale el id bloqueado**: un escritor nuevo, o un segundo `INSERT` en un fichero ya permitido, cambia la cuenta y
obliga a decidir de donde sale su id.

Que se cuenta (por sentencia, en literales de cadena sin docstrings, con `ast`):
- `INSERT/UPDATE/MERGE/DELETE` sobre `artist_provider_ref`, `track_artist`, `followed_artist` (todas sus escrituras
  tocan `artist_id`; el `DELETE` cuenta: tras el merge borrar con el id de A no quita nada);
- `INSERT INTO track` / `INSERT INTO album` (llevan `primary_artist_id`);
- `UPDATE track|album|artist SET ...` solo si el `SET` nombra `primary_artist_id` o `merged_into_id`
  (`SET artwork_id`, `total_tracks`... no escriben columnas de artista).

Exclusiones, con motivo: `migrations/` (historia inmutable, escribe por definicion) y `catalog/demo_seed.py`
(siembra de demo retirada el 2026-10-17: no corre contra datos reales).

Lo que esta primera regla NO cubre: SQL armado con la API de SQLAlchemy (la convencion es `text()`); `INSERT INTO
artist` (no bloquea nada: no tiene id de artista ajeno que resolver); y que la fuente que se nombra en el motivo
bloquee de verdad: eso lo miden las pruebas de integracion de S10b-2a/2b.

SEGUNDA REGLA (cierra `docs/improvements.md` §52): por columna, no por tabla. Los privilegios de la base permiten
insertar una fila de `artist` ya redirigida (el `INSERT` es de tabla e incluye `merged_into_id`), tambien a
`melora_app`, asi que «solo la fusion redirige» lo sostiene el codigo y no los permisos. Por eso ningun `INSERT` ni
`UPDATE` de `src/melora` puede **nombrar** `merged_into_id` salvo en `_MERGED_INTO_WRITERS`. Un `INSERT INTO artist
(.., merged_into_id)` es justo el caso que la primera regla deja pasar, y esta lo caza. Un `SELECT` o un `WHERE
merged_into_id IS NULL` no cuentan: la regla es sobre escribir. Las migraciones quedan excluidas (escriben la columna
por definicion; las funciones SQL de fusion de pistas viven ahi).

Limitacion estructural (la revelo el defecto de `unfollow_external_identity`, que borraba sin bloquear): el guardian
cuenta escrituras POR FICHERO, asi que un llamador nuevo de un store ya permitido le es invisible. Por eso el motivo de
la lista hay que releerlo contra los llamadores reales, no solo contar.
"""

from __future__ import annotations

import ast
import re
from collections import Counter

from tests.architecture._source_tree import SRC_ROOT, iter_python_files

_MIGRATIONS_ROOT = SRC_ROOT / "migrations"
_EXCLUDED = {"catalog/demo_seed.py"}

_WRITE = re.compile(
    r"\b(?:insert\s+into|update|merge\s+into|delete\s+from)\s+(?:public\.)?(?:artist_provider_ref|track_artist|followed_artist)\b"
    r"|\binsert\s+into\s+(?:public\.)?(?:track|album)\b"
    r"|\bupdate\s+(?:public\.)?(?:track|album|artist)\s+set\b(?:(?!\bwhere\b).)*?\b(?:primary_artist_id|merged_into_id)\b",
    re.IGNORECASE | re.DOTALL,
)

# Segunda regla: una sentencia que NOMBRA `merged_into_id` como columna escrita. `INSERT INTO t (.. merged_into_id ..)`
# (la lista de columnas, hasta su `)`) o `UPDATE [t] SET ..` / `DO UPDATE SET ..` con la columna antes del `WHERE`.
_MERGED_INTO_WRITE = re.compile(
    r"\binsert\s+into\s+(?:public\.)?\w+\s*\([^)]*?\bmerged_into_id\b"
    r"|\bupdate\s+(?:(?:public\.)?\w+\s+)?set\b(?:(?!\bwhere\b).)*?\bmerged_into_id\b",
    re.IGNORECASE | re.DOTALL,
)

_MERGED_INTO_WHAT_TO_DO = (
    "Solo la fusion redirige: `merged_into_id` la escriben las funciones de fusion y deshacer, y nada mas. Una fila "
    "nacida ya redirigida (un `INSERT` que nombra la columna) es invisible en los listados y resuelve a otra fila "
    "SIN que ninguna fusion lo explique, y el deshacer no la puede revertir porque no hay fusion en el diario "
    "(`docs/improvements.md` §52: los privilegios de la base lo permiten, tambien a `melora_app`, asi que lo "
    "sostiene este guardian). Si la columna es de otra tabla con otro significado (como `artwork`) o es la funcion "
    "de fusion legitima, anadela a `_MERGED_INTO_WRITERS` con la cuenta y el motivo."
)

_WHAT_TO_DO = (
    "Un escritor de las columnas de artista que el merge reescribe tiene que partir de un artista vivo resuelto CON "
    "bloqueo en la misma transaccion: `catalog.artist_identity.resolve_artist_for_insert` / `record_ref_for_artist`, "
    "o `lock_live_artist_ids`. Sin eso, el merge deja un MBID colgado del absorbido (deshacer choca con "
    "`ux_artist_provider_ref_one_mbid`) o un follow sobre un artista muerto (spec m24d §4.4). Si el id te llega "
    "ya bloqueado, anadelo a `_ALLOWED` nombrando la fuente en el motivo."
)

# ruta relativa a `src/melora` -> (escrituras esperadas, motivo)
_ALLOWED: dict[str, tuple[int, str]] = {
    "worker/musicbrainz_resolution.py": (
        1,
        "`INSERT INTO artist_provider_ref` del MBID: bloquea el mismo con `lock_live_artist_ids` en lote.",
    ),
    "catalog/artist_identity.py": (
        1,
        "`INSERT INTO artist_provider_ref` de `record_ref_for_artist`, que bloquea (`FOR KEY SHARE`) antes. Los "
        "`INSERT INTO artist` no cuentan aqui: los vigila la segunda regla (`merged_into_id`).",
    ),
    "catalog/search_result_materialization.py": (
        2,
        "`INSERT INTO track` y `INSERT INTO track_artist`: no bloquea; el id de artista se lo da "
        "`resolve_artist_for_insert` (ramas `known` y `winner`, con bloqueo).",
    ),
    "catalog/album_import.py": (
        1,
        "`INSERT INTO album`: no bloquea; el id de artista se lo da `resolve_artist_for_insert`.",
    ),
    "catalog/album_refresh_apply.py": (
        1,
        "`UPDATE album SET ... primary_artist_id`: no bloquea; el id de artista se lo da `resolve_artist_for_insert`.",
    ),
    "library/followed_artist_store.py": (
        2,
        "`INSERT` (follow) y `DELETE` (unfollow) de `followed_artist`: no bloquea el store. El `INSERT` lo "
        "alimenta la ruta `PUT` de `routes/library.py`, que resuelve y bloquea el id; el `DELETE` lo alimenta "
        "`unfollow_catalog_identity` (`interfaces/http/follow_identity.py`), que bloquea para sus dos llamadores "
        "(`DELETE` de `routes/library.py` y `unfollow_external_identity`).",
    ),
}


# Segunda regla: ruta relativa -> (sentencias que nombran `merged_into_id` al escribir, motivo). Medido: la fusion y el
# deshacer de PISTAS no estan aqui porque `catalog/track_merge.py` y `catalog/merge_undo.py` solo LEEN la columna; la
# escritura vive en las funciones SQL de las migraciones. El merge de artistas llegara con 0074 (S11a) y se anotara.
_MERGED_INTO_WRITERS: dict[str, tuple[int, str]] = {
    "catalog/search_result_materialization.py": (
        1,
        "`INSERT INTO track` nombra `merged_into_id` pero le da `NULL` literal: pista nueva, siempre viva.",
    ),
    "media/artwork_fetch_store.py": (
        2,
        "`merged_into_id` de `artwork`, no de `artist`: la fusion de caratulas del janitor/fetch, con su propio "
        "significado y sin relacion con la fusion de artistas.",
    ),
    "media/artwork_virtual.py": (
        1,
        "`INSERT INTO artwork (.., merged_into_id)`: caratula virtual; es la columna de `artwork`, no la de `artist`.",
    ),
}


def _string_literals(source: str) -> list[str]:
    tree = ast.parse(source)
    docstrings: set[int] = set()
    for container in ast.walk(tree):
        if isinstance(container, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = container.body
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                docstrings.add(id(body[0].value))
    return [
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings
    ]


def _count_writes(source: str) -> int:
    return sum(len(_WRITE.findall(literal)) for literal in _string_literals(source))


def _count_merged_into_writes(source: str) -> int:
    return sum(len(_MERGED_INTO_WRITE.findall(literal)) for literal in _string_literals(source))


def _scan(count_in_source) -> Counter[str]:
    found: Counter[str] = Counter()
    for path in iter_python_files(SRC_ROOT):
        relative = path.relative_to(SRC_ROOT).as_posix()
        if _MIGRATIONS_ROOT in path.parents or relative in _EXCLUDED:
            continue
        count = count_in_source(path.read_text(encoding="utf-8"))
        if count:
            found[relative] = count
    return found


def _writes_by_file() -> Counter[str]:
    return _scan(_count_writes)


def _merged_into_writes_by_file() -> Counter[str]:
    return _scan(_count_merged_into_writes)


def _merged_into_problems(found: Counter[str]) -> list[str]:
    problems = []
    for name, count in sorted(found.items()):
        if name not in _MERGED_INTO_WRITERS:
            problems.append(f"{name}: {count} sentencia(s) que escriben `merged_into_id` fuera de la lista.")
        elif _MERGED_INTO_WRITERS[name][0] != count:
            problems.append(f"{name}: {count} sentencia(s) y la lista anota {_MERGED_INTO_WRITERS[name][0]}.")
    problems += [
        f"{name}: esta en la lista y ya no escribe `merged_into_id`."
        for name in sorted(set(_MERGED_INTO_WRITERS) - set(found))
    ]
    return problems


def _problems(found: Counter[str]) -> list[str]:
    problems = []
    for name, count in sorted(found.items()):
        if name not in _ALLOWED:
            problems.append(f"{name}: {count} escritura(s) fuera de la lista.")
        elif _ALLOWED[name][0] != count:
            problems.append(f"{name}: {count} escritura(s) y la lista anota {_ALLOWED[name][0]}.")
    problems += [f"{name}: esta en la lista y ya no escribe." for name in sorted(set(_ALLOWED) - set(found))]
    return problems


def test_only_the_known_writers_write_artist_columns() -> None:
    problems = _problems(_writes_by_file())
    assert not problems, "\n".join(problems) + "\n" + _WHAT_TO_DO


def test_only_the_known_writers_name_merged_into_id() -> None:
    problems = _merged_into_problems(_merged_into_writes_by_file())
    assert not problems, "\n".join(problems) + "\n" + _MERGED_INTO_WHAT_TO_DO


def test_a_born_redirected_artist_row_fails_and_explains_the_invariant() -> None:
    found = _merged_into_writes_by_file()
    found["library/nuevo_escritor_falso.py"] = 1
    assert _merged_into_problems(found) == [
        "library/nuevo_escritor_falso.py: 1 sentencia(s) que escriben `merged_into_id` fuera de la lista."
    ]
    assert "Solo la fusion redirige" in _MERGED_INTO_WHAT_TO_DO
    assert "no hay fusion en el diario" in _MERGED_INTO_WHAT_TO_DO


def test_the_merged_into_rule_does_not_feed_the_first_rules_count() -> None:
    assert _count_writes('X = "INSERT INTO artist (id, name, merged_into_id) VALUES (1, 2, 3)"') == 0
    assert _count_merged_into_writes('X = "INSERT INTO artist (id, name, merged_into_id) VALUES (1, 2, 3)"') == 1


def test_the_merged_into_scanner_sees_writes_and_ignores_reads() -> None:
    assert _count_merged_into_writes('X = "INSERT INTO artist (id, name, merged_into_id) VALUES (1, 2, 3)"') == 1
    assert _count_merged_into_writes('X = "INSERT INTO public.track (id, merged_into_id, a) VALUES (1, NULL, 2)"') == 1
    assert _count_merged_into_writes('X = "UPDATE artist SET merged_into_id = :b WHERE id = 1"') == 1
    assert _count_merged_into_writes('X = "UPDATE artist SET name = 1, merged_into_id = :b WHERE id = 1"') == 1
    assert _count_merged_into_writes('X = "INSERT INTO " "artist (id, merged_into_id) VALUES (1, 2)"') == 1
    assert _count_merged_into_writes('X = "... ON CONFLICT (id) DO UPDATE SET merged_into_id = 1"') == 1
    # No cuentan: lecturas, filtros, `WHERE` de un `UPDATE` de otra columna, insercion sin la columna, docstrings.
    assert _count_merged_into_writes('X = "SELECT id, merged_into_id FROM artist WHERE id = 1"') == 0
    assert _count_merged_into_writes('X = "SELECT id FROM artist WHERE merged_into_id IS NULL"') == 0
    assert _count_merged_into_writes('X = "UPDATE artist SET name = 1 WHERE merged_into_id IS NULL"') == 0
    assert _count_merged_into_writes('X = "INSERT INTO artist (id, name) VALUES (1, 2)"') == 0
    assert _count_merged_into_writes('X = "INSERT INTO t (id) SELECT merged_into_id FROM artist"') == 0
    assert _count_merged_into_writes('def f():\n    """INSERT INTO artist (merged_into_id)"""\n') == 0


def test_every_allowed_entry_states_a_reason() -> None:
    assert all(len(reason) > 20 for _, reason in _ALLOWED.values())
    assert all(len(reason) > 20 for _, reason in _MERGED_INTO_WRITERS.values())


def test_the_exclusions_exist() -> None:
    assert _MIGRATIONS_ROOT.is_dir()
    assert all((SRC_ROOT / name).is_file() for name in _EXCLUDED)


def test_a_new_writer_outside_the_list_fails_and_says_what_to_do() -> None:
    found = _writes_by_file()
    found["library/nuevo_escritor_falso.py"] = 1
    assert _problems(found) == ["library/nuevo_escritor_falso.py: 1 escritura(s) fuera de la lista."]
    assert "resolve_artist_for_insert" in _WHAT_TO_DO and "_ALLOWED" in _WHAT_TO_DO


def test_a_second_writer_in_an_allowed_file_also_fails() -> None:
    found = _writes_by_file()
    found["catalog/album_import.py"] += 1
    assert any("album_import.py" in problem for problem in _problems(found))


def test_the_scanner_sees_the_shapes_a_writer_takes() -> None:
    assert _count_writes('X = "INSERT INTO track_artist (a) VALUES (1)"') == 1
    assert _count_writes('X = "insert into  artist_provider_ref (a)"') == 1
    assert _count_writes('X = "DELETE FROM followed_artist WHERE a = 1"') == 1
    assert _count_writes('X = "INSERT INTO track (a)"') == 1
    assert _count_writes('X = "INSERT INTO " "album (a)"') == 1
    assert _count_writes('X = "UPDATE album SET title = :t, primary_artist_id = :a WHERE id = 1"') == 1
    assert _count_writes('X = "UPDATE artist SET\\n merged_into_id = :b WHERE id = 1"') == 1
    assert _count_writes('X = "UPDATE track SET primary_artist_id = :a"') == 1
    # No cuentan: lecturas, otras tablas, columnas ajenas, filas nuevas de artista y docstrings.
    assert _count_writes('X = "SELECT * FROM track_artist"') == 0
    assert _count_writes('X = "INSERT INTO track_artist_extra (a)"') == 0
    assert _count_writes('X = "INSERT INTO track_like (a)"') == 0
    assert _count_writes('X = "INSERT INTO artist (id, name)"') == 0
    assert _count_writes('X = "UPDATE album SET total_tracks = 1 WHERE id = 1"') == 0
    assert _count_writes('X = "UPDATE track SET artwork_id = 1 WHERE primary_artist_id = 2"') == 0
    assert _count_writes('def f():\n    """INSERT INTO track_artist"""\n') == 0
