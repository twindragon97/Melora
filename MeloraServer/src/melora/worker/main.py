"""Bucle principal del worker.

El worker comprueba que su esquema coincide con el del código y corre dos
bucles concurrentes hasta recibir una señal de apagado ordenado:

- El bucle de latido/mantenimiento (`run_idle_loop`): late en el log y
  ejecuta la purga por retención de la auditoría, que corre
  aquí y no en `api` porque `audit_purge_expired_batch` está concedida solo a
  `melora_worker`.
- El bucle de adquisición (`AcquisitionWorker.run_forever`):
  reclama, descarga y publica jobs de la cola, con su reaper de leases
  vencidos corriendo dentro.

Los dos comparten el mismo `stop_event` y el mismo `engine`, pero son
independientes entre sí: ninguno espera al otro para avanzar.
"""

from __future__ import annotations

import asyncio
import functools
import logging
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as installed_version
import signal
import time
from collections.abc import Awaitable, Callable
from datetime import timedelta

import httpx
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.acquisition.worker import AcquisitionWorker
from melora.audit.retention import PurgeResult, purge_expired_entries
from melora.data.connection_failure import (
    DATABASE_STARTUP_ERRORS,
    RoleCredential,
    raise_classified_connection_failure,
)
from melora.data.engine import create_worker_engine
from melora.data.schema_version import code_head_revision, database_schema_version
from melora.lastfm.cache_usage_store import PostgresCacheUsageStore
from melora.lastfm.gate import LastFmGate
from melora.lastfm.gate_store import PostgresPacerStore, build_gate
from melora.lastfm.pacer import LastFmPacer
from melora.lastfm.link_service import LastFmLinkService
from melora.lastfm.link_notify import build_link_announcer
from melora.lastfm.scrobbling_notify import build_scrobbling_announcer
from melora.lastfm.link_store import LastFmLinkStore
from melora.lastfm.love_queue_store import LoveQueueStore
from melora.lastfm.loved_sync_notify import notify_loved_sync_changed
from melora.lastfm.loved_duration_demand import LovedDurationDemandStore, wanted_durations_with_loved
from melora.lastfm.scrobble_outbox_store import ScrobbleOutboxStore
from melora.lastfm.artist_graph_store import PostgresArtistGraphStore
from melora.lastfm.readiness_store import PostgresReadinessEvaluator
from melora.lastfm.signal_purge import PostgresSignalPurger
from melora.lastfm.signal_store import PostgresSignalStore
from melora.lastfm.signal_turn_store import SignalTurnStore
from melora.lastfm.tag_cache_store import PostgresTagCacheStore
from melora.lastfm.track_duration_store import PostgresTrackDurationStore
from melora.personalization.candidate_memory_store import PostgresCandidateMemoryStore
from melora.personalization.duration_demand import discovery_pool_for, wanted_durations_for
from melora.personalization.radio_graph_demand import radio_graph_for
from melora.personalization.tag_demand import wanted_tags_for
from melora.personalization.generation_snapshot_store import PostgresGenerationSnapshotStore
from melora.personalization.generation_state_store import PostgresGenerationStateStore
from melora.personalization.profile_store import PostgresProfileStore
from melora.platform.config import (
    DB_WORKER_USER_ENV,
    WORKER_PASSWORD_ENV,
    Settings,
    load_acquisition_settings,
    load_lastfm_credentials,
    load_musicbrainz_contact,
    load_public_url,
    load_scrobble_enqueue_window_days,
    load_scrobble_max_attempts,
    load_scrobble_terminal_retention_days,
    load_pacer_settings,
    load_scrobble_worker_interval_seconds,
    load_signal_calls_per_turn,
    load_signal_idle_seconds,
    load_worker_settings,
    security_journal_directory,
)
from melora.platform.errors import SchemaMismatchError
from melora.platform.keyring import lazy_keyring
from melora.providers.lastfm_client import LastFmClient, build_lastfm_http_client
from melora.providers.musicbrainz import MusicBrainzAdapter
from melora.worker.generation_loop import build_generation_loop_parts, run_generation_loop
from melora.worker.cache_usage import run_cache_usage_loop
from melora.worker.lastfm_link_poll import LinkPoller, run_link_poll_loop
from melora.worker.invitation_purge import purge_old_terminal_invitations, run_invitation_purge_loop
from melora.worker.readiness_sweep import ReadinessSweep, run_readiness_sweep_loop
from melora.worker.restore_gate_wait import wait_for_open_restore_gate
from melora.worker.scrobble_purge import ScrobblePurger, run_scrobble_purge_loop
from melora.worker.scrobble_sender import ScrobbleSender, run_scrobble_sender_loop
from melora.worker.signal_reader import SignalReader
from melora.providers.youtube_music_audio import YouTubeMusicAudioSource
from melora.platform.service_pacer import ServicePacer
from melora.worker.listenbrainz_loop import (
    build_listenbrainz_http_client,
    build_listenbrainz_turn,
    run_listenbrainz_loop,
)
from melora.worker.musicbrainz_resolution import resolve_next_lookup, run_musicbrainz_loop
from melora.worker.ytdlp_update import YTDLP_UPDATE_INTERVAL_SECONDS, make_update_pass, run_update_loop

