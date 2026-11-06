"""El break-glass del Owner escribe en el diario de seguridad, contra la `melora_ci` real (M24a-1a, I3b).

`tests/unit/test_owner_break_glass_journal.py` lo cubre con dobles; aqui se comprueba con la base de verdad y
con el rol que usa en produccion (`owner_database_url`, el mismo de `cli.py`): la fila espejo, `journal_initialized`
antes de ella si el contador era 0 (H4), el vaciado al fichero con `journaled_at` marcado y el relleno del digest
de un Owner anterior a 0055.

El contador del diario no baja nunca (0057), asi que las expectativas son relativas a `base`, el valor con que
llega la base compartida. Si `base > 0` se siembra un fichero cuya cola concuerda con el espejo (como en
`test_security_journal_concurrency.py`); si es 0 se ejerce H4 de verdad.

La rama H4 (contador a 0: `journal_initialized` antes de `credential_changed`) solo es alcanzable en una base
recien creada, porque el contador nunca baja (0057); en la `melora_ci` compartida normalmente se omite, y H4 la
cubren los unitarios `tests/unit/test_security_journal_writer.py::test_stage_con_contador_a_cero_escribe_journal_initialized_antes_del_evento`
y `::test_stage_de_journal_initialized_con_contador_a_cero_no_se_duplica`.
"""

from __future__ import annotations

import importlib
import json
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations
from melora.identity import owner_break_glass
from melora.identity.owner_break_glass import (
    NewOwnerPassword,
    find_resettable_owner,
    reset_owner_password,
)
from melora.platform.config import Settings
from melora.platform.security_journal.format import GENESIS_PREV, build_line
from melora.platform.security_journal.startup import read_mirror_state
from melora.platform.security_journal.writer import flush, journal_path
from tests.integration.test_owner_bootstrap import _truncate_identity_tables
from tests.support.subject_digest import SQL_SUBJECT_DIGEST_FROM_ID_PARAM, TEST_KEYRING, test_subject_digest

_NEW_PASSWORD = "tendedero-azul-lluvia-4471"
_ARGON_PLACEHOLDER = "$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo"
# El nombre del modulo empieza por digito: no se puede importar con `import`.
_TRIGGER_NAME = importlib.import_module("melora.migrations.versions.0055_user_subject_digest")._TRIGGER_NAME

_INSERT_OWNER_WITH_DIGEST = (
    "INSERT INTO app_user (id, username, email, display_name, password_hash, role, status, "
    "created_at, updated_at, subject_digest, digest_key_version) "
    "VALUES (:id, 'bgjournal', 'bgjournal@example.test', 'BG', :hash, 'owner', 'active', now(), now(), "
    f"{SQL_SUBJECT_DIGEST_FROM_ID_PARAM}, 1)"
)
_INSERT_OWNER_WITHOUT_DIGEST = (
    "INSERT INTO app_user (id, username, email, display_name, password_hash, role, status, "
    "created_at, updated_at, subject_digest, digest_key_version) "
    "VALUES (:id, 'bgjournal', 'bgjournal@example.test', 'BG', :hash, 'owner', 'active', now(), now(), "
    "NULL, NULL)"
)


@dataclass(frozen=True)
class Env:
    settings: Settings
    engine: AsyncEngine
    journal_file: Path
    base: int


async def _reset(settings: Settings) -> None:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(text("TRUNCATE user_tombstone, security_journal_entry, audit_event"))
    finally:
        await engine.dispose()
    await _truncate_identity_tables(settings)


@pytest.fixture
async def env(test_db_env: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Env]:
    await apply_migrations()
    await _reset(test_db_env)
    # Nunca los directorios por defecto (`/data/instance`, `/keyring`).
    monkeypatch.setattr(owner_break_glass, "security_journal_directory", lambda: tmp_path)
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        state = await read_mirror_state(engine)
        journal_file = journal_path(tmp_path)
        if state.generation > 0:
            seed, _ = build_line(
                kind="journal_initialized",
                instance_id=uuid.UUID(state.instance_id),
                generation=state.generation,
                at=datetime.now(UTC),
                subject_digest=None,
                digest_key_version=None,
                payload={},
                prev=GENESIS_PREV,
            )
            journal_file.write_bytes((seed + "\n").encode("utf-8"))  # bytes: write_text traduciria \n
        yield Env(test_db_env, engine, journal_file, state.generation)
    finally:
        await engine.dispose()
        await _reset(test_db_env)


