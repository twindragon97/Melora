"""Pasos 1 y 2 de la reconciliacion tras restaurar (M25 P4-3, ADR-0004 §8.4).

Vive en este paquete porque nombra `journal.jsonl` (la prueba de escritor unico lo prohibe fuera de el).

Orden: el paso 1 lee el fichero ANTES de que el paso 2 le anexe nada. No hace falta releerlo despues: lo que el
paso 2 anexa son tombstones que ya estan en la base, y el paso 3 los insertaria con `ON CONFLICT DO NOTHING`.

Paso 1 aqui NO incluye la fusion con una exportacion aportada por el operador (§8.4 paso 1, «Reparto del paso 1
entre P4 y P9» en docs/specifications/m25-backup.md): eso es de P9, porque solo existe en los caminos de perdida
y necesita la mecanica de importar. No es un olvido.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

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


# Misma forma que `ck_user_tombstone_pseudonym_format` (0007).
_PSEUDONYM_FORMAT = re.compile(r"^deleted-user:[0-9A-HJKMNP-TV-Z]{26}$")
_SUBJECT_DIGEST_BYTES = 32

# `melora_app` no puede insertar en `user_tombstone` (0009): el paso 3 lo hace por esta funcion `SECURITY DEFINER`
# (0078), que solo funciona con la reconciliacion reclamada (`restore_reconciliation.state = 'running'`).
_INSERT_TOMBSTONE_SQL = text(
    "SELECT public.restore_journal_tombstone(:id, :subject_digest, :digest_key_version, :pseudonym, :deleted_at)"
)
_SELECT_TOMBSTONE_SQL = text(
    "SELECT id, digest_key_version, pseudonym FROM user_tombstone WHERE subject_digest = :subject_digest"
)


@dataclass(frozen=True, slots=True)
class TombstoneRestoreResult:
    inserted: int
    already_present: int


@dataclass(frozen=True, slots=True)
class _TombstoneValues:
    id: uuid.UUID
    subject_digest: bytes
    digest_key_version: int
    pseudonym: str
    deleted_at: datetime


def _tombstone_values(record: EffectiveRecord) -> _TombstoneValues:
    """Los valores de `user_tombstone` salen del `payload["tombstone"]` del diario (0064), contrastados con la linea.

    Los mensajes no llevan digests ni seudonimos: solo la generacion y el motivo.
    """
    where = f"registro user_deleted de la generacion {record.generation}"
    tombstone = record.payload.get("tombstone")
    if not isinstance(tombstone, dict):
        raise JournalReconciliationError(f"{where}: el payload no trae `tombstone`")
    try:
        values = _TombstoneValues(
            id=uuid.UUID(tombstone["id"]),
            subject_digest=bytes.fromhex(tombstone["subject_digest"]),
            digest_key_version=tombstone["digest_key_version"],
            pseudonym=tombstone["pseudonym"],
            deleted_at=datetime.fromisoformat(tombstone["deleted_at"]),
        )
    except (KeyError, TypeError, ValueError, AttributeError) as error:
        raise JournalReconciliationError(
            f"{where}: el tombstone del payload esta incompleto o mal formado ({type(error).__name__})"
        ) from error
    if len(values.subject_digest) != _SUBJECT_DIGEST_BYTES:
        raise JournalReconciliationError(f"{where}: el subject_digest no mide {_SUBJECT_DIGEST_BYTES} bytes")
    if values.subject_digest != record.subject_digest or values.digest_key_version != record.digest_key_version:
        raise JournalReconciliationError(f"{where}: el tombstone del payload no coincide con la linea")
    if isinstance(values.digest_key_version, bool) or not isinstance(values.digest_key_version, int):
        raise JournalReconciliationError(f"{where}: digest_key_version no es un entero")
    if not isinstance(values.pseudonym, str) or not _PSEUDONYM_FORMAT.fullmatch(values.pseudonym):
        raise JournalReconciliationError(f"{where}: el seudonimo no tiene la forma esperada")
    if values.deleted_at.tzinfo is None:
        raise JournalReconciliationError(f"{where}: deleted_at no lleva zona horaria")
    return values


async def restore_tombstones(connection: AsyncConnection, records: list[EffectiveRecord]) -> TombstoneRestoreResult:
    """Paso 3: devuelve a `user_tombstone` los tombstones vigentes del diario, con los valores del diario.

    El llamante abre la transaccion (`engine.begin()`) con la reconciliacion reclamada (`state = 'running'`; si no,
    la funcion falla): todo o nada. Corre con `melora_app`. La funcion deja la fila de la base (`ON CONFLICT
    (subject_digest) DO NOTHING`) cuando ya existe, asi que despues se comprueba que coincide con el diario en `id`, `pseudonym` y
    `digest_key_version`; si no, fallo cerrado (el borrado original y la re-seudonimizacion usarian seudonimos
    distintos para la misma persona). Un `id` o `pseudonym` ya usado por OTRO sujeto lo rechaza la base (UNIQUE).
    """
    values = [_tombstone_values(record) for record in records]
    inserted = 0
    mismatched = 0
    for item in values:
        parameters = {
            "id": item.id, "subject_digest": item.subject_digest,
            "digest_key_version": item.digest_key_version, "pseudonym": item.pseudonym,
            "deleted_at": item.deleted_at,
        }
        if (await connection.execute(_INSERT_TOMBSTONE_SQL, parameters)).scalar_one():
            inserted += 1
            continue
        row = (await connection.execute(_SELECT_TOMBSTONE_SQL, {"subject_digest": item.subject_digest})).one()
        if (row.id, row.pseudonym, row.digest_key_version) != (item.id, item.pseudonym, item.digest_key_version):
            mismatched += 1
    if mismatched:
        raise JournalReconciliationError(
            f"{mismatched} tombstone(s) de la base no coinciden con el diario (id, seudonimo o version de clave)"
        )
    return TombstoneRestoreResult(inserted=inserted, already_present=len(values) - inserted)
