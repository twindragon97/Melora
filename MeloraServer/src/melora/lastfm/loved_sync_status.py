"""Estado del bloque `loved_sync` de la tarjeta de Last.fm.

Parte pura: sin base de datos y sin reloj propio. Quien lee la base rellena `LovedSyncInputs` y pasa `now`.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from datetime import datetime, timedelta

from melora.identity.lastfm_models import LastFmLinkStatus

STATE_PAUSED = "paused"
STATE_IMPORTING = "importing"
STATE_SYNCING = "syncing"
STATE_UP_TO_DATE = "up_to_date"

REASON_LASTFM_UNREACHABLE = "lastfm_unreachable"
#: Last.fm devuelve la lista de loved incompleta.
REASON_LASTFM_INCOMPLETE = "lastfm_incomplete"

#: La clave de Last.fm de la instancia necesita Last.fm Pro: las lecturas están en pausa.
REASON_LASTFM_PRO_REQUIRED = "lastfm_pro_required"

#: Resultados de `loved_incremental` que paran la lectura.
UNREADABLE_OUTCOMES = frozenset({"unreadable", "unknown_user"})
#: Resultado de `loved_full` que significa lista incompleta o contradictoria.
MALFORMED_OUTCOME = "malformed"

#: «Syncing…» tras un «Sync now» caduca a los 10 min sin lectura.
SYNCING_WINDOW = timedelta(minutes=10)
#: Una «Sync now» aceptada cada 5 min.
SYNC_NOW_INTERVAL = timedelta(minutes=5)
#: Un fallo de lectura de más de 24 h pausa la tarjeta.
FAILING_PAUSE_AFTER = timedelta(hours=24)


@dataclass(frozen=True)
class LovedSyncInputs:
    total: int
    added: int
    pending: int
    needs_pick: int
    not_found: int
    failed: int
    #: De `lastfm_loved_sync`.
    initial_completed_at: datetime | None
    sync_now_at: datetime | None
    #: De `lastfm_signal_sync` `loved_incremental`.
    incremental_last_outcome: str | None
    incremental_last_success_at: datetime | None
    incremental_failing_since: datetime | None
    #: De `lastfm_signal_sync` `loved_full`.
    full_last_outcome: str | None
    #: De `lastfm_link.status`: con `auth_error` no se lee nada.
    link_status: str
    now: datetime
    #: De la puerta de la instancia, no del usuario.
    pro_required: bool = False


@dataclass(frozen=True)
class LovedSyncStatus:
    state: str
    paused_reason: str | None
    total: int
    added: int
    pending: int
    needs_pick: int
    not_found: int
    failed: int
    last_synced_at: datetime | None
    sync_now_available_at: datetime | None


#: Vinculado pero el runner aún no ha sembrado `lastfm_loved_sync`: la importación no ha empezado, y con vínculo
#: el bloque nunca es `null`.
LOVED_SYNC_NOT_STARTED = LovedSyncStatus(
    state=STATE_IMPORTING, paused_reason=None, total=0, added=0, pending=0, needs_pick=0, not_found=0, failed=0,
    last_synced_at=None, sync_now_available_at=None,
)


def loved_sync_not_started(link_status: str) -> LovedSyncStatus:
    """Bloque de un vínculo sin fila en `lastfm_loved_sync`; con `auth_error` ya está pausado."""
    if link_status == LastFmLinkStatus.AUTH_ERROR.value:
        return replace(LOVED_SYNC_NOT_STARTED, state=STATE_PAUSED, paused_reason=REASON_LASTFM_UNREACHABLE)
    return LOVED_SYNC_NOT_STARTED


def derive_loved_sync_status(inputs: LovedSyncInputs) -> LovedSyncStatus:
    paused_reason = _paused_reason(inputs)
    if paused_reason is not None:
        state = STATE_PAUSED
    elif inputs.initial_completed_at is None:
        state = STATE_IMPORTING
    elif inputs.pending > 0 or _is_sync_now_waiting(inputs) or _has_no_incremental_row(inputs):
        state = STATE_SYNCING
    else:
        state = STATE_UP_TO_DATE
    return LovedSyncStatus(
        state=state,
        paused_reason=paused_reason,
        total=inputs.total,
        added=inputs.added,
        pending=inputs.pending,
        needs_pick=inputs.needs_pick,
        not_found=inputs.not_found,
        failed=inputs.failed,
        last_synced_at=inputs.incremental_last_success_at,
        sync_now_available_at=_sync_now_available_at(inputs),
    )


def sync_now_wait_seconds(sync_now_at: datetime | None, now: datetime) -> int:
    """Segundos que faltan para aceptar otra «Sync now» (0 si ya se puede), redondeados hacia arriba."""
    if sync_now_at is None:
        return 0
    remaining = sync_now_at + SYNC_NOW_INTERVAL - now
    return max(0, math.ceil(remaining.total_seconds()))


def _paused_reason(inputs: LovedSyncInputs) -> str | None:
    """Orden de motivos si hay varios: sesión del usuario rota, Pro requerido, Last.fm inalcanzable, lista incompleta.

    Pro va antes que los fallos de lectura porque es lo que los provoca: las lecturas que fallaron con el 33
    dejan un historial de fallos que, si mandara, escondería el motivo real.
    No hay pausa por cuota: las señales de loved son fuente privada y nunca se congelan (`cache_budget`).
    """
    if inputs.link_status == LastFmLinkStatus.AUTH_ERROR.value:
        return REASON_LASTFM_UNREACHABLE
    if inputs.pro_required:
        return REASON_LASTFM_PRO_REQUIRED
    if inputs.incremental_last_outcome in UNREADABLE_OUTCOMES or _is_failing_too_long(inputs):
        return REASON_LASTFM_UNREACHABLE
    # «Una y otra vez» = la última lectura completa acabó `malformed`: cada reintento la reescribe,
    # así que una lectura buena posterior la limpia sola. Antes de la importación inicial manda `importing`.
    if inputs.initial_completed_at is not None and inputs.full_last_outcome == MALFORMED_OUTCOME:
        return REASON_LASTFM_INCOMPLETE
    return None


def _is_failing_too_long(inputs: LovedSyncInputs) -> bool:
    since = inputs.incremental_failing_since
    return since is not None and inputs.now - since > FAILING_PAUSE_AFTER


def _has_no_incremental_row(inputs: LovedSyncInputs) -> bool:
    """Importación inicial marcada y aún sin lectura incremental (p. ej. tras la purga por gracia)."""
    return (
        inputs.incremental_last_outcome is None
        and inputs.incremental_last_success_at is None
        and inputs.incremental_failing_since is None
    )


def _is_sync_now_waiting(inputs: LovedSyncInputs) -> bool:
    sync_now_at = inputs.sync_now_at
    if sync_now_at is None or inputs.now - sync_now_at >= SYNCING_WINDOW:
        return False
    last_success_at = inputs.incremental_last_success_at
    return last_success_at is None or sync_now_at > last_success_at


def _sync_now_available_at(inputs: LovedSyncInputs) -> datetime | None:
    """`None` cuando ya se puede pulsar; si no, cuándo se podrá."""
    if inputs.sync_now_at is None:
        return None
    available_at = inputs.sync_now_at + SYNC_NOW_INTERVAL
    return available_at if available_at > inputs.now else None
