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
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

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
from melora.platform.security_journal.writer import journal_path
from tests.support.mirror_journal import (
    SyntheticEntry,
    build_chain_lines,
    default_synthetic_entry,
    read_mirror_rows,
    seed_pending_row,
)

pytestmark = pytest.mark.asyncio

_KEYRING = Keyring(active_version=1, keys_by_version={1: bytes(range(32))})
_PASSWORD_HASH = "$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo"
_DELETED_AT = "2026-11-01T10:20:30.123456+00:00"


@pytest.fixture
async def owner_engine(test_db_env: Settings):
    await apply_migrations()
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    async with engine.connect() as conn:
        assert (await conn.execute(text("SELECT current_database()"))).scalar_one() == test_db_env.db_name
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


async def _insert_user(owner: AsyncEngine, user_id: uuid.UUID, name: str, *, make_owner_if_none: bool = False) -> None:
    """`make_owner_if_none`: una base restaurada siempre tiene Owner y el paso 4b falla cerrado si no queda ninguno."""
    async with owner.begin() as conn:
        role = "listener"
        if make_owner_if_none and (await conn.execute(text("SELECT count(*) FROM app_user WHERE role = 'owner'"))).scalar_one() == 0:
            role = "owner"
        await conn.execute(
            text(
                "INSERT INTO app_user (id, username, email, display_name, password_hash, role, status, "
                "created_at, updated_at, subject_digest, digest_key_version) "
                "VALUES (:id, :name, :email, :name, :hash, :role, 'active', now(), now(), :digest, 1)"
            ),
            {"id": user_id, "name": name, "email": f"{name}@example.test", "hash": _PASSWORD_HASH,
             "digest": compute_subject_digest(_KEYRING, user_id), "role": role},
        )


def _write_journal_ahead(path: Path, instance_id: uuid.UUID, mirror_rows: Mapping[int, Any], mirror_generation: int,
                         deleted: uuid.UUID, tombstone: dict[str, object]) -> int:
    """Cadena valida hasta el espejo, mas dos lineas que el espejo no tiene; la ultima es el `user_deleted`.

    Hasta el contador las lineas salen de las filas REALES del espejo (L3): una pendiente que dejara otra prueba
    tiene que coincidir con su linea, y solo lo posterior se inventa.
    """
    digest = compute_subject_digest(_KEYRING, deleted)
    total = mirror_generation + 2

    def synthetic(generation: int) -> SyntheticEntry:
        if generation == total:
            return "user_deleted", digest, 1, {"tombstone": tombstone}
        return default_synthetic_entry(generation)

    lines = build_chain_lines(instance_id, mirror_rows, total, synthetic)
    # `write_bytes`: `write_text` traduce el salto a CRLF en Windows y el diario exige `\n` exacto.
    path.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))
    return total