logger = logging.getLogger(__name__)


async def check_schema_or_raise(settings: Settings) -> None:
    """Compara la versión de esquema de la base con la cabeza del código.

    Falla ruidosamente si no coinciden o si la base todavía no está
    migrada: el worker nunca opera contra un esquema desconocido.
    """
    expected = code_head_revision()
    try:
        actual = await database_schema_version(settings)
    except DATABASE_STARTUP_ERRORS as exc:
        raise_classified_connection_failure(
            exc,
            roles=(RoleCredential(settings.db_worker.user, DB_WORKER_USER_ENV, WORKER_PASSWORD_ENV),),
            database_name=settings.db_name,
        )

    if actual != expected:
        raise SchemaMismatchError(
            "Esquema de base de datos desalineado: el código espera la "
            f"revisión {expected!r}, la base de datos tiene {actual!r}. "
            "El worker no arranca contra un esquema desconocido."
        )
    logger.info("Esquema verificado: %s", actual)


def _register_shutdown_handlers(loop: asyncio.AbstractEventLoop, stop_event: asyncio.Event) -> None:
    """Registra SIGINT/SIGTERM para un apagado ordenado.

    `loop.add_signal_handler` no está soportado en el bucle de eventos de
    Windows (el despliegue nativo en Windows no está soportado,
    solo en contenedor); en ese caso se usa `signal.signal` como
    alternativa para poder seguir probando `melora worker` localmente.

    Con el alternativo, `stop_event.set()` se llama desde el manejador de la
    señal, pero el bucle de `run()` sigue dormido en `asyncio.wait_for` hasta
    que ese `wait_for` se reevalúa: el apagado puede tardar hasta
    `worker_heartbeat_interval_seconds`, no colgarse. Es un retraso, no un
    cuelgue, y solo afecta a la ejecución nativa en Windows, que no se
    soporta como forma de despliegue.
    """
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            signal.signal(sig, lambda *_args: stop_event.set())


async def _run_purge_without_dying(purge: Callable[[], Awaitable[PurgeResult]]) -> None:
    """Ejecuta una purga y, si falla, lo registra y deja vivo al worker.

    Un mantenimiento roto no puede tumbar al proceso: un worker caído deja de
    hacer también todo lo que se le encargue después. Pero tampoco se traga en
    silencio: se registra en `ERROR` con la traza **en cada intento fallido**,
    no una vez, de modo que una purga que lleva un mes rota se vea en el log
    cada hora. El fallo no se reintenta antes de tiempo: el siguiente intento
    es el del intervalo normal.

    Se captura `Exception`, no `BaseException`: `CancelledError` y las señales
    de salida tienen que seguir propagándose para que el apagado funcione.
    """
    try:
        result = await purge()
    except Exception:
        logger.exception(
            "La purga de retención de la auditoría ha fallado; "
            "se reintentará en el siguiente intervalo"
        )
        return
    if result.deleted_count > 0:
        logger.info("Purga de retención de la auditoría: %d entradas borradas", result.deleted_count)


