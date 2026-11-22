"""Diario de seguridad contra la base real: concurrencia y arranque (M24a-1a, item I2).

Spec `docs/specifications/m24a-users.md` §1.7:

- B2: el vaciado se detiene en el hueco y lo retoma otro posterior; el fichero queda en orden, sin huecos ni
  duplicados, con la cadena `prev` valida.
- N5 (orden de bloqueo, con las operaciones reales): `test_security_journal_lock_order.py`.
- S4: espejo con generacion > 0 y fichero ausente o de otra instancia -> el arranque se niega.

Por que no hay un caso "la 8 confirma antes que la 7": `stage` toma `FOR UPDATE` sobre la unica fila de
`security_journal_state` y no la suelta hasta el final de la transaccion, asi que quien obtiene la 8 espero a que
la 7 terminara. Las generaciones se confirman en orden por construccion; un `ROLLBACK` de la 7 deshace tambien
el contador, de modo que tampoco deja hueco. Lo que SI existe es la transaccion de la 8 aun abierta durante un
vaciado (la fila no es visible), y un hueco real solo se produce por una intervencion fuera de la aplicacion
(el dueño de la base): ese es el caso que fija `break` en `_append_pending`.

El contador no puede bajar ni para el dueno (0057, ME005), asi que la base compartida arrastra el valor que
dejaron otras pruebas. Se parte de ese valor (`base`): se vacia `security_journal_entry` y se siembra el fichero
con una unica linea `journal_initialized` en la generacion `base`, de modo que la cola del fichero y el espejo
concuerdan y las expectativas son relativas a `base`.

El bloqueo de fichero en POSIX (`fcntl.flock`) no se ejercita aqui (maquina Windows, `msvcrt.locking`).
"""

from __future__ import annotations

import asyncio
import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from melora.backup.restore_gate import RestoreGateStatus, RestoreSignal, evaluate_restore_gate
from melora.platform.config import Settings
from melora.platform.security_journal.format import GENESIS_PREV, build_line, parse_line, validate_chain
from melora.platform.security_journal.startup import (
    JournalStartupRefused,
    initialize_journal,
    read_mirror_state,
    verify_journal,
    verify_journal_against_mirror,
)
from melora.platform.security_journal.writer import (
    JournalCorrupt,
    ReconciliationFlush,
    flush,
    journal_path,
    stage,
)
from tests.integration.test_owner_bootstrap import _truncate_identity_tables
from tests.support.subject_digest import SQL_SUBJECT_DIGEST_FROM_ID_PARAM, TEST_KEYRING

WAIT_SECONDS = 15.0
BLOCKED_PROBE_SECONDS = 1.0


@dataclass(frozen=True)
class JournalEnv:
    settings: Settings
    app_engine: AsyncEngine
    owner_engine: AsyncEngine
    directory: Path
    journal_file: Path
    base: int
    instance_id: str


async def _reset_journal_tables(settings: Settings) -> None:
    owner_engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with owner_engine.begin() as connection:
            await connection.execute(text("TRUNCATE user_tombstone, security_journal_entry"))
    finally:
        await owner_engine.dispose()
    await _truncate_identity_tables(settings)


@pytest.fixture
async def journal_env(test_db_env: Settings, tmp_path: Path):
    await _reset_journal_tables(test_db_env)
    app_engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    owner_engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        if (await read_mirror_state(app_engine)).generation == 0:
            await initialize_journal(app_engine)
            async with owner_engine.begin() as connection:
                await connection.execute(text("TRUNCATE security_journal_entry"))
        state = await read_mirror_state(app_engine)
        assert state.generation > 0
        journal_file = journal_path(tmp_path)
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
        journal_file.write_bytes((seed + "\n").encode("utf-8"))  # bytes: write_text traduciria \n a \r\n
        yield JournalEnv(
            test_db_env,
            app_engine,
            owner_engine,
            tmp_path,
            journal_file,
            state.generation,
            state.instance_id,
        )
    finally:
        await app_engine.dispose()
        await owner_engine.dispose()
        await _reset_journal_tables(test_db_env)