@pytest.mark.parametrize("with_pending_row", [False, True])
async def test_restoring_a_backup_older_than_a_deletion_reapplies_the_deletion(
    owner_engine: AsyncEngine, test_db_env: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    with_pending_row: bool,
) -> None:
    """`with_pending_row`: el estado que otras pruebas dejan en `melora_ci`; el paso 2 la tiene que MARCAR (L3)."""
    owner = owner_engine
    pending_generation = await seed_pending_row(owner) if with_pending_row else None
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
        mirror_rows = await read_mirror_rows(conn, state.journal_generation)
    assert state.journal_generation >= 1, "el diario de melora_ci no esta inicializado"

    await _insert_user(owner, survivor_id, f"rs-survivor-{survivor_id.hex[:8]}", make_owner_if_none=True)
    await _insert_user(owner, deleted_id, f"rs-deleted-{deleted_id.hex[:8]}")
    try:
        _write_journal_ahead(journal_path(tmp_path), state.instance_id, mirror_rows, state.journal_generation,
                             deleted_id, tombstone)
        for module in (startup, api_entrypoint):
            monkeypatch.setattr(module, "security_journal_directory", lambda: tmp_path, raising=False)
        # Solo en `startup`: el checkpoint lo usa el vaciado del paso de inicializacion, y `api_entrypoint` ya no
        # importa `default_checkpoint_file` (la reconciliacion NO toca el checkpoint, B1-b). Se parchea donde el
        # atributo existe y no con `raising=False`, para que si manana desaparece de aqui tambien, salte.
        monkeypatch.setattr(startup, "default_checkpoint_file", lambda: tmp_path / "journal.checkpoint")

        await startup.verify_security_journal(test_db_env, _KEYRING, startup.default_checkpoint_file())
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
        if pending_generation is not None:
            async with owner.connect() as conn:
                journaled_at = (await conn.execute(
                    text("SELECT journaled_at FROM security_journal_entry WHERE generation = :g"),
                    {"g": pending_generation})).scalar_one()
            assert journaled_at is not None, "el paso 2 no marco la pendiente que ya estaba en el fichero"
    finally:
        async with owner.begin() as conn:
            await conn.execute(text("DELETE FROM app_user WHERE id = ANY(:ids)"), {"ids": [survivor_id, deleted_id]})
            # El paso 8 reproduce el `user_deleted` en el espejo (append-only) y esa fila referencia al tombstone
            # por FK, asi que este borrado NO se lo lleva: cada ejecucion deja UNA fila en `user_tombstone` de
            # `melora_ci`, con un digest aleatorio.
            #
            # Medido (2026-11-21) antes de dejarlo asi, porque "es inocuo" sin comprobarlo es lo que produce una
            # prueba que se rompe meses despues: `test_delete_user_account_function` exige recuentos EXACTOS de
            # `user_tombstone` (== 0 dos veces y == 1 una), y en el peor orden --este escenario primero-- los 24
            # casos pasan, porque su propio fixture hace `TRUNCATE audit_event, user_tombstone,
            # security_journal_entry` (las dos tablas del par con FK a la vez, que es la forma que funciona). O sea
            # que la fuga esta ACOTADA: la reclama esa prueba, no crece sin limite.
            #
            # Deliberadamente NO se copia aqui ese TRUNCATE, aunque quitaria la fila: vaciaria el espejo en un
            # segundo punto del recorrido alfabetico y podria dejar sin contenido a una prueba intermedia que hoy
            # no esta expuesta a eso. Si la bateria completa demuestra lo contrario, se cambia entonces.
            await conn.execute(
                text("DELETE FROM user_tombstone t WHERE t.subject_digest = :d "
                     "AND NOT EXISTS (SELECT 1 FROM security_journal_entry e WHERE e.tombstone_id = t.id)"),
                {"d": deleted_digest},
            )


_TWO_VERSION_KEYRING = Keyring(active_version=1, keys_by_version={1: bytes(range(32)), 2: bytes(range(32, 64))})


async def _insert_user_with_role(
    owner: AsyncEngine, user_id: uuid.UUID, name: str, role: str, keyring: Keyring, key_version: int
) -> None:
    async with owner.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO app_user (id, username, email, display_name, password_hash, role, status, "
                "created_at, updated_at, subject_digest, digest_key_version) "
                "VALUES (:id, :name, :email, :name, :hash, :role, 'active', now(), now(), :digest, :version)"
            ),
            {"id": user_id, "name": name, "email": f"{name}@example.test", "hash": _PASSWORD_HASH, "role": role,
             "digest": compute_subject_digest(keyring, user_id, key_version=key_version), "version": key_version},
        )


