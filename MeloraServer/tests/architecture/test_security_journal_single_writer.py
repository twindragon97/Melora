"""M24a-1a S4: solo `platform/security_journal/` toca el espejo y el fichero del diario (ADR-0039 §6).

Las migraciones y las pruebas quedan fuera: `src/melora/migrations` crea las tablas y `tests/` no se recorre.
"""

from __future__ import annotations

from tests.architecture._source_tree import SRC_ROOT, is_under, iter_python_files

WRITER_PACKAGE = SRC_ROOT / "platform" / "security_journal"
MIGRATIONS = SRC_ROOT / "migrations"
FORBIDDEN_NAMES = ("security_journal_entry", "security_journal_state", "journal.jsonl")


def test_ningun_otro_modulo_nombra_el_espejo_ni_el_fichero() -> None:
    offenders = []
    for path in iter_python_files(SRC_ROOT):
        if is_under(path, WRITER_PACKAGE) or is_under(path, MIGRATIONS):
            continue
        text = path.read_text(encoding="utf-8")
        offenders.extend(f"{path.relative_to(SRC_ROOT)}: {name}" for name in FORBIDDEN_NAMES if name in text)
    assert not offenders, offenders


def test_el_paquete_del_escritor_existe_y_nombra_los_tres() -> None:
    text = (WRITER_PACKAGE / "writer.py").read_text(encoding="utf-8")
    assert "security_journal_entry" in text and "security_journal_state" in text and "journal.jsonl" in text