async def run_idle_loop(
    stop_event: asyncio.Event,
    *,
    heartbeat_interval_seconds: float,
    purge_interval_seconds: float,
    purge: Callable[[], Awaitable[PurgeResult]],
    monotonic: Callable[[], float] = time.monotonic,
) -> None:
    """Late hasta que `stop_event` se activa, purgando cada `purge_interval_seconds`.

    La purga se comprueba una vez por latido, no con un temporizador propio:
    así hay una sola espera en el bucle (la de `stop_event`, que es lo que
    mantiene el apagado inmediato) y el intervalo efectivo se redondea al
    múltiplo de latido siguiente, una imprecisión irrelevante para una
    retención medida en años. La primera purga corre en el primer latido, para
    que un worker reiniciado con frecuencia no la posponga indefinidamente.

    `monotonic` se inyecta para poder probar el calendario sin dormir.
    """
    next_purge_at = monotonic()
    while not stop_event.is_set():
        # Late aunque la cola de adquisición corra en su propio bucle,
        # aparte: este latido es sólo el de mantenimiento (purga de
        # auditoría), no un indicador de si hay jobs en curso.
        logger.info("heartbeat: mantenimiento en marcha")

        now = monotonic()
        if now >= next_purge_at:
            await _run_purge_without_dying(purge)
            next_purge_at = now + purge_interval_seconds

        try:
            await asyncio.wait_for(stop_event.wait(), timeout=heartbeat_interval_seconds)
        except TimeoutError:
            pass


_FALLBACK_VERSION = "0"


def _package_version() -> str:
    """Version para el `User-Agent`; un entorno sin el paquete instalado no tumba el worker."""
    try:
        return installed_version("melora-server")
    except PackageNotFoundError:
        return _FALLBACK_VERSION


