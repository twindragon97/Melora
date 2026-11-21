"""Pasos 1 y 2 de la reconciliacion tras restaurar (M25 P4-3, ADR-0004 §8.4).

Vive en este paquete porque nombra `journal.jsonl` (la prueba de escritor unico lo prohibe fuera de el).

Orden: el paso 1 lee el fichero ANTES de que el paso 2 le anexe nada. No hace falta releerlo despues: lo que el
paso 2 anexa son tombstones que ya estan en la base, y el paso 3 los insertaria con `ON CONFLICT DO NOTHING`.

Paso 1 aqui NO incluye la fusion con una exportacion aportada por el operador (§8.4 paso 1, «Reparto del paso 1
entre P4 y P9» en docs/specifications/m25-backup.md): eso es de P9, porque solo existe en los caminos de perdida
y necesita la mecanica de importar. No es un olvido.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import AsyncEngine

from melora.platform.keyring import Keyring
from melora.platform.security_journal.format import JournalFormatError, parse_line, validate_chain
from melora.platform.security_journal.startup import flush_and_checkpoint

USER_DELETED_KIND = "user_deleted"
TOMBSTONES_OVERRIDDEN_KIND = "tombstones_overridden"


class JournalReconciliationError(RuntimeError):
    """Fallo cerrado de la reconciliacion: el diario no es fiable o el llavero no lo cubre. Sin datos de usuario."""


@dataclass(frozen=True, slots=True)
class EffectiveRecord:
    """Un `user_deleted` no superado por un `tombstones_overridden` posterior."""

    generation: int
    subject_digest: bytes
    digest_key_version: int
    at: str
    payload: dict[str, Any]


def read_effective_records(journal_file: Path, keyring: Keyring) -> list[EffectiveRecord]:
    """Paso 1: valida la cadena, comprueba el llavero y devuelve los registros vigentes por generacion.

    Fallo cerrado (`JournalReconciliationError`) si el fichero falta o esta vacio, la cadena esta rota, o algun
    registro vigente usa una `digest_key_version` que el llavero no tiene (S5).
    """
    try:
        lines = journal_file.read_bytes().decode("utf-8").splitlines()
    except (OSError, UnicodeDecodeError) as error:
        raise JournalReconciliationError(
            f"no se puede leer el diario de seguridad ({type(error).__name__})"
        ) from error
    if not lines:
        raise JournalReconciliationError("el diario de seguridad esta vacio")
    try:
        validate_chain(lines)
        parsed = [parse_line(line) for line in lines]
    except JournalFormatError as error:
        raise JournalReconciliationError(f"la cadena del diario de seguridad no es valida: {error}") from error

    last_override_generation: dict[str, int] = {}
    for fields in parsed:
        if fields["kind"] == TOMBSTONES_OVERRIDDEN_KIND:
            for digest in _overridden_digests(fields):
                last_override_generation[digest] = fields["generation"]

    records = [
        EffectiveRecord(
            generation=fields["generation"],
            subject_digest=bytes.fromhex(fields["subject_digest"]),
            digest_key_version=fields["digest_key_version"],
            at=fields["at"],
            payload=fields["payload"],
        )
        for fields in parsed
        if fields["kind"] == USER_DELETED_KIND
        and last_override_generation.get(fields["subject_digest"], 0) < fields["generation"]
    ]

    missing = sorted({record.digest_key_version for record in records} - keyring.versions)
    if missing:
        raise JournalReconciliationError(
            f"el llavero no tiene la(s) version(es) {missing} de clave de digest que usa el diario"
        )
    return records


def _overridden_digests(fields: dict[str, Any]) -> set[str]:
    """Los digests que supera un `tombstones_overridden`: el del sujeto de la linea y `payload.subject_digests`.

    El formato `v:1` obliga a que la linea lleve un sujeto, y la especificacion habla de una lista de digests;
    se admiten las dos formas y se unen.
    """
    digests = {fields["subject_digest"]}
    listed = fields["payload"].get("subject_digests", [])
    if not isinstance(listed, list) or not all(isinstance(item, str) for item in listed):
        raise JournalReconciliationError("tombstones_overridden con subject_digests mal formado")
    digests.update(item.lower() for item in listed)
    return digests


async def append_missing_tombstones(
    engine: AsyncEngine, journal_file: Path, keyring: Keyring, checkpoint_file: Path
) -> int:
    """Paso 2: anexa al diario lo que la base tiene y el fichero no (filas del espejo con `journaled_at` nulo).

    Es el vaciado de siempre; `engine` debe poder escribir (marca `journaled_at`).
    """
    return await flush_and_checkpoint(engine, journal_file, keyring, checkpoint_file)
