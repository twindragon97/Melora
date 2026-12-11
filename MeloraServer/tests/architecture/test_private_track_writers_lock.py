"""AT: solo los escritores conocidos de `track_like`, `playlist_item` y `lastfm_love_queue` existen.

Escribir en esas tablas con un `track_id` obtenido por un `SELECT` normal es una carrera: el merge tiene las
dos pistas `FOR UPDATE`, el `SELECT` no espera, y el dato queda sobre la absorbida sin ningun error. Todo escritor
de esas tablas tiene que resolver la pista con `melora.platform.live_track.lock_live_track_id(s)` (`FOR KEY SHARE`,
en la misma transaccion) o estar en `_ALLOWED` diciendo por que no lo necesita.

Alcance, dicho: busca literales de cadena `INSERT INTO` / `UPDATE` / `MERGE INTO` / `DELETE FROM` sobre esas tres
tablas en `src/melora` **sin** `migrations/` (historia inmutable), con `ast`, sin docstrings, y cuenta apariciones
por fichero (un segundo escritor en un fichero ya permitido tambien hay que justificarlo). `DELETE` cuenta porque
un borrado con el id de A tras el merge no quita nada y el `204` miente (`delete_like`).

Lo que NO cubre, para que el proximo lo sepa:
- SQL armado con la API de SQLAlchemy (`insert(tabla)`, `delete(Modelo)`): no se ve. Basta hoy porque la
  convencion del proyecto es `text()` con SQL literal; si eso cambia, esta prueba deja de ser fiable.
- Que un fichero de la lista llame de verdad al helper **en la sentencia que escribe**: `test_files_that_write_a_track_id_name_the_lock_helper`
  solo exige que el fichero nombre `lock_live_track_id(s)`. Si alguien quita la llamada de un escritor y deja otra
  en el mismo fichero, no lo ve; eso lo miden las pruebas de integracion de `test_merged_track_writers_lock.py`.
- Otras tablas con `track_id` privado (`lastfm_love_sent`, `lastfm_loved_item`, `match_resolution`): no estan
  en el alcance de esta prueba.
"""

from __future__ import annotations

import ast
import re
from collections import Counter

from tests.architecture._source_tree import SRC_ROOT, iter_python_files

_MIGRATIONS_ROOT = SRC_ROOT / "migrations"
_WRITE = re.compile(
    r"\b(?:insert\s+into|update|merge\s+into|delete\s+from)\s+(?:public\.)?(track_like|playlist_item|lastfm_love_queue)\b",
    re.IGNORECASE,
)

_WHAT_TO_DO = (
    "Un escritor de `track_like`, `playlist_item` o `lastfm_love_queue` tiene que resolver la pista viva CON "
    "bloqueo en la misma transaccion: `melora.platform.live_track.lock_live_track_id` / `lock_live_track_ids` "
    "(`FOR KEY SHARE`), y usar el id que devuelve. Si de verdad no necesita resolver, "
    "anadelo a `_ALLOWED` con el motivo. No lo resuelvas con `resolve_live_track_id`: es un `SELECT` normal y "
    "no espera al merge."
)

