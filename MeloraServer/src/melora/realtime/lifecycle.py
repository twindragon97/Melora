"""Arranque y parada de la escucha de avisos en el `lifespan` de la API (M19 S6b).

Dos tareas, ambas de este proceso:

- el `RealtimeListener` (S6a), que alimenta la `ProgressCache`;
- un sondeo periódico de `pg_notification_queue_usage()`, **sólo a registros**:
  nunca en `/healthz` ni en rutas sin autenticar (RA-L3), porque la ocupación de
  la cola de avisos es información de infraestructura.

Si la base no está al arrancar, el listener reintenta solo; el arranque de la
API no depende de ella.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from dataclasses import dataclass
from typing import Awaitable, Callable

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.acquisition.admin_queue import AdminQueueReader
from melora.acquisition.admin_queue_account import AdminAccountQueueReader
from melora.acquisition.admin_queue_account_event import AdminAccountEventReader
from melora.platform.config import Settings
from melora.realtime.hub import DownloadsReader, HubRegistry
from melora.media.artwork_interest import ArtworkInterest
from melora.realtime.admin_account_interest import AdminAccountInterest
from melora.realtime.admin_queue_interest import AdminQueueInterest
from melora.media.artwork_refs import ArtworkRefs
from melora.lastfm.link_service import personalization_of
from melora.lastfm.link_store import PublishedReadiness
from melora.lastfm.loved_sync_status_reader import read_loved_sync_status
from melora.lastfm.personalization_notify import SCOPE_ALL
from melora.library import playlist_import_store
from melora.identity.account_events_notify import EVENT_SESSION_REVOKED
from melora.realtime.stream_registry import StreamRegistry
from melora.realtime.listener import (
    AccountEvent,
    AccountLinkChange,
    ImportChange,
    LovedSyncChange,
    MixInvalidation,
    PersonalizationChange,
    ProgressNotice,
    RealtimeListener,
    connect_with_app_role,
)
from melora.realtime.progress_cache import ProgressCache

logger = logging.getLogger(__name__)

QUEUE_USAGE_INTERVAL_SECONDS = 60.0
# Por encima de esta fracción de la cola, algo no la está vaciando (típicamente
# una conexión que escucha con una transacción abierta) y conviene avisar.
QUEUE_USAGE_WARNING_FRACTION = 0.5

_LISTENER_TASK_NAME = "realtime-listener"
_QUEUE_MONITOR_TASK_NAME = "realtime-queue-monitor"


@dataclass(frozen=True)
class RealtimeRuntime:
    """Lo que `create_app` deja en `app.state.realtime` para que el `lifespan`
    lo arranque y para que S7a (caché) y S8 (hub) lo encuentren."""

    enabled: bool
    progress_cache: ProgressCache
    listener: RealtimeListener
    read_queue_usage: Callable[[], Awaitable[float]]
    #: Interés por sesión en carátulas (S11b): lo anotan las respuestas, lo consume el hub.
    artwork_interest: ArtworkInterest
    #: Interés de admin en la cola de descargas (M24c-1b): lo anota la ruta, lo consume el hub.
    admin_queue_interest: AdminQueueInterest
    #: Interés de admin en una cuenta de la cola (M24c-4 S5b).
    admin_account_interest: AdminAccountInterest
    #: Hubs por usuario (S8b). `None` cuando quien construye no aporta lector.
    hubs: HubRegistry | None = None


def deliver_and_close_account_streams(
    event: AccountEvent, hubs: HubRegistry, streams: StreamRegistry | None
) -> None:
    """Entrega el cambio de cuenta a los streams del usuario y cierra los afectados al momento (B4).

    - `status_changed` y `permissions_changed`: se cierran todos los streams del usuario (el cliente
      reabre y la base decide; ADR-0009 §3).
    - `session.revoked`: se entrega a todos (otros dispositivos refrescan sus sesiones) y sólo se
      cierran los de esa sesión.
    La entrega es previa al cierre pero el cierre no la espera: la trama final `reauthorize_required`
    es la que obliga al cliente a releer. La revalidación de 30 s sigue de red de seguridad.
    """
    hubs.notify_account_event(event)
    if streams is None:
        return
    if event.type == EVENT_SESSION_REVOKED and event.session_id is not None:
        streams.close_session_streams(event.user_id, event.session_id)
    else:
        streams.close_user_streams(event.user_id)


def build_realtime_runtime(
    *,
    settings: Settings,
    engine: AsyncEngine,
    enabled: bool,
    build_reader: Callable[[ProgressCache], DownloadsReader] | None = None,
    stream_registry: StreamRegistry | None = None,
) -> RealtimeRuntime:
    """`build_reader` recibe la caché de progreso y devuelve el lector de las
    descargas del hub. Lo aporta `create_app` para que `realtime/` no importe
    `interfaces/`."""
    progress_cache = ProgressCache()
    artwork_interest = ArtworkInterest()
    admin_queue_interest = AdminQueueInterest()
    admin_account_interest = AdminAccountInterest()
    hubs = (
        None
        if build_reader is None
        else HubRegistry(
            reader=build_reader(progress_cache),
            interest=artwork_interest,
            admin_queue_interest=admin_queue_interest,
            admin_account_interest=admin_account_interest,
            admin_queue_read=AdminQueueReader(engine).read,
            admin_account_read=AdminAccountEventReader(
                AdminAccountQueueReader(engine), ArtworkRefs(engine), progress_cache
            ).read,
        )
    )

    def on_progress(notice: ProgressNotice) -> None:
        # Un aviso que la caché rechaza (repetido, atrasado, salto inventado)
        # tampoco llega a los hubs.
        if progress_cache.update(notice) and hubs is not None:
            hubs.notify_progress(notice)

    def on_downloads_changed() -> None:
        if hubs is not None:
            hubs.notify_downloads_changed()

    def on_reconnect() -> None:
        # Se pudieron perder avisos: se comparan las versiones (agrupado, una
        # consulta) en vez de relecturas completas de todos los hubs. Los de
        # progreso sólo adelantan, la caché nunca decide.
        logger.debug("Escucha restablecida")
        if hubs is not None:
            hubs.notify_downloads_changed()
            # Pausa y freno no suben la versión: `notify_downloads_changed` no los recuperaría.
            hubs.mark_scheduler_state_dirty()
            # Los avisos de mixes no tienen versión que comparar: se pide releerlo todo (DM-24).
            hubs.notify_all_personalization_invalidated()
            hubs.notify_all_lastfm_reread()

    def on_listening() -> None:
        # Los avisos `permissions_changed` se pierden mientras no hay LISTEN:
        # con el listener caído (reconexión) y también antes del primer LISTEN,
        # cuando la API ya sirve y `on_reconnect` no se llama. No se pueden
        # reconstruir; el cliente rehace su anotación con el GET (≤ 30 s).
        admin_queue_interest.clear()
        admin_account_interest.clear()

    async def read_queue_usage() -> float:
        async with engine.connect() as connection:
            result = await connection.execute(text("SELECT pg_notification_queue_usage()"))
            return float(result.scalar_one())

    async def read_imports(pairs: list[tuple[uuid.UUID, uuid.UUID]]) -> list[ImportChange]:
        async with engine.connect() as connection:
            rows = await playlist_import_store.read_import_states(connection, pairs)
        return [
            ImportChange(
                user_id=row.user_id,
                import_id=row.import_id,
                playlist_id=row.playlist_id,
                state=row.state,
            )
            for row in rows
        ]

    async def read_account_links(
        notices: list[tuple[uuid.UUID, str]],
    ) -> list[AccountLinkChange]:
        # Un NOTIFY no está autenticado: sólo se entrega a usuarios que existen.
        async with engine.connect() as connection:
            result = await connection.execute(
                text("SELECT id FROM app_user WHERE id = ANY(CAST(:user_ids AS uuid[]))"),
                {"user_ids": [str(user_id) for user_id, _ in notices]},
            )
            existing = {row[0] for row in result}
        return [
            AccountLinkChange(user_id=user_id, state=state)
            for user_id, state in notices
            if user_id in existing
        ]

    async def read_personalization(user_ids: list[uuid.UUID]) -> list[PersonalizationChange]:
        # Un NOTIFY no está autenticado: se entrega lo publicado en la base, no lo que dice el aviso,
        # y sólo a usuarios que existen. Desvincular y la purga borran la fila de readiness antes del
        # aviso, así que sin fila el par se deriva con la misma función que `GET` (`personalization_of`).
        # Un solo SELECT: vínculo y readiness salen de la misma instantánea.
        async with engine.connect() as connection:
            result = await connection.execute(
                text(
                    "SELECT u.id, (l.user_id IS NOT NULL) AS is_linked, "
                    "r.published_state, r.reason_code, r.evaluated_at "
                    "FROM app_user u "
                    "LEFT JOIN lastfm_link l ON l.user_id = u.id "
                    "LEFT JOIN personalization_readiness r ON r.user_id = u.id "
                    "WHERE u.id = ANY(CAST(:user_ids AS uuid[]))"
                ),
                {"user_ids": [str(user_id) for user_id in user_ids]},
            )
            changes: list[PersonalizationChange] = []
            for row in result:
                readiness = (
                    None
                    if row.published_state is None
                    else PublishedReadiness(row.published_state, row.reason_code, row.evaluated_at)
                )
                view = personalization_of(row.is_linked, readiness)
                changes.append(PersonalizationChange(row.id, view.state, view.reason_code))
            return changes

    async def read_mix_invalidations(
        notices: list[tuple[uuid.UUID, str]],
    ) -> list[MixInvalidation]:
        # Un NOTIFY no está autenticado: los ids salen de la base y sólo de usuarios que existen.
        scopes = dict(notices)
        async with engine.connect() as connection:
            result = await connection.execute(
                text(
                    "SELECT u.id, COALESCE(array_agg(m.id ORDER BY m.id) FILTER (WHERE m.id IS NOT NULL), '{}') "
                    "AS mix_ids FROM app_user u LEFT JOIN mix m ON m.user_id = u.id "
                    "WHERE u.id = ANY(CAST(:user_ids AS uuid[])) GROUP BY u.id"
                ),
                {"user_ids": [str(user_id) for user_id in scopes]},
            )
            return [
                MixInvalidation(
                    user_id=row.id,
                    scope=scopes[row.id],
                    mix_ids=() if scopes[row.id] == SCOPE_ALL else tuple(row.mix_ids),
                )
                for row in result
            ]

    async def read_existing_users(user_ids: list[uuid.UUID]) -> list[uuid.UUID]:
        # Un NOTIFY no está autenticado: sólo se entrega a usuarios que existen.
        async with engine.connect() as connection:
            result = await connection.execute(
                text("SELECT id FROM app_user WHERE id = ANY(CAST(:user_ids AS uuid[]))"),
                {"user_ids": [str(user_id) for user_id in user_ids]},
            )
            return [row[0] for row in result]

    async def read_loved_sync(user_ids: list[uuid.UUID]) -> list[LovedSyncChange]:
        # Un NOTIFY no está autenticado (A26): el estado sale de la base, con la misma derivación que
        # el `GET`, y sólo para usuarios que existen y con vínculo vigente (`linked` o `auth_error`).
        changes: list[LovedSyncChange] = []
        async with engine.connect() as connection:
            links = await connection.execute(
                text(
                    "SELECT l.user_id, l.status FROM lastfm_link l JOIN app_user u ON u.id = l.user_id "
                    "WHERE l.user_id = ANY(CAST(:user_ids AS uuid[]))"
                ),
                {"user_ids": [str(user_id) for user_id in user_ids]},
            )
            link_statuses = {row[0]: row[1] for row in links}
            if not link_statuses:
                return changes
            now = (await connection.execute(text("SELECT now()"))).scalar_one()
            for user_id, link_status in link_statuses.items():
                status = await read_loved_sync_status(connection, user_id, link_status=link_status, now=now)
                changes.append(LovedSyncChange(user_id=user_id, state=status.state))
        return changes

    artwork_refs = ArtworkRefs(engine)
    listener = RealtimeListener(
        connect=lambda: connect_with_app_role(settings),
        on_downloads_changed=on_downloads_changed,
        on_progress=on_progress,
        on_reconnect=on_reconnect,
        on_listening=on_listening,
        read_artwork=artwork_refs.resolve_for_artwork_ids,
        read_artwork_aliases=artwork_refs.aliases_of,
        artwork_interest=artwork_interest,
        read_imports=read_imports,
        read_account_links=read_account_links,
        read_personalization=read_personalization,
        read_mix_invalidations=read_mix_invalidations,
        read_existing_users=read_existing_users,
        read_loved_sync=read_loved_sync,
    )
    if hubs is not None:
        listener.set_artwork_sink(hubs.notify_artwork_changes)
        listener.set_import_sink(hubs.notify_import_changes)
        listener.set_account_link_sink(hubs.notify_account_link_changes)
        listener.set_personalization_sink(hubs.notify_personalization_changes)
        listener.set_mix_invalidation_sink(hubs.notify_mix_invalidations)
        listener.set_scrobbling_sink(hubs.notify_scrobbling_changes)
        listener.set_loved_sync_sink(hubs.notify_loved_sync_changes)
        listener.set_scheduler_sink(hubs.notify_scheduler_changed)
        listener.set_account_event_sink(
            lambda event: deliver_and_close_account_streams(event, hubs, stream_registry)
        )
    return RealtimeRuntime(
        artwork_interest=artwork_interest,
        admin_queue_interest=admin_queue_interest,
        admin_account_interest=admin_account_interest,
        enabled=enabled,
        progress_cache=progress_cache,
        listener=listener,
        read_queue_usage=read_queue_usage,
        hubs=hubs,
    )


async def run_queue_usage_monitor(
    read_queue_usage: Callable[[], Awaitable[float]],
    *,
    interval_seconds: float = QUEUE_USAGE_INTERVAL_SECONDS,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> None:
    """Registra la ocupación de la cola de avisos hasta que se cancele.

    Un fallo del sondeo (base caída, permisos) se registra y no afecta a nada.
    """
    while True:
        try:
            usage = await read_queue_usage()
        except Exception as exc:
            logger.warning("No se pudo leer la ocupación de la cola de avisos (%s)", type(exc).__name__)
        else:
            if usage >= QUEUE_USAGE_WARNING_FRACTION:
                logger.warning("La cola de avisos de PostgreSQL está al %.0f %%", usage * 100)
            else:
                logger.info("Cola de avisos de PostgreSQL al %.1f %%", usage * 100)
        await sleep(interval_seconds)


def _log_unexpected_death(task: "asyncio.Task[None]") -> None:
    """Una tarea de escucha sólo debe acabar cancelada; si muere por otra cosa,
    la API queda sorda sin que nada lo diga. Sólo el tipo: el texto puede llevar
    el host o el usuario de la conexión."""
    if task.cancelled():
        return
    exc = task.exception()
    if exc is not None:
        logger.error("La tarea %s murió inesperadamente (%s)", task.get_name(), type(exc).__name__)


def start_realtime(runtime: RealtimeRuntime | None) -> "list[asyncio.Task[None]]":
    if runtime is None or not runtime.enabled:
        return []
    tasks = [
        asyncio.create_task(runtime.listener.run(), name=_LISTENER_TASK_NAME),
        asyncio.create_task(
            run_queue_usage_monitor(runtime.read_queue_usage), name=_QUEUE_MONITOR_TASK_NAME
        ),
    ]
    for task in tasks:
        task.add_done_callback(_log_unexpected_death)
    return tasks


async def stop_realtime(
    tasks: "list[asyncio.Task[None]]", hubs: HubRegistry | None = None
) -> None:
    """Cancela y espera: `run()` cierra su conexión en el `finally` al cancelarse.

    Una tarea que ya murió con otra excepción no debe impedir parar las demás ni
    propagarse al `finally` del lifespan.
    """
    for task in tasks:
        task.cancel()
    for task in tasks:
        try:
            await task
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            logger.error("Error al parar la tarea %s (%s)", task.get_name(), type(exc).__name__)
    if hubs is not None:
        await hubs.shutdown()
