"""Borrado de lo derivado de Last.fm de un usuario.

`purge_user_signals` borra `personalization_readiness`, `personalization_signal` y `lastfm_signal_sync` del
usuario; `purge_lastfm_signals` (desvincular) sólo las dos últimas, y conserva readiness y mixes;
`delete_generated_data`, sus mixes y recomendaciones; `purge_loved_data`, lo importado de sus loved
(`lastfm_loved_item`, `lastfm_loved_sync` y los expedientes `loved_sync` abiertos, vía `lastfm_loved_purge_user`).
Las llama quien ya tiene `lastfm_link` bloqueado (`unlink` y el cambio de
cuenta lo tienen `FOR UPDATE`; la purga por gracia, `FOR SHARE`): el orden es siempre vínculo y después
`personalization_readiness`, el mismo que el evaluador, para no cruzarse. **No** toca
`personalization_settings`, `track_like` ni la caché compartida por artista.

La gracia (`relink_grace_period`, 7 d) tiene dos casos y ninguno desvincula:
- `auth_error`: a los 7 d de `status_changed_at` se purga todo; revincular antes la misma cuenta conserva lo suyo.
- `unknown_user` (error 6 de `user.*`): a los 7 d de `failing_since` se purga y el vínculo sigue; el siguiente
  turno recrea las filas vacías y vuelve a intentarlo.

Registros: sólo el usuario de Melora y recuentos, nunca nombres.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from melora.data.advisory_lock import (
    acquire_personalization_instance_gate,
    acquire_personalization_user_lock,
)
from melora.lastfm.loved_sync_notify import LOVED_SYNC_CHANNEL
from melora.lastfm.personalization_notify import SCOPE_ALL, notify_mixes_invalidated, notify_status_changed
from melora.platform.errors import PersonalizationLockTimeoutError

logger = logging.getLogger(__name__)

#: Cuánto se conservan las señales de una cuenta que ya no se lee antes de borrarlas.
RELINK_GRACE_PERIOD = timedelta(days=7)
#: Con qué frecuencia el worker busca gracias vencidas; el plazo es de días, no hace falta más.
PURGE_INTERVAL = timedelta(hours=1)

#: Lo publicado cuando no queda fila de readiness y sigue habiendo vínculo.
PUBLISHED_AFTER_PURGE_LINKED = ("insufficient", "insufficient_signals")
PUBLISHED_AFTER_UNLINK = ("insufficient", "not_linked")

_DELETE_READINESS = text(
    "DELETE FROM personalization_readiness WHERE user_id = :user_id RETURNING published_state, reason_code"
)
_DELETE_SIGNALS = text("DELETE FROM personalization_signal WHERE user_id = :user_id")
_EVALUATE_NOW = text("UPDATE personalization_readiness SET next_eval_at = now() WHERE user_id = :user_id")
_DELETE_SYNC = text("DELETE FROM lastfm_signal_sync WHERE user_id = :user_id")
_DELETE_MIXES = text("DELETE FROM mix WHERE user_id = :user_id")
# No se borra la fila: subir la época descarta el turno del worker que la reclamó antes de la purga. La demanda
# vuelve a `none` porque quien llama borra también la readiness, y el cruce a `ready` pedirá `initial` otra vez.
_RESET_GENERATION_STATE = text(
    "UPDATE mix_generation_state SET purge_epoch = purge_epoch + 1, demand = 'none', not_before = now(), "
    "cycle_turns = 0 WHERE user_id = :user_id"
)
_DELETE_RECOMMENDATION_SETS = text("DELETE FROM recommendation_set WHERE user_id = :user_id")
# Sólo los que aún tienen algo de Last.fm que borrar: si no, cada hora se repetiría la purga (y su aviso) en vano.
# La readiness y los mixes no cuentan: el barrido de readiness los recrea para todo usuario con su historial propio,
# y contarlos haría que se perdieran los mixes nuevos cada hora.
_EXPIRED_AUTH_ERROR_USERS = text(
    "SELECT l.user_id FROM lastfm_link l WHERE l.status = 'auth_error' AND l.status_changed_at <= :cutoff AND ("
    "EXISTS (SELECT 1 FROM personalization_signal WHERE user_id = l.user_id) "
    "OR EXISTS (SELECT 1 FROM lastfm_signal_sync WHERE user_id = l.user_id) "
    # Quien sólo tiene loved (vació sus señales o ya se le purgaron) también entra.
    "OR EXISTS (SELECT 1 FROM lastfm_loved_item WHERE user_id = l.user_id) "
    "OR EXISTS (SELECT 1 FROM lastfm_loved_sync WHERE user_id = l.user_id))"
)
_PURGE_LOVED = text("SELECT * FROM lastfm_loved_purge_user(:user_id)")
_NOTIFY_LOVED_SYNC = text("SELECT pg_notify(:channel, :payload)")
# `unknown_user` vencido y ninguna señal del usuario con éxito desde el `failing_since` más reciente (MAX) de los vencidos:
# el error 6 puede ser «parámetros inválidos» de un solo método y no una cuenta que ya no existe.
_UNKNOWN_USER_EXPIRED_WITHOUT_SUCCESS = (
    "s.last_outcome = 'unknown_user' AND s.failing_since <= :cutoff AND NOT EXISTS ("
    "SELECT 1 FROM lastfm_signal_sync ok WHERE ok.user_id = s.user_id AND ok.last_success_at > ("
    "SELECT MAX(f.failing_since) FROM lastfm_signal_sync f "
    "WHERE f.user_id = s.user_id AND f.last_outcome = 'unknown_user' AND f.failing_since <= :cutoff))"
)
_UNKNOWN_USER_FOR_TOO_LONG = text(
    f"SELECT DISTINCT s.user_id FROM lastfm_signal_sync s WHERE {_UNKNOWN_USER_EXPIRED_WITHOUT_SUCCESS}"
)
_LOCK_LINK = text("SELECT status, status_changed_at FROM lastfm_link WHERE user_id = :user_id FOR SHARE")
_STILL_UNKNOWN_USER = text(
    f"SELECT EXISTS (SELECT 1 FROM lastfm_signal_sync s WHERE s.user_id = :user_id "
    f"AND {_UNKNOWN_USER_EXPIRED_WITHOUT_SUCCESS})"
)


@dataclass(frozen=True, slots=True)
class PurgeCounts:
    signals: int
    syncs: int
    #: `(estado, reason_code)` que estaba publicado, o `None` si no había fila de readiness.
    previous_published: tuple[str, str] | None


async def purge_user_signals(connection: AsyncConnection, user_id: UUID) -> PurgeCounts:
    """Borra lo personal de las señales. Con `lastfm_link` ya bloqueado por quien llama."""
    params = {"user_id": user_id}
    readiness = (await connection.execute(_DELETE_READINESS, params)).first()
    # Primero sync, como `replace_signal`: el `FOR SHARE` del vínculo no las serializa entre sí.
    syncs = await connection.execute(_DELETE_SYNC, params)
    signals = await connection.execute(_DELETE_SIGNALS, params)
    previous = None if readiness is None else (readiness.published_state, readiness.reason_code)
    return PurgeCounts(signals.rowcount, syncs.rowcount, previous)


async def purge_lastfm_signals(connection: AsyncConnection, user_id: UUID) -> PurgeCounts:
    """Borra las señales y sincronizaciones de Last.fm conservando la readiness y lo generado.

    Es lo de desvincular: el usuario puede seguir teniendo recomendaciones con su historial propio. La fila de
    readiness queda, pero sus entradas cambiaron, así que se adelanta su próxima evaluación a ahora.
    """
    params = {"user_id": user_id}
    syncs = await connection.execute(_DELETE_SYNC, params)
    signals = await connection.execute(_DELETE_SIGNALS, params)
    await connection.execute(_EVALUATE_NOW, params)
    return PurgeCounts(signals.rowcount, syncs.rowcount, None)


async def purge_and_publish(
    connection: AsyncConnection, user_id: UUID, published_after: tuple[str, str], *, always_notify: bool
) -> PurgeCounts:
    """Purga y avisa por `NOTIFY` (que sólo sale al confirmar) si lo publicado cambia."""
    counts = await purge_user_signals(connection, user_id)
    # Sin fila de readiness lo publicado ya equivale a `published_after`, así que no hay cambio.
    if always_notify or (counts.previous_published or published_after) != published_after:
        await notify_status_changed(connection, user_id, *published_after)
    return counts


async def delete_generated_data(connection: AsyncConnection, user_id: UUID) -> None:
    """Borra los mixes y recomendaciones del usuario, que dependían de la cuenta que ya no es.

    En la misma transacción que la purga de señales; `mix_item` y `recommendation_item` caen por `CASCADE`.
    El estado de generación no se borra: sube su época y vuelve a `none`. Con las claves 17 y 16 ya tomadas.
    Se conserva lo compartido (catálogo, `mix_candidate_resolution`, cachés). El aviso sale al confirmar.
    """
    params = {"user_id": user_id}
    await connection.execute(_DELETE_MIXES, params)
    await connection.execute(_RESET_GENERATION_STATE, params)
    await connection.execute(_DELETE_RECOMMENDATION_SETS, params)
    await notify_mixes_invalidated(connection, user_id, SCOPE_ALL)


@dataclass(frozen=True, slots=True)
class LovedPurgeCounts:
    items: int
    syncs: int
    cases: int

    @property
    def is_empty(self) -> bool:
        return self.items == 0 and self.syncs == 0 and self.cases == 0


async def purge_loved_data(connection: AsyncConnection, user_id: UUID) -> LovedPurgeCounts:
    """Borra lo importado de los loved del usuario con `lastfm_link` ya bloqueado por quien llama.

    El SQL vive en `lastfm_loved_purge_user` (SECURITY DEFINER, migración 0050): ni la app ni el worker pueden
    caducar expedientes por su cuenta. Si borró algo, el aviso `melora_loved_sync` sale en esta transacción,
    es decir, al confirmar. Los likes (`track_like`) no se tocan.
    """
    row = (await connection.execute(_PURGE_LOVED, {"user_id": user_id})).one()
    counts = LovedPurgeCounts(*row)
    if not counts.is_empty:
        payload = json.dumps({"user_id": str(user_id)}, separators=(",", ":"))
        await connection.execute(_NOTIFY_LOVED_SYNC, {"channel": LOVED_SYNC_CHANNEL, "payload": payload})
    return counts


class PostgresSignalPurger:
    """Purga por gracia vencida. La usa el worker, que tiene `DELETE` sobre las tablas de señales y `EXECUTE` de la función de loved."""

    def __init__(self, engine: AsyncEngine, grace: timedelta = RELINK_GRACE_PERIOD) -> None:
        self._engine = engine
        self._grace = grace

    async def purge_expired(self, now: datetime) -> int:
        """Devuelve cuántos usuarios se purgaron. Cada uno en su transacción."""
        cutoff = now - self._grace
        async with self._engine.connect() as connection:
            auth_error_users = [row[0] for row in await connection.execute(_EXPIRED_AUTH_ERROR_USERS, {"cutoff": cutoff})]
            unknown_users = [row[0] for row in await connection.execute(_UNKNOWN_USER_FOR_TOO_LONG, {"cutoff": cutoff})]
        purged = 0
        for user_id in auth_error_users:
            purged += await self._purge_one_user(user_id, cutoff, status="auth_error")
        for user_id in unknown_users:
            if user_id not in auth_error_users:
                purged += await self._purge_one_user(user_id, cutoff, status="linked")
        return purged

    async def _purge_one_user(self, user_id: UUID, cutoff: datetime, *, status: str) -> int:
        """Un fallo (p. ej. el cerrojo del usuario ocupado) no corta la pasada de los demás: se reintenta a la hora."""
        try:
            return await self._purge_if_still_expired(user_id, cutoff, status=status)
        except PersonalizationLockTimeoutError:
            logger.warning("signals.grace_purge_lock_busy user=%s", user_id)
            return 0
        except Exception as error:  # noqa: BLE001 - un usuario roto no corta la pasada de los demás
            logger.error("signals.grace_purge_failed user=%s error=%s", user_id, type(error).__name__)
            return 0

    async def _purge_if_still_expired(self, user_id: UUID, cutoff: datetime, *, status: str) -> int:
        """Vuelve a comprobar con el vínculo bloqueado: entre la búsqueda y aquí pudo revincularse o leerse bien."""
        async with self._engine.begin() as connection:
            await acquire_personalization_instance_gate(connection, exclusive=False)
            await acquire_personalization_user_lock(connection, user_id)
            link = (await connection.execute(_LOCK_LINK, {"user_id": user_id})).first()
            if link is None or link.status != status:
                return 0
            if status == "auth_error":
                if link.status_changed_at > cutoff:
                    return 0
            elif not (await connection.execute(_STILL_UNKNOWN_USER, {"user_id": user_id, "cutoff": cutoff})).scalar_one():
                return 0
            counts = await purge_and_publish(
                connection, user_id, PUBLISHED_AFTER_PURGE_LINKED, always_notify=False
            )
            if status == "auth_error":
                # Los mixes dependían de la cuenta caducada; con `unknown_user` el vínculo sigue y se conservan.
                await delete_generated_data(connection, user_id)
                # Con `unknown_user` no: el vínculo sigue y lo con like se conserva.
                await purge_loved_data(connection, user_id)
        logger.info(
            "signals.grace_purged user=%s reason=%s signals=%d syncs=%d",
            user_id,
            "auth_error" if status == "auth_error" else "unknown_user",
            counts.signals,
            counts.syncs,
        )
        return 1