def _write_journal_transfer_then_delete(
    path: Path, instance_id: uuid.UUID, mirror_rows: Mapping[int, Any], mirror_generation: int,
    outgoing_digest: bytes, incoming_digest: bytes, tombstone: dict[str, object],
) -> None:
    """Cadena valida hasta el espejo, y despues, en este orden, `owner_transferred` (A -> B) y `user_deleted` (A)."""
    total = mirror_generation + 2

    def synthetic(generation: int) -> SyntheticEntry:
        if generation == total - 1:
            return "owner_transferred", outgoing_digest, 1, {"to_digest": incoming_digest.hex()}
        if generation == total:
            return "user_deleted", outgoing_digest, 1, {"tombstone": tombstone}
        return default_synthetic_entry(generation)

    lines = build_chain_lines(instance_id, mirror_rows, total, synthetic)
    path.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))


@pytest.mark.parametrize("incoming_key_version", [1, 2])
async def test_restoring_a_backup_older_than_an_ownership_transfer_and_the_old_owners_deletion(
    owner_engine: AsyncEngine, test_db_env: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    incoming_key_version: int,
) -> None:
    """La trampa: la copia tiene a A de Owner y a B de admin, y el diario dice que A traspaso a B y luego se borro.

    Sin el paso 4b la purga de A falla con LAST_OWNER en cada arranque. `incoming_key_version=2` estresa que el 4b
    resuelva la version de clave de `to_digest` (no esta en el diario) probando todas las del llavero.
    """
    owner = owner_engine
    keyring = _TWO_VERSION_KEYRING
    outgoing_id, incoming_id = uuid.uuid4(), uuid.uuid4()
    outgoing_digest = compute_subject_digest(keyring, outgoing_id, key_version=1)
    incoming_digest = compute_subject_digest(keyring, incoming_id, key_version=incoming_key_version)
    tombstone = {
        "id": str(uuid.uuid4()),
        "subject_digest": outgoing_digest.hex(),
        "digest_key_version": 1,
        "pseudonym": generate_pseudonym(),
        "deleted_at": _DELETED_AT,
    }
    async with owner.connect() as conn:
        state = (await conn.execute(text("SELECT journal_generation, instance_id FROM security_journal_state"))).one()
        mirror_rows = await read_mirror_rows(conn, state.journal_generation)
    assert state.journal_generation >= 1, "el diario de melora_ci no esta inicializado"

    # La trampa solo salta si A es el **unico** Owner, asi que el Owner que haya dejado otra prueba se
    # degrada mientras dura esta y se restaura en el `finally`. Los demas usuarios heredados son
    # inofensivos. Antes se exigia `app_user` vacia, y eso ponia en rojo en la bateria completa una
    # prueba que aislada pasaba: medido el 2026-11-21, la bateria deja entre 55 y 179 filas segun el
    # orden. La precondicion real es la que impone `ux_app_user_single_owner`, no la tabla vacia.
    async with owner.begin() as conn:
        displaced_owner_id = (
            await conn.execute(text("SELECT id FROM app_user WHERE role = 'owner'"))
        ).scalar_one_or_none()
        if displaced_owner_id is not None:
            await conn.execute(
                text("UPDATE app_user SET role = 'admin' WHERE id = :id"), {"id": displaced_owner_id}
            )
    try:
        await _insert_user_with_role(owner, outgoing_id, f"rs-old-owner-{outgoing_id.hex[:8]}", "owner", keyring, 1)
        await _insert_user_with_role(owner, incoming_id, f"rs-new-owner-{incoming_id.hex[:8]}", "admin", keyring,
                                     incoming_key_version)
        _write_journal_transfer_then_delete(
            journal_path(tmp_path), state.instance_id, mirror_rows, state.journal_generation, outgoing_digest,
            incoming_digest, tombstone,
        )
        for module in (startup, api_entrypoint):
            monkeypatch.setattr(module, "security_journal_directory", lambda: tmp_path, raising=False)
        monkeypatch.setattr(startup, "default_checkpoint_file", lambda: tmp_path / "journal.checkpoint")

        await startup.verify_security_journal(test_db_env, keyring, startup.default_checkpoint_file())
        await api_entrypoint._require_open_restore_gate(test_db_env, keyring)
        await startup.initialize_security_journal(test_db_env, keyring)

        async with owner.connect() as conn:
            users = {row.id: row.role for row in await conn.execute(
                text("SELECT id, role FROM app_user WHERE id = ANY(:ids)"), {"ids": [outgoing_id, incoming_id]})}
            tombstone_row = (await conn.execute(
                text("SELECT id, pseudonym, digest_key_version, deleted_at FROM user_tombstone "
                     "WHERE subject_digest = :digest"), {"digest": outgoing_digest})).one_or_none()
            reconciliation = (await conn.execute(
                text("SELECT state, last_reconciled_at FROM restore_reconciliation WHERE id = 1"))).one()
            audit = (await conn.execute(
                text("SELECT change_summary FROM audit_event WHERE action = 'restore.reconciled'"))).all()
        assert outgoing_id not in users, "el Owner saliente, borrado en el diario, sigue en app_user"
        assert users == {incoming_id: "owner"}, "el destino del traspaso no quedo como owner"
        assert tombstone_row is not None, "el tombstone del diario no esta en user_tombstone"
        assert str(tombstone_row.id) == tombstone["id"]
        assert tombstone_row.pseudonym == tombstone["pseudonym"]
        assert tombstone_row.digest_key_version == 1
        assert tombstone_row.deleted_at == datetime.fromisoformat(_DELETED_AT)
        assert reconciliation.state == "idle"
        assert reconciliation.last_reconciled_at is not None
        assert len(audit) == 1
        summary = audit[0].change_summary
        assert all(isinstance(value, int) for value in summary.values()), "el resumen debe ser solo recuentos"
        assert summary["roles_reapplied_count"] >= 1
        rendered = str(summary)
        for identifier in (str(outgoing_id), str(incoming_id), outgoing_digest.hex(), incoming_digest.hex(),
                           str(tombstone["pseudonym"])):
            assert identifier not in rendered
    finally:
        # Cada paso en su propia transaccion y con su fallo recogido: en una sola, un borrado que falle revierte
        # tambien el `UPDATE` final y `melora_ci` se queda sin Owner, que envenena las pruebas siguientes. El
        # orden es: limpiar (A y B), y SIEMPRE despues devolver el Owner heredado. Si la limpieza fallo, A o B
        # pueden seguir siendo el Owner y `ux_app_user_single_owner` rechazaria el `UPDATE`, asi que la
        # restauracion degrada primero a cualquier otro Owner. Los fallos no se tragan: se relanzan al final,
        # ya con el Owner devuelto.
        cleanup_failures: list[Exception] = []

        async def cleanup_step(statement: str, parameters: dict[str, object]) -> None:
            try:
                async with owner.begin() as conn:
                    await conn.execute(text(statement), parameters)
            except Exception as error:
                cleanup_failures.append(error)

        await cleanup_step("DELETE FROM app_user WHERE id = ANY(:ids)", {"ids": [outgoing_id, incoming_id]})
        await cleanup_step(
            "DELETE FROM user_tombstone t WHERE t.subject_digest = :d "
            "AND NOT EXISTS (SELECT 1 FROM security_journal_entry e WHERE e.tombstone_id = t.id)",
            {"d": outgoing_digest},
        )
        if displaced_owner_id is not None:
            try:
                async with owner.begin() as conn:
                    await conn.execute(
                        text("UPDATE app_user SET role = 'admin' WHERE role = 'owner' AND id <> :id"),
                        {"id": displaced_owner_id},
                    )
                    await conn.execute(
                        text("UPDATE app_user SET role = 'owner' WHERE id = :id"), {"id": displaced_owner_id}
                    )
            except Exception as error:
                cleanup_failures.append(error)
        if cleanup_failures:
            raise ExceptionGroup("la limpieza del escenario del Owner fallo", cleanup_failures)