def _lastfm_poll_loops(
    engine: AsyncEngine,
    stop_event: asyncio.Event,
    http_client: httpx.Client,
    shutdown_hooks: list[Callable[[], None]] | None = None,
    gate: LastFmGate | None = None,
) -> list[Awaitable[None]]:
    """El bucle de sondeo de vinculaciones de Last.fm, o nada sin credenciales.

    Lo que haya que apagar al salir (el ejecutor del servicio) se añade a `shutdown_hooks`.
    """
    credentials = load_lastfm_credentials()
    if credentials is None:
        logger.info("lastfm: sondeo de vinculaciones apagado (sin MELORA_LASTFM_API_KEY/SHARED_SECRET)")
        return []
    public_url = load_public_url()
    store = LastFmLinkStore(engine)
    # El llavero se carga al primer uso y por el mismo camino que `api` (`lazy_keyring`).
    service = LastFmLinkService(
        store,
        lazy_keyring(),
        load_lastfm_credentials,
        load_public_url,
        lambda creds, url: LastFmClient(creds, http_client, url),
        gate=gate,
    )
    if shutdown_hooks is not None:
        shutdown_hooks.append(service.shutdown)
    # Único por worker: sondeo, scrobbles y love comparten el cerrojo y las cubetas.
    pacer = LastFmPacer(PostgresPacerStore(engine), load_pacer_settings())
    poller = LinkPoller(
        store,
        service,
        LastFmClient(credentials, http_client, public_url),
        pacer,
        on_changed=build_link_announcer(engine),
    )
    scrobbling_announcer = build_scrobbling_announcer(engine)
    outbox_store = ScrobbleOutboxStore(engine, on_changed=scrobbling_announcer)
    purger = ScrobblePurger(
        outbox_store,
        window=timedelta(days=load_scrobble_enqueue_window_days()),
        retention=timedelta(days=load_scrobble_terminal_retention_days()),
        love_store=LoveQueueStore(engine),
    )
    purge_loop = run_scrobble_purge_loop(stop_event, run_pass=purger.run_pass)
    if gate is None:
        return [run_link_poll_loop(stop_event, run_turn=poller.run_turn), purge_loop]
    sender = ScrobbleSender(
        ScrobbleOutboxStore(engine, on_changed=scrobbling_announcer),
        gate,
        pacer,
        LastFmClient(credentials, http_client, public_url),
        lazy_keyring(),
        window=timedelta(days=load_scrobble_enqueue_window_days()),
        max_attempts=load_scrobble_max_attempts(),
        idle_seconds=load_scrobble_worker_interval_seconds(),
        on_link_changed=build_link_announcer(engine),
        love_store=LoveQueueStore(engine),
    )
    tag_store = PostgresTagCacheStore(engine)
    cache_usage = PostgresCacheUsageStore(engine)
    # Aquí la clave de Last.fm siempre está configurada: sin credenciales la función ya salió antes
    # (`lastfm_key_configured=True` de los almacenes de abajo).
    signal_reader = SignalReader(
        SignalTurnStore(engine, duration_demand=True),
        PostgresSignalStore(engine),
        gate,
        pacer,
        LastFmClient(credentials, http_client, public_url),
        calls_per_turn=load_signal_calls_per_turn(),
        idle_seconds=load_signal_idle_seconds(),
        graph=PostgresArtistGraphStore(engine),
        readiness=PostgresReadinessEvaluator(engine),
        purger=PostgresSignalPurger(engine),
        on_loved_read=functools.partial(notify_loved_sync_changed, engine),
        duration_demand=functools.partial(
            wanted_durations_with_loved,
            mixes=functools.partial(
                wanted_durations_for,
                state_store=PostgresGenerationStateStore(engine),
                profile_store=PostgresProfileStore(engine),
                snapshot_store=PostgresGenerationSnapshotStore(engine, lastfm_key_configured=True),
                memory_store=PostgresCandidateMemoryStore(engine),
            ),
            loved_store=LovedDurationDemandStore(engine),
        ),
        duration_store=PostgresTrackDurationStore(engine),
        pool_demand=functools.partial(
            discovery_pool_for,
            state_store=PostgresGenerationStateStore(engine),
            profile_store=PostgresProfileStore(engine),
            snapshot_store=PostgresGenerationSnapshotStore(engine, lastfm_key_configured=True),
        ),
        tag_demand=functools.partial(
            wanted_tags_for,
            state_store=PostgresGenerationStateStore(engine),
            profile_store=PostgresProfileStore(engine),
            snapshot_store=PostgresGenerationSnapshotStore(engine, lastfm_key_configured=True),
            memory_store=PostgresCandidateMemoryStore(engine),
            tag_store=tag_store,
        ),
        tag_store=tag_store,
        quota=cache_usage,
        radio_demand=functools.partial(
            radio_graph_for,
            state_store=PostgresGenerationStateStore(engine),
            profile_store=PostgresProfileStore(engine),
            snapshot_store=PostgresGenerationSnapshotStore(engine, lastfm_key_configured=True),
        ),
    )
    return [
        run_link_poll_loop(stop_event, run_turn=poller.run_turn),
        run_scrobble_sender_loop(stop_event, run_turn=sender.run_turn, idle_seconds=sender.idle_seconds),
        # Mismo bucle genérico: turnos seguidos mientras haya peticiones y pausa cuando no.
        run_scrobble_sender_loop(stop_event, run_turn=signal_reader.run_turn, idle_seconds=signal_reader.idle_seconds),
        purge_loop,
        run_cache_usage_loop(stop_event, run_pass=cache_usage.run_pass),
    ]


