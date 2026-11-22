"""El checkpoint firmado frente a la cola del fichero, en el arranque de `api` y de punta a punta (M25 P5).

Las pruebas unitarias de `startup.py` y de `checkpoint.py` fijan cada pieza. Aqui el camino completo: fichero de
diario real en disco, checkpoint escrito con `write_checkpoint` y la base de pruebas de verdad, conducido por
`verify_security_journal` (la fase 1 del arranque).

El fichero va POR DELANTE del espejo (lineas nuevas y validas tras el contador), igual que en el escenario de
restauracion: asi, al recortarlo, la cola sigue sin quedar por debajo de lo que el espejo dio por anexado y la
senal S4 (`verify_journal_against_mirror`) no salta antes. Lo que se ejerce es el veredicto del checkpoint y no
otra negativa del arranque, y cada prueba lo comprueba por el texto del mensaje.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations
from melora.platform.config import Settings
from melora.platform.keyring import Keyring
from melora.platform.security_journal import startup
from melora.platform.security_journal.format import parse_line
from melora.platform.security_journal.checkpoint import write_checkpoint
from melora.platform.security_journal.startup import JournalStartupRefused
from melora.platform.security_journal.writer import journal_path
from tests.support.mirror_journal import (
    SyntheticEntry,
    build_chain_lines,
    default_synthetic_entry,
    read_mirror_rows,
)

pytestmark = pytest.mark.asyncio

_KEYRING = Keyring(active_version=1, keys_by_version={1: bytes(range(32))})
_EXTRA_GENERATIONS = 3


async def _read_mirror(test_db_env: Settings):
    engine: AsyncEngine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as conn:
            assert (await conn.execute(text("SELECT current_database()"))).scalar_one() == test_db_env.db_name
            state = (await conn.execute(
                text("SELECT journal_generation, instance_id FROM security_journal_state"))).one()
            rows = await read_mirror_rows(conn, state.journal_generation)
    finally:
        await engine.dispose()
    assert state.journal_generation >= 1, "el diario de la base de pruebas no esta inicializado"
    return state.instance_id, int(state.journal_generation), rows


@pytest.fixture
async def mirror(test_db_env: Settings):
    """Estado del espejo de la base de pruebas: `(instance_id, journal_generation, filas)`."""
    await apply_migrations()
    return await _read_mirror(test_db_env)


async def _append_mirror_rows(test_db_env: Settings, journaled: list[bool]) -> list[int]:
    """Anexa filas al espejo por el camino legal (contador +1, INSERT pendiente y, si se pide, marcarla).

    Una fila `True` queda con `journaled_at`; una `False` queda PENDIENTE. El espejo es append-only: las filas
    se quedan en la base de pruebas. Devuelve sus generaciones.
    """
    engine: AsyncEngine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    generations: list[int] = []
    try:
        for is_journaled in journaled:
            async with engine.begin() as conn:
                generation = (await conn.execute(text(
                    "UPDATE security_journal_state SET journal_generation = journal_generation + 1 "
                    "RETURNING journal_generation"))).scalar_one()
                await conn.execute(
                    text("INSERT INTO security_journal_entry "
                         "(generation, kind, subject_digest, digest_key_version, payload, at) "
                         "VALUES (:generation, 'user_disabled', :digest, 1, '{}'::jsonb, now())"),
                    {"generation": generation, "digest": bytes([generation % 256]) * 32},
                )
                if is_journaled:
                    await conn.execute(
                        text("UPDATE security_journal_entry SET journaled_at = now() WHERE generation = :generation"),
                        {"generation": generation},
                    )
                generations.append(int(generation))
    finally:
        await engine.dispose()
    return generations


def _chain(mirror_state, total: int, *, rewritten: bool = False) -> list[str]:
    """Cadena 1..`total`. `rewritten` cambia el sujeto de una linea posterior al espejo y recalcula la cadena.

    El `sha256` de la cadena no lleva clave (`format.build_line`), asi que quien tiene el fichero puede
    reescribir una linea y recalcular todas las siguientes con la MISMA ultima generacion. Esa es la
    falsificacion que el checkpoint (firmado con clave) existe para detectar.
    """
    instance_id, mirror_generation, rows = mirror_state
    rewritten_generation = mirror_generation + 2

    def synthetic(generation: int) -> SyntheticEntry:
        kind, subject, version, payload = default_synthetic_entry(generation)
        if rewritten and generation == rewritten_generation:
            return kind, bytes([(generation + 1) % 256]) * 32, version, payload
        return kind, subject, version, payload

    return build_chain_lines(instance_id, rows, total, synthetic)


def _write_file(directory: Path, lines: list[str]) -> Path:
    path = journal_path(directory)
    # `write_bytes`: `write_text` traduce el salto a CRLF en Windows y el diario exige `\n` exacto.
    path.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))
    return path


def _write_checkpoint_at(checkpoint_file: Path, instance_id, lines: list[str], generation: int) -> None:
    """Firma la generacion `generation` (por detras de la cola: lo que deja la ventana (G, cola] abierta)."""
    shas = {int(parse_line(line)["generation"]): str(parse_line(line)["sha256"]) for line in lines}
    write_checkpoint(
        checkpoint_file, _KEYRING, generation, shas[generation], str(instance_id),
        sha256_at_generation=shas.get, contrasted_after=0,
    )


def _write_checkpoint_at_tail(checkpoint_file: Path, instance_id, lines: list[str]) -> None:
    shas = {int(parse_line(line)["generation"]): str(parse_line(line)["sha256"]) for line in lines}
    last_generation = max(shas)
    write_checkpoint(
        checkpoint_file, _KEYRING, last_generation, shas[last_generation], str(instance_id),
        sha256_at_generation=shas.get, contrasted_after=0,
    )


@pytest.fixture
def point_startup_at(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    monkeypatch.setattr(startup, "security_journal_directory", lambda: tmp_path)
    return tmp_path / "journal.checkpoint"


def _assert_no_user_data(message: str, mirror_state) -> None:
    instance_id, _, rows = mirror_state
    for forbidden in ("user_id", "subject_digest", "pseudonym"):
        assert forbidden not in message
    for row in rows.values():
        if row.subject_digest is not None:
            assert bytes(row.subject_digest).hex() not in message


async def test_startup_accepts_a_journal_that_matches_its_checkpoint(
    mirror, test_db_env: Settings, point_startup_at: Path, tmp_path: Path
) -> None:
    lines = _chain(mirror, mirror[1] + _EXTRA_GENERATIONS)
    _write_file(tmp_path, lines)
    _write_checkpoint_at_tail(point_startup_at, mirror[0], lines)

    await startup.verify_security_journal(test_db_env, _KEYRING, point_startup_at)


async def test_startup_refuses_when_the_file_lost_its_tail(
    mirror, test_db_env: Settings, point_startup_at: Path, tmp_path: Path
) -> None:
    total = mirror[1] + _EXTRA_GENERATIONS
    lines = _chain(mirror, total)
    _write_file(tmp_path, lines)
    _write_checkpoint_at_tail(point_startup_at, mirror[0], lines)
    # Se recorta hasta el contador del espejo: el fichero sigue valido y S4 no tiene nada que decir.
    _write_file(tmp_path, lines[: mirror[1]])

    with pytest.raises(JournalStartupRefused, match="le falta la cola") as refused:
        await startup.verify_security_journal(test_db_env, _KEYRING, point_startup_at)

    message = str(refused.value)
    assert f"generacion {total}" in message and f"a la {mirror[1]}" in message
    _assert_no_user_data(message, mirror)


async def test_startup_refuses_when_the_content_was_rewritten_with_a_recomputed_chain(
    mirror, test_db_env: Settings, point_startup_at: Path, tmp_path: Path
) -> None:
    total = mirror[1] + _EXTRA_GENERATIONS
    original = _chain(mirror, total)
    forged = _chain(mirror, total, rewritten=True)
    assert forged != original and len(forged) == len(original)
    assert parse_line(forged[-1])["sha256"] != parse_line(original[-1])["sha256"], "la falsificacion no cambio la cola"
    assert parse_line(forged[-1])["generation"] == parse_line(original[-1])["generation"]
    _write_checkpoint_at_tail(point_startup_at, mirror[0], original)
    _write_file(tmp_path, forged)

    with pytest.raises(JournalStartupRefused, match="se reescribio") as refused:
        await startup.verify_security_journal(test_db_env, _KEYRING, point_startup_at)

    _assert_no_user_data(str(refused.value), mirror)


# --- La ventana (G, cola]: lo que el checkpoint no autentica y el espejo si (M25 P5, decision 8) -------------

_ATTACKER_DIGEST = bytes([0xAB]) * 32


def _chain_with_replaced(mirror_state, total: int, replaced: dict[int, SyntheticEntry]) -> list[str]:
    """Cadena 1..`total` autentica, salvo las generaciones de `replaced`, que llevan OTRA linea (cadena recalculada).

    Se quita la fila del diccionario para que `build_chain_lines` invente esa generacion; las posteriores se
    construyen desde su fila con el `prev` de la linea sustituida, asi que la cadena sigue siendo valida.
    """
    instance_id, _, rows = mirror_state
    kept = {generation: row for generation, row in rows.items() if generation not in replaced}
    return build_chain_lines(
        instance_id, kept, total, lambda generation: replaced.get(generation) or default_synthetic_entry(generation)
    )


async def test_startup_refuses_a_line_rewritten_inside_the_window_the_checkpoint_does_not_cover(
    test_db_env: Settings, point_startup_at: Path, tmp_path: Path, mirror
) -> None:
    """El ataque: checkpoint en G, tres filas ANEXADAS tras G, y una linea de (G, cola] cambiada a un
    `owner_transferred` ajeno con la cadena recalculada. G no cambia, asi que sin la comprobacion de la
    ventana el arranque lo daria por bueno."""
    checkpoint_generation = mirror[1]
    first, forged_generation, last = await _append_mirror_rows(test_db_env, [True, True, True])
    state = await _read_mirror(test_db_env)
    honest = _chain_with_replaced(state, last, {})
    forged = _chain_with_replaced(state, last, {
        forged_generation: ("owner_transferred", _ATTACKER_DIGEST, 1, {}),
    })
    assert forged[checkpoint_generation - 1] == honest[checkpoint_generation - 1], "G debe quedar intacta"
    assert parse_line(forged[-1])["sha256"] != parse_line(honest[-1])["sha256"], "la cadena no se recalculo"
    _write_checkpoint_at(point_startup_at, state[0], honest, checkpoint_generation)

    # Control: el fichero honesto, con las mismas filas anexadas, arranca (la consulta ve las filas y casan).
    _write_file(tmp_path, honest)
    await startup.verify_security_journal(test_db_env, _KEYRING, point_startup_at)

    _write_file(tmp_path, forged)
    with pytest.raises(JournalStartupRefused, match="no coincide con la fila del espejo") as refused:
        await startup.verify_security_journal(test_db_env, _KEYRING, point_startup_at)

    message = str(refused.value)
    assert f"generacion {forged_generation}" in message
    _assert_no_user_data(message, state)
    assert _ATTACKER_DIGEST.hex() not in message and str(state[0]) not in message
    assert first == forged_generation - 1


async def test_startup_skips_a_pending_row_inside_the_window_even_when_its_line_differs(
    test_db_env: Settings, point_startup_at: Path, tmp_path: Path, mirror
) -> None:
    """Fila PENDIENTE (`journaled_at` NULL) entre dos anexadas y dentro de (G, cola]: se omite.

    Contrastarla es el paso 2 de la reconciliacion y adelantarlo en el arranque pasaria por encima de la
    compuerta de restauracion. Para que la prueba discrimine, la linea del fichero en esa generacion NO es la
    de la fila: si la consulta la incluyera, el arranque se negaria.
    """
    checkpoint_generation = mirror[1]
    _, pending_generation, last = await _append_mirror_rows(test_db_env, [True, False, True])
    state = await _read_mirror(test_db_env)
    honest = _chain_with_replaced(state, last, {})
    different = _chain_with_replaced(state, last, {
        pending_generation: ("user_disabled", _ATTACKER_DIGEST, 1, {"not": "the pending row"}),
    })
    assert parse_line(different[pending_generation - 1])["sha256"] != parse_line(honest[pending_generation - 1])["sha256"]
    _write_checkpoint_at(point_startup_at, state[0], different, checkpoint_generation)
    _write_file(tmp_path, different)

    await startup.verify_security_journal(test_db_env, _KEYRING, point_startup_at)


@pytest.mark.parametrize("appended_rows", [0, 1], ids=["no_row_in_window", "row_then_restored_gap"])
async def test_startup_does_not_refuse_window_generations_that_have_no_mirror_row(
    appended_rows: int, test_db_env: Settings, point_startup_at: Path, tmp_path: Path, mirror
) -> None:
    """Base restaurada: el fichero va por delante del espejo y las generaciones sin fila se omiten.

    Exigir fila por cada generacion de (G, cola] taparia la compuerta de restauracion con un falso positivo.
    """
    checkpoint_generation = mirror[1]
    if appended_rows:
        await _append_mirror_rows(test_db_env, [True] * appended_rows)
    state = await _read_mirror(test_db_env)
    total = state[1] + _EXTRA_GENERATIONS
    lines = _chain_with_replaced(state, total, {})
    assert all(generation not in state[2] for generation in range(state[1] + 1, total + 1))
    _write_checkpoint_at(point_startup_at, state[0], lines, checkpoint_generation)
    _write_file(tmp_path, lines)

    await startup.verify_security_journal(test_db_env, _KEYRING, point_startup_at)
