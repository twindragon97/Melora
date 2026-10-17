"""Trabajo del worker que vacia la cola `musicbrainz_lookup` (M10 S27, ADR-0025 §4).

Un turno = una transaccion: toma el lock consultivo (clave 8), elige **una** fila
vencida, pregunta a MusicBrainz, y escribe el resultado y, si procede, la
referencia `musicbrainz` del artista, todo bajo el mismo lock. El bucle espera
>= 1 s entre turnos (limite de MusicBrainz, por IP) y, tras un 503/429, lo que
diga `Retry-After`.

Nunca fusiona artistas (no hay merge hasta M24): si el MBID ya es de otro
artista, o el artista ya tiene otro MBID, solo se cuenta. Los logs llevan
conteos y estados, nunca ids de canal, de artista ni MBID.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from melora.data.advisory_lock import try_acquire_musicbrainz_consumer_lock
from melora.providers.musicbrainz import MbidResult, MbidStatus, MusicBrainzProvider

logger = logging.getLogger(__name__)

#: MusicBrainz admite ~1 peticion/s por IP: una peticion por turno y este suelo entre turnos.
MIN_SECONDS_BETWEEN_REQUESTS = 1.0
#: Espera cuando no hay nada vencido o otra replica tiene el turno.
IDLE_SECONDS = 15.0
#: Intentos fallidos seguidos antes de dar el canal por `none` (cache negativa).
MAX_ATTEMPTS = 8
BACKOFF_BASE_SECONDS = 60.0
BACKOFF_CAP_SECONDS = 6 * 60 * 60.0
#: Caducidad del negativo (`none`): pasado este tiempo la fila vuelve a consultarse.
NEGATIVE_CACHE_TTL = timedelta(days=30)
#: Tras `resolved` no hay nueva consulta; la fila solo necesita un `next_attempt_at` que no vuelva a vencer.
_RESOLVED_NEXT_ATTEMPT = timedelta(days=36500)

_YOUTUBE_MUSIC_PROVIDER = "youtube_music"
_MUSICBRAINZ_PROVIDER = "musicbrainz"
_MBID_REF_CONFIDENCE = "musicbrainz_url"


@dataclass(frozen=True, slots=True)
class LookupUpdate:
    status: str
    mbid: str | None
    attempts: int
    next_attempt_at: datetime


class LinkOutcome(StrEnum):
    LINKED = "linked"
    ALREADY_LINKED = "already_linked"
    CONFLICT = "conflict"
    NO_CATALOG_ARTIST = "no_catalog_artist"


class TurnKind(StrEnum):
    SKIPPED = "skipped"  # otra replica tiene el turno
    IDLE = "idle"  # nada vencido
    PROCESSED = "processed"


@dataclass(frozen=True, slots=True)
class TurnResult:
    kind: TurnKind
    lookup_status: MbidStatus | None = None
    retry_after_seconds: float | None = None
    link: LinkOutcome | None = None


def backoff_seconds(attempts: int) -> float:
    """Espera exponencial tras el intento numero `attempts` (1, 2, ...), con tope."""
    return min(BACKOFF_BASE_SECONDS * 2 ** (attempts - 1), BACKOFF_CAP_SECONDS)


def plan_update(result: MbidResult, previous_attempts: int, now: datetime) -> LookupUpdate:
    """Que escribir en la fila segun lo que dijo MusicBrainz. `DISABLED` no llega aqui."""
    if result.status is MbidStatus.RESOLVED and result.mbid is not None:
        try:
            canonical = str(uuid.UUID(result.mbid))
        except ValueError:
            return _failure(previous_attempts, now, retry_after=None)
        return LookupUpdate("resolved", canonical, 0, now + _RESOLVED_NEXT_ATTEMPT)
    if result.status in (MbidStatus.NOT_FOUND, MbidStatus.AMBIGUOUS):
        return LookupUpdate("none", None, 0, now + NEGATIVE_CACHE_TTL)
    return _failure(previous_attempts, now, retry_after=result.retry_after_seconds)


def _failure(previous_attempts: int, now: datetime, *, retry_after: float | None) -> LookupUpdate:
    attempts = previous_attempts + 1
    if attempts >= MAX_ATTEMPTS:
        return LookupUpdate("none", None, 0, now + NEGATIVE_CACHE_TTL)
    wait = max(backoff_seconds(attempts), retry_after or 0.0)
    return LookupUpdate("failed", None, attempts, now + timedelta(seconds=wait))


async def resolve_next_lookup(
    engine: AsyncEngine,
    provider: MusicBrainzProvider,
    *,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> TurnResult:
    async with engine.begin() as connection:
        if not await try_acquire_musicbrainz_consumer_lock(connection):
            return TurnResult(TurnKind.SKIPPED)
        current = now()
        row = (
            await connection.execute(
                text(
                    "SELECT channel_id, attempts FROM musicbrainz_lookup "
                    "WHERE status IN ('pending', 'failed', 'none') AND next_attempt_at <= :now "
                    "ORDER BY next_attempt_at LIMIT 1"
                ),
                {"now": current},
            )
        ).first()
        if row is None:
            return TurnResult(TurnKind.IDLE)
        channel_id, attempts = row.channel_id, row.attempts
        result = await provider.artist_for_channel(channel_id)
        if result.status is MbidStatus.DISABLED:
            return TurnResult(TurnKind.IDLE)
        update = plan_update(result, attempts, current)
        await connection.execute(
            text(
                "UPDATE musicbrainz_lookup SET status = :status, mbid = CAST(:mbid AS uuid), "
                "attempts = :attempts, next_attempt_at = :next_attempt_at, checked_at = :now "
                "WHERE channel_id = :channel_id"
            ),
            {
                "status": update.status,
                "mbid": update.mbid,
                "attempts": update.attempts,
                "next_attempt_at": update.next_attempt_at,
                "now": current,
                "channel_id": channel_id,
            },
        )
        link = None
        if update.mbid is not None:
            link = await _link_mbid_to_catalog_artist(connection, channel_id, update.mbid)
        return TurnResult(TurnKind.PROCESSED, result.status, result.retry_after_seconds, link)


async def _link_mbid_to_catalog_artist(
    connection: AsyncConnection, channel_id: str, mbid: str
) -> LinkOutcome:
    """Apunta el MBID al artista dueno del canal; nunca mueve ni fusiona."""
    owner = (
        await connection.execute(
            text(
                "SELECT artist_id FROM artist_provider_ref "
                "WHERE provider = :ytm AND external_id = :channel_id"
            ),
            {"ytm": _YOUTUBE_MUSIC_PROVIDER, "channel_id": channel_id},
        )
    ).scalar_one_or_none()
    if owner is None:
        return LinkOutcome.NO_CATALOG_ARTIST
    inserted = await connection.execute(
        text(
            "INSERT INTO artist_provider_ref (artist_id, provider, external_id, confidence) "
            "VALUES (:artist_id, :mb, :mbid, :confidence) ON CONFLICT DO NOTHING"
        ),
        {
            "artist_id": owner,
            "mb": _MUSICBRAINZ_PROVIDER,
            "mbid": mbid,
            "confidence": _MBID_REF_CONFIDENCE,
        },
    )
    if inserted.rowcount == 1:
        return LinkOutcome.LINKED
    mbid_owner = (
        await connection.execute(
            text(
                "SELECT artist_id FROM artist_provider_ref "
                "WHERE provider = :mb AND external_id = :mbid"
            ),
            {"mb": _MUSICBRAINZ_PROVIDER, "mbid": mbid},
        )
    ).scalar_one_or_none()
    return LinkOutcome.ALREADY_LINKED if mbid_owner == owner else LinkOutcome.CONFLICT


TurnRunner = Callable[[], Awaitable[TurnResult]]


def _seconds_before_next_turn(turn: TurnResult) -> float:
    if turn.kind is not TurnKind.PROCESSED:
        return IDLE_SECONDS
    if turn.lookup_status is MbidStatus.RATE_LIMITED:
        return max(MIN_SECONDS_BETWEEN_REQUESTS, turn.retry_after_seconds or BACKOFF_BASE_SECONDS)
    return MIN_SECONDS_BETWEEN_REQUESTS


async def run_musicbrainz_loop(
    stop_event: asyncio.Event,
    *,
    is_enabled: bool,
    run_turn: TurnRunner,
    sleep_scale: float = 1.0,
) -> None:
    """Un turno tras otro hasta `stop_event`. Apagado (sin contacto): avisa una vez y sale.

    `sleep_scale` solo existe para que las pruebas no duerman segundos reales.
    """
    if not is_enabled:
        logger.warning("musicbrainz: capa apagada (MELORA_MUSICBRAINZ_CONTACT sin definir)")
        return
    processed = linked = conflicts = 0
    while not stop_event.is_set():
        try:
            turn = await run_turn()
        except Exception:
            logger.exception("musicbrainz: el turno ha fallado; se reintenta tras la espera")
            delay = IDLE_SECONDS
        else:
            delay = _seconds_before_next_turn(turn)
            if turn.kind is TurnKind.PROCESSED:
                processed += 1
                linked += turn.link is LinkOutcome.LINKED
                conflicts += turn.link is LinkOutcome.CONFLICT
                logger.info(
                    "musicbrainz: turno status=%s link=%s (procesados=%d enlazados=%d conflictos=%d)",
                    turn.lookup_status,
                    turn.link,
                    processed,
                    linked,
                    conflicts,
                )
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop_event.wait(), timeout=delay * sleep_scale)
