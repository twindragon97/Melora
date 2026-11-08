"""Purga de invitaciones terminales con más de 30 días (M24a-3 S8b, D-92).

Una invitación es terminal si está revocada, agotada (`uses >= max_uses`) o caducada. Se borra cuando su
momento terminal (el primero que aplicó: `revoked_at`, `redeemed_at` si está agotada, o `expires_at`)
quedó más atrás que la retención. Una pendiente nunca cumple ninguna rama, así que nunca se borra.

Un único `DELETE` sin lotes: el volumen es diminuto. La auditoría no guarda el código ni la fila
(`invitations.*` referencia el id como texto), así que borrar no la rompe. Se registra sólo el recuento,
nunca ids ni códigos.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

logger = logging.getLogger(__name__)

INVITATION_RETENTION = timedelta(days=30)
INVITATION_PURGE_INTERVAL_SECONDS = 24 * 60 * 60.0

_DELETE_OLD_TERMINAL_INVITATIONS = text(
    "DELETE FROM invitation WHERE "
    "revoked_at < :cutoff "
    "OR (uses >= max_uses AND redeemed_at < :cutoff) "
    "OR expires_at < :cutoff"
)

# M24a-4 S5b (B7): en la misma pasada y con la misma retención se purgan los resets de credencial terminales
# (usados, revocados o caducados). Un reset vivo no cumple ninguna rama. El módulo conserva su nombre.
_DELETE_OLD_TERMINAL_CREDENTIAL_RESETS = text(
    "DELETE FROM credential_reset WHERE "
    "used_at < :cutoff "
    "OR revoked_at < :cutoff "
    "OR expires_at < :cutoff"
)


async def purge_old_terminal_invitations(
    engine: AsyncEngine, *, now: Callable[[], datetime] = lambda: datetime.now(UTC)
) -> int:
    """Borra las terminales viejas (invitaciones y resets) y devuelve cuántas invitaciones. Idempotente."""
    cutoff = now() - INVITATION_RETENTION
    async with engine.begin() as connection:
        result = await connection.execute(_DELETE_OLD_TERMINAL_INVITATIONS, {"cutoff": cutoff})
        reset_result = await connection.execute(_DELETE_OLD_TERMINAL_CREDENTIAL_RESETS, {"cutoff": cutoff})
    if result.rowcount:
        logger.info("invitation.purge.deleted count=%d", result.rowcount)
    if reset_result.rowcount:
        logger.info("credential_reset.purge.deleted count=%d", reset_result.rowcount)
    return result.rowcount


async def run_invitation_purge_loop(
    stop_event: asyncio.Event,
    *,
    run_pass,
    interval_seconds: float = INVITATION_PURGE_INTERVAL_SECONDS,
) -> None:
    """Una pasada cada `interval_seconds`; un fallo se registra y el bucle sigue."""
    while not stop_event.is_set():
        try:
            await run_pass()
        except Exception as error:  # noqa: BLE001 - una pasada rota no tumba el bucle
            logger.error("invitation.purge_failed (%s)", type(error).__name__)
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop_event.wait(), timeout=interval_seconds)