async def _insert_user(env: JournalEnv) -> uuid.UUID:
    user_id = uuid.uuid4()
    suffix = user_id.hex[:12]
    async with env.owner_engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO app_user (id, username, email, display_name, password_hash, "
                "role, status, created_at, updated_at, subject_digest, digest_key_version) "
                "VALUES (:id, :username, :email, 'J', "
                "'$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo', "
                "'listener', 'active', now(), now(), "
                f"{SQL_SUBJECT_DIGEST_FROM_ID_PARAM}, 1)"
            ),
            {"id": user_id, "username": f"jc-{suffix}", "email": f"jc-{suffix}@example.test"},
        )
    return user_id


async def _insert_raw_entry(env: JournalEnv, generation: int, *, journaled: bool = False) -> None:
    """Fila `journal_initialized` insertada por el dueno, como una intervencion fuera de la aplicacion."""
    async with env.owner_engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO security_journal_entry (generation, kind, payload, at, journaled_at) "
                "VALUES (:generation, 'journal_initialized', CAST('{}' AS jsonb), now(), NULL)"
            ),
            {"generation": generation},
        )
        if journaled:
            # 0075/R-2 solo admite el INSERT pendiente; R-3 permite el paso NULL -> valor.
            await connection.execute(
                text("UPDATE security_journal_entry SET journaled_at = now() WHERE generation = :generation"),
                {"generation": generation},
            )


async def _raise_counter(env: JournalEnv, generation: int) -> None:
    """Sube el contador de uno en uno (0075/R-1 sólo admite +1) hasta `generation`, en una transaccion."""
    async with env.owner_engine.begin() as connection:
        while True:
            current = (
                await connection.execute(text("SELECT journal_generation FROM security_journal_state"))
            ).scalar_one()
            if current >= generation:
                return
            await connection.execute(
                text("UPDATE security_journal_state SET journal_generation = journal_generation + 1")
            )


def _file_chain(env: JournalEnv) -> list[int]:
    """Valida la cadena completa del fichero (hash, prev, consecutivas, sin duplicados) y devuelve las generaciones."""
    lines = env.journal_file.read_bytes().decode("utf-8").split("\n")
    assert lines.pop() == "", "el fichero debe terminar en salto de linea"
    validate_chain(lines, first_generation=env.base)
    return [json.loads(line)["generation"] for line in lines]


async def _stage_and_commit(env: JournalEnv, user_id: uuid.UUID) -> int:
    async with env.app_engine.connect() as connection:
        async with connection.begin():
            return await stage(connection, "credential_changed", {}, user_id)


async def test_b2_la_transaccion_abierta_no_se_anexa_y_el_vaciado_siguiente_la_retoma(
    journal_env: JournalEnv,
) -> None:
    env = journal_env
    user_id = await _insert_user(env)

    generation_a = await asyncio.wait_for(_stage_and_commit(env, user_id), WAIT_SECONDS)
    assert generation_a == env.base + 1

    # B toma la 8 y su transaccion sigue abierta durante el vaciado.
    connection_b = await env.app_engine.connect()
    transaction_b = None
    task_c: asyncio.Task[int] | None = None
    try:
        transaction_b = await connection_b.begin()
        generation_b = await asyncio.wait_for(
            stage(connection_b, "credential_changed", {}, user_id), WAIT_SECONDS
        )
        assert generation_b == generation_a + 1

        # C llega mientras B tiene el candado del contador: espera, no se cuela ni obtiene la misma generacion.
        task_c = asyncio.create_task(_stage_and_commit(env, user_id))
        done, _ = await asyncio.wait({task_c}, timeout=BLOCKED_PROBE_SECONDS)
        assert not done, "C deberia esperar al candado del contador mientras B sigue abierta"

        appended = await asyncio.wait_for(flush(env.app_engine, env.journal_file), WAIT_SECONDS)
        assert appended == 1
        assert _file_chain(env) == [env.base, generation_a]

        await transaction_b.commit()
    finally:
        # Un fallo no debe dejar la transaccion abierta: el TRUNCATE de limpieza esperaria para siempre.
        if transaction_b is not None and transaction_b.is_active:
            await transaction_b.rollback()
        await connection_b.close()
        if task_c is not None and not task_c.done():
            await asyncio.wait({task_c}, timeout=WAIT_SECONDS)
            task_c.cancel()
    generation_c = await asyncio.wait_for(task_c, WAIT_SECONDS)
    assert generation_c == generation_b + 1

    appended = await asyncio.wait_for(flush(env.app_engine, env.journal_file), WAIT_SECONDS)
    assert appended == 2
    assert _file_chain(env) == [env.base, generation_a, generation_b, generation_c]
    assert await asyncio.wait_for(flush(env.app_engine, env.journal_file), WAIT_SECONDS) == 0
    assert _file_chain(env) == [env.base, generation_a, generation_b, generation_c]