# ruta relativa a `src/melora` -> (escrituras esperadas, motivo)
_ALLOWED: dict[str, tuple[int, str]] = {
    "library/like_store.py": (
        2,
        "`put_like` (`INSERT`, escritor 1) y `delete_like` (`DELETE`): los dos resuelven con `lock_live_track_id`.",
    ),
    "lastfm/loved_like_writer.py": (
        1,
        "Like de una loved: resuelve con `lock_live_track_id` antes del `INSERT`. Escritor 2.",
    ),
    "library/playlist_store.py": (
        6,
        "Un `INSERT` (`append_locked_item`, que **no** bloquea: la puerta que hay que vigilar; la usan `append_item`, que "
        "resuelve con `lock_live_track_id` (cubre `add_item` y la pista inicial), y `mix_save`, que resuelve su lote "
        "con `lock_live_track_ids` y por eso esta en `_LOCKED_APPENDERS_MUST_NAME_THE_HELPER`; escritor 3), cuatro `UPDATE ... SET position`, que solo mueven posiciones y nunca escriben "
        "un `track_id`, y un `DELETE` por `item_id` (no depende de la pista).",
    ),
    "library/playlist_import_store.py": (
        1,
        "Importacion de Spotify: `create_imported_playlist` resuelve el lote con `lock_live_track_ids`. Escritor 4.",
    ),
    "matching/store.py": (
        1,
        "`_FILL_ITEMS_SQL` solo se ejecuta por `_fill_items`, que resuelve con `lock_live_track_id`. Escritor 5.",
    ),
    "lastfm/love_reconcile.py": (
        2,
        "`_ENQUEUE_MISSING_LOVES` y `_ENQUEUE_MISSING_UNLOVES`: `INSERT ... SELECT` sobre pistas vivas con "
        "`FOR KEY SHARE OF t`, que espera al merge y relee `merged_into_id` igual que `lock_live_track_id`.",
    ),
    "lastfm/love_enqueue.py": (
        1,
        "`_UPSERT_INTENT`: `enqueue_love` y `enqueue_unlove` resuelven con `lock_live_track_id` antes. Escritor 6.",
    ),
    "lastfm/love_queue_store.py": (
        7,
        "Tres `UPDATE` del estado del worker (reclamar, reprogramar, fallar) y cuatro `DELETE` (vaciar pendientes, "
        "aplicar respuesta, descartar), todos sobre filas que ya existen y por su clave: no escriben ningun "
        "`track_id` nuevo.",
    ),
    "lastfm/link_store.py": (
        1,
        "`DELETE` de toda la cola del usuario al desvincular: por `user_id`, sin `track_id`.",
    ),
    "lastfm/gate_store.py": (
        1,
        "`UPDATE` que renueva `created_at` y `next_attempt_at` de las filas pendientes al recuperar Pro: no "
        "escribe ningun `track_id`.",
    ),
    "lastfm/instance_purge.py": (
        1,
        "`DELETE` de toda la cola al purgar la instancia: sin `track_id`.",
    ),
}

# Los que escriben un `track_id` y por tanto tienen que nombrar el helper; el resto solo borra o mueve por clave.
_MUST_NAME_THE_HELPER = (
    "library/like_store.py",
    "lastfm/loved_like_writer.py",
    "library/playlist_store.py",
    "library/playlist_import_store.py",
    "matching/store.py",
    "lastfm/love_enqueue.py",
)

# `mix_save` no tiene `INSERT` propio (no esta en `_ALLOWED`): entra en `playlist_item` por `append_locked_item`, que
# no bloquea, asi que tiene que resolver su lote con el helper igualmente.
_LOCKED_APPENDERS_MUST_NAME_THE_HELPER = ("personalization/mix_save.py",)

# La admision de descarga crea el job mediante `acquisition/store.py`, no con SQL propio sobre las tres
# tablas, asi que no esta en `_ALLOWED`; pero tiene que resolver la pista con bloqueo igualmente.
_ADMISSION_MUST_NAME_THE_HELPER = ("acquisition/service.py",)


