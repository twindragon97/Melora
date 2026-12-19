"""SQL del vínculo con Last.fm.

Todo filtra por `user_id`. Los cambios de estado que se auditan escriben la entrada
en la misma transacción. De lo que pasa por aquí sólo se registran recuentos: nunca la `sk`
(siempre cifrada), ni el token, ni el nombre de usuario de Last.fm.

Quien atiende un pendiente lo hace con `attend_pending`, que primero mira si hay
uno vivo y luego lo bloquea con `FOR UPDATE SKIP LOCKED`; así hay una sola
`auth.getSession` con éxito por token. La transacción (y el bloqueo) se mantienen
mientras el servicio llama a Last.fm, acotada por el *timeout* del cliente.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from melora.audit import store as audit_store
from melora.audit.actor_snapshot import load_audit_actor
from melora.audit.lastfm_audit import link_failed_entry, linked_entry, unlinked_entry
from melora.identity.lastfm_models import LastFmLinkStatus, LastFmPendingOutcome
from melora.lastfm.loved_sync_status import (
    sync_now_wait_seconds,
    LovedSyncStatus,
)
from melora.lastfm.loved_sync_status_reader import read_loved_sync_status
from melora.lastfm.signal_purge import (
    PUBLISHED_AFTER_PURGE_LINKED,
    delete_generated_data,
    purge_and_publish,
    purge_lastfm_signals,
    purge_loved_data,
)
from melora.data.advisory_lock import (
    acquire_personalization_instance_gate,
    acquire_personalization_user_lock,
    try_acquire_personalization_locks,
)
from melora.platform.config import (
    load_scrobble_enqueue_window_days,
    load_scrobble_terminal_retention_days,
)
from melora.platform.errors import DatabaseUnavailableError
from melora.platform.security_journal.reapply_plan import EXTERNAL_ACCOUNT_UNLINKED_KIND
from melora.platform.security_journal.writer import stage

logger = logging.getLogger(__name__)

#: Proveedor que lleva el payload de `external_account_unlinked`.
JOURNAL_PROVIDER = "lastfm"

#: Vida del token de Last.fm (60 min, oficial): es también la del pendiente.
PENDING_TTL_SECONDS = 3600
#: Nombre de la restricción UNIQUE de la cuenta de Last.fm (migración 0044).
_USERNAME_UNIQUE_CONSTRAINT = "uq_lastfm_link_username_key"
#: PK de `lastfm_link` (sin nombre explícito en 0044: el que pone PostgreSQL por defecto).
_LINK_PRIMARY_KEY_CONSTRAINT = "lastfm_link_pkey"


class LastFmLinkIntegrityError(Exception):
    """Violación de integridad inesperada al guardar el vínculo.

    Sustituye a la `IntegrityError` original porque el DETAIL de PostgreSQL lleva los valores de la fila
    (el nombre de Last.fm, el `user_id`); aquí sólo viaja el nombre de la restricción.
    """


def _violated_constraint(error: IntegrityError) -> str | None:
    """Nombre de la restricción violada.

    SQLAlchemy traduce la excepción de asyncpg a su propia `IntegrityError` con `raise ... from`, así que
    el original, que es quien tiene `constraint_name`, está en `error.orig.__cause__`.
    """
    return getattr(error.orig.__cause__, "constraint_name", None)

_SELECT_LINK = text(
    "SELECT lastfm_username, linked_at, status FROM lastfm_link WHERE user_id = :user_id"
)
_SELECT_DATABASE_NOW = text("SELECT now()")
_SELECT_PUBLISHED_READINESS = text(
    "SELECT published_state, reason_code, evaluated_at FROM personalization_readiness WHERE user_id = :user_id"
)
_SELECT_PENDING = text(
    "SELECT outcome, expires_at, token_ciphertext, token_key_version, "
    "(outcome IS NULL AND expires_at > now()) AS is_live "
    "FROM lastfm_link_pending WHERE user_id = :user_id"
)
# `CAST` en cada parámetro del SELECT: sin tabla de origen, el servidor no puede inferir sus tipos.
# El `WHERE NOT EXISTS` evita iniciar un vínculo nuevo encima de uno `linked` (409); con `auth_error`
# se permite.
_REPLACE_PENDING = text(
    "INSERT INTO lastfm_link_pending (user_id, token_hash, token_ciphertext, token_key_version, "
    "created_at, expires_at, next_poll_at, outcome, finished_at) "
    "SELECT CAST(:user_id AS uuid), CAST(:token_hash AS bytea), CAST(:token_ciphertext AS bytea), "
    "CAST(:key_version AS integer), now(), now() + make_interval(secs => CAST(:ttl AS double precision)), "
    "now(), NULL, NULL "
    "WHERE NOT EXISTS (SELECT 1 FROM lastfm_link WHERE user_id = :user_id AND status = 'linked') "
    "ON CONFLICT (user_id) DO UPDATE SET token_hash = EXCLUDED.token_hash, "
    "token_ciphertext = EXCLUDED.token_ciphertext, token_key_version = EXCLUDED.token_key_version, "
    "created_at = EXCLUDED.created_at, expires_at = EXCLUDED.expires_at, "
    "next_poll_at = EXCLUDED.next_poll_at, outcome = NULL, finished_at = NULL "
    "RETURNING user_id"
)
_DELETE_PENDING = text("DELETE FROM lastfm_link_pending WHERE user_id = :user_id")
_DELETE_LINK = text("DELETE FROM lastfm_link WHERE user_id = :user_id RETURNING user_id")
_DELETE_AUTH_ERROR_LINK = text(
    "DELETE FROM lastfm_link WHERE user_id = :user_id AND status = 'auth_error'"
)
# El vínculo se bloquea antes de comparar y de borrar, para serializar con `FOR SHARE` de encolar.
_LOCK_LINK_FOR_RELINK = text(
    "SELECT lastfm_username_key, status FROM lastfm_link WHERE user_id = :user_id FOR UPDATE"
)
# Otra cuenta (revincular): lo vivo y lo no confirmado se descarta sin conservar nombres
# (el CHECK de la tabla exige lápida sin ellos); lo ya entregado de la cuenta anterior se borra.
_DROP_UNDELIVERED_SCROBBLES = text(
    "UPDATE scrobble_outbox SET state = 'dropped', drop_reason = 'account_changed', "
    "artist = NULL, track = NULL, album = NULL, duration_s = NULL, "
    "resolved_at = now(), claimed_at = NULL "
    "WHERE user_id = :user_id AND state IN ('pending', 'sending', 'unconfirmed')"
)
_DELETE_DELIVERED_SCROBBLES = text(
    "DELETE FROM scrobble_outbox WHERE user_id = :user_id AND state IN ('accepted', 'ignored')"
)
_DELETE_LOVE_QUEUE = text("DELETE FROM lastfm_love_queue WHERE user_id = :user_id")
_DELETE_LOVE_SENT = text("DELETE FROM lastfm_love_sent WHERE user_id = :user_id")
# Desvincular: lo no confirmado se cuenta con el vínculo ya bloqueado; luego se borra todo.
_COUNT_UNDELIVERED_SCROBBLES = text(
    "SELECT count(*) FROM scrobble_outbox "
    "WHERE user_id = :user_id AND state IN ('pending', 'sending', 'unconfirmed')"
)
_DELETE_ALL_SCROBBLES = text("DELETE FROM scrobble_outbox WHERE user_id = :user_id")
# Una sola consulta. `ignored` y los loves no cuentan nunca; `account_changed` queda en los
# registros. Un `unconfirmed` fuera de ventana se cuenta hasta que la purga lo cierre.
_COUNT_SCROBBLING = text(
    "SELECT "
    "count(*) FILTER (WHERE state = 'unconfirmed') AS unconfirmed, "
    "count(*) FILTER (WHERE state = 'dropped' AND drop_reason <> 'account_changed' "
    "  AND resolved_at > now() - make_interval(days => :retention_days)) AS discarded, "
    "count(*) FILTER (WHERE state IN ('pending', 'sending', 'unconfirmed')) AS undelivered "
    "FROM scrobble_outbox WHERE user_id = :user_id"
)
# Reintento manual: el vínculo se bloquea antes de leer su estado y de tocar filas.
_LOCK_LINK_FOR_RETRY = text(
    "SELECT status FROM lastfm_link WHERE user_id = :user_id FOR SHARE"
)
# La pausa vigente es la mayor `next_attempt_at` futura de las `pending` del usuario.
_SELECT_PAUSE_UNTIL = text(
    "SELECT max(next_attempt_at) FROM scrobble_outbox "
    "WHERE user_id = :user_id AND state = 'pending' AND next_attempt_at > now()"
)
_RETRY_IN_WINDOW = text(
    "UPDATE scrobble_outbox SET state = 'pending', attempts = 0, claimed_at = NULL, "
    "next_attempt_at = COALESCE(CAST(:pause_until AS timestamptz), now()) "
    "WHERE user_id = :user_id AND state = 'unconfirmed' "
    "AND now() - timestamp_utc <= make_interval(days => :window_days)"
)
_RETRY_OUT_OF_WINDOW = text(
    "UPDATE scrobble_outbox SET state = 'dropped', drop_reason = 'unconfirmed_expired', "
    "artist = NULL, track = NULL, album = NULL, duration_s = NULL, "
    "resolved_at = now(), claimed_at = NULL "
    "WHERE user_id = :user_id AND state = 'unconfirmed' "
    "AND now() - timestamp_utc > make_interval(days => :window_days)"
)
# «Sync now»: cuánto falta para poder aceptar otra, con el reloj de la base (el mismo que sella
# `sync_now_at`).
_SELECT_SYNC_NOW_STATE = text(
    "SELECT sync_now_at, now() FROM lastfm_loved_sync WHERE user_id = :user_id FOR UPDATE"
)
_ENSURE_LOVED_SYNC_ROW = text(
    "INSERT INTO lastfm_loved_sync (user_id) VALUES (:user_id) ON CONFLICT DO NOTHING"
)
_STAMP_SYNC_NOW = text(
    "INSERT INTO lastfm_loved_sync (user_id, sync_now_at) VALUES (:user_id, now()) "
    "ON CONFLICT (user_id) DO UPDATE SET sync_now_at = now(), updated_at = now()"
)
_ADVANCE_LOVED_INCREMENTAL = text(
    "UPDATE lastfm_signal_sync SET next_due_at = now() WHERE user_id = :user_id AND signal = 'loved_incremental'"
)
_INSERT_LINK = text(
    "INSERT INTO lastfm_link (user_id, lastfm_username, lastfm_username_key, "
    "session_key_ciphertext, session_key_key_version, status) "
    "VALUES (:user_id, :username, :username_key, :ciphertext, :key_version, 'linked')"
)
_EVALUATE_READINESS_NOW = text(
    "UPDATE personalization_readiness SET next_eval_at = now() WHERE user_id = :user_id"
)
_LIVE_PENDING = text(
    "SELECT 1 FROM lastfm_link_pending "
    "WHERE user_id = :user_id AND outcome IS NULL AND expires_at > now()"
)
# El callback no tiene sesión: localiza al dueño por el hash del token (único índice por token_hash).
_LIVE_PENDING_USER_BY_TOKEN_HASH = text(
    "SELECT user_id FROM lastfm_link_pending "
    "WHERE token_hash = :token_hash AND outcome IS NULL AND expires_at > now()"
)
_LOCK_LIVE_PENDING = text(
    "SELECT token_ciphertext, token_key_version, "
    # La antigüedad sale de `created_at` (que `_REPLACE_PENDING` reinicia al reemplazar), con el
    # reloj de la base, el mismo que fija `next_poll_at`.
    "EXTRACT(EPOCH FROM (now() - created_at))::float8 AS age_seconds "
    "FROM lastfm_link_pending "
    "WHERE user_id = :user_id AND outcome IS NULL AND expires_at > now() "
    "FOR UPDATE SKIP LOCKED"
)
_FAIL_PENDING = text(
    "UPDATE lastfm_link_pending SET token_hash = NULL, token_ciphertext = NULL, "
    "token_key_version = NULL, outcome = :outcome, finished_at = now() WHERE user_id = :user_id"
)
# El rol worker mata las sesiones ociosas dentro de una transacción a los 10 s, y este turno la
# mantiene abierta durante la llamada a Last.fm (15 s de plazo total en el servicio): se sube sólo para esta transacción.
_TURN_IDLE_IN_TRANSACTION_TIMEOUT_MS = "30000"
_RAISE_IDLE_TIMEOUT = text(
    "SELECT set_config('idle_in_transaction_session_timeout', :timeout_ms, true)"
)
_DUE_PENDING_USERS = text(
    "SELECT user_id FROM lastfm_link_pending "
    "WHERE outcome IS NULL AND expires_at > now() AND next_poll_at <= now() "
    "ORDER BY next_poll_at LIMIT :limit"
)
# `SKIP LOCKED`: un pendiente que atiende el botón o el callback se cierra por ese camino, no aquí.
_EXPIRE_OVERDUE = text(
    "UPDATE lastfm_link_pending SET token_hash = NULL, token_ciphertext = NULL, "
    "token_key_version = NULL, outcome = 'expired', finished_at = now() "
    "WHERE user_id IN ("
    "SELECT user_id FROM lastfm_link_pending WHERE outcome IS NULL AND expires_at <= now() "
    "FOR UPDATE SKIP LOCKED) RETURNING user_id"
)
_PURGE_FINISHED = text("DELETE FROM lastfm_link_pending WHERE finished_at < :cutoff")
_POSTPONE_PENDING = text(
    "UPDATE lastfm_link_pending SET next_poll_at = now() + make_interval(secs => :seconds) "
    "WHERE user_id = :user_id"
)


@dataclass(frozen=True, slots=True)
class LinkRow:
    username: str
    linked_at: datetime
    status: LastFmLinkStatus


@dataclass(frozen=True, slots=True)
class PendingRow:
    outcome: LastFmPendingOutcome | None
    expires_at: datetime
    is_live: bool
    token_ciphertext: bytes | None
    token_key_version: int | None


@dataclass(frozen=True, slots=True)
class ScrobblingCounts:
    unconfirmed: int
    discarded: int
    undelivered: int


@dataclass(frozen=True, slots=True)
class PublishedReadiness:
    """Sólo lo publicado. El estado interno del motor no sale de la base hacia aquí."""

    state: str
    reason_code: str
    evaluated_at: datetime | None


@dataclass(frozen=True, slots=True)
class LinkSnapshot:
    link: LinkRow | None
    pending: PendingRow | None
    #: Sólo con vínculo (`linked` o `auth_error`); sin él, `None`.
    scrobbling: ScrobblingCounts | None = None
    #: Fila de readiness del usuario; `None` si aún no hay.
    readiness: PublishedReadiness | None = None
    #: Sólo con vínculo; sin él, `None`.
    loved_sync: LovedSyncStatus | None = None


class RetryRefusal(StrEnum):
    NOT_LINKED = "not_linked"
    AUTH_ERROR = "auth_error"


@dataclass(frozen=True)
class SyncNowResult:
    """`refusal` es `None` si se aceptó; `retry_after_s` sólo cuenta con `LIMITED`."""

    refusal: SyncNowRefusal | None
    retry_after_s: int = 0


class SyncNowRefusal(StrEnum):
    NOT_LINKED = "not_linked"
    AUTH_ERROR = "auth_error"
    LIMITED = "limited"


class AttendStatus(StrEnum):
    #: No hay pendiente vivo.
    NO_PENDING = "no_pending"
    #: Lo está atendiendo otro proceso (la fila está bloqueada).
    BUSY = "busy"
    #: Fila bloqueada por este turno.
    LOCKED = "locked"


class PendingTurn:
    """Un pendiente bloqueado (o su ausencia) dentro de una transacción abierta."""

    def __init__(
        self,
        connection: AsyncConnection,
        user_id: uuid.UUID,
        session_id: uuid.UUID | None,
        status: AttendStatus,
        token_ciphertext: bytes | None = None,
        token_key_version: int | None = None,
        age_seconds: float | None = None,
    ) -> None:
        self._connection = connection
        self._user_id = user_id
        self._session_id = session_id
        self.status = status
        #: Segundos desde que se creó el pendiente; `None` si no hay pendiente bloqueado.
        self.age_seconds = age_seconds
        self.token_ciphertext = token_ciphertext
        self.token_key_version = token_key_version
        self._locks_taken = False

    async def take_user_locks(self) -> bool:
        """Toma las claves de personalización del usuario (17 y 16) hasta el fin de la transacción.

        Se llama antes de canjear el token en Last.fm: el token se gasta al canjearse, así que no se
        puede canjear para descubrir después que no hay claves. No se espera a la 16 con la fila del
        pendiente tomada (el borrado de la cuenta toma la 16 y después espera esta fila: esperar sería un
        interbloqueo), por eso es un intento sin espera. `False`: no se tomó el juego completo y el pendiente sigue
        intacto, pero la 17 pudo quedar tomada hasta el final de la transacción (se suelta con el rollback).
        """
        self._locks_taken = await try_acquire_personalization_locks(self._connection, self._user_id)
        return self._locks_taken

    async def complete(self, username: str, ciphertext: bytes, key_version: int) -> bool:
        """Guarda el vínculo y borra el pendiente. `False` si esa cuenta de Last.fm ya es de otro usuario.

        En el conflicto no se guarda nada (la `sk` se descarta) y no se sabe a quién pertenece.
        Exige haber tomado antes las claves con `take_user_locks`.
        """
        if not self._locks_taken:
            raise DatabaseUnavailableError(
                "No se tomaron las claves de personalización antes de confirmar el vínculo de Last.fm."
            )
        try:
            async with self._connection.begin_nested():
                # Un vínculo en `auth_error` se sustituye; si el INSERT falla, el savepoint lo devuelve
                # (también lo descartado por cambio de cuenta).
                discarded = await self._discard_data_of_previous_account(username.lower())
                await self._connection.execute(_DELETE_AUTH_ERROR_LINK, {"user_id": self._user_id})
                await self._connection.execute(
                    _INSERT_LINK,
                    {
                        "user_id": self._user_id,
                        "username": username,
                        "username_key": username.lower(),
                        "ciphertext": ciphertext,
                        "key_version": key_version,
                    },
                )
        except IntegrityError as error:
            constraint = _violated_constraint(error)
            if constraint == _USERNAME_UNIQUE_CONSTRAINT:
                return False
            if constraint != _LINK_PRIMARY_KEY_CONSTRAINT:
                raise LastFmLinkIntegrityError(constraint or "unknown") from None
            # Carrera con `start`: otro `complete` vinculó mientras este pendiente nacía. El usuario ya
            # está vinculado; se cierra el pendiente y se descarta la `sk` nueva (sólo se sustituye
            # `auth_error`).
            await self._connection.execute(_DELETE_PENDING, {"user_id": self._user_id})
            return True
        if discarded is not None:
            # Después del savepoint: si el INSERT falla, no se ha descartado nada que contar.
            logger.info(
                "lastfm.relink.account_changed user=%s dropped=%d deleted=%d loves_queued=%d loves_sent=%d",
                self._user_id,
                *discarded,
            )
        # La fila de disponibilidad puede no existir (el descarte por cambio de cuenta la borra y el barrido la
        # recrea después); entonces este UPDATE no toca nada y la crea el barrido ya vencida. Si existe, sin
        # adelantarla la primera evaluación con señales esperaría al siguiente barrido.
        await self._connection.execute(_EVALUATE_READINESS_NOW, {"user_id": self._user_id})
        await self._connection.execute(_DELETE_PENDING, {"user_id": self._user_id})
        await self._audit(linked_entry)
        return True

    async def _discard_data_of_previous_account(
        self, new_username_key: str
    ) -> tuple[int, int, int, int] | None:
        """Con el vínculo bloqueado, si era de otra cuenta, descarta lo suyo; con la misma, no toca nada.

        Sólo un vínculo en `auth_error` se sustituye; sin fila no hay nada que comparar.
        Devuelve los recuentos de lo descartado, o `None` si no se tocó nada.
        """
        previous = (
            await self._connection.execute(_LOCK_LINK_FOR_RELINK, {"user_id": self._user_id})
        ).mappings().first()
        if previous is None or previous["status"] != LastFmLinkStatus.AUTH_ERROR.value:
            return None
        if previous["lastfm_username_key"] == new_username_key:
            return None
        params = {"user_id": self._user_id}
        dropped = await self._connection.execute(_DROP_UNDELIVERED_SCROBBLES, params)
        deleted = await self._connection.execute(_DELETE_DELIVERED_SCROBBLES, params)
        loves_queued = await self._connection.execute(_DELETE_LOVE_QUEUE, params)
        loves_sent = await self._connection.execute(_DELETE_LOVE_SENT, params)
        # Quedará vinculado sin fila de readiness: lo publicado pasa a `insufficient_signals`.
        purged = await purge_and_publish(
            self._connection, self._user_id, PUBLISHED_AFTER_PURGE_LINKED, always_notify=False
        )
        await delete_generated_data(self._connection, self._user_id)
        await purge_loved_data(self._connection, self._user_id)
        logger.info(
            "lastfm.relink.signals_deleted user=%s signals=%d syncs=%d",
            self._user_id,
            purged.signals,
            purged.syncs,
        )
        return dropped.rowcount, deleted.rowcount, loves_queued.rowcount, loves_sent.rowcount

    async def fail(self, outcome: LastFmPendingOutcome) -> None:
        """El pendiente queda con el motivo y sin rastro del token."""
        await self._connection.execute(
            _FAIL_PENDING, {"user_id": self._user_id, "outcome": outcome.value}
        )
        actor = await load_audit_actor(
            self._connection, user_id=self._user_id, session_id=self._session_id
        )
        await audit_store.record(self._connection, link_failed_entry(actor, outcome))

    async def postpone(self, seconds: float) -> None:
        await self._connection.execute(
            _POSTPONE_PENDING, {"user_id": self._user_id, "seconds": seconds}
        )

    async def _audit(self, build_entry) -> None:  # noqa: ANN001 - uno de los constructores de lastfm_audit
        actor = await load_audit_actor(
            self._connection, user_id=self._user_id, session_id=self._session_id
        )
        await audit_store.record(self._connection, build_entry(actor))


async def _take_personalization_locks(connection: AsyncConnection, user_id: uuid.UUID) -> None:
    """Claves 17 (compartida) y 16 del usuario, antes de cualquier fila del vínculo o del pendiente.

    Quien rehace o descarta lo generado de un usuario comparte orden con el borrado de la cuenta y con el
    worker. Si vencen, sale `PersonalizationLockTimeoutError`, que es un `DatabaseUnavailableError` (503 en las rutas).
    """
    await acquire_personalization_instance_gate(connection, exclusive=False)
    await acquire_personalization_user_lock(connection, user_id)


@dataclass(frozen=True, slots=True)
class LastFmPurgeResult:
    """Lo que borró `purge_lastfm_user_data`; el camino vivo lo vuelca al registro y decide si audita."""

    outbox: int
    loves_queued: int
    loves_sent: int
    signals: int
    syncs: int
    link_deleted: bool
    pending_deleted: bool


async def purge_lastfm_user_data(
    connection: AsyncConnection, user_id: uuid.UUID, *, purge_user_data: bool
) -> LastFmPurgeResult:
    """LA secuencia de desvincular Last.fm: el orden de estas operaciones esta escrito AQUI y en ningun otro sitio.

    La usan `LastFmLinkStore.unlink` (camino vivo) y `backup.reconciliation_reapply` (reaplicacion de una
    restauracion). Cambiar el orden o anadir un paso es cambiarlo para los dos a la vez.

    Es la purga de DATOS, no todo `unlink`. Lo que queda fuera, porque es de cada llamador y no del estado final:

    * el `FOR UPDATE` del vinculo, la auditoria y el `stage` en el diario son del camino vivo (la reaplicacion corre
      al arrancar sin concurrencia, no audita y ya esta reaplicando una linea del diario que existe);
    * `purge_user_data` lo decide quien llama. El vivo lo pone a `True` solo si habia vinculo; la reaplicacion, siempre,
      aunque la copia no traiga fila de vinculo, porque lo que cuenta es el estado final. Con `False` solo se borran
      el vinculo y el pendiente, que es lo que hacia `unlink` sin vinculo.

    Desvincular no avisa de un estado publicado nuevo: la readiness y los mixes se conservan.
    """
    params = {"user_id": user_id}
    outbox = loves_queued = loves_sent = None
    signals = syncs = 0
    if purge_user_data:
        outbox = await connection.execute(_DELETE_ALL_SCROBBLES, params)
        loves_queued = await connection.execute(_DELETE_LOVE_QUEUE, params)
        loves_sent = await connection.execute(_DELETE_LOVE_SENT, params)
        # Con el vínculo ya bloqueado (en el vivo), y sin pasar por `settings` ni la caché compartida.
        # Se conservan la readiness y los mixes: con historial propio el usuario sigue teniendo recomendaciones.
        purged = await purge_lastfm_signals(connection, user_id)
        signals, syncs = purged.signals, purged.syncs
        await purge_loved_data(connection, user_id)
    link = (await connection.execute(_DELETE_LINK, params)).first()
    pending = await connection.execute(_DELETE_PENDING, params)
    return LastFmPurgeResult(
        outbox=outbox.rowcount if outbox is not None else 0,
        loves_queued=loves_queued.rowcount if loves_queued is not None else 0,
        loves_sent=loves_sent.rowcount if loves_sent is not None else 0,
        signals=signals,
        syncs=syncs,
        link_deleted=link is not None,
        pending_deleted=pending.rowcount > 0,
    )


class LastFmLinkStore:
    def __init__(
        self,
        engine: AsyncEngine,
        retention_days_loader: Callable[[], int] = load_scrobble_terminal_retention_days,
        window_days_loader: Callable[[], int] = load_scrobble_enqueue_window_days,
    ) -> None:
        self._engine = engine
        self._retention_days_loader = retention_days_loader
        self._window_days_loader = window_days_loader

    async def retry_unconfirmed(self, user_id: uuid.UUID) -> RetryRefusal | None:
        """Único camino `unconfirmed -> pending`. `None` si se aplicó, también con 0 filas."""
        params = {"user_id": user_id}
        async with self._engine.begin() as connection:
            status = (await connection.execute(_LOCK_LINK_FOR_RETRY, params)).scalar_one_or_none()
            if status is None:
                # READ COMMITTED: ver `scrobble_enqueue._linked_at_of_user`; un revincular en curso
                # no debe dar un `NOT_LINKED` falso.
                status = (
                    await connection.execute(_LOCK_LINK_FOR_RETRY, params)
                ).scalar_one_or_none()
            if status is None:
                return RetryRefusal.NOT_LINKED
            if status != LastFmLinkStatus.LINKED.value:
                return RetryRefusal.AUTH_ERROR
            window = {**params, "window_days": self._window_days_loader()}
            pause_until = (await connection.execute(_SELECT_PAUSE_UNTIL, params)).scalar()
            await connection.execute(_RETRY_IN_WINDOW, {**window, "pause_until": pause_until})
            await connection.execute(_RETRY_OUT_OF_WINDOW, window)
        return None

    async def request_loved_sync_now(self, user_id: uuid.UUID) -> SyncNowResult:
        """«Sync now»: una transacción; adelanta `loved_incremental`, no toca `loved_full`.

        Con `auth_error` no hay lectura posible, pero se distingue de «sin vínculo»: la tarjeta
        dice `paused` y el cliente debe poder ofrecer volver a vincular.
        """
        params = {"user_id": user_id}
        async with self._engine.begin() as connection:
            status = (await connection.execute(_LOCK_LINK_FOR_RETRY, params)).scalar_one_or_none()
            if status is None:
                return SyncNowResult(SyncNowRefusal.NOT_LINKED)
            if status != LastFmLinkStatus.LINKED.value:
                return SyncNowResult(SyncNowRefusal.AUTH_ERROR)
            # Sin fila no habría nada que bloquear y dos pulsaciones a la vez se aceptarían las dos.
            await connection.execute(_ENSURE_LOVED_SYNC_ROW, params)
            state = (await connection.execute(_SELECT_SYNC_NOW_STATE, params)).first()
            wait_s = sync_now_wait_seconds(state[0], state[1])
            if wait_s > 0:
                return SyncNowResult(SyncNowRefusal.LIMITED, wait_s)
            await connection.execute(_STAMP_SYNC_NOW, params)
            await connection.execute(_ADVANCE_LOVED_INCREMENTAL, params)
        return SyncNowResult(None)

    @staticmethod
    async def _read_loved_sync(
        connection: AsyncConnection, user_id: uuid.UUID, link_status: str, pro_required: bool
    ) -> LovedSyncStatus:
        # La hora es la de la base, la misma con la que la API sella `sync_now_at`.
        now = (await connection.execute(_SELECT_DATABASE_NOW)).scalar_one()
        return await read_loved_sync_status(
            connection, user_id, link_status=link_status, now=now, pro_required=pro_required
        )

    async def load_snapshot(self, user_id: uuid.UUID, *, pro_required: bool = False) -> LinkSnapshot:
        async with self._engine.connect() as connection:
            link = (await connection.execute(_SELECT_LINK, {"user_id": user_id})).mappings().first()
            pending = (
                await connection.execute(_SELECT_PENDING, {"user_id": user_id})
            ).mappings().first()
            counts = (
                None
                if link is None
                else (
                    await connection.execute(
                        _COUNT_SCROBBLING,
                        {"user_id": user_id, "retention_days": self._retention_days_loader()},
                    )
                ).one()
            )
            readiness = (
                await connection.execute(_SELECT_PUBLISHED_READINESS, {"user_id": user_id})
            ).mappings().first()
            loved_sync = (
                None
                if link is None
                else await self._read_loved_sync(connection, user_id, link["status"], pro_required)
            )
        return LinkSnapshot(
            loved_sync=loved_sync,
            readiness=None
            if readiness is None
            else PublishedReadiness(
                readiness["published_state"], readiness["reason_code"], readiness["evaluated_at"]
            ),
            scrobbling=None
            if counts is None
            else ScrobblingCounts(counts.unconfirmed, counts.discarded, counts.undelivered),
            link=None
            if link is None
            else LinkRow(link["lastfm_username"], link["linked_at"], LastFmLinkStatus(link["status"])),
            pending=None
            if pending is None
            else PendingRow(
                outcome=None
                if pending["outcome"] is None
                else LastFmPendingOutcome(pending["outcome"]),
                expires_at=pending["expires_at"],
                is_live=bool(pending["is_live"]),
                token_ciphertext=pending["token_ciphertext"],
                token_key_version=pending["token_key_version"],
            ),
        )

    async def replace_pending(
        self, user_id: uuid.UUID, token_hash: bytes, token_ciphertext: bytes, key_version: int
    ) -> bool:
        """Sustituye el pendiente o fallo anterior. `False` si el vínculo ya está en `linked`."""
        async with self._engine.begin() as connection:
            result = await connection.execute(
                _REPLACE_PENDING,
                {
                    "user_id": user_id,
                    "token_hash": token_hash,
                    "token_ciphertext": token_ciphertext,
                    "key_version": key_version,
                    "ttl": PENDING_TTL_SECONDS,
                },
            )
            return result.first() is not None

    async def find_live_pending_user(self, token_hash: bytes) -> uuid.UUID | None:
        """Dueño del pendiente vivo cuyo token tiene ese hash, o `None`."""
        async with self._engine.connect() as connection:
            row = (
                await connection.execute(
                    _LIVE_PENDING_USER_BY_TOKEN_HASH, {"token_hash": token_hash}
                )
            ).first()
        return None if row is None else row[0]

    async def due_pending_users(self, limit: int) -> list[uuid.UUID]:
        """Dueños de pendientes vivos cuyo siguiente sondeo ya toca, el más atrasado primero."""
        async with self._engine.connect() as connection:
            rows = await connection.execute(_DUE_PENDING_USERS, {"limit": limit})
            return [row[0] for row in rows]

    async def expire_overdue(self) -> list[uuid.UUID]:
        """Cierra con `expired` los pendientes vivos vencidos y audita cada uno. Devuelve sus dueños."""
        async with self._engine.begin() as connection:
            owners = [row[0] for row in await connection.execute(_EXPIRE_OVERDUE)]
            for user_id in owners:
                actor = await load_audit_actor(connection, user_id=user_id, session_id=None)
                await audit_store.record(
                    connection, link_failed_entry(actor, LastFmPendingOutcome.EXPIRED)
                )
        return owners

    async def purge_finished_before(self, cutoff: datetime) -> int:
        """Borra los pendientes terminados antes de `cutoff`. Devuelve cuántos."""
        async with self._engine.begin() as connection:
            result = await connection.execute(_PURGE_FINISHED, {"cutoff": cutoff})
            return result.rowcount

    async def delete_pending(self, user_id: uuid.UUID) -> bool:
        """Borra el pendiente. `False` si no había nada que borrar."""
        async with self._engine.begin() as connection:
            result = await connection.execute(_DELETE_PENDING, {"user_id": user_id})
            return result.rowcount > 0

    async def unlink(self, user_id: uuid.UUID, session_id: uuid.UUID | None) -> bool:
        """Borra vínculo (con su `sk`), pendiente y los datos de scrobbling del usuario.

        Con el vínculo bloqueado `FOR UPDATE` para serializar con el `FOR SHARE` de encolar.
        Sólo audita si había vínculo. `False` si no había nada.
        """
        params = {"user_id": user_id}
        async with self._engine.begin() as connection:
            await _take_personalization_locks(connection, user_id)
            locked = (await connection.execute(_LOCK_LINK_FOR_RELINK, params)).first()
            undelivered = 0
            if locked is not None:
                undelivered = (await connection.execute(_COUNT_UNDELIVERED_SCROBBLES, params)).scalar_one()
            purge = await purge_lastfm_user_data(connection, user_id, purge_user_data=locked is not None)
            if locked is not None:
                logger.info(
                    "lastfm.unlink.data_deleted user=%s undelivered=%d outbox=%d loves_queued=%d loves_sent=%d",
                    user_id,
                    undelivered,
                    purge.outbox,
                    purge.loves_queued,
                    purge.loves_sent,
                )
                logger.info(
                    "lastfm.unlink.signals_deleted user=%s signals=%d syncs=%d",
                    user_id,
                    purge.signals,
                    purge.syncs,
                )
            if purge.link_deleted:
                actor = await load_audit_actor(connection, user_id=user_id, session_id=session_id)
                await audit_store.record(connection, unlinked_entry(actor))
                # Lo último que bloquea la transacción. Sin esta línea una desvinculación posterior a
                # una copia no se reaplicaría al restaurar: el lector existe, el escritor era este.
                await stage(
                    connection,
                    EXTERNAL_ACCOUNT_UNLINKED_KIND,
                    {"provider": JOURNAL_PROVIDER},
                    user_id=user_id,
                )
            return purge.link_deleted or purge.pending_deleted

    @asynccontextmanager
    async def attend_pending(
        self, user_id: uuid.UUID, session_id: uuid.UUID | None
    ) -> AsyncIterator[PendingTurn]:
        """Atiende el pendiente: mira si hay uno vivo y lo bloquea.

        La transacción dura lo que dure el cuerpo del `async with`."""
        async with self._engine.begin() as connection:
            await connection.execute(
                _RAISE_IDLE_TIMEOUT, {"timeout_ms": _TURN_IDLE_IN_TRANSACTION_TIMEOUT_MS}
            )
            if (await connection.execute(_LIVE_PENDING, {"user_id": user_id})).first() is None:
                yield PendingTurn(connection, user_id, session_id, AttendStatus.NO_PENDING)
                return
            locked = (
                await connection.execute(_LOCK_LIVE_PENDING, {"user_id": user_id})
            ).mappings().first()
            if locked is None:
                yield PendingTurn(connection, user_id, session_id, AttendStatus.BUSY)
                return
            yield PendingTurn(
                connection,
                user_id,
                session_id,
                AttendStatus.LOCKED,
                locked["token_ciphertext"],
                locked["token_key_version"],
                locked["age_seconds"],
            )