async def test_b2_un_hueco_detiene_el_vaciado(journal_env: JournalEnv) -> None:
    env = journal_env
    # Intervencion fuera de la aplicacion: el espejo tiene la base+2 pero no la base+1.
    # Desde la 0075 (R-1/R-2) el hueco ya no se puede rellenar despues: la base+1 solo se inserta con el
    # contador en base+1, asi que "uno posterior lo retoma" dejo de ser posible y ya no se mide.
    await _raise_counter(env, env.base + 2)
    await _insert_raw_entry(env, env.base + 2)

    appended = await asyncio.wait_for(flush(env.app_engine, env.journal_file), WAIT_SECONDS)
    assert appended == 0, "el vaciado no puede saltarse el hueco"
    assert _file_chain(env) == [env.base]


async def test_s4_espejo_con_contenido_anexado_y_sin_fichero_el_arranque_se_niega(
    journal_env: JournalEnv,
) -> None:
    env = journal_env
    await _insert_raw_entry(env, env.base, journaled=True)
    state = await read_mirror_state(env.app_engine)
    assert state.generation > 0
    assert state.max_journaled_generation == env.base

    # Control: con el fichero sembrado y de esta instancia, el arranque acepta.
    verify_journal_against_mirror(state, env.journal_file)

    env.journal_file.unlink()
    with pytest.raises(JournalStartupRefused):
        verify_journal_against_mirror(state, env.journal_file)
    with pytest.raises(JournalStartupRefused):
        await asyncio.wait_for(
            verify_journal(env.app_engine, env.directory, TEST_KEYRING, env.directory / "checkpoint.json"),
            WAIT_SECONDS,
        )
    assert not env.journal_file.exists(), "el arranque rechazado no debe crear un diario nuevo"


async def test_s4_fichero_de_otra_instancia_el_arranque_se_niega(journal_env: JournalEnv) -> None:
    env = journal_env
    foreign, _ = build_line(
        kind="journal_initialized",
        instance_id=uuid.uuid4(),
        generation=env.base,
        at=datetime.now(UTC),
        subject_digest=None,
        digest_key_version=None,
        payload={},
        prev=GENESIS_PREV,
    )
    env.journal_file.write_bytes((foreign + "\n").encode("utf-8"))

    state = await read_mirror_state(env.app_engine)
    with pytest.raises(JournalStartupRefused):
        verify_journal_against_mirror(state, env.journal_file)
    with pytest.raises(JournalStartupRefused):
        await asyncio.wait_for(
            verify_journal(env.app_engine, env.directory, TEST_KEYRING, env.directory / "checkpoint.json"),
            WAIT_SECONDS,
        )
    assert env.journal_file.read_bytes() == (foreign + "\n").encode("utf-8")


