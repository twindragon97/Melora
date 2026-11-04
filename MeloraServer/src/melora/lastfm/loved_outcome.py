"""Salida del resolvedor de un loved y transición de sus fallos transitorios (M22b S4b1).

Código puro: sin base de datos. La tabla de traducción es la de
`docs/specifications/m22b-s4-resolution.md` §5.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from melora.lastfm.signal_turns import failure_backoff
from melora.matching.models import ResolutionState
from melora.matching.service import QueuedOutcome

#: Al llegar a este número de fallos transitorios seguidos el ítem pasa a `failed` (§5).
LOVED_MAX_TRANSIENT_FAILURES = 5


class LovedOutcomeKind(StrEnum):
    RESOLVED = "resolved"
    NEEDS_PICK = "needs_pick"
    NO_MATCH = "no_match"
    TRANSIENT = "transient"  # cuenta intento
    RATE_LIMITED = "rate_limited"  # no cuenta; el runner acaba el turno
    NO_BUDGET = "no_budget"  # no cuenta
    SPACING = "spacing"  # no cuenta; wait_seconds
    WAIT = "wait"  # no cuenta; until (tope diario) o sin fecha


@dataclass(frozen=True)
class LovedOutcome:
    kind: LovedOutcomeKind
    track_id: uuid.UUID | None = None
    #: Sólo en NEEDS_PICK (el expediente propio) y en RESOLVED con `own_case`.
    resolution_id: uuid.UUID | None = None
    wait_seconds: float | None = None
    until: datetime | None = None
    #: En RESOLVED: True si lo resolvió el expediente propio del ítem (R3 sin `reused`) y el
    #: ítem conserva `resolution_id`; False si vino de R0/R2/mapeo/mapeo adoptado (queda NULL).
    own_case: bool = False
    #: Sólo en WAIT: lo pone S4d cuando espera la duración de Last.fm (marca `awaiting_duration_since`).
    awaiting_duration: bool = False


def translate_queued(
    outcome: QueuedOutcome,
    case_id: uuid.UUID,
    *,
    daily_cap_until: datetime | None = None,
) -> LovedOutcome:
    """Traduce lo que devolvió `resolve_queued` (§5).

    `QueuedOutcome` no trae el hueco del tope diario, así que el llamante pasa
    `daily_cap_until`. D-316 Q2 materializa el loved como actor de sistema sin tope diario,
    por lo que esa rama puede ser inalcanzable; se mantiene mapeada por si cambia.
    """
    state = outcome.state
    if state == ResolutionState.RESOLVED_AUTO:
        return LovedOutcome(
            LovedOutcomeKind.RESOLVED,
            track_id=outcome.track_id,
            resolution_id=None if outcome.reused else case_id,
            own_case=not outcome.reused,
        )
    if state == ResolutionState.NEEDS_CHOICE:
        return LovedOutcome(LovedOutcomeKind.NEEDS_PICK, resolution_id=case_id)
    if state == ResolutionState.NO_CANDIDATES:
        return LovedOutcome(LovedOutcomeKind.NO_MATCH)
    if state == ResolutionState.TRANSIENT_FAILURE:
        kind = LovedOutcomeKind.RATE_LIMITED if outcome.rate_limited else LovedOutcomeKind.TRANSIENT
        return LovedOutcome(kind)
    if state == ResolutionState.QUEUED:
        until = daily_cap_until if outcome.daily_cap else None
        return LovedOutcome(LovedOutcomeKind.WAIT, until=until)
    raise ValueError(f"estado de expediente sin traducción para un loved: {state}")


@dataclass(frozen=True)
class TransientStep:
    """`failed=True` ⇒ el ítem pasa a `failed` (sin `not_before`); si no, nuevo contador y fecha."""

    failed: bool
    transient_failures: int = 0
    not_before: datetime | None = None


def next_after_transient(transient_failures: int, *, now: datetime, jitter: float) -> TransientStep:
    new_count = transient_failures + 1
    if new_count >= LOVED_MAX_TRANSIENT_FAILURES:
        return TransientStep(failed=True)
    return TransientStep(
        failed=False,
        transient_failures=new_count,
        not_before=now + failure_backoff(new_count, jitter),
    )
