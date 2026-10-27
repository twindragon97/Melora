"""Refresco de la copia de un álbum de YouTube Music (saved-album-import.md §3.3).

Orquesta, en este orden: reserva (transacción corta), presupuesto, lectura del
proveedor (sin transacción), plan, carátula (sin transacción) y aplicación (una
transacción). Qué hacer con la lectura lo decide `plan_album_refresh`; qué escribir,
`apply_refresh`. Aquí sólo se ordena y se reparte el reloj.

**Reloj:** el de la base de datos. La reserva devuelve `now()` y ese valor es el `now`
de `plan_album_refresh` y de `apply_refresh`, para que la sospecha de 24 h y las
esperas se comparen siempre contra el mismo reloj que `refresh_claimed_until`.

Un error inesperado no se reintenta: la reserva de 5 minutos caduca sola.
"""

from __future__ import annotations

import logging
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import Enum

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.catalog.album_copy_read import load_refresh_input
from melora.catalog.album_refresh_apply import ApplyStatus, apply_refresh
from melora.catalog.album_refresh_plan import ReadStatus, RefreshOutcome, plan_album_refresh
from melora.interfaces.http.artwork_serving import ArtworkServing
from melora.interfaces.http.external_search import ExternalSearchService, ExternalStatus
from melora.library.external_album_save import ALBUM_IMPORT_PROVIDER

logger = logging.getLogger(__name__)

CLAIM_DURATION = timedelta(minutes=5)
DEFAULT_MAX_ATTEMPTS_PER_HOUR = 30
DEFAULT_MAX_AGE = timedelta(days=30)
_BUDGET_WINDOW_SECONDS = 3600.0

_STATUS_TRANSLATION = {
    ExternalStatus.OK: ReadStatus.OK,
    ExternalStatus.NOT_FOUND: ReadStatus.NOT_FOUND,
    ExternalStatus.UNAVAILABLE: ReadStatus.UNAVAILABLE,
    ExternalStatus.RATE_LIMITED: ReadStatus.RATE_LIMITED,
}

_CLAIM_SQL = text(
    "UPDATE album_provider_ref "
    "SET refresh_claimed_until = now() + make_interval(secs => :claim_seconds) "
    "WHERE provider = :provider AND external_id = :external_id "
    "AND (refresh_claimed_until IS NULL OR refresh_claimed_until < now()) "
    "RETURNING refresh_claimed_until, now() AS db_now"
)
_RELEASE_SQL = text(
    "UPDATE album_provider_ref SET refresh_claimed_until = NULL "
    "WHERE provider = :provider AND external_id = :external_id "
    "AND refresh_claimed_until = :mine"
)


def needs_refresh(fetched_at: datetime | None, now: datetime, max_age: timedelta) -> bool:
    """Una copia sin lectura, o con una más vieja que `max_age`, pide refresco."""
    return fetched_at is None or now - fetched_at > max_age


class AlbumRefreshBudget:
    """`max_attempts` lecturas de álbum por hora deslizante; cuenta **todas**, fallidas incluidas.

    La unidad es una lectura de álbum, no una petición HTTP: con videoclips la lectura hace
    `get_album` y además `get_album_audio_tracks`, así que el techo en llamadas puede ser el doble.

    Es por proceso: el techo real es `max_attempts` × procesos `api`. Si la API llega a
    correr en varios procesos, tiene que pasar a la base de datos (lo dice la
    especificación).
    """

    def __init__(
        self, max_attempts: int, clock: Callable[[], float]
    ) -> None:
        self._max_attempts = max_attempts
        self._clock = clock
        self._attempts: deque[float] = deque()

    def try_acquire(self) -> bool:
        """Gasta un intento si queda; el que lo pide lo gasta antes de llamar al proveedor."""
        now = self._clock()
        while self._attempts and now - self._attempts[0] >= _BUDGET_WINDOW_SECONDS:
            self._attempts.popleft()
        if len(self._attempts) >= self._max_attempts:
            return False
        self._attempts.append(now)
        return True


class RefreshRunStatus(Enum):
    #: Otro la tiene o está en espera: no se llamó al proveedor.
    NOT_CLAIMED = "not_claimed"
    #: Presupuesto agotado: reserva liberada, no se llamó al proveedor.
    BUDGET_EXHAUSTED = "budget_exhausted"
    APPLIED = "applied"
    #: La reserva dejó de ser nuestra antes de escribir: no se escribió nada.
    CLAIM_LOST = "claim_lost"
    #: Error inesperado: sin reintento, la reserva caduca sola.
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class RefreshRunResult:
    status: RefreshRunStatus
    outcome: RefreshOutcome | None = None


class AlbumRefresher:
    def __init__(
        self,
        engine: AsyncEngine,
        search: ExternalSearchService,
        artwork: ArtworkServing,
        budget: AlbumRefreshBudget,
    ) -> None:
        self._engine = engine
        self._search = search
        self._artwork = artwork
        self._budget = budget

    async def refresh(self, browse_id: str) -> RefreshRunResult:
        params = {"provider": ALBUM_IMPORT_PROVIDER, "external_id": browse_id}
        try:
            async with self._engine.begin() as connection:
                claim = (
                    await connection.execute(
                        _CLAIM_SQL,
                        {**params, "claim_seconds": CLAIM_DURATION.total_seconds()},
                    )
                ).one_or_none()
            if claim is None:
                return RefreshRunResult(RefreshRunStatus.NOT_CLAIMED)
            mine: datetime = claim.refresh_claimed_until
            now: datetime = claim.db_now

            if not self._budget.try_acquire():
                async with self._engine.begin() as connection:
                    await connection.execute(_RELEASE_SQL, {**params, "mine": mine})
                return RefreshRunResult(RefreshRunStatus.BUDGET_EXHAUSTED)

            fetched = await self._search.fetch_album_for_refresh(browse_id=browse_id)

            async with self._engine.begin() as connection:
                refresh_input = await load_refresh_input(connection, browse_id)
            if refresh_input is None:
                return RefreshRunResult(RefreshRunStatus.CLAIM_LOST)
            decision = plan_album_refresh(
                copy=refresh_input.positions,
                upstream_suspect_since=refresh_input.upstream_suspect_since,
                now=now,
                status=_STATUS_TRANSLATION[fetched.status],
                album=fetched.album,
                audio_versions_resolved=fetched.audio_versions_resolved,
            )

            artwork_id = None
            applies_metadata = decision.metadata is not None and decision.outcome in (
                RefreshOutcome.APPLY,
                RefreshOutcome.METADATA_ONLY,
            )
            if applies_metadata and fetched.album is not None and fetched.album.images:
                artwork_id = await self._artwork.register_source(fetched.album.images, "cover")

            async with self._engine.begin() as connection:
                applied = await apply_refresh(
                    connection,
                    browse_id=browse_id,
                    mine=mine,
                    decision=decision,
                    artwork_id=artwork_id,
                    now=now,
                )
            if applied.status is ApplyStatus.NOT_MINE:
                logger.warning("album refresh lost its claim before applying")
                return RefreshRunResult(RefreshRunStatus.CLAIM_LOST, decision.outcome)
            return RefreshRunResult(RefreshRunStatus.APPLIED, decision.outcome)
        except Exception as error:  # noqa: BLE001 - fondo del refresco: nada debe subir a la ruta
            logger.error("album refresh failed: %s", type(error).__name__)
            return RefreshRunResult(RefreshRunStatus.FAILED)