def _count_writes(source: str) -> int:
    tree = ast.parse(source)
    docstrings: set[int] = set()
    for container in ast.walk(tree):
        if isinstance(container, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = container.body
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                docstrings.add(id(body[0].value))
    return sum(
        len(_WRITE.findall(node.value))
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings
    )


def _writes_by_file() -> Counter[str]:
    found: Counter[str] = Counter()
    for path in iter_python_files(SRC_ROOT):
        if _MIGRATIONS_ROOT in path.parents:
            continue
        count = _count_writes(path.read_text(encoding="utf-8"))
        if count:
            found[path.relative_to(SRC_ROOT).as_posix()] = count
    return found


def _problems(found: Counter[str]) -> list[str]:
    problems = []
    for name, count in sorted(found.items()):
        if name not in _ALLOWED:
            problems.append(f"{name}: {count} escritura(s) fuera de la lista.")
        elif _ALLOWED[name][0] != count:
            problems.append(f"{name}: {count} escritura(s) y la lista anota {_ALLOWED[name][0]}.")
    problems += [f"{name}: esta en la lista y ya no escribe." for name in sorted(set(_ALLOWED) - set(found))]
    return problems


def test_only_the_known_writers_write_private_track_tables() -> None:
    problems = _problems(_writes_by_file())
    assert not problems, "\n".join(problems) + "\n" + _WHAT_TO_DO


def test_every_allowed_entry_states_a_reason() -> None:
    assert all(len(reason) > 20 for _, reason in _ALLOWED.values())


def test_a_new_writer_outside_the_list_fails_and_says_what_to_do() -> None:
    # Mutacion: un escritor falso fuera de la lista tiene que romper la prueba principal.
    found = _writes_by_file()
    found["library/nuevo_escritor_falso.py"] = 1
    problems = _problems(found)
    assert problems == ["library/nuevo_escritor_falso.py: 1 escritura(s) fuera de la lista."]
    assert "lock_live_track_id" in _WHAT_TO_DO and "_ALLOWED" in _WHAT_TO_DO


def test_a_second_writer_in_an_allowed_file_also_fails() -> None:
    found = _writes_by_file()
    found["library/like_store.py"] += 1
    assert any("like_store.py" in problem for problem in _problems(found))


def test_the_scanner_sees_the_shapes_a_writer_takes() -> None:
    assert _count_writes('X = "INSERT INTO track_like (a) VALUES (1)"') == 1
    assert _count_writes('X = "insert into  playlist_item (a) VALUES (1)"') == 1
    assert _count_writes('X = "UPDATE playlist_item SET track_id = 1"') == 1
    assert _count_writes('X = "INSERT INTO " "lastfm_love_queue (a)"') == 1
    assert _count_writes('X = "WITH w AS (INSERT INTO\\n track_like (a) VALUES (1) RETURNING a) SELECT 1"') == 1
    assert _count_writes('X = f"UPDATE {t} SET a = 1" + " INSERT INTO track_like (a)"') == 1
    assert _count_writes('X = "DELETE FROM playlist_item WHERE a = 1"') == 1
    # No cuentan: lecturas, otras tablas con el mismo prefijo y los docstrings.
    assert _count_writes('X = "SELECT * FROM track_like"') == 0
    assert _count_writes('X = "INSERT INTO track_like_extra (a)"') == 0
    assert _count_writes('def f():\n    """INSERT INTO track_like"""\n') == 0


def _names_the_helper(source: str) -> bool:
    return any(
        (isinstance(node, ast.ImportFrom) and node.module == "melora.platform.live_track")
        or (isinstance(node, ast.Name) and node.id in {"lock_live_track_id", "lock_live_track_ids"})
        for node in ast.walk(ast.parse(source))
    )


def test_files_that_write_a_track_id_name_the_lock_helper() -> None:
    missing = [
        name
        for name in (
            *_MUST_NAME_THE_HELPER,
            *_ADMISSION_MUST_NAME_THE_HELPER,
            *_LOCKED_APPENDERS_MUST_NAME_THE_HELPER,
        )
        if not _names_the_helper((SRC_ROOT / name).read_text(encoding="utf-8"))
    ]
    assert not missing, f"{missing} ya no usan `lock_live_track_id(s)`. " + _WHAT_TO_DO
    assert set(_MUST_NAME_THE_HELPER) <= set(_ALLOWED)


def test_the_helper_check_sees_a_removed_lock() -> None:
    assert _names_the_helper("from melora.platform.live_track import lock_live_track_id\n")
    assert _names_the_helper("x = await lock_live_track_ids(c, ids)\n")
    assert not _names_the_helper("from melora.acquisition.store import resolve_live_track_id\n")
