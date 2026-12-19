"""Trabajo del worker que vacia la cola `musicbrainz_lookup`.

Un turno = una transaccion: toma el lock consultivo (clave 8), elige **una** fila
vencida, pregunta a MusicBrainz, escribe el resultado y, si procede, la
referencia `musicbrainz` del artista. El separo minimo (MusicBrainz limita por IP)
lo da el limitador del proceso, que el turno espera **antes** de abrir la transaccion
y que comparte con el lector de ListenBrainz; el lock consultivo ya solo evita que dos
replicas procesen la misma fila.

Un 429/503 o una red caida (`UNAVAILABLE`) no gastan intentos de la fila: no dicen
nada del canal. Una respuesta inutilizable (`UNUSABLE`: 4xx, cuerpo roto) si cuenta.
Un 429/503 retrasa ademas toda la cola vencida hasta `Retry-After`, que es el unico
estado compartido entre replicas sin migracion; el bucle de esta replica anade un
backoff exponencial global. Solo cuentan para el tope de intentos las respuestas
que llegaron pero no se pueden usar (`UNUSABLE`, MBID mal formado).

Nunca fusiona artistas: si el MBID ya es de otro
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

from melora.catalog.artist_identity import resolve_live_artist_ids
from melora.data.advisory_lock import try_acquire_musicbrainz_consumer_lock
from melora.platform.live_artist import lock_live_artist_ids
from melora.platform.service_pacer import ServicePacer
from melora.providers.musicbrainz import (
    TOTAL_DEADLINE_SECONDS,
    MbidResult,
    MbidStatus,
    MusicBrainzProvider,
)

logger = logging.getLogger(__name__)

#: MusicBrainz admite ~1 peticion/s por IP: una peticion por turno y este suelo entre turnos.
MIN_SECONDS_BETWEEN_REQUESTS = 1.0
#: El turno mantiene la transaccion (y el lock) abierta durante la peticion HTTP y el
#: separo; el rol worker mata sesiones ociosas a los 10 s, asi que el turno sube su
#: propio plazo (solo para esa transaccion) por encima de ambas esperas.
_TURN_IDLE_MARGIN_SECONDS = 5.0
TURN_IDLE_IN_TRANSACTION_TIMEOUT_MS = int(
    (TOTAL_DEADLINE_SECONDS + MIN_SECONDS_BETWEEN_REQUESTS + _TURN_IDLE_MARGIN_SECONDS) * 1000
)
#: Espera cuando no hay nada vencido o otra replica tiene el turno.
IDLE_SECONDS = 15.0
#: Intentos fallidos seguidos antes de dar el canal por `none` (cache negativa).
MAX_ATTEMPTS = 8
BACKOFF_BASE_SECONDS = 60.0
BACKOFF_CAP_SECONDS = 6 * 60 * 60.0
#: Tope de la espera global del bucle: las filas ya estan retrasadas en la base de datos.
GLOBAL_BACKOFF_CAP_SECONDS = 15 * 60.0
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


#: Estados que hablan de la red o del limite de ritmo, no del canal consultado.
_TRANSIENT_STATUSES = frozenset({MbidStatus.RATE_LIMITED, MbidStatus.UNAVAILABLE})


def backoff_seconds(attempts: int) -> float:
    """Espera exponencial tras el intento numero `attempts` (1, 2, ...), con tope."""
    return min(BACKOFF_BASE_SECONDS * 2 ** (attempts - 1), BACKOFF_CAP_SECONDS)


def plan_update(result: MbidResult, previous_attempts: int, now: datetime) -> LookupUpdate:
    """Que escribir en la fila segun lo que dijo MusicBrainz.

    `DISABLED`, `RATE_LIMITED` y `UNAVAILABLE` no llegan aqui (ver `deferred_until`).
    """
    if result.status is MbidStatus.RESOLVED and result.mbid is not None:
        try:
            canonical = str(uuid.UUID(result.mbid))
        except ValueError:
            return _failure(previous_attempts, now)
        return LookupUpdate("resolved", canonical, 0, now + _RESOLVED_NEXT_ATTEMPT)
    if result.status in (MbidStatus.NOT_FOUND, MbidStatus.AMBIGUOUS):
        return LookupUpdate("none", None, 0, now + NEGATIVE_CACHE_TTL)
    return _failure(previous_attempts, now)


def deferred_until(result: MbidResult, now: datetime) -> datetime:
    """Cuando volver a pedir una fila cuya consulta fue `RATE_LIMITED` o `UNAVAILABLE`.

    Se retrasa la fila (no se toca `attempts`) para que una fila que siempre falle no
    bloquee la cabeza de la cola.
    """
    wait = max(BACKOFF_BASE_SECONDS, result.retry_after_seconds or 0.0)
    return now + timedelta(seconds=wait)


def _failure(previous_attempts: int, now: datetime) -> LookupUpdate:
    attempts = previous_attempts + 1
    if attempts >= MAX_ATTEMPTS:
        return LookupUpdate("none", None, 0, now + NEGATIVE_CACHE_TTL)
    return LookupUpdate("failed", None, attempts, now + timedelta(seconds=backoff_seconds(attempts)))


async def resolve_next_lookup(
    engine: AsyncEngine,
    provider: MusicBrainzProvider,
    *,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    pacer: ServicePacer | None = None,
    pace: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> TurnResult:
    """`pacer` es el limitador de MusicBrainz del proceso, compartido con el lector de ListenBrainz.

    Sin uno (pruebas) el turno usa uno recien creado, que no espera. `pace` es la espera posterior a la
    peticion, que se hace con el cerrojo tomado para que otra replica no pida en ese hueco; solo existe
    para que las pruebas no esperen el segundo real.
    """
    pacer = pacer or ServicePacer()
    # Antes de abrir la transaccion: la espera puede durar mucho tras un aplazamiento y no debe sujetar el
    # cerrojo ni agotar el plazo de ociosidad. A cambio, el hueco se gasta aunque el turno no tenga nada que pedir.
    await pacer.wait_turn()
    claimed_channel: str | None = None
    try:
        async with engine.begin() as connection:
            # set_config(..., true) = SET LOCAL, pero admite parametro enlazado.
            await connection.execute(
                text("SELECT set_config('idle_in_transaction_session_timeout', :timeout_ms, true)"),
                {"timeout_ms": str(TURN_IDLE_IN_TRANSACTION_TIMEOUT_MS)},
            )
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
            claimed_channel = channel_id
            result = await provider.artist_for_channel(channel_id)
            if result.status is MbidStatus.DISABLED:
                return TurnResult(TurnKind.IDLE)
            link = None
            if result.status is MbidStatus.RATE_LIMITED:
                # Tambien frena al lector de ListenBrainz, que pregunta a MusicBrainz desde la misma IP.
                pacer.defer(result.retry_after_seconds or 0.0)
            if result.status in _TRANSIENT_STATUSES:
                await _defer_lookup(connection, channel_id, result, current)
            else:
                update = plan_update(result, attempts, current)
                await _write_update(connection, channel_id, update, current)
                if update.mbid is not None:
                    link = await _link_mbid_to_catalog_artist(connection, channel_id, update.mbid)
            # Con el cerrojo aun tomado: el limitador del proceso no ve a otras replicas, el cerrojo si.
            await pace(MIN_SECONDS_BETWEEN_REQUESTS)
            return TurnResult(TurnKind.PROCESSED, result.status, result.retry_after_seconds, link)
    except Exception:
        if claimed_channel is not None:
            await _defer_after_failed_turn(engine, claimed_channel, now())
        raise


async def _write_update(
    connection: AsyncConnection, channel_id: str, update: LookupUpdate, current: datetime
) -> None:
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


async def _defer_lookup(
    connection: AsyncConnection, channel_id: str, result: MbidResult, current: datetime
) -> None:
    """Retrasa la fila sin gastar intentos; un 429/503 retrasa tambien toda la cola vencida."""
    until = deferred_until(result, current)
    await connection.execute(
        text(
            "UPDATE musicbrainz_lookup SET next_attempt_at = :until WHERE channel_id = :channel_id"
        ),
        {"until": until, "channel_id": channel_id},
    )
    if result.status is MbidStatus.RATE_LIMITED:
        await connection.execute(
            text(
                "UPDATE musicbrainz_lookup SET next_attempt_at = :until "
                "WHERE status IN ('pending', 'failed', 'none') AND next_attempt_at < :until"
            ),
            {"until": until},
        )


async def _defer_after_failed_turn(engine: AsyncEngine, channel_id: str, current: datetime) -> None:
    """Tras un turno que lanza, aparta la fila en otra transaccion para no repetirla cada 15 s."""
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    "UPDATE musicbrainz_lookup SET next_attempt_at = :until "
                    "WHERE channel_id = :channel_id"
                ),
                {"until": current + timedelta(seconds=BACKOFF_BASE_SECONDS), "channel_id": channel_id},
            )
    except Exception:
        # Sin traza: el error original del turno se relanza y lo registra el bucle.
        logger.warning("musicbrainz: no se pudo apartar la fila de un turno fallido")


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
    mbid_owner = (
        await connection.execute(
            text(
                "SELECT artist_id FROM artist_provider_ref "
                "WHERE provider = :mb AND external_id = :mbid"
            ),
            {"mb": _MUSICBRAINZ_PROVIDER, "mbid": mbid},
        )
    ).scalar_one_or_none()
    # Bloqueado en esta misma transaccion: un merge que absorba al dueno espera a que acabemos, o ya lo
    # absorbio y escribimos sobre el superviviente. Sobre el absorbido el MBID haria imposible deshacer la fusion.
    # Los dos ids van en UNA llamada: el `ORDER BY id` del ayudante da un orden de bloqueo estable frente al del
    # merge. Dos llamadas seguidas bloquearian en orden owner -> mbid_owner, arbitrario, y esos dos artistas (que
    # comparten un MBID) son justo la pareja que un administrador fusiona: un abrazo (40P01, no 55P03).
    raw_ids = [owner] if mbid_owner is None else [owner, mbid_owner]
    live = await lock_live_artist_ids(connection, raw_ids)
    owner = live[owner]
    if mbid_owner is not None:
        # El dueno del MBID puede ser un absorbido (referencia anterior al merge); sin resolverlo, un enlace ya
        # existente del mismo artista vivo se reportaria como CONFLICT.
        mbid_owner = live[mbid_owner]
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
    if mbid_owner is None:
        # La lectura de arriba fue antes del INSERT: otra transaccion pudo insertar la referencia entre medias, y
        # entonces el dueno real no es "nadie". Se relee solo para comparar. Resolverlo con la lectura SIN bloqueo
        # (`resolve_live_artist_ids`) es deliberado: un segundo bloqueo seria una segunda llamada al lote y daria
        # orden arbitrario frente al merge (abrazo 40P01); aqui no se escribe nada sobre ese artista.
        # `resolve_live_artist_ids` puede lanzar con una cadena de merge corrupta (bucle o tope): seria un turno
        # fallido (se aparta la fila) y no una clasificacion de contador. Solo ocurre con datos corruptos.
        reread = (
            await connection.execute(
                text(
                    "SELECT artist_id FROM artist_provider_ref "
                    "WHERE provider = :mb AND external_id = :mbid"
                ),
                {"mb": _MUSICBRAINZ_PROVIDER, "mbid": mbid},
            )
        ).scalar_one_or_none()
        if reread is not None:
            mbid_owner = (await resolve_live_artist_ids(connection, [reread]))[reread]
    return LinkOutcome.ALREADY_LINKED if mbid_owner == owner else LinkOutcome.CONFLICT


TurnRunner = Callable[[], Awaitable[TurnResult]]


def _seconds_before_next_turn(turn: TurnResult, consecutive_transient: int = 0) -> float:
    """Espera tras un turno. El separo de 1 s ya se cumplio dentro del turno, bajo el lock."""
    if turn.kind is not TurnKind.PROCESSED:
        return IDLE_SECONDS
    if turn.lookup_status is MbidStatus.RATE_LIMITED and turn.retry_after_seconds:
        return max(MIN_SECONDS_BETWEEN_REQUESTS, turn.retry_after_seconds)
    if turn.lookup_status in _TRANSIENT_STATUSES:
        return min(backoff_seconds(max(consecutive_transient, 1)), GLOBAL_BACKOFF_CAP_SECONDS)
    return 0.0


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
    processed = linked = conflicts = consecutive_transient = 0
    while not stop_event.is_set():
        try:
            turn = await run_turn()
        except Exception:
            logger.exception("musicbrainz: el turno ha fallado; se reintenta tras la espera")
            delay = IDLE_SECONDS
        else:
            if turn.kind is TurnKind.PROCESSED:
                if turn.lookup_status in _TRANSIENT_STATUSES:
                    consecutive_transient += 1
                else:
                    consecutive_transient = 0
            delay = _seconds_before_next_turn(turn, consecutive_transient)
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
