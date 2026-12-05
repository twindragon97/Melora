"""Lee lo que hace falta del destino y de la copia y pregunta a `judge_new_instance` si el destino es nuevo.

Solo informa: quien llama decide que hacer con el veredicto. Si no se puede leer alguna de las entradas, no hay
veredicto y se devuelve el motivo, para que una comprobacion que falla nunca aborte la restauracion ni se tome por un
«si».
"""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from melora.backup.database_dump import is_safe_instance_id, parse_backup_mark
from melora.backup.new_instance import (
    DestinationJournalState,
    NewInstanceVerdict,
    NotNewInstanceReason,
    judge_new_instance,
)
from melora.platform.keyring import Keyring
from melora.platform.safe_read import path_presence
from melora.platform.security_journal.checkpoint import CheckpointReading, read_checkpoint
from melora.platform.security_journal.reconcile import read_journal_fields
from melora.platform.security_journal.startup import MirrorState

_REASON_TEXT = {
    NotNewInstanceReason.JOURNAL_GENERATION_ABOVE_ONE: "el diario de la base de destino ya tiene historia (generación mayor que 1)",
    NotNewInstanceReason.SAME_INSTANCE_ID: "la base de destino tiene el mismo identificador de instancia que la copia",
    NotNewInstanceReason.JOURNAL_HAS_HISTORY: "el fichero del diario del destino tiene historia o no se pudo leer",
    NotNewInstanceReason.NEWER_BACKUP_EXISTS: "existen copias más recientes que la elegida",
    NotNewInstanceReason.COPY_CHECKPOINT_UNVERIFIABLE: "el punto de control de la clave no se puede verificar",
}


@dataclass(frozen=True)
class NewInstanceAssessment:
    """`verdict` es `None` si no se pudo comprobar; entonces `could_not_check` dice por que."""

    verdict: NewInstanceVerdict | None
    could_not_check: str | None


def assess_new_instance(
    *,
    copy_directory: Path,
    copy_instance_id: str,
    backup_root: Path,
    keyring: Keyring | None,
    journal_file: Path,
    checkpoint_file: Path,
    read_destination_state: Callable[[], MirrorState | None],
    read_journal: Callable[[Path], list[dict[str, Any]]] = read_journal_fields,
    read_checkpoint_file: Callable[[Path, Keyring, str], CheckpointReading] = read_checkpoint,
    journal_presence: Callable[[Path], bool | None] = path_presence,
) -> NewInstanceAssessment:
    """Lee las entradas reales y las juzga. No lanza por fallos de lectura: los devuelve como `could_not_check`.

    Las copias hermanas se listan en `backup_root/<copy_instance_id>`, no en la carpeta de la copia dada: una copia
    movida fuera de su carpeta de instancia no vería las más recientes y pasaría por nueva.
    """
    if keyring is None:
        return NewInstanceAssessment(None, "no se pudo cargar el llavero")
    try:
        mirror = read_destination_state()
    except Exception as error:  # noqa: BLE001 - cualquier fallo de la base es «no se pudo comprobar»
        return NewInstanceAssessment(None, f"error al leer la base de destino ({type(error).__name__})")
    destination_state = (
        None if mirror is None else DestinationJournalState(mirror.generation, mirror.instance_id)
    )
    if not is_safe_instance_id(copy_instance_id):
        return NewInstanceAssessment(None, "identificador de instancia no válido")
    instance_directory = backup_root / copy_instance_id
    try:
        resolved_instance_directory = instance_directory.resolve(strict=True)
        if resolved_instance_directory.parent != backup_root.resolve():
            return NewInstanceAssessment(None, "la carpeta de la instancia no está directamente bajo la raíz de copias")
        sibling_names = os.listdir(resolved_instance_directory)
    except OSError as error:
        return NewInstanceAssessment(None, f"no se pudo listar las copias hermanas ({type(error).__name__})")
    if copy_directory.is_symlink() or copy_directory.resolve().parent != resolved_instance_directory:
        return NewInstanceAssessment(None, "la copia no está en la carpeta de copias de su instancia")
    if parse_backup_mark(copy_directory.name) is None:
        return NewInstanceAssessment(None, "el nombre de la copia no es una marca de tiempo canónica")

    journal_exists = journal_presence(journal_file)
    if journal_exists is None:
        return NewInstanceAssessment(None, "no se pudo comprobar si existe el fichero del diario del destino")
    records = _read_destination_records(journal_file, journal_exists, read_journal)
    checkpoint = read_checkpoint_file(checkpoint_file, keyring, copy_instance_id)
    verdict = judge_new_instance(
        copy_instance_id=copy_instance_id,
        copy_mark=copy_directory.name,
        destination_state=destination_state,
        destination_journal_records=records,
        sibling_backup_names=sibling_names,
        copy_instance_checkpoint=checkpoint,
    )
    return NewInstanceAssessment(verdict, None)


def _read_destination_records(
    journal_file: Path, journal_exists: bool, read_journal: Callable[[Path], list[dict[str, Any]]]
) -> list[Mapping[str, Any]] | None:
    """`None` solo si el fichero no existe; uno que existe y no se puede leer o validar cuenta como historia.

    La lista vacia que se devuelve en ese caso nunca es un diario recien creado (ese tiene un registro), asi que el
    juicio la trata como historia. Un enlace simbolico en lugar del fichero tambien es historia: no se sigue.
    """
    if not journal_exists:
        return None
    if journal_file.is_symlink():
        return []
    try:
        return list(read_journal(journal_file))
    except Exception:  # noqa: BLE001 - ilegible, roto o vacio: no se puede decir que este recien creado
        return []


def describe_assessment(assessment: NewInstanceAssessment) -> str:
    """Texto para el operador, sin claves ni contenido del diario."""
    if assessment.verdict is None:
        return f"Destino: no se pudo comprobar si es una instancia nueva ({assessment.could_not_check})."
    verdict = assessment.verdict
    if verdict.is_new_instance:
        return "Destino: reconocido como instancia nueva."
    lines = ["Destino: NO se reconoció como instancia nueva. Motivos:"]
    lines.extend(f"  - {_REASON_TEXT[reason]}" for reason in verdict.reasons)
    if verdict.newer_backup_marks:
        lines.append(f"  Copias más recientes: {', '.join(verdict.newer_backup_marks)}")
    return "\n".join(lines)