async def _insert_owner(env: Env, *, with_digest: bool) -> uuid.UUID:
    owner_id = uuid.uuid4()
    sql = _INSERT_OWNER_WITH_DIGEST if with_digest else _INSERT_OWNER_WITHOUT_DIGEST
    async with env.engine.begin() as connection:
        if not with_digest:
            # Una cuenta anterior a 0055: el disparador no deja insertarla, asi que se apaga en la misma
            # transaccion (`DISABLE TRIGGER` es transaccional: un fallo lo deja activo).
            await connection.execute(text(f"ALTER TABLE app_user DISABLE TRIGGER {_TRIGGER_NAME}"))
        await connection.execute(text(sql), {"id": owner_id, "hash": _ARGON_PLACEHOLDER})
        if not with_digest:
            await connection.execute(text(f"ALTER TABLE app_user ENABLE TRIGGER {_TRIGGER_NAME}"))
    return owner_id


async def _owner_digest(env: Env, owner_id: uuid.UUID) -> bytes | None:
    async with env.engine.connect() as connection:
        row = (
            await connection.execute(
                text("SELECT subject_digest FROM app_user WHERE id = :id"), {"id": owner_id}
            )
        ).one()
    return None if row.subject_digest is None else bytes(row.subject_digest)


async def _mirror_rows(env: Env) -> list[dict[str, Any]]:
    async with env.engine.connect() as connection:
        result = await connection.execute(
            text(
                "SELECT generation, kind, subject_digest, journaled_at "
                "FROM security_journal_entry ORDER BY generation"
            )
        )
        return [dict(row) for row in result.mappings()]


def _file_lines(env: Env) -> list[dict[str, Any]]:
    if not env.journal_file.exists():
        return []
    raw = env.journal_file.read_bytes().decode("utf-8")
    return [json.loads(line) for line in raw.split("\n") if line]


async def _break_glass(env: Env) -> None:
    owner = await find_resettable_owner(env.settings)
    await reset_owner_password(env.settings, owner, NewOwnerPassword(_NEW_PASSWORD), TEST_KEYRING)


def _assert_mirror_shape(env: Env, rows: list[dict[str, Any]], owner_digest: bytes) -> None:
    """Fila `credential_changed` del Owner, precedida por `journal_initialized` solo si el contador era 0."""
    assert rows[-1]["kind"] == "credential_changed"
    assert bytes(rows[-1]["subject_digest"]) == owner_digest
    if env.base == 0:
        assert [row["kind"] for row in rows] == ["journal_initialized", "credential_changed"]
        assert [row["generation"] for row in rows] == [1, 2]
        assert rows[0]["subject_digest"] is None
    else:
        assert [row["kind"] for row in rows] == ["credential_changed"]
        assert rows[0]["generation"] == env.base + 1


async def test_break_glass_stages_a_credential_changed_row_for_the_owner_and_flush_writes_it(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner_id = await _insert_owner(env, with_digest=True)
    owner_digest = await _owner_digest(env, owner_id)
    assert owner_digest is not None

    async def no_flush(*_args: object, **_kwargs: object) -> int:
        return 0

    # Sin el vaciado propio del comando: asi se ve la fila pendiente, y el `flush` de debajo es el de la prueba.
    monkeypatch.setattr(owner_break_glass, "flush", no_flush)

    await _break_glass(env)

    rows = await _mirror_rows(env)
    _assert_mirror_shape(env, rows, owner_digest)
    assert all(row["journaled_at"] is None for row in rows)

    appended = await flush(env.engine, env.journal_file)

    assert appended == len(rows)
    rows_after = await _mirror_rows(env)
    assert all(row["journaled_at"] is not None for row in rows_after)
    last_line = _file_lines(env)[-1]
    assert last_line["kind"] == "credential_changed"
    assert last_line["generation"] == rows[-1]["generation"]
    assert last_line["subject_digest"] == owner_digest.hex()
    assert last_line["payload"] == {"via": "break_glass"}


async def test_break_glass_flushes_the_journal_by_itself_after_the_commit(env: Env) -> None:
    owner_id = await _insert_owner(env, with_digest=True)
    owner_digest = await _owner_digest(env, owner_id)
    assert owner_digest is not None

    await _break_glass(env)

    rows = await _mirror_rows(env)
    _assert_mirror_shape(env, rows, owner_digest)
    assert all(row["journaled_at"] is not None for row in rows)
    assert _file_lines(env)[-1]["subject_digest"] == owner_digest.hex()


async def test_break_glass_fills_a_missing_owner_digest_before_journaling(env: Env) -> None:
    owner_id = await _insert_owner(env, with_digest=False)
    assert await _owner_digest(env, owner_id) is None

    await _break_glass(env)

    expected = test_subject_digest(owner_id)
    assert await _owner_digest(env, owner_id) == expected
    rows = await _mirror_rows(env)
    _assert_mirror_shape(env, rows, expected)