async def test_diario_por_delante_del_espejo_la_verificacion_pasa_y_la_compuerta_ve_s2(
    journal_env: JournalEnv,
) -> None:
    """El orden verificar -> compuerta: un diario por delante (base restaurada) no es S4; la compuerta lo evalua
    y devuelve RECONCILIATION_PENDING con S2."""
    env = journal_env
    instance = uuid.UUID(env.instance_id)
    previous = GENESIS_PREV
    lines: list[str] = []
    for generation in range(1, env.base + 2):  # una linea mas que el espejo
        kind, digest = ("journal_initialized", None) if generation == 1 else ("user_disabled", bytes([generation % 256]) * 32)
        line, previous = build_line(
            kind=kind, instance_id=instance, generation=generation, at=datetime.now(UTC),
            subject_digest=digest, digest_key_version=None if digest is None else 1, payload={}, prev=previous,
        )
        lines.append(line)
    env.journal_file.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))

    await asyncio.wait_for(
        verify_journal(env.app_engine, env.directory, TEST_KEYRING, env.directory / "checkpoint.json"),
        WAIT_SECONDS,
    )

    async with env.app_engine.connect() as connection:
        result = await evaluate_restore_gate(connection, instance_directory=env.directory, keyring=TEST_KEYRING)
        await connection.rollback()
    assert result.status is RestoreGateStatus.RECONCILIATION_PENDING
    assert RestoreSignal.S2_DATABASE_BEHIND_JOURNAL in result.signals


def _synthetic_chain(env: JournalEnv, last_generation: int) -> list[str]:
    """Cadena valida de la generacion 1 a `last_generation`, de esta instancia, con `user_disabled` ajenos."""
    previous = GENESIS_PREV
    lines: list[str] = []
    for generation in range(1, last_generation + 1):
        kind, digest = ("journal_initialized", None) if generation == 1 else ("user_disabled", bytes([generation % 256]) * 32)
        line, previous = build_line(
            kind=kind, instance_id=uuid.UUID(env.instance_id), generation=generation, at=datetime.now(UTC),
            subject_digest=digest, digest_key_version=None if digest is None else 1, payload={}, prev=previous,
        )
        lines.append(line)
    return lines


async def test_el_aflojamiento_de_la_reconciliacion_no_llega_al_vaciado_de_servicio(journal_env: JournalEnv) -> None:
    """Fichero POR DELANTE del espejo: el servicio lanza `JournalCorrupt`; solo la politica de reconciliacion lo admite."""
    env = journal_env
    lines = _synthetic_chain(env, env.base + 1)
    env.journal_file.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))
    before = env.journal_file.read_bytes()

    with pytest.raises(JournalCorrupt, match="por delante del espejo"):
        await asyncio.wait_for(flush(env.app_engine, env.journal_file), WAIT_SECONDS)

    # Contraste: sin pendientes, la reconciliacion admite exactamente esa misma condicion y no toca el fichero.
    policy = ReconciliationFlush([parse_line(line) for line in lines])
    assert await asyncio.wait_for(flush(env.app_engine, env.journal_file, policy=policy), WAIT_SECONDS) == 0
    assert env.journal_file.read_bytes() == before


async def test_la_reconciliacion_anexa_las_pendientes_si_el_fichero_va_por_detras(journal_env: JournalEnv) -> None:
    env = journal_env
    user_id = await _insert_user(env)
    generation = await _stage_and_commit(env, user_id)
    assert _file_chain(env) == [env.base], "precondicion: el fichero va por detras del espejo"

    appended = await asyncio.wait_for(
        flush(env.app_engine, env.journal_file, policy=ReconciliationFlush([])), WAIT_SECONDS
    )

    assert appended == 1
    assert _file_chain(env) == [env.base, generation]


async def test_la_reconciliacion_no_marca_una_pendiente_cuya_linea_del_fichero_es_otra(
    journal_env: JournalEnv,
) -> None:
    """Fallo cerrado: la pendiente esta en el fichero por generacion pero con otro contenido; no se marca nada."""
    env = journal_env
    user_id = await _insert_user(env)
    generation = await _stage_and_commit(env, user_id)
    lines = _synthetic_chain(env, generation + 1)  # la linea de `generation` es un user_disabled, no la fila
    env.journal_file.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))

    policy = ReconciliationFlush([parse_line(line) for line in lines])
    with pytest.raises(JournalCorrupt, match="no coincide con la fila"):
        await asyncio.wait_for(flush(env.app_engine, env.journal_file, policy=policy), WAIT_SECONDS)

    async with env.owner_engine.connect() as connection:
        pending = (
            await connection.execute(
                text("SELECT count(*) FROM security_journal_entry WHERE generation = :g AND journaled_at IS NULL"),
                {"g": generation},
            )
        ).scalar_one()
    assert pending == 1, "la fila no debe marcarse"