async def run(settings: Settings) -> None:
    """Comprueba el esquema y corre los dos bucles (latido/purga y
    adquisición) hasta el apagado.
    """
    await check_schema_or_raise(settings)

    # Todos los ajustes se leen antes de crear el motor: un contacto invalido falla
    # aqui, con el error de configuracion, y no tras "Worker listo".
    musicbrainz_contact = load_musicbrainz_contact()
    acquisition_settings = load_acquisition_settings()
    worker_settings = load_worker_settings()

    stop_event = asyncio.Event()
    _register_shutdown_handlers(asyncio.get_running_loop(), stop_event)

    engine = create_worker_engine(settings)
    # Antes de construir nada que pueda trabajar: con la compuerta cerrada el worker no arranca
    # ni la cola, ni el scheduler, ni las purgas.
    try:
        gate_opened = await wait_for_open_restore_gate(
            engine, stop_event, instance_directory=security_journal_directory()
        )
    except BaseException:
        await engine.dispose()
        raise
    if not gate_opened:
        await engine.dispose()
        logger.info("Apagado durante la espera de la compuerta de restauracion")
        return
    acquisition_worker = AcquisitionWorker(
        engine=engine,
        audio_source=YouTubeMusicAudioSource(
            preferred_source_format=acquisition_settings.preferred_source_format
        ),
        # `load_worker_settings()` lee `heartbeat_interval_seconds` de
        # `WorkerSettings` (renovación del *lease* de un job).
        # No confundir con `settings.worker_heartbeat_interval_seconds` de
        # abajo (el latido de *log* de `run_idle_loop`) -- nombres
        # parecidos, ajustes y propósitos distintos.
        settings=worker_settings,
    )
    logger.info("Worker listo: late, purga la auditoría y procesa la cola de adquisición")
    musicbrainz_client = httpx.AsyncClient()
    musicbrainz = MusicBrainzAdapter(
        client=musicbrainz_client,
        contact=musicbrainz_contact,
        version=_package_version() if musicbrainz_contact is not None else _FALLBACK_VERSION,
    )
    # MusicBrainz limita por IP: la resolucion de canales y el lector de ListenBrainz comparten este limitador.
    musicbrainz_pacer = ServicePacer()
    listenbrainz_http_client = build_listenbrainz_http_client()
    listenbrainz_turn = build_listenbrainz_turn(
        engine, listenbrainz_http_client, musicbrainz_pacer=musicbrainz_pacer, version=_package_version()
    )
    lastfm_http_client = build_lastfm_http_client()
    lastfm_shutdown_hooks: list[Callable[[], None]] = []
    lastfm_gate = build_gate(engine)
    try:
        await lastfm_gate.clear_startup_stops()
    except Exception as error:
        logger.error("lastfm.gate.startup_clear_failed (%s)", type(error).__name__)
    lastfm_poll_loops = _lastfm_poll_loops(
        engine, stop_event, lastfm_http_client, lastfm_shutdown_hooks, lastfm_gate
    )
    generation_runner, generation_state_store = build_generation_loop_parts(engine)
    try:
        await asyncio.gather(
            *lastfm_poll_loops,
            run_generation_loop(
                stop_event,
                run_turn=generation_runner.run_once,
                bootstrap=generation_state_store.bootstrap_missing_states,
                promote=generation_state_store.promote_due_regenerations,
            ),
            run_idle_loop(
                stop_event,
                heartbeat_interval_seconds=settings.worker_heartbeat_interval_seconds,
                purge_interval_seconds=settings.audit_purge_interval_seconds,
                purge=functools.partial(purge_expired_entries, engine),
            ),
            acquisition_worker.run_forever(stop_event),
            run_invitation_purge_loop(stop_event, run_pass=functools.partial(purge_old_terminal_invitations, engine)),
            run_update_loop(
                stop_event,
                interval_seconds=YTDLP_UPDATE_INTERVAL_SECONDS,
                update_pass=make_update_pass(engine),
            ),
            run_musicbrainz_loop(
                stop_event,
                is_enabled=musicbrainz_contact is not None,
                run_turn=functools.partial(
                    resolve_next_lookup, engine, musicbrainz, pacer=musicbrainz_pacer
                ),
            ),
            run_listenbrainz_loop(stop_event, run_turn=listenbrainz_turn.run),
            run_readiness_sweep_loop(
                stop_event, run_pass=ReadinessSweep(engine, PostgresReadinessEvaluator(engine)).run_pass
            ),
        )
    finally:
        for shutdown_hook in lastfm_shutdown_hooks:
            shutdown_hook()
        lastfm_http_client.close()
        await listenbrainz_http_client.aclose()
        await musicbrainz_client.aclose()
        await engine.dispose()
        logger.info("Apagado ordenado completo")
