"""M24a-1a S4: solo `platform/security_journal/` toca el espejo y el fichero del diario (ADR-0039 §6).

Las migraciones no quedan fuera: solo pueden nombrar el espejo las de `ALLOWED_MIGRATIONS`, cada una con su motivo.
`tests/` no se recorre.
"""

from __future__ import annotations

from tests.architecture._source_tree import SRC_ROOT, is_under, iter_python_files

WRITER_PACKAGE = SRC_ROOT / "platform" / "security_journal"
MIGRATIONS = SRC_ROOT / "migrations"
FORBIDDEN_NAMES = ("security_journal_entry", "security_journal_state", "journal.jsonl")

#: Las unicas migraciones que pueden nombrar el espejo, cada una por su motivo. Una migracion nueva que lo nombre
#: tiene que anadirse aqui a proposito.
ALLOWED_MIGRATIONS = {
    "0056_security_journal.py": "crea las tablas del espejo",
    "0057_security_journal_grants.py": "endurece los permisos y el disparador del contador",
    "0064_delete_user_account.py": "segundo escritor: delete_user_account inserta el espejo user_deleted (M24a-5)",
    "0075_security_journal_hardening.py": "disparadores +1, INSERT pendiente y NULL->valor del espejo (M25 P1)",
    "0079_delete_user_reconciling.py": "delete_user_account con modo reconciliacion: mismo cuerpo que la 0064 (M25 P4-7)",
    "0084_worker_reads_restore_gate.py": "SELECT del worker sobre el contador del espejo, para S2 (M25 P4 ronda dos)",
    "0087_credential_state_and_kind.py": "amplia el CHECK del tipo del espejo con external_account_unlinked (M25 P6)",
}


def test_ningun_otro_modulo_nombra_el_espejo_ni_el_fichero() -> None:
    offenders = []
    for path in iter_python_files(SRC_ROOT):
        if is_under(path, WRITER_PACKAGE):
            continue
        if is_under(path, MIGRATIONS) and path.name in ALLOWED_MIGRATIONS:
            continue
        text = path.read_text(encoding="utf-8")
        offenders.extend(f"{path.relative_to(SRC_ROOT)}: {name}" for name in FORBIDDEN_NAMES if name in text)
    assert not offenders, offenders


def test_el_paquete_del_escritor_existe_y_nombra_los_tres() -> None:
    text = (WRITER_PACKAGE / "writer.py").read_text(encoding="utf-8")
    assert "security_journal_entry" in text and "security_journal_state" in text and "journal.jsonl" in text
