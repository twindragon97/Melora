"""Decide si un destino es una instancia nueva donde importar el diario de una copia sin ceremonia.

Es una decision pura: quien llama lee la base, el diario, las carpetas de copias y el punto de control, y aqui solo
se juzga. Si el destino no es una instancia nueva se devuelven TODOS los motivos, no solo el primero, para que la
salida de la orden pueda explicarlos juntos.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Any

from melora.backup.database_dump import PARTIAL_SUFFIX, parse_backup_mark
from melora.backup.retention import PURGING_SUFFIX
from melora.platform.security_journal.checkpoint import CheckpointReading, CheckpointState, UnverifiableReason
from melora.platform.security_journal.format import SUBJECTLESS_KIND

# Un primer arranque deja la generacion en 1 (la que ocupa `journal_initialized`); mas es historia de seguridad.
MAX_FRESH_JOURNAL_GENERATION = 1


class NotNewInstanceReason(Enum):
    JOURNAL_GENERATION_ABOVE_ONE = "journal_generation_above_one"
    SAME_INSTANCE_ID = "same_instance_id"
    JOURNAL_HAS_HISTORY = "journal_has_history"
    NEWER_BACKUP_EXISTS = "newer_backup_exists"
    COPY_CHECKPOINT_UNVERIFIABLE = "copy_checkpoint_unverifiable"


class FreshnessEvidence(Enum):
    """Si el punto de control prueba que la copia es la ultima del diario de su instancia."""

    ATTESTED = "attested"
    NOT_PROVEN = "not_proven"


@dataclass(frozen=True)
class DestinationJournalState:
    """Generacion e `instance_id` del diario que la base del destino tiene guardados."""

    journal_generation: int
    instance_id: str


@dataclass(frozen=True)
class NewInstanceVerdict:
    is_new_instance: bool
    reasons: tuple[NotNewInstanceReason, ...]
    #: Nombres de las copias posteriores a la elegida (completas, `.partial` o `.purging`); solo con `NEWER_BACKUP_EXISTS`.
    newer_backup_marks: tuple[str, ...]
    freshness: FreshnessEvidence


def judge_new_instance(
    *,
    copy_instance_id: str,
    copy_mark: str,
    destination_state: DestinationJournalState | None,
    destination_journal_records: Iterable[Mapping[str, Any]] | None,
    sibling_backup_names: Iterable[str],
    copy_instance_checkpoint: CheckpointReading,
) -> NewInstanceVerdict:
    """Aplica las comprobaciones de destino.

    `destination_state` es `None` solo si la tabla no existe. `destination_journal_records` es `None` si el
    diario esta ausente. `copy_instance_checkpoint` es el punto de control de `/keyring` leido con el `instance_id` de
    la copia: `OTHER_INSTANCE` significa que es de otra instancia (lo esperado en un destino nuevo).
    """
    reasons: list[NotNewInstanceReason] = []

    if destination_state is not None:
        if destination_state.journal_generation > MAX_FRESH_JOURNAL_GENERATION:
            reasons.append(NotNewInstanceReason.JOURNAL_GENERATION_ABOVE_ONE)
        if destination_state.instance_id == copy_instance_id:
            reasons.append(NotNewInstanceReason.SAME_INSTANCE_ID)

    if not _journal_is_fresh(destination_state, destination_journal_records):
        reasons.append(NotNewInstanceReason.JOURNAL_HAS_HISTORY)

    # Se comparan instantes, no texto: solo las marcas canonicas cuentan como copia. Una marca de la copia elegida que
    # no se pueda leer no deja comparar nada, y seguir daria por nueva una instancia que no se ha podido juzgar.
    copy_instant = parse_backup_mark(copy_mark)
    if copy_instant is None:
        raise ValueError(f"{copy_mark!r} no es una marca de copia canonica")
    newer_marks = tuple(
        sorted(
            name
            for name in sibling_backup_names
            if (sibling_instant := _sibling_instant(name)) is not None and sibling_instant > copy_instant
        )
    )
    if newer_marks:
        reasons.append(NotNewInstanceReason.NEWER_BACKUP_EXISTS)

    freshness = FreshnessEvidence.NOT_PROVEN
    if copy_instance_checkpoint.state is CheckpointState.USABLE:
        freshness = FreshnessEvidence.ATTESTED
    elif copy_instance_checkpoint.state is CheckpointState.UNVERIFIABLE and (
        copy_instance_checkpoint.reason is not UnverifiableReason.OTHER_INSTANCE
    ):
        reasons.append(NotNewInstanceReason.COPY_CHECKPOINT_UNVERIFIABLE)

    return NewInstanceVerdict(
        is_new_instance=not reasons,
        reasons=tuple(reasons),
        newer_backup_marks=newer_marks,
        freshness=freshness,
    )


def _sibling_instant(name: str) -> datetime | None:
    """Instante de una copia hermana, o `None` si no prueba que la instancia de origen siguiera viva.

    Cuenta la copia completa, la que quedo a medias (`.partial`) y la que se esta purgando (`.purging`). La que quedo
    a medias prueba que la instancia seguia activa en esa marca aunque el volcado no terminara. La que se purga tambien: tanto la
    retencion como el barrido de copias a medias renombran asi cualquier copia que retiran, sin mirar su antiguedad,
    y haberla escrito prueba lo mismo. Se quita un unico sufijo: un nombre con dos o con otro no cuenta.
    """
    for suffix in (PARTIAL_SUFFIX, PURGING_SUFFIX):
        if name.endswith(suffix):
            return parse_backup_mark(name.removesuffix(suffix))
    return parse_backup_mark(name)


def _journal_is_fresh(
    destination_state: DestinationJournalState | None,
    records: Iterable[Mapping[str, Any]] | None,
) -> bool:
    """Ausente, o exactamente un `journal_initialized` con el `instance_id` del destino."""
    if records is None:
        return True
    listed = list(records)
    if destination_state is None or len(listed) != 1:
        return False
    only = listed[0]
    return only.get("kind") == SUBJECTLESS_KIND and only.get("instance_id") == destination_state.instance_id
