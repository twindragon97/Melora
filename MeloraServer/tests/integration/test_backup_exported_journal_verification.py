"""`verify_exported_journal` de la copia con el contraste REAL contra el espejo (M25, hueco de revision).

Las pruebas unitarias de la copia sustituyen `verify_window_against_mirror` por un doble: fijan el cableado pero no
que el contraste compare de verdad. Aqui corre sin dobles, con un fichero exportado real en disco, el `instance_id`
del espejo, un motor real contra `melora_d_ci` y filas anexadas por el camino legal.

Fichero aparte y no dentro de `test_security_journal_startup_checkpoint.py`: aquel fija el arranque y este el camino
de la copia (`backup.database_dump`); mezclarlos haria que un cambio de la copia moviera pruebas de arranque.
Lo unico que no se monta es una copia completa (pg_dump, medios): `verify_exported_journal` no la necesita, solo
el fichero ya copiado, el bloque `JournalExport`, la pareja avalada y el `instance_id`.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from melora.backup.database_dump import verify_exported_journal
from melora.backup.errors import BackupError
from melora.data.migrate import apply_migrations
from melora.platform.config import Settings
from melora.platform.security_journal.export import JournalExport
from melora.platform.security_journal.format import parse_line
from tests.support.mirror_journal import SyntheticEntry, build_chain_lines, default_synthetic_entry, read_mirror_rows

pytestmark = pytest.mark.asyncio

_ATTACKER_DIGEST = bytes([0xAB]) * 32
_APPENDED_ROWS = 3


async def _append_journaled_rows(owner: AsyncEngine, count: int) -> None:
    """Anexa `count` filas por el camino legal y las deja marcadas (`journaled_at`): el contraste omite las pendientes."""
    for _ in range(count):
        async with owner.begin() as conn:
            generation = (await conn.execute(text(
                "UPDATE security_journal_state SET journal_generation = journal_generation + 1 "
                "RETURNING journal_generation"))).scalar_one()
            await conn.execute(
                text("INSERT INTO security_journal_entry "
                     "(generation, kind, subject_digest, digest_key_version, payload, at) "
                     "VALUES (:generation, 'user_disabled', :digest, 1, '{}'::jsonb, now())"),
                {"generation": generation, "digest": bytes([generation % 256]) * 32},
            )
            await conn.execute(
                text("UPDATE security_journal_entry SET journaled_at = now() WHERE generation = :generation"),
                {"generation": generation},
            )


async def _mirror(owner: AsyncEngine):
    async with owner.connect() as conn:
        state = (await conn.execute(text(
            "SELECT journal_generation, instance_id FROM security_journal_state"))).one()
        rows = await read_mirror_rows(conn, state.journal_generation)
    return state.instance_id, int(state.journal_generation), rows


def _export_of(lines: list[str]) -> JournalExport:
    last = parse_line(lines[-1])
    return JournalExport(
        file="journal.jsonl", sha256="0" * 64, lines=len(lines), last_generation=int(last["generation"]),
        last_sha256=str(last["sha256"]), key_version=1, mac="0" * 64,
    )


def _chain(instance_id, rows, total: int, replaced: dict[int, SyntheticEntry]) -> list[str]:
    """Cadena 1..`total`; las generaciones de `replaced` llevan OTRA linea y las siguientes se recalculan encima."""
    kept = {generation: row for generation, row in rows.items() if generation not in replaced}
    return build_chain_lines(
        instance_id, kept, total, lambda generation: replaced.get(generation) or default_synthetic_entry(generation)
    )


def _write_exported(directory: Path, lines: list[str]) -> Path:
    path = directory / "journal.jsonl"
    # `write_bytes`: `write_text` traduce el salto a CRLF en Windows y el diario exige `\n` exacto.
    path.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))
    return path


async def _scenario(test_db_env: Settings, tmp_path: Path, forged_offset: int | None):
    """Devuelve `(owner, settings, instance_id, honest, exported_file, attested, forged_generation)`.

    La generacion avalada es la ultima del espejo ANTES de anexar; el tramo posterior son las filas anexadas.
    `forged_offset` (1..N) reescribe esa fila del tramo; `None` deja el fichero honesto.
    """
    await apply_migrations()
    owner = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    _, attested_generation, _ = await _mirror(owner)
    await _append_journaled_rows(owner, _APPENDED_ROWS)
    instance_id, last, rows = await _mirror(owner)
    honest = _chain(instance_id, rows, last, {})
    forged_generation = attested_generation + (forged_offset or 0)
    if forged_offset is None:
        exported_lines = honest
    else:
        exported_lines = _chain(instance_id, rows, last, {
            forged_generation: ("owner_transferred", _ATTACKER_DIGEST, 1, {}),
        })
        assert parse_line(exported_lines[attested_generation - 1])["sha256"] == parse_line(
            honest[attested_generation - 1])["sha256"], "la linea avalada debe quedar intacta"
        assert parse_line(exported_lines[-1])["sha256"] != parse_line(honest[-1])["sha256"], "la cadena no se recalculo"
    attested = (attested_generation, str(parse_line(honest[attested_generation - 1])["sha256"]))
    return owner, instance_id, rows, exported_lines, _write_exported(tmp_path, exported_lines), attested


@pytest.mark.parametrize("has_attestation", [True, False], ids=["with_attested_pair", "without_attested_pair"])
async def test_honest_exported_journal_passes_the_real_mirror_contrast(
    has_attestation: bool, test_db_env: Settings, tmp_path: Path
) -> None:
    owner, instance_id, _, lines, exported_file, attested = await _scenario(test_db_env, tmp_path, None)
    try:
        await verify_exported_journal(
            test_db_env, owner, exported_file, _export_of(lines), attested if has_attestation else None,
            str(instance_id), appended_before_export=_export_of(lines).last_generation,
        )
    finally:
        await owner.dispose()


@pytest.mark.parametrize("has_attestation", [True, False], ids=["with_attested_pair", "without_attested_pair"])
async def test_line_rewritten_after_the_attested_generation_is_refused_by_the_real_contrast(
    has_attestation: bool, test_db_env: Settings, tmp_path: Path
) -> None:
    """TOCTOU: la linea avalada no cambia, una posterior se reescribe con la cadena recalculada."""
    owner, instance_id, rows, lines, exported_file, attested = await _scenario(test_db_env, tmp_path, 2)
    try:
        with pytest.raises(BackupError, match="contradice el espejo") as refused:
            await verify_exported_journal(
                test_db_env, owner, exported_file, _export_of(lines), attested if has_attestation else None,
                str(instance_id), appended_before_export=_export_of(lines).last_generation,
            )
    finally:
        await owner.dispose()

    message = str(refused.value)
    for forbidden in ("user_id", "subject_digest", "pseudonym", str(instance_id), _ATTACKER_DIGEST.hex()):
        assert forbidden not in message
    for row in rows.values():
        if row.subject_digest is not None:
            assert bytes(row.subject_digest).hex() not in message
