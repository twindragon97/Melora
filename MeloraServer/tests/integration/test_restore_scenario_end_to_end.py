"""El escenario de restauracion de verdad, de punta a punta (M25 P4, ronda dos).

`test_reconciliation_run` escribe un diario con `J_max == H_db` y sin ningun `user_deleted`: el bucle reproduce 0
generaciones y los pasos 3 a 7 no hacen nada, asi que seguiria verde si se borraran. Aqui el diario va POR DELANTE
del espejo y trae un `user_deleted` cuyo sujeto sigue existiendo en la base, que es exactamente lo que deja restaurar
una copia anterior al borrado.

Los disparadores de 0075 impiden bajar `journal_generation` (R-1: solo +1), asi que el desfase se crea por el lado
del fichero: se extiende la cadena del espejo con lineas nuevas y validas.

Se conduce por `verify_security_journal` + `_require_open_restore_gate` + `initialize_security_journal`, que son los
pasos de `_prepare` que importan aqui y **en su orden real** (B1-a partio la preparacion del diario en dos),
y no por `_prepare` entero: este ultimo ademas migra, carga/crea el llavero de la instancia, rellena digests y crea al
Owner, y nada de eso interviene aqui. Con el llavero de pruebas fijo `_prepare` obligaria a vaciar tablas compartidas.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from melora.audit.tombstone import compute_subject_digest, generate_pseudonym
from melora.data.migrate import apply_migrations
from melora.entrypoints import api_entrypoint
from melora.platform.config import Settings
from melora.platform.keyring import Keyring
from melora.platform.security_journal import startup
from melora.platform.security_journal.format import GENESIS_PREV, build_line
from melora.platform.security_journal.writer import journal_path

pytestmark = pytest.mark.asyncio

_KEYRING = Keyring(active_version=1, keys_by_version={1: bytes(range(32))})
_PASSWORD_HASH = "$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo"
_DELETED_AT = "2026-11-01T10:20:30.123456+00:00"


@pytest.fixture
async def owner_engine(test_db_env: Settings):
    await apply_migrations()
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    async with engine.connect() as conn:
        assert (await conn.execute(text("SELECT current_database()"))).scalar_one() == "melora_ci"
    await _reset_reconciliation(engine)
    try:
        yield engine
    finally:
        await _reset_reconciliation(engine)
        await engine.dispose()


async def _reset_reconciliation(owner: AsyncEngine) -> None:
    async with owner.begin() as conn:
        await conn.execute(
            text("UPDATE restore_reconciliation SET state = 'idle', claimed_by = NULL, lease_expires_at = NULL, "
                 "heartbeat_at = NULL, failed_step = NULL, error_code = NULL WHERE id = 1")
        )
        await conn.execute(text("TRUNCATE audit_event"))


async def _insert_user(owner: AsyncEngine, user_id: uuid.UUID, name: str) -> None:
    async with owner.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO app_user (id, username, email, display_name, password_hash, role, status, "
                "created_at, updated_at, subject_digest, digest_key_version) "
                "VALUES (:id, :name, :email, :name, :hash, 'listener', 'active', now(), now(), :digest, 1)"
            ),
            {"id": user_id, "name": name, "email": f"{name}@example.test", "hash": _PASSWORD_HASH,
             "digest": compute_subject_digest(_KEYRING, user_id)},
        )


def _write_journal_ahead(path: Path, instance_id: uuid.UUID, mirror_generation: int, deleted: uuid.UUID,
                         tombstone: dict[str, object]) -> int:
    """Cadena valida hasta el espejo, mas dos lineas que el espejo no tiene; la ultima es el `user_deleted`."""
    previous = GENESIS_PREV
    lines: list[str] = []
    digest = compute_subject_digest(_KEYRING, deleted)
    total = mirror_generation + 2
    for generation in range(1, total + 1):
        if generation == 1:
            kind, subject, version, payload = "journal_initialized", None, None, {}
        elif generation == total:
            kind, subject, version, payload = "user_deleted", digest, 1, {"tombstone": tombstone}
        else:
            kind, subject, version, payload = "user_disabled", bytes([generation % 256]) * 32, 1, {}
        line, previous = build_line(
            kind=kind, instance_id=instance_id, generation=generation,
            at=datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=generation),
            subject_digest=subject, digest_key_version=version, payload=payload, prev=previous,
        )
        lines.append(line)
    # `write_bytes`: `write_text` traduce el salto a CRLF en Windows y el diario exige `\n` exacto.
    path.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))
    return total


@pytest.mark.xfail(
    strict=True,
    reason=(
        "Bloqueador 1 ARREGLADO (B1-a): la verificacion del diario ya no trata 'va por delante' como fallo "
        "cerrado y el orden del arranque es verificar -> compuerta -> inicializar, asi que la compuerta SI se "
        "evalua y arranca la reconciliacion. "
        "Bloqueador 2, el que queda y el que esta prueba exhibe hoy: el paso 2 es `flush_and_checkpoint`, cuyo "
        "`_require_tail_matches_mirror` (writer.py) lanza JournalCorrupt en esa misma condicion. Medido: muere en "
        "writer.py:410 pasando por reconciliation_run.py:148. Lo quita B1-b; entonces esta prueba pasara y el "
        "xfail estricto obligara a quitar la marca."
    ),
)
async def test_restoring_a_backup_older_than_a_deletion_reapplies_the_deletion(
    owner_engine: AsyncEngine, test_db_env: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = owner_engine
    survivor_id, deleted_id = uuid.uuid4(), uuid.uuid4()
    deleted_digest = compute_subject_digest(_KEYRING, deleted_id)
    tombstone = {
        "id": str(uuid.uuid4()),
        "subject_digest": deleted_digest.hex(),
        "digest_key_version": 1,
        "pseudonym": generate_pseudonym(),
        "deleted_at": _DELETED_AT,
    }
    async with owner.connect() as conn:
        state = (await conn.execute(text("SELECT journal_generation, instance_id FROM security_journal_state"))).one()
    assert state.journal_generation >= 1, "el diario de melora_ci no esta inicializado"

    await _insert_user(owner, survivor_id, f"rs-survivor-{survivor_id.hex[:8]}")
    await _insert_user(owner, deleted_id, f"rs-deleted-{deleted_id.hex[:8]}")
    try:
        _write_journal_ahead(journal_path(tmp_path), state.instance_id, state.journal_generation, deleted_id, tombstone)
        for module in (startup, api_entrypoint):
            monkeypatch.setattr(module, "security_journal_directory", lambda: tmp_path, raising=False)
            monkeypatch.setattr(module, "default_checkpoint_file", lambda: tmp_path / "journal.checkpoint")

        await startup.verify_security_journal(test_db_env)
        await api_entrypoint._require_open_restore_gate(test_db_env, _KEYRING)
        await startup.initialize_security_journal(test_db_env, _KEYRING)

        async with owner.connect() as conn:
            remaining = {row.id for row in await conn.execute(
                text("SELECT id FROM app_user WHERE id = ANY(:ids)"), {"ids": [survivor_id, deleted_id]})}
            tombstone_row = (await conn.execute(
                text("SELECT id, pseudonym, digest_key_version, deleted_at FROM user_tombstone "
                     "WHERE subject_digest = :digest"), {"digest": deleted_digest})).one_or_none()
            reconciliation = (await conn.execute(
                text("SELECT state, last_reconciled_at FROM restore_reconciliation WHERE id = 1"))).one()
        assert remaining == {survivor_id}, "el usuario borrado en el diario sigue en app_user"
        assert tombstone_row is not None, "el tombstone del diario no esta en user_tombstone"
        assert str(tombstone_row.id) == tombstone["id"]
        assert tombstone_row.pseudonym == tombstone["pseudonym"]
        assert tombstone_row.digest_key_version == 1
        assert tombstone_row.deleted_at == datetime.fromisoformat(_DELETED_AT)
        assert reconciliation.state == "idle"
        assert reconciliation.last_reconciled_at is not None
    finally:
        async with owner.begin() as conn:
            await conn.execute(text("DELETE FROM app_user WHERE id = ANY(:ids)"), {"ids": [survivor_id, deleted_id]})
            await conn.execute(text("DELETE FROM user_tombstone WHERE subject_digest = :d"), {"d": deleted_digest})
