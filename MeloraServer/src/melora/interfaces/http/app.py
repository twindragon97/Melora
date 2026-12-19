"""Fábrica de la aplicación FastAPI.

Los routers son `/healthz`, el handshake público `GET /api/v1/server`,
`POST /api/v1/auth/login`, `POST /api/v1/auth/refresh`,
`POST /api/v1/auth/logout`, `GET /api/v1/me/sessions`,
`DELETE /api/v1/me/sessions/{session_id}` y `POST /api/v1/me/sessions/revoke`,
los de navegación de catálogo
(`GET /api/v1/artists`, `GET /api/v1/artists/{artist_id}`, `routes/catalog.py`;
el álbum, `GET /api/v1/albums/{ref}`, está en `routes/albums.py`),
`GET /api/v1/admin/audit` (`routes/admin_audit.py`), la primera ruta que exige
un permiso real (`audit.read`), `POST /api/v1/auth/reauth`
(`routes/reauth.py`) y el ajuste de retención de la auditoría
(`routes/admin_settings.py`), la primera operación crítica. Los tres primeros
están en la lista pública cerrada y no exigen sesión; todos los demás sí --
AT-6 (`session_enforcement.py`) falla la build si a alguno se le olvida
`require_session`. AT-1..AT-3 (confinamiento de importaciones) están en
`tests/architecture/`; AT-4 (declaración de capacidad por ruta) y AT-6 se
aplican aquí mismo, al construir la aplicación, además de en sus propias
pruebas.

**Numeración**: esta comprobación es **AT-6**; AT-5 está reservada a otra
prueba de arquitectura distinta ("un caso de uso representativo por módulo
sin cliente HTTP").

La comprobación de AT-4 y la de sesión en `create_app()` son puntuales, no
un invariante permanente del proceso: una
ruta añadida a `app.routes` después de que esta función devuelva no pasa por
aquí, y un middleware que responda directamente a una petición no es una
ruta y queda fuera de su alcance por diseño.
"""

from __future__ import annotations

import asyncio
import functools
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from importlib.metadata import PackageNotFoundError, version as installed_version
from typing import Protocol
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import httpx
from fastapi import FastAPI
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.acquisition.bulk_drainer import BulkDrainer, run_forever
from melora.realtime.lifecycle import build_realtime_runtime, start_realtime, stop_realtime
from melora.acquisition.bulk_service import BulkDownloadService
from melora.acquisition.own_pause import OwnPauseService
from melora.acquisition.queue_rotation import QueueRotationService
from melora.acquisition.service import AcquisitionService
from melora.audit.actor_snapshot import load_audit_actor
from melora.audit.entry import AuditAction, AuditEntry, AuditOutcome, ChangeSummary
from melora.audit.reading import AuditReader
from melora.audit.store import record
from melora.audit.retention_setting import AuditRetentionSetting
from melora.catalog.queries import CatalogStore
from melora.data.engine import create_app_engine
from melora.identity.login import LoginService
from melora.identity.passwords import Argon2PasswordHasher, load_password_hashing_settings
from melora.identity.owner_transfer import OwnerTransferService
from melora.identity.reauth import ReauthService
from melora.identity.refresh import RefreshService
from melora.identity.session_validation import SessionValidator
from melora.identity.sessions import SessionService
from melora.interfaces.http.capability_audit import assert_all_routes_declare_capability
from melora.interfaces.http.client_version_gate import ClientVersionGateMiddleware
from melora.observability.metrics import ApiMetrics, MetricsMiddleware
from melora.observability.refresh import MetricsRefresher, MetricsSources, build_download_job_counter
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.identity.permission_store import PermissionStore
from melora.identity.profile import ProfileReader
from melora.interfaces.http.rate_limit import RateLimitMiddleware, RateLimitRule
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
from melora.interfaces.http.response_headers import ResponseHeadersMiddleware
from melora.interfaces.http.routes.auth import build_auth_router
from melora.identity.user_directory import UserDirectory
from melora.interfaces.http.routes.admin_audit import build_admin_audit_router
from melora.interfaces.http.routes.admin_downloads_queue import build_admin_downloads_queue_router
from melora.interfaces.http.routes.admin_downloads_failed_jobs import build_admin_downloads_failed_jobs_router
from melora.interfaces.http.routes.admin_downloads_job_priority import build_admin_downloads_job_priority_router
from melora.interfaces.http.routes.admin_downloads_settings import build_admin_downloads_settings_router
from melora.acquisition.failed_jobs_retry import FailedJobsRetry
from melora.acquisition.job_priority import JobPriority
from melora.catalog.artist_merge import ArtistMerge
from melora.catalog.duplicate_candidates import DuplicateCandidatesReader
from melora.catalog.duplicate_dismissal import DuplicateDismissal
from melora.catalog.merge_preview import MergePreviewReader
from melora.catalog.merge_registry import MergeRegistryReader
from melora.catalog.merge_undo import MergeUndo
from melora.catalog.track_merge import TrackMerge
from melora.interfaces.http.routes.admin_catalog_duplicates import build_admin_catalog_duplicates_router
from melora.interfaces.http.routes.admin_catalog_merges import build_admin_catalog_merges_router
from melora.acquisition.max_parallel_jobs import MaxParallelJobs
from melora.interfaces.http.routes.admin_users import build_admin_users_router
from melora.acquisition.admin_queue import AdminQueueReader
from melora.acquisition.admin_queue_account import AdminAccountQueueReader
from melora.interfaces.http.routes.admin_downloads_queue_account import (
    build_admin_downloads_queue_account_router,
)
from melora.acquisition.queue_pause import QueuePause
from melora.platform.errors import DatabaseUnavailableError
from melora.interfaces.http.routes.admin_user_status import build_admin_user_status_router
from melora.identity.user_status_change import UserStatusService
from melora.identity.user_account_deletion import UserDeletionService
from melora.interfaces.http.routes.admin_owner_transfer import build_admin_owner_transfer_router
from melora.interfaces.http.routes.admin_user_delete import build_admin_user_delete_router
from melora.identity.user_access_change import UserAccessService
from melora.identity.credential_reset_issue import CredentialResetIssueService
from melora.identity.invitation_create import InvitationCreateService
from melora.identity.invitation_manage import InvitationManageService
from melora.identity.invitation_preview import InvitationPreviewService
from melora.identity.credential_reset_redeem import CredentialResetRedeemService
from melora.identity.invitation_register import InvitationRegisterService
from melora.interfaces.http.routes.auth_credential_reset import build_auth_credential_reset_router
from melora.interfaces.http.routes.auth_register import build_auth_register_router
from melora.interfaces.http.routes.invite_page import (
    INVITE_PAGE_RATE_LIMIT_PER_MINUTE,
    build_invite_page_router,
)
from melora.interfaces.http.routes.reset_page import (
    RESET_PAGE_RATE_LIMIT_PER_MINUTE,
    build_reset_page_router,
)
from melora.interfaces.http.routes.admin_credential_reset import build_admin_credential_reset_router
from melora.interfaces.http.routes.admin_invitations import build_admin_invitations_router
from melora.interfaces.http.routes.invitations_public import (
    PREVIEW_PATH as INVITATION_PREVIEW_PATH,
    PREVIEW_RATE_LIMIT_PER_MINUTE as INVITATION_PREVIEW_RATE_LIMIT_PER_MINUTE,
    build_invitations_public_router,
)
from melora.interfaces.http.routes.admin_user_access import build_admin_user_access_router
from melora.interfaces.http.routes.admin_settings import build_admin_settings_router
from melora.interfaces.http.provider_probes import (
    PRO_PROBE_METHOD,
    PRO_PROBE_PARAMS,
    ProbeOutcome,
    probe_lastfm,
    probe_listenbrainz,
    probe_spotify_import,
    probe_youtube_music,
)
from melora.interfaces.http.provider_status_reader import read_provider_status
from melora.interfaces.http.routes.admin_lastfm_cache import build_admin_lastfm_cache_router
from melora.interfaces.http.routes.admin_provider_test import build_admin_provider_test_router
from melora.interfaces.http.routes.admin_providers import build_admin_providers_router
from melora.backup.backup_pass import run_backup_pass
from melora.interfaces.http.routes.admin_backup import (
    ManualBackupRunner,
    build_admin_backup_router,
    build_backup_status_reader,
    build_last_attempt_reader,
    build_last_good_backup_reader,
)
from melora.interfaces.http.routes.admin_status import build_admin_status_router
from melora.lastfm.cache_usage_reader import read_cache_usage
from melora.identity.password_change import PasswordChangeService
from melora.identity.email_change import EmailChangeService
from melora.identity.avatar_change import AvatarService
from melora.identity.avatar_sweep import AvatarOrphanSweeper
from melora.identity.profile_change import ProfileChangeService
from melora.interfaces.http.routes.me_profile import build_me_profile_router
from melora.interfaces.http.routes.me_email import ME_EMAIL_PATH, build_me_email_router
from melora.interfaces.http.routes.me_password import ME_PASSWORD_PATH, build_me_password_router
from melora.interfaces.http.routes.reauth import build_reauth_router
from melora.interfaces.http.artwork_serving import ArtworkServing
from melora.interfaces.http.routes.albums import build_albums_router
from melora.interfaces.http.routes.catalog import build_catalog_router
from melora.media.artwork_backfill import ArtworkBackfill, ArtworkBackfillQueue, ArtworkBackfillStore
from melora.media.artwork_refs import ArtworkRefs
from melora.media.artwork_store import ArtworkStore
from melora.interfaces.http.routes.library import (
    LIBRARY_PATH,
    LIBRARY_WRITE_BODY_LIMIT_BYTES,
    build_library_router,
)
from melora.interfaces.http.routes.listens import build_listens_router
from melora.interfaces.http.routes.history import build_history_router
from melora.interfaces.http.routes.lastfm_recent import build_lastfm_recent_router
from melora.interfaces.http.routes.mixes import build_mixes_router
from melora.interfaces.http.routes.recommendations import build_recommendations_router
from melora.interfaces.http.routes.playlists import (
    PLAYLIST_WRITE_BODY_LIMIT_BYTES,
    PLAYLISTS_PATH,
    build_playlists_router,
)
from melora.interfaces.http.routes.recently_played import build_recently_played_router
from melora.interfaces.http.routes.recent_searches import build_recent_searches_router
from melora.interfaces.http.routes.search import build_search_router
from melora.interfaces.http.bulk_reader import BulkReader
from melora.interfaces.http.downloads_feed_reader import DownloadsFeedReader
from melora.interfaces.http.routes.bulk_downloads import build_bulk_downloads_router
from melora.interfaces.http.routes.own_pause import build_own_pause_router
from melora.interfaces.http.routes.queue_rotation import build_queue_rotation_router
from melora.interfaces.http.local_track_metadata import load_local_track_metadata
from melora.interfaces.http.routes.downloads import build_downloads_router
from melora.interfaces.http.routes.events import build_events_router
from melora.realtime.restore_state_watch import RestoreStateWatcher
from melora.realtime.stream_registry import StreamRegistry
from melora.interfaces.http.event_stream_liveness import EventStreamLiveness
from melora.interfaces.http.routes.search_result_download import (
    build_search_result_download_router,
)
from melora.interfaces.http.routes.search_result_click import (
    SearchResultClick,
    build_cap_reader,
    build_materializer,
)
from melora.interfaces.http.routes.health import router as health_router
from melora.interfaces.http.routes.refresh import build_refresh_router
from melora.interfaces.http.routes.server import build_server_router
from melora.interfaces.http.routes.server_stats import build_server_stats_router
from melora.matching.service import ResolutionService
from melora.providers.catalog import MusicCatalogProvider
from melora.matching.target_source import MatchTargetSource
from functools import cache

from melora.interfaces.http.album_refresh import AlbumRefreshBudget, AlbumRefresher
from melora.interfaces.http.external_search import ExternalSearchService
from melora.interfaces.http.routes.external_library import build_external_library_router
from melora.interfaces.http.routes.external_pages import build_external_pages_router
from melora.platform.config import (
    load_acquisition_settings,
    load_album_import_daily_cap,
    load_radio_on_demand_daily_max,
    load_album_refresh_hourly_budget,
    load_album_refresh_max_age_days,
    load_artwork_dev_fetch_delay_seconds,
    load_artwork_root,
    load_artwork_storage_limits,
    load_bulk_drain_settings,
    load_external_search_settings,
    load_matching_settings,
    load_realtime_enabled,
    load_restore_watch_enabled,
    load_credential_reset_ttl_hours,
    load_credential_reset_max_failed_attempts,
    load_invitation_max_failed_attempts,
    load_library_write_rate_limit_per_minute,
    load_track_rows_lookup_rate_limit_per_minute,
    load_listen_rate_limit_per_minute,
    load_max_items_per_playlist,
    load_max_playlists_per_user,
    load_playlist_write_rate_limit_per_minute,
    load_listen_window,
    load_max_request_body_bytes,
    load_search_result_daily_cap,
    load_loved_sync_runner_settings,
    load_playlist_import_runner_settings,
    load_spotify_import_max_reading,
    load_spotify_import_max_unfinished,
    load_spotify_import_preview_rate_limit_per_minute,
)
from melora.interfaces.http.request_body_limit import RaisedRouteLimit, RequestBodyLimitMiddleware
from melora.interfaces.http.routes.me_avatar import ME_AVATAR_PATH, build_me_avatar_router
from melora.media.image_decode import AVATAR_MAX_BYTES
from melora.providers.lazy import LazyCatalogProvider
from melora.providers.spotify_import import SpotifyImportProvider
from melora.library.playlist_import_runner import PlaylistImportRunner, run_forever as run_import_runner
from melora.library.playlist_import_service import PlaylistImportService
from melora.interfaces.http.routes.spotify_imports import build_spotify_imports_router
from melora.interfaces.http.external_album_saver import ExternalAlbumSaver
from melora.interfaces.http.spotify_album_link import SpotifyAlbumLinkService
from melora.interfaces.http.spotify_track_link import SpotifyTrackLinkService
from melora.providers.factory import build_catalog_provider
from melora.interfaces.http.routes.matching import build_matching_router
from melora.interfaces.http.routes.me import build_me_router
from melora.interfaces.http.routes.media_artwork import build_media_artwork_router
from melora.media.derivatives import ArtworkDerivatives
from melora.interfaces.http.routes.media_audio import build_media_audio_router
from melora.interfaces.http.routes.media_tickets import build_media_tickets_router
from melora.media.artwork_fetch_store import ArtworkFetchStore
from melora.media.artwork_ingest import ArtworkFetcher, ArtworkThumbnailIngest, BlurhashBatchWriter
from melora.media.artwork_janitor import ArtworkJanitor, ArtworkJanitorStore
from melora.media.artwork_wait import ArtworkWait
from melora.media.artwork_servable import ServableArtworkReader
from melora.media.artwork_ticket_authorizer import ArtworkTicketAuthorizer
from melora.media.image_cpu import ImageCpu
from melora.media.image_fetch import ImageFetcher
from melora.media.image_host_limiter import ImageHostLimiter
from melora.media.audio_ticket_authorizer import AudioTicketAuthorizer
from melora.media.servable_audio import DEFAULT_MEDIA_ROOT, ServableAudioReader
from melora.media.session_liveness import MediaSessionLiveness
from melora.media.artwork_states import ArtworkStates
from melora.media.playable_assets import PlayableAssets
from melora.platform.config import (
    load_lastfm_credentials,
    load_listenbrainz_token,
    load_now_playing_max_threads,
    load_public_url,
)
from melora.platform.service_pacer import ServicePacer
from melora.providers.listenbrainz import ListenBrainzAdapter
from melora.interfaces.http.routes.now_playing import NowPlayingService, build_now_playing_router
from melora.interfaces.http.routes.personalization_settings import build_personalization_settings_router
from melora.interfaces.http.routes.recommendation_providers import (
    build_graph_inputs_reader,
    build_recommendation_providers_router,
)
from melora.lastfm.gate_store import build_gate
from melora.lastfm.love_reconcile import LoveReconciler
from melora.lastfm.loved_case_store import LovedCaseStore
from melora.lastfm.loved_free_stages import LovedFreeStages
from melora.lastfm.loved_item_store import LovedItemStore
from melora.lastfm.loved_like_writer import LovedLikeWriter
from melora.lastfm.loved_pick_follow_up import LovedPickFollowUp
from melora.lastfm.loved_resolver import LovedResolver
from melora.lastfm.loved_sync_notify import notify_loved_sync_changed
from melora.lastfm.loved_sync_runner import LovedSyncRunner, run_forever as run_loved_sync_runner
from melora.personalization.candidate_memory_store import PostgresCandidateMemoryStore
from melora.personalization.duration_access import duration_providers
from melora.personalization.ytm_budget_store import PostgresYtmBudgetStore
from melora.lastfm.link_service import LastFmLinkService, lastfm_server_features
from melora.lastfm.link_notify import build_link_announcer
from melora.lastfm.scrobbling_notify import build_scrobbling_announcer
from melora.lastfm.link_store import LastFmLinkStore
from melora.interfaces.http.routes.lastfm_link import (
    CONFIRM_RATE_LIMIT_PER_MINUTE,
    START_RATE_LIMIT_PER_MINUTE,
    build_lastfm_link_router,
)
from melora.interfaces.http.routes.lastfm_callback import (
    CALLBACK_PATH as LASTFM_CALLBACK_PATH,
    CALLBACK_RATE_LIMIT_PER_MINUTE as LASTFM_CALLBACK_RATE_LIMIT_PER_MINUTE,
    build_lastfm_callback_router,
)
from melora.providers.lastfm_client import (
    Delivery,
    LastFmClient,
    LastFmError,
    LastFmErrorKind,
    build_lastfm_http_client,
)
from melora.platform.keyring import Keyring, lazy_keyring
from melora.platform.config import security_journal_directory
from melora.backup.restore_gate import RestoreGateClosed, evaluate_restore_gate, refusal_message
from melora.platform.security_journal.health import read_journal_health
from melora.backup.database_dump import is_safe_instance_id
from melora.backup.nightly import NightlyResultMemory, backup_instant, run_nightly_backup_loop
from melora.backup.retention import latest_good_backup
from melora.platform.security_journal.startup import (
    default_checkpoint_file,
    flush_and_checkpoint,
    read_mirror_state,
    run_periodic_flush,
)
from melora.platform.security_journal.writer import KindClass, journal_path, preflight
from melora.interfaces.http.routes.sessions import build_sessions_router
from melora.interfaces.http.session_enforcement import assert_all_routes_require_session
from melora.platform.config import (
    Settings,
    load_access_token_settings,
    load_handshake_settings,
    load_refresh_token_settings,
    load_session_lifetime_settings,
    load_session_validation_settings,
    load_settings,
)

# 60/min por IP, tanto para el handshake como para `/healthz`. Cada ruta
# limitada tiene su propia regla; no hay una lista implícita de "todo lo
# público", porque cada una tiene un límite distinto.
#
# El `HEALTHCHECK` del `Dockerfile` sondea `/healthz` cada 10 s (6/min),
# muy por debajo de este límite, y lo hace contra `127.0.0.1` **desde
# dentro del propio contenedor `api`**: ese origen de loopback no lo
# comparte ningún otro contenedor ni cliente externo, que llegan por la
# interfaz de red del contenedor, no por su loopback. No hay colisión de
# contador entre la sonda y tráfico real.
_HANDSHAKE_RATE_LIMIT = RateLimitRule(
    method="GET", path="/api/v1/server", limit_per_minute=60
)
_HEALTHZ_RATE_LIMIT = RateLimitRule(method="GET", path="/healthz", limit_per_minute=60)
# 5/min por IP, bloqueo duro. El límite por cuenta (10/h, retardo
# progresivo) no es un bloqueo y no encaja en `RateLimitMiddleware`
# (ventanas fijas de 60 s, `429` al superarlas): vive en
# `identity/login.py:FailedLoginTracker`, dentro de `LoginService`.
_LOGIN_RATE_LIMIT = RateLimitRule(
    method="POST", path="/api/v1/auth/login", limit_per_minute=5
)
# Como el login, 5/min por IP. Además hay 5/min **por usuario**
# (`routes/reauth.py`): quien ya tiene un token robado puede cambiar de IP, y lo
# que se protege aquí es la contraseña de esa cuenta.
_REAUTH_RATE_LIMIT = RateLimitRule(
    method="POST", path="/api/v1/auth/reauth", limit_per_minute=5
)
_REAUTH_PER_USER_RATE_LIMIT_PER_MINUTE = 5
# Registrar calcula Argon2 en el mismo semáforo que el login. 5/min por IP para toda
# petición (canjeable o no); se suma al cupo 5/h de códigos no canjeables del servicio.
_REGISTER_RATE_LIMIT = RateLimitRule(
    method="POST", path="/api/v1/auth/register", limit_per_minute=5
)
# Canjear un reset calcula Argon2 en el mismo semáforo; 5/min por IP para toda petición. El cupo 5/h
# de códigos no canjeables (mismas constantes que el registro, cubo propio) lo aplica el servicio.
_CREDENTIAL_RESET_REDEEM_RATE_LIMIT = RateLimitRule(
    method="POST", path="/api/v1/auth/credential-reset/redeem", limit_per_minute=5
)
# Cambiar la contraseña verifica la actual con Argon2id, igual que reauth: mismo tope,
# 5/min por IP y 5/min por cuenta (`routes/me_password.py`).
_PASSWORD_CHANGE_RATE_LIMIT = RateLimitRule(
    method="POST", path=ME_PASSWORD_PATH, limit_per_minute=5
)
_PASSWORD_CHANGE_PER_USER_RATE_LIMIT_PER_MINUTE = 5
# Cambiar el email también verifica la actual con Argon2id: mismo tope que la contraseña.
_EMAIL_CHANGE_RATE_LIMIT = RateLimitRule(method="PATCH", path=ME_EMAIL_PATH, limit_per_minute=5)
_EMAIL_CHANGE_PER_USER_RATE_LIMIT_PER_MINUTE = 5
# Cambiar el nombre no hace Argon2 pero audita cada cambio: 10/min por cuenta (como el avatar).
_PROFILE_CHANGE_PER_USER_RATE_LIMIT_PER_MINUTE = 10
# 5 intentos por hora y por IP con códigos de invitación no canjeables.
_REGISTER_UNREDEEMABLE_PER_IP_PER_HOUR = 5
_REGISTER_UNREDEEMABLE_WINDOW_SECONDS = 3600.0
# Subir un avatar decodifica una imagen (CPU, `image_cpu`): 10/min por IP basta de sobra para una
# persona eligiendo foto y frena a quien la use para quemar CPU.
_AVATAR_UPLOAD_RATE_LIMIT = RateLimitRule(method="PUT", path=ME_AVATAR_PATH, limit_per_minute=10)
# Y 10/min por cuenta (elección: igual que la IP; el cuerpo es de hasta 2 MB, no hay Argon2 que justifique 5).
_AVATAR_UPLOAD_PER_USER_RATE_LIMIT_PER_MINUTE = 10
_AVATAR_UPLOAD_BODY_LIMIT = RaisedRouteLimit(
    limit_bytes=AVATAR_MAX_BYTES, code="users.avatar_too_large"
)
# 60/min por IP, **además** del 60/min por sesión que aplica
# `RefreshSessionRateLimiter` dentro de `routes/refresh.py` -- sin este
# segundo contador, cambiar de prefijo en cada petición saltaría el límite
# por sesión libremente.
_REFRESH_RATE_LIMIT = RateLimitRule(
    method="POST", path="/api/v1/auth/refresh", limit_per_minute=60
)
# El callback público de Last.fm, 20/min por IP.
_LASTFM_CALLBACK_RATE_LIMIT = RateLimitRule(
    method="GET", path=LASTFM_CALLBACK_PATH, limit_per_minute=LASTFM_CALLBACK_RATE_LIMIT_PER_MINUTE
)
# La vista previa de una invitación, 10/min por IP.
_INVITATION_PREVIEW_RATE_LIMIT = RateLimitRule(
    method="POST",
    path=INVITATION_PREVIEW_PATH,
    limit_per_minute=INVITATION_PREVIEW_RATE_LIMIT_PER_MINUTE,
)
# 30/min por usuario en las dos operaciones de revocación de
# `/me/sessions`. No se expresa como `RateLimitRule` (esas emparejan método y
# camino *exactos*): `DELETE /api/v1/me/sessions/{session_id}` tiene un
# camino distinto en cada llamada, así que la clave tiene que ser el
# `user_id` del portador, conocido solo tras `require_session`, no la IP de
# conexión. Se aplica dentro de la ruta (`routes/sessions.py`), igual que el
# límite por sesión de `/auth/refresh`. No hay variable `MELORA_*` para él,
# igual que los demás límites de esta tabla (`_LOGIN_RATE_LIMIT`,
# `_REFRESH_RATE_LIMIT`…) tampoco la tienen.
_SESSION_MUTATION_RATE_LIMIT_PER_MINUTE = 30


def _installed_package_version() -> str:
    """Versión para el `User-Agent`; un entorno sin el paquete instalado no tumba el Test."""
    try:
        return installed_version("melora-server")
    except PackageNotFoundError:
        return "0"


def _build_login_service(engine: AsyncEngine, hasher: Argon2PasswordHasher) -> LoginService:
    """Construye el `LoginService` de este proceso. El hasher de Argon2id lo
    comparte con `ReauthService` (mismo semáforo de concurrencia para todo el
    proceso: verificar es tan caro en un sitio como en el otro).

    Comparte `engine` con `_build_session_validator`: las dos hablan con
    las mismas tablas bajo el mismo rol `melora_app`, y un solo motor por
    proceso es lo que hace que `app.state.login_service.aclose()` (patrón ya
    usado por las pruebas) cierre también el motor que usa
    `require_session`, sin que cada prueba tenga que aprenderse un segundo
    `aclose()`.

    También carga `RefreshTokenSettings` y el tope absoluto de sesión -- los
    mismos valores que usa `_build_refresh_service`, para que el primer par
    emitido por el login y el que emite una rotación posterior calculen la
    caducidad de la sesión con la misma fórmula.
    """
    access_token_settings = load_access_token_settings()
    refresh_token_settings = load_refresh_token_settings()
    session_lifetime_settings = load_session_lifetime_settings()
    return LoginService(
        engine=engine,
        hasher=hasher,
        access_token_ttl_seconds=access_token_settings.ttl_seconds,
        refresh_token_settings=refresh_token_settings,
        session_absolute_max_days_remembered=(
            session_lifetime_settings.absolute_max_days_remembered
        ),
    )


def _build_session_validator(engine: AsyncEngine) -> SessionValidator:
    """Construye el `SessionValidator` de este proceso, sobre el
    mismo motor que `_build_login_service` (ver su docstring).
    """
    session_validation_settings = load_session_validation_settings()
    return SessionValidator(
        engine=engine,
        last_seen_throttle_seconds=session_validation_settings.last_seen_throttle_seconds,
    )


def _build_refresh_service(engine: AsyncEngine) -> RefreshService:
    """Construye el `RefreshService` de este proceso, sobre el mismo
    motor que `_build_login_service` y `_build_session_validator`: las tres
    hablan con las mismas tablas bajo el mismo rol `melora_app`.
    """
    access_token_settings = load_access_token_settings()
    refresh_token_settings = load_refresh_token_settings()
    return RefreshService(
        engine=engine,
        access_token_ttl_seconds=access_token_settings.ttl_seconds,
        refresh_token_settings=refresh_token_settings,
    )


def _build_session_service(engine: AsyncEngine) -> SessionService:
    """Construye el `SessionService` de este proceso, sobre el
    mismo motor que los otros tres: las cuatro hablan con las mismas tablas
    bajo el mismo rol `melora_app`.
    """
    return SessionService(engine=engine)


def _start_bulk_drainer(app: FastAPI) -> "asyncio.Task[None] | None":
    """Arranca el bucle del drenador si está activado.

    Vive en el proceso `api`; la clave 9 evita que dos réplicas
    drenen a la vez.
    """
    drainer = getattr(app.state, "bulk_drainer", None)
    settings = getattr(app.state, "bulk_drain_settings", None)
    if drainer is None or settings is None or not settings.enabled:
        return None
    return asyncio.create_task(run_forever(drainer, settings), name="bulk-drainer")


def _start_playlist_import_runner(app: FastAPI) -> "asyncio.Task[None] | None":
    """Arranca el runner de importaciones de playlist si está activado.

    Vive en el proceso `api`; la clave 12 evita que dos réplicas lo ejecuten a la vez.
    """
    runner = getattr(app.state, "playlist_import_runner", None)
    settings = getattr(app.state, "playlist_import_runner_settings", None)
    if runner is None or settings is None or not settings.enabled:
        return None
    return asyncio.create_task(run_import_runner(runner, settings), name="playlist-import-runner")


def _start_loved_sync_runner(app: FastAPI) -> "asyncio.Task[None] | None":
    """Arranca el runner de sincronización de loved si está activado.

    Vive en el proceso `api`; la clave 13 evita que dos réplicas lo ejecuten a la vez.
    """
    runner = getattr(app.state, "loved_sync_runner", None)
    settings = getattr(app.state, "loved_sync_runner_settings", None)
    if runner is None or settings is None or not settings.enabled:
        return None
    return asyncio.create_task(run_loved_sync_runner(runner, settings), name="loved-sync-runner")


async def _stop_bulk_drainer(task: "asyncio.Task[None] | None") -> None:
    await _stop_task(task)


def _start_artwork_backfill(app: FastAPI) -> "asyncio.Task[None] | None":
    """Arranca la resolución perezosa de carátulas."""
    backfill: ArtworkBackfill | None = getattr(app.state, "artwork_backfill", None)
    if backfill is None:
        return None
    return asyncio.create_task(backfill.run_forever(), name="artwork-backfill")


def _start_artwork_janitor(app: FastAPI) -> "asyncio.Task[None] | None":
    """Arranca la limpieza y promoción de carátulas."""
    janitor: ArtworkJanitor | None = getattr(app.state, "artwork_janitor", None)
    if janitor is None:
        return None
    return asyncio.create_task(janitor.run_forever(), name="artwork-janitor")


def _start_avatar_sweeper(app: FastAPI) -> "asyncio.Task[None] | None":
    """Arranca el barrido de avatares huérfanos."""
    sweeper: AvatarOrphanSweeper | None = getattr(app.state, "avatar_sweeper", None)
    if sweeper is None:
        return None
    return asyncio.create_task(sweeper.run_forever(), name="avatar-sweeper")


def _start_security_journal_flush(app: FastAPI) -> "asyncio.Task[None] | None":
    """Arranca el vaciado periodico del diario de seguridad."""
    flush_loop = getattr(app.state, "security_journal_flush_loop", None)
    if flush_loop is None:
        return None
    return asyncio.create_task(flush_loop(), name="security-journal-flush")


def build_last_good_backup_at(
    engine: AsyncEngine, backup_dir: str
) -> Callable[[], Awaitable[datetime | None]]:
    """Instante UTC de la ultima copia buena de ESTA instancia, o `None` si no hay ninguna.

    El `instance_id` se lee del espejo en cada llamada y no una vez al arrancar: una restauracion
    cambia el espejo y un valor congelado apuntaria al directorio de la instancia anterior.
    """

    def newest_instant(instance_dir: Path) -> datetime | None:
        newest = latest_good_backup(instance_dir)
        return None if newest is None else backup_instant(newest)

    async def last_good_backup_at() -> datetime | None:
        mirror = await read_mirror_state(engine)
        # `run_nightly_backup_loop` trata cualquier excepcion como «no se sabe» y hace la pasada, que rechaza el
        # identificador con `BackupError`: aqui basta con no componer la ruta.
        if not is_safe_instance_id(mirror.instance_id):
            raise ValueError("el instance_id del espejo no es un nombre de directorio seguro")
        return await asyncio.to_thread(newest_instant, Path(backup_dir) / mirror.instance_id)

    return last_good_backup_at


def build_metrics_sources(
    engine: AsyncEngine, backup_dir: str, *, sse_connections: Callable[[], int]
) -> MetricsSources:
    """Las fuentes del refresco de métricas; el pool se lee del motor en cada llamada."""
    return MetricsSources(
        download_job_counts=build_download_job_counter(engine),
        last_good_backup_at=build_last_good_backup_at(engine, backup_dir),
        sse_connections=sse_connections,
        db_pool_in_use=lambda: engine.sync_engine.pool.checkedout(),
    )


def build_backup_request_auditor(engine: AsyncEngine) -> Callable[[UUID, UUID], Awaitable[None]]:
    """El apunte de que un admin pulso «Back up now». Estricto: si no se escribe, la pasada no arranca.

    Mismo molde que `QueuePause`: una transaccion, el actor cargado con su sesion, `record` estricto, y el fallo
    de base traducido a `DatabaseUnavailableError` con su causa. Nada de rutas ni de datos del usuario.
    """

    async def audit_request(actor_user_id: UUID, actor_session_id: UUID) -> None:
        try:
            async with engine.connect() as connection:
                async with connection.begin():
                    actor = await load_audit_actor(
                        connection, user_id=actor_user_id, session_id=actor_session_id
                    )
                    await record(
                        connection,
                        AuditEntry(
                            action=AuditAction.BACKUP_MANUAL_REQUESTED,
                            outcome=AuditOutcome.SUCCEEDED,
                            actor=actor,
                            change_summary=ChangeSummary.empty(),
                        ),
                    )
        except (OSError, SQLAlchemyError) as exc:
            raise DatabaseUnavailableError(
                "No se pudo auditar la copia manual: la base de datos no respondio o no se pudo escribir el apunte."
            ) from exc

    return audit_request


def build_restore_notice_dismissal_auditor(
    engine: AsyncEngine,
) -> Callable[[UUID, UUID, datetime, datetime | None], Awaitable[None]]:
    """El apunte del descarte del aviso de frescura no probada. Estricto, mismo molde que el de la copia manual."""

    async def audit_dismissal(
        actor_user_id: UUID, actor_session_id: UUID, raised_at: datetime, backup_mark: datetime | None
    ) -> None:
        try:
            async with engine.connect() as connection:
                async with connection.begin():
                    actor = await load_audit_actor(
                        connection, user_id=actor_user_id, session_id=actor_session_id
                    )
                    await record(
                        connection,
                        AuditEntry(
                            action=AuditAction.BACKUP_RESTORE_NOTICE_DISMISSED,
                            outcome=AuditOutcome.SUCCEEDED,
                            actor=actor,
                            change_summary=ChangeSummary.restore_notice_dismissed(raised_at, backup_mark),
                        ),
                    )
        except (OSError, SQLAlchemyError) as exc:
            raise DatabaseUnavailableError(
                "No se pudo auditar el descarte del aviso: la base de datos no respondio o no se pudo escribir el apunte."
            ) from exc

    return audit_dismissal


def _start_nightly_backup(app: FastAPI) -> "asyncio.Task[None] | None":
    """Arranca el bucle de la copia nocturna si la puerta lo permite."""
    nightly_loop = getattr(app.state, "nightly_backup_loop", None)
    if nightly_loop is None:
        return None
    return asyncio.create_task(nightly_loop(), name="nightly-backup")


def _start_restore_state_watch(app: FastAPI) -> "asyncio.Task[None] | None":
    """Arranca la defensa `LISTEN` del estado de restauración si está activada."""
    watcher: RestoreStateWatcher | None = getattr(app.state, "restore_state_watcher", None)
    if watcher is None:
        return None
    return asyncio.create_task(watcher.run(), name="restore-state-watch")


async def _stop_task(task: "asyncio.Task[None] | None") -> None:
    if task is None:
        return
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass


async def _close_quietly(description: str, closable: "_AsyncClosable | None") -> None:
    """Cierra una pieza al apagar; un fallo se registra y no impide cerrar las demás."""
    if closable is None:
        return
    try:
        await closable.aclose()
    except Exception as exc:
        logging.getLogger(__name__).error(
            "No se pudo cerrar %s al apagar (%s).", description, type(exc).__name__
        )


class _AsyncClosable(Protocol):
    async def aclose(self) -> None: ...


async def _clear_lastfm_startup_stops(app: FastAPI) -> None:
    """El arranque limpia `invalid_key` y `bad_signature`, nunca `suspended`.

    Un fallo aquí no impide servir: las paradas siguen puestas y la primera llamada las repone o no.
    """
    gate = getattr(app.state, "lastfm_gate", None)
    if gate is None:
        return
    try:
        await gate.clear_startup_stops()
    except Exception as error:
        logging.getLogger(__name__).error("lastfm.gate.startup_clear_failed (%s)", type(error).__name__)


async def _require_open_restore_gate(app: FastAPI) -> None:
    """Si la compuerta no esta abierta, el `lifespan` falla y no se sirve.

    Reutiliza `evaluate_restore_gate`, la misma evaluacion que la preparacion.
    Una excepcion en el `lifespan` hace que Uvicorn no sirva y que `server.started` quede en falso,
    asi que `api_entrypoint.run` sale con `STARTUP_FAILURE` y el contenedor lo nota.

    El despliegue es monoproceso (`uvicorn.Config` sin `workers=`), asi que NO es el arreglo del
    peligro multiproceso: es defensa en profundidad para la ventana entre que `_prepare`
    termina y el puerto se abre (otra replica podria iniciar una restauracion) y para el dia que
    alguien anada `workers=`.

    Unica excepcion: si la base NO SE PUEDE ALCANZAR (`OSError` al abrir la conexion: rechazada,
    sin ruta, DNS, tiempo agotado) la comprobacion no opina y deja seguir. La excepcion es SOLO
    esa: un `SQLAlchemyError` (credencial rechazada, tabla ausente, permiso, `CHECK`) o cualquier
    fallo al evaluar con la conexion ya abierta es una anomalia que una compuerta de seguridad no
    debe ignorar, y sigue propagando.

    Lo que esa excepcion asume, dicho como supuesto y no como garantia: que el veredicto de
    `_prepare` **sigue siendo valido**. En produccion `_prepare` corre antes de Uvicorn y ya se
    niega a lanzarlo sin base (`DatabaseUnavailableError`), asi que no se llega aqui con la base
    caida desde el principio; una app construida a mano si (la resiliencia que fija
    `test_realtime_lifespan`).

    Pero derivar la excepcion de `_prepare` seria circular, porque esta comprobacion existe
    justamente para la ventana en la que la conclusion de `_prepare` puede haber dejado de valer.
    El riesgo residual, dicho entero: si la base se vuelve inalcanzable **entre** que `_prepare`
    termina y el puerto se abre, y vuelve con una restauracion pendiente, `api` queda sirviendo sin
    que nadie haya evaluado la compuerta. Se acepta porque con la base inalcanzable en ese instante
    ninguna peticion puede leer ni escribir nada, y el siguiente arranque vuelve a evaluar; cerrarlo
    del todo exigiria reevaluar en la primera conexion que funcione, que esta
    pendiente.
    """
    engine = getattr(app.state, "restore_gate_engine", None)
    keyring_provider = getattr(app.state, "restore_gate_keyring_provider", None)
    if engine is None or keyring_provider is None:
        return
    connection = engine.connect()
    try:
        await connection.start()
    except OSError as error:
        # Solo el tipo: el mensaje puede arrastrar configuracion.
        logging.getLogger(__name__).warning(
            "restore.gate.lifespan_check_skipped_database_unreachable (%s)", type(error).__name__
        )
        return
    try:
        result = await evaluate_restore_gate(
            connection, instance_directory=security_journal_directory(), keyring=keyring_provider()
        )
        await connection.rollback()
    finally:
        await connection.close()
    if not result.is_open:
        raise RestoreGateClosed(refusal_message(result))


@asynccontextmanager
async def _close_services_on_shutdown(app: FastAPI) -> AsyncIterator[None]:
    """Cierra al apagar lo que tiene hilos propios que haya que parar.

    `app.state.resolution_service` se expone para cerrar su proveedor al
    terminar, y es este `lifespan` quien lo cierra. Los hilos del
    adaptador de YouTube Music son no-demonio, así que una llamada
    colgada retrasaba la salida del proceso hasta agotar su tiempo de espera de
    red: en un despliegue eso se ve como un contenedor que no se muere.

    Se lee de `app.state` y no por clausura para poder declararse antes de que
    el servicio exista. El estado se asigna dentro de `create_app`, mucho antes
    de que el servidor arranque, así que al apagar siempre está.

    Un fallo al cerrar **no** tumba el apagado: un proceso que no puede morir
    porque no pudo cerrar bien es peor que uno que muere dejando un aviso.
    """
    await _require_open_restore_gate(app)
    await _clear_lastfm_startup_stops(app)
    drain_task = _start_bulk_drainer(app)
    import_runner_task = _start_playlist_import_runner(app)
    loved_runner_task = _start_loved_sync_runner(app)
    backfill_task = _start_artwork_backfill(app)
    janitor_task = _start_artwork_janitor(app)
    journal_flush_task = _start_security_journal_flush(app)
    avatar_sweeper_task = _start_avatar_sweeper(app)
    nightly_backup_task = _start_nightly_backup(app)
    metrics_refresher: MetricsRefresher | None = getattr(app.state, "metrics_refresher", None)
    if metrics_refresher is not None:
        metrics_refresher.start()
    artwork_fetcher:ArtworkFetcher | None = getattr(app.state, "artwork_fetcher", None)
    if artwork_fetcher is not None:
        artwork_fetcher.start()
    thumbnail_ingest: ArtworkThumbnailIngest | None = getattr(app.state, "thumbnail_ingest", None)
    if thumbnail_ingest is not None:
        thumbnail_ingest.start()
    realtime_tasks = start_realtime(getattr(app.state, "realtime", None))
    restore_watch_task = _start_restore_state_watch(app)
    try:
        yield
    finally:
        try:
            await _stop_task(restore_watch_task)
        except Exception as exc:
            logging.getLogger(__name__).error(
                "No se pudo parar la defensa LISTEN de restauración al apagar (%s).", type(exc).__name__
            )
        # Con Uvicorn ya lo activó `handle_exit` y los streams terminaron antes
        # de llegar aquí; esto cubre a quien sirva la app sin esa subclase.
        shutdown_event = getattr(app.state, "shutdown_event", None)
        if shutdown_event is not None:
            shutdown_event.set()
        # Antes de cerrar el proveedor: un turno en vuelo lo está usando.
        # Que una pieza falle al parar no impide parar las demás.
        # También antes de cerrar el proveedor de importación que usa su lectura.
        try:
            await _stop_task(import_runner_task)
        except Exception as exc:
            logging.getLogger(__name__).error(
                "No se pudo parar el runner de importaciones al apagar (%s).", type(exc).__name__
            )
        try:
            await _stop_task(loved_runner_task)
        except Exception as exc:
            logging.getLogger(__name__).error(
                "No se pudo parar el runner de loved al apagar (%s).", type(exc).__name__
            )
        try:
            await _stop_bulk_drainer(drain_task)
        except Exception as exc:
            logging.getLogger(__name__).error(
                "No se pudo parar el drenador al apagar (%s).", type(exc).__name__
            )
        if metrics_refresher is not None:
            try:
                await metrics_refresher.stop()
            except Exception as exc:
                logging.getLogger(__name__).error(
                    "No se pudo parar el refresco de métricas al apagar (%s).", type(exc).__name__
                )
        try:
            await _stop_task(nightly_backup_task)
        except Exception as exc:
            logging.getLogger(__name__).error(
                "No se pudo parar la copia nocturna al apagar (%s).", type(exc).__name__
            )
        manual_backup_runner = getattr(app.state, "manual_backup_runner", None)
        if manual_backup_runner is not None:
            try:
                await manual_backup_runner.stop()
            except Exception as exc:
                logging.getLogger(__name__).error(
                    "No se pudo parar la copia manual al apagar (%s).", type(exc).__name__
                )
        try:
            await _stop_task(journal_flush_task)
        except Exception as exc:
            logging.getLogger(__name__).error(
                "No se pudo parar el vaciado del diario de seguridad al apagar (%s).", type(exc).__name__
            )
        try:
            await _stop_task(avatar_sweeper_task)
        except Exception as exc:
            logging.getLogger(__name__).error(
                "No se pudo parar el barrido de avatares al apagar (%s).", type(exc).__name__
            )
        try:
            await _stop_task(janitor_task)
        except Exception as exc:
            logging.getLogger(__name__).error(
                "No se pudo parar la limpieza de carátulas al apagar (%s).",
                type(exc).__name__,
            )
        try:
            await _stop_task(backfill_task)
        except Exception as exc:
            logging.getLogger(__name__).error(
                "No se pudo parar la resolución perezosa de carátulas al apagar (%s).",
                type(exc).__name__,
            )
        image_fetcher: ImageFetcher | None = getattr(app.state, "image_fetcher", None)
        derivatives: ArtworkDerivatives | None = getattr(app.state, "artwork_derivatives", None)
        # Cada cierre con su guarda: que uno falle no deja sin cerrar a los demás.
        await _close_quietly("la ingesta de miniaturas", thumbnail_ingest)
        await _close_quietly("el fetcher de carátulas", artwork_fetcher)
        await _close_quietly(
            "el proveedor de importación", getattr(app.state, "playlist_import_provider", None)
        )
        await _close_quietly("el cliente de imágenes", image_fetcher)
        await _close_quietly("los derivados de carátulas", derivatives)
        for lastfm_service in (
            getattr(app.state, "now_playing_service", None),
            getattr(app.state, "lastfm_link_service", None),
        ):
            if lastfm_service is None:
                continue
            try:
                lastfm_service.shutdown()
            except Exception as exc:
                logging.getLogger(__name__).error(
                    "No se pudo apagar el ejecutor de Last.fm al apagar (%s).", type(exc).__name__
                )
        try:
            await stop_realtime(
                realtime_tasks, getattr(getattr(app.state, "realtime", None), "hubs", None)
            )
        except Exception as exc:
            logging.getLogger(__name__).error(
                "No se pudo parar la escucha de avisos al apagar (%s).", type(exc).__name__
            )
    service = getattr(app.state, "resolution_service", None)
    if service is None:
        return
    try:
        await service.aclose()
    except Exception:
        logging.getLogger(__name__).exception(
            "No se pudo cerrar el proveedor de catálogo al apagar."
        )


#: Por usuario y por minuto. El número no sale de una medición de carga:
#: sale de que pulsar descargar diez veces en un minuto ya es mucho para una
#: persona, y de que cien peticiones concurrentes bastan para dejar la cola del
#: proveedor en el orden de los dos mil segundos.
_RESOLUTION_RATE_LIMIT_PER_MINUTE = 10

#: `POST /me/downloads`, por usuario y por minuto. Más holgado que el
#: de arriba a propósito: `AcquisitionService.ensure_playable` no llama a
#: ningún proveedor externo, sólo abre una transacción Postgres corta bajo
#: un advisory lock, así que no hay una frontera externa que agotar -- el
#: límite existe para contener un cliente roto en bucle contra la cuota de
#: solicitudes activas, no un recurso escaso.
_DOWNLOAD_REQUEST_RATE_LIMIT_PER_MINUTE = 30

#: `POST /me/bulk-downloads` y su `preview`, compartidos, por
#: usuario y por minuto; `cancel` tiene el suyo.
_BULK_DOWNLOAD_CREATE_RATE_LIMIT_PER_MINUTE = 10
_BULK_DOWNLOAD_CANCEL_RATE_LIMIT_PER_MINUTE = 30

#: Las cuatro acciones de cola (`rotate` x2, `pause` y `resume`),
#: un solo limitador por usuario.
_QUEUE_ACTION_RATE_LIMIT_PER_MINUTE = 30


def _lazy_keyring() -> Callable[[], Keyring]:
    """Carga el llavero al primer ticket, no al construir la app (ver `platform.keyring.lazy_keyring`).

    `create_app` es síncrona y la llama Uvicorn dentro de un bucle activo, así que no puede leer
    `user_tombstone`; `api_entrypoint._load_keyring_or_fail` ya cargó la clave antes de servir.
    """
    return lazy_keyring()


def create_app(
    settings: Settings | None = None,
    *,
    catalog_provider_factory: Callable[[], MusicCatalogProvider] | None = None,
    keyring: Keyring | None = None,
    media_root: Path | None = None,
    artwork_root: Path | None = None,
    shutdown_event: asyncio.Event | None = None,
    restore_stop_event: asyncio.Event | None = None,
    metrics: ApiMetrics | None = None,
) -> FastAPI:
    """La aplicación. `catalog_provider_factory`, `keyring`, `media_root` y
    `artwork_root` existen para las pruebas.

    `metrics`, si se aporta, monta el middleware que cuenta las peticiones HTTP; el arranque
    lo crea sólo cuando hay un puerto de métricas configurado.

    `shutdown_event` lo activa el arranque cuando Uvicorn empieza a apagarse
    (`api_entrypoint`); cada stream de eventos lo vigila y termina. Si no se
    aporta, la propia app crea uno que sólo activa su `lifespan`.

    Es un parámetro explícito y no un atributo que se reemplace después
    porque el router captura el servicio por clausura: cambiarlo a posteriori
    funcionaría por accidente y dejaría de funcionar el día que el router
    guarde una referencia distinta.

    `restore_stop_event` lo activa la defensa `LISTEN` cuando el estado de
    `restore_reconciliation` deja de ser `idle`; el servidor que lo posee (`api_entrypoint`) pide
    entonces la parada ordenada. Sin él, la defensa queda inerte (nadie la atiende).

    Las pruebas **no pueden**
    construir el proveedor real: `ytmusicapi` vive en la imagen, no en el
    host donde corre la batería.
    """
    # Sin `/docs`, `/redoc` ni `/openapi.json`: no están en la lista cerrada de
    # endpoints públicos, y en un servidor autohospedado
    # expuesto publicarían a cualquier anónimo el mapa completo de rutas,
    # parámetros y esquemas. Además son rutas de infraestructura, así que
    # AT-4 no las vigila: dejarlas encendidas sería superficie que crece sin
    # que nada la mire.
    #
    # `redirect_slashes=False`: por
    # defecto, Starlette responde a `GET /api/v1/server/` con un `307` cuyo
    # `Location` se construye a partir del `Host` de la petición entrante, y
    # esa ruta con barra final no la cubre ninguna regla de límite de
    # peticiones (las reglas son por ruta exacta). Con esto desactivado, una
    # ruta con barra final que no coincide con ninguna registrada es un `404`
    # en `problem+json`, como cualquier otra ruta inexistente.
    app = FastAPI(
        lifespan=_close_services_on_shutdown,
        title="Melora",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        redirect_slashes=False,
    )
    app.include_router(health_router)

    # Resuelto una sola vez aquí, no en cada petición: ver el docstring de
    # `routes/server.py:build_server_router`.
    handshake_settings = load_handshake_settings()
    app.include_router(
        build_server_router(
            handshake_settings,
            server_features=lastfm_server_features(load_lastfm_credentials(), load_public_url()),
        )
    )

    # `settings` es `None` en el único caso real (Uvicorn invoca esta
    # función con `factory=True` y sin argumentos): se resuelve leyendo el
    # entorno del proceso, igual que hace `load_handshake_settings()` más
    # arriba. Las pruebas pasan un `Settings` ya construido (por ejemplo,
    # apuntando a `melora_ci`) para no depender de qué haya en `.env`.
    #
    # Un solo motor de base de datos para todo lo que sirve tráfico como
    # `melora_app` (login, validación de sesión): ver el docstring de
    # `_build_login_service`.
    resolved_settings = settings or load_settings()
    app_engine = create_app_engine(resolved_settings)
    # La escucha de avisos se arranca en el `lifespan` si está activada.
    app.state.shutdown_event = shutdown_event or asyncio.Event()
    app.state.stream_registry = StreamRegistry()
    app.state.realtime = build_realtime_runtime(
        settings=resolved_settings,
        engine=app_engine,
        enabled=load_realtime_enabled(),
        build_reader=lambda progress_cache: DownloadsFeedReader(
            app_engine, progress_cache, ArtworkRefs(app_engine)
        ),
        stream_registry=app.state.stream_registry,
    )
    password_hasher = Argon2PasswordHasher(load_password_hashing_settings())
    login_service = _build_login_service(app_engine, password_hasher)
    reauth_service = ReauthService(engine=app_engine, hasher=password_hasher)
    session_validator = _build_session_validator(app_engine)
    refresh_service = _build_refresh_service(app_engine)
    session_service = _build_session_service(app_engine)
    permission_store = PermissionStore(app_engine)
    profile_reader = ProfileReader(app_engine)
    # Un motor compartido con el resto de servicios de este proceso, igual
    # que ellos (ver el docstring de `_build_login_service`).
    catalog_store = CatalogStore(app_engine)
    # `melora_app` tiene `SELECT` sobre `audit_event` (migración 0007) y este
    # servicio no hace nada más con ella que leerla.
    audit_reader = AuditReader(app_engine)
    # `melora_app` tiene `INSERT` sobre el expediente y `UPDATE` acotado
    # a tres columnas (migración `0012`), más `SELECT` sobre el catálogo para
    # construir el objetivo. El proveedor se construye **perezosamente**: ver
    # el docstring de `ResolutionService._catalog_provider`.
    # 10 identificaciones por minuto y usuario. Holgado para lo que es
    # -- se pulsa descargar con el dedo -- y tres órdenes de magnitud por debajo
    # de lo que hace falta para agotar la frontera con YouTube Music.
    resolution_rate_limiter = RefreshSessionRateLimiter(
        limit_per_minute=_RESOLUTION_RATE_LIMIT_PER_MINUTE
    )
    # Una sola instancia del proveedor para identificar y para buscar: la
    # memoización la comparte (un solo cliente, un solo pool de hilos y un solo
    # cierre, el de `resolution_service`).
    shared_provider_factory = cache(catalog_provider_factory or build_catalog_provider)
    # Mismo motor que el resto: `AcquisitionService` no abre uno propio, y no tiene hilos ni
    # proveedor externo que cerrar al apagar (a diferencia de `resolution_service`), así que no
    # entra en `_close_services_on_shutdown`. Se construye antes que la resolución porque la
    # importación de playlists la usa para el lote perezoso.
    acquisition_service = AcquisitionService(
        engine=app_engine, settings=load_acquisition_settings()
    )
    search_result_daily_cap = load_search_result_daily_cap()
    resolution_service = ResolutionService(
        engine=app_engine,
        provider_factory=shared_provider_factory,
        target_source=MatchTargetSource(app_engine),
        settings=load_matching_settings(),
        acquisition=acquisition_service,
        search_result_daily_cap=search_result_daily_cap,
    )
    # `melora_app` tiene `SELECT` y `UPDATE (retention_days)` sobre
    # `audit_retention_setting` (migración 0007), y nada más sobre ella.
    audit_retention_setting = AuditRetentionSetting(app_engine)
    download_rate_limiter = RefreshSessionRateLimiter(
        limit_per_minute=_DOWNLOAD_REQUEST_RATE_LIMIT_PER_MINUTE
    )
    refresh_session_rate_limiter = RefreshSessionRateLimiter()
    # Reutiliza el mismo limitador genérico por clave (`refresh_session_rate_limit.py`
    # no tiene nada específico de refresh salvo el nombre): aquí la clave es
    # `str(user_id)`, no un prefijo de token. Una instancia propia, con su
    # propio límite de 30/min -- no comparte contador con el de refresh.
    session_mutation_rate_limiter = RefreshSessionRateLimiter(
        limit_per_minute=_SESSION_MUTATION_RATE_LIMIT_PER_MINUTE
    )
    app.include_router(build_auth_router(login_service))
    # Compartido con `owner-transfer`: la contraseña del traspaso se verifica con el mismo contador.
    reauth_rate_limiter = RefreshSessionRateLimiter(limit_per_minute=_REAUTH_PER_USER_RATE_LIMIT_PER_MINUTE)
    app.include_router(build_reauth_router(reauth_service, reauth_rate_limiter))
    app.include_router(build_refresh_router(refresh_service, refresh_session_rate_limiter))
    app.include_router(build_sessions_router(session_service, session_mutation_rate_limiter))
    app.include_router(build_me_router(permission_store, profile_reader))
    # El llavero se resuelve aquí porque las rutas de lista firman carátulas.
    keyring_provider = (lambda: keyring) if keyring is not None else _lazy_keyring()
    # El directorio del diario se lee en cada llamada, como en el arranque.
    app.include_router(
        build_me_password_router(
            PasswordChangeService(
                engine=app_engine,
                hasher=password_hasher,
                instance_name=handshake_settings.server_name,
                journal_preflight=lambda: preflight(
                    KindClass.RESTRICTIVE,
                    journal_file=journal_path(security_journal_directory()),
                    keyring=keyring_provider(),
                ),
                # Con checkpoint, para que el cambio de contrasena no deje el checkpoint hasta 60 s atrasado.
                journal_flush=lambda: flush_and_checkpoint(
                    app_engine,
                    journal_path(security_journal_directory()),
                    keyring_provider(),
                    default_checkpoint_file(),
                ),
            ),
            RefreshSessionRateLimiter(limit_per_minute=_PASSWORD_CHANGE_PER_USER_RATE_LIMIT_PER_MINUTE),
        )
    )
    # Sin diario ni llavero: el email no es una credencial.
    app.include_router(
        build_me_email_router(
            EmailChangeService(engine=app_engine, hasher=password_hasher),
            RefreshSessionRateLimiter(limit_per_minute=_EMAIL_CHANGE_PER_USER_RATE_LIMIT_PER_MINUTE),
        )
    )
    # Sin Argon2, pero cada cambio escribe una fila de auditoría: 10/min por cuenta.
    app.include_router(
        build_me_profile_router(
            ProfileChangeService(engine=app_engine),
            RefreshSessionRateLimiter(limit_per_minute=_PROFILE_CHANGE_PER_USER_RATE_LIMIT_PER_MINUTE),
        )
    )
    # El cliente de Last.fm es síncrono (se llama con `to_thread`) y sin conexiones hasta la
    # primera llamada, así que no hay nada que cerrar si la instancia no tiene credenciales.
    lastfm_http_client = build_lastfm_http_client()
    app.state.lastfm_gate = build_gate(app_engine)
    app.state.lastfm_link_service = LastFmLinkService(
        LastFmLinkStore(app_engine),
        keyring_provider,
        load_lastfm_credentials,
        load_public_url,
        lambda credentials, public_url: LastFmClient(credentials, lastfm_http_client, public_url),
        on_changed=build_link_announcer(app_engine),
        on_scrobbles_changed=build_scrobbling_announcer(app_engine),
        gate=app.state.lastfm_gate,
        on_loved_sync_changed=functools.partial(notify_loved_sync_changed, app_engine),
    )
    app.include_router(
        build_lastfm_link_router(
            app.state.lastfm_link_service,
            permission_store,
            RefreshSessionRateLimiter(limit_per_minute=START_RATE_LIMIT_PER_MINUTE),
            RefreshSessionRateLimiter(limit_per_minute=CONFIRM_RATE_LIMIT_PER_MINUTE),
        )
    )
    app.include_router(build_lastfm_callback_router(app.state.lastfm_link_service))
    # "Ahora suena" sale de `api` con hilos propios y acotados.
    app.state.now_playing_service = NowPlayingService(
        app_engine,
        keyring_provider,
        load_lastfm_credentials,
        lambda credentials: LastFmClient(credentials, lastfm_http_client, load_public_url()),
        app.state.lastfm_gate,
        load_now_playing_max_threads(),
    )
    app.include_router(build_now_playing_router(app.state.now_playing_service))
    app.include_router(build_personalization_settings_router(app_engine))
    app.include_router(
        build_recommendation_providers_router(
            build_graph_inputs_reader(app_engine, lambda: load_lastfm_credentials() is not None)
        )
    )
    artwork_backfill_queue = ArtworkBackfillQueue()
    # Del proceso: los comparten la espera acotada, el paso 1 y el paso 2.
    app.state.image_fetcher = ImageFetcher()
    app.state.image_host_limiter = ImageHostLimiter()
    app.state.image_cpu = ImageCpu()
    artwork_store = ArtworkStore(app_engine)
    # El escritor despierta al paso 2 al terminar cada lote; `artwork_fetcher` se
    # crea más abajo, así que se lee de `app.state` al llamar.
    app.state.thumbnail_ingest = ArtworkThumbnailIngest(
        fetcher=app.state.image_fetcher,
        limiter=app.state.image_host_limiter,
        image_cpu=app.state.image_cpu,
        writer=BlurhashBatchWriter(
            artwork_store, on_flushed=lambda: app.state.artwork_fetcher.wake()
        ),
    )
    artwork_serving = ArtworkServing(
        ArtworkRefs(app_engine, artwork_backfill_queue, keyring_provider),
        keyring_provider,
        store=artwork_store,
        wait=ArtworkWait(
            sources=artwork_store,
            ingest=app.state.thumbnail_ingest,
            limiter=app.state.image_host_limiter,
        ),
        interest=app.state.realtime.artwork_interest,
    )
    app.include_router(
        build_catalog_router(catalog_store, permission_store, app_engine, artwork=artwork_serving)
    )
    # Los mismos objetos que usa el runner de loved (más abajo), construidos aquí porque el
    # router de matching se monta antes.
    loved_item_store = LovedItemStore(app_engine)
    loved_like_writer = LovedLikeWriter(app_engine)
    loved_notify = functools.partial(notify_loved_sync_changed, app_engine)
    app.include_router(
        build_matching_router(
            resolution_service,
            resolution_rate_limiter,
            LovedPickFollowUp(loved_item_store, loved_like_writer, loved_notify),
        )
    )
    # Una sola instancia por proceso: el limitador por usuario vive en
    # `ExternalSearchService`, y dos instancias darían a cada usuario el doble.
    external_search_service = ExternalSearchService(
        LazyCatalogProvider(shared_provider_factory), load_external_search_settings()
    )
    app.include_router(
        build_search_router(
            app_engine, permission_store, external_search_service, artwork=artwork_serving
        )
    )
    app.include_router(build_recent_searches_router(app_engine))
    # Aquí y no junto a la ruta de vínculo porque compone filas con `artwork_serving`.
    app.include_router(
        build_lastfm_recent_router(app_engine, permission_store, artwork=artwork_serving)
    )
    app.include_router(
        build_history_router(app_engine, permission_store, artwork=artwork_serving)
    )
    app.include_router(build_recently_played_router(app_engine, artwork=artwork_serving))
    # Un solo limitador: guardar un mix cuenta en las mismas 120 escrituras/min que las playlists.
    playlist_write_rate_limiter = RefreshSessionRateLimiter(
        limit_per_minute=load_playlist_write_rate_limit_per_minute()
    )
    app.include_router(
        build_playlists_router(
            app_engine,
            permission_store,
            playlist_write_rate_limiter,
            max_playlists=load_max_playlists_per_user(),
            max_items=load_max_items_per_playlist(),
            artwork=artwork_serving,
        )
    )
    app.include_router(
        build_mixes_router(
            app_engine,
            permission_store,
            playlist_write_rate_limiter,
            max_playlists=load_max_playlists_per_user(),
            artwork=artwork_serving,
            radio_daily_max=load_radio_on_demand_daily_max(),
        )
    )
    app.include_router(
        build_recommendations_router(app_engine, permission_store, artwork=artwork_serving)
    )
    # Un solo proveedor y servicio por proceso; el runner usa el mismo servicio.
    app.state.playlist_import_provider = SpotifyImportProvider()
    app.state.playlist_import_service = PlaylistImportService(
        app_engine,
        app.state.playlist_import_provider,
        max_playlists=load_max_playlists_per_user(),
        max_reading=load_spotify_import_max_reading(),
        max_unfinished=load_spotify_import_max_unfinished(),
    )
    # Antes del enlace de álbum de la importación, que comparte su cupo con el PUT.
    # Limitador propio, con su ajuste: no comparte cubo con playlists.
    library_write_rate_limiter = RefreshSessionRateLimiter(
        limit_per_minute=load_library_write_rate_limit_per_minute()
    )
    app.include_router(
        build_spotify_imports_router(
            app.state.playlist_import_service,
            permission_store,
            RefreshSessionRateLimiter(
                limit_per_minute=load_spotify_import_preview_rate_limit_per_minute()
            ),
            album_link=SpotifyAlbumLinkService(
                external_search_service,
                ExternalAlbumSaver(
                    app_engine,
                    external_search_service,
                    artwork_serving,
                    daily_cap=load_album_import_daily_cap(),
                ),
            ),
            album_write_rate_limiter=library_write_rate_limiter,
            track_link=SpotifyTrackLinkService(
                app_engine,
                permission_store,
                app.state.playlist_import_provider,
                resolution_service,
                artwork_serving,
                search_result_daily_cap=search_result_daily_cap,
                resolve_timeout_seconds=load_playlist_import_runner_settings().resolve_timeout_seconds,
            ),
            artwork=artwork_serving,
        )
    )
    app.include_router(
        build_library_router(
            app_engine, library_write_rate_limiter, permission_store, artwork=artwork_serving
        )
    )
    # Mismo limitador de escritura que la biblioteca y mismo cupo del proveedor.
    app.include_router(
        build_external_library_router(
            app_engine,
            library_write_rate_limiter,
            external_search_service,
            artwork=artwork_serving,
            artwork_backfill=artwork_backfill_queue,
            album_import_daily_cap=load_album_import_daily_cap(),
        )
    )
    # Limitador propio por usuario: no comparte contador con ninguna otra ruta.
    app.include_router(
        build_listens_router(
            app_engine,
            RefreshSessionRateLimiter(limit_per_minute=load_listen_rate_limit_per_minute()),
            load_listen_window(),
        )
    )
    # Un presupuesto y un refrescador por proceso; con presupuesto 0 no hay refresco
    # (la conversión no depende de él).
    album_refresh_budget_per_hour = load_album_refresh_hourly_budget()
    album_refresh_budget = (
        AlbumRefreshBudget(album_refresh_budget_per_hour, time.monotonic)
        if album_refresh_budget_per_hour > 0
        else None
    )
    album_refresher = (
        AlbumRefresher(app_engine, external_search_service, artwork_serving, album_refresh_budget)
        if album_refresh_budget is not None
        else None
    )
    # La página externa de artista comparte el limitador de la búsqueda.
    app.include_router(
        build_external_pages_router(
            app_engine,
            permission_store,
            external_search_service,
            RefreshSessionRateLimiter(
                limit_per_minute=load_track_rows_lookup_rate_limit_per_minute()
            ),
            artwork=artwork_serving,
        )
    )
    # La vista única de álbum (`GET /albums/{ref}`) elige entre catálogo, copia y YouTube Music.
    app.include_router(
        build_albums_router(
            catalog_store,
            permission_store,
            app_engine,
            external_search_service,
            artwork=artwork_serving,
            album_refresher=album_refresher,
            album_refresh_max_age=timedelta(days=load_album_refresh_max_age_days()),
        )
    )
    app.include_router(build_admin_audit_router(audit_reader))
    app.include_router(build_admin_users_router(UserDirectory(app_engine), permission_store))
    app.include_router(
        build_admin_downloads_queue_router(
            AdminQueueReader(app_engine), app.state.realtime.admin_queue_interest, QueuePause(app_engine, permission_store)
        )
    )
    app.include_router(
        build_admin_downloads_queue_account_router(
            AdminAccountQueueReader(app_engine),
            app.state.realtime.progress_cache,
            artwork=artwork_serving,
            interest=app.state.realtime.admin_account_interest,
            on_noted=None
            if app.state.realtime.hubs is None
            else app.state.realtime.hubs.mark_admin_account_dirty,
        )
    )
    app.include_router(
        build_admin_downloads_settings_router(MaxParallelJobs(app_engine, permission_store))
    )
    app.include_router(
        build_admin_downloads_failed_jobs_router(FailedJobsRetry(app_engine, permission_store))
    )
    app.include_router(
        build_admin_downloads_job_priority_router(
            JobPriority(app_engine, permission_store),
            on_changed=None
            if app.state.realtime.hubs is None
            else app.state.realtime.hubs.mark_admin_account_dirty,
        )
    )
    app.include_router(
        build_admin_catalog_duplicates_router(
            DuplicateCandidatesReader(app_engine),
            DuplicateDismissal(app_engine, permission_store),
            MergePreviewReader(app_engine),
            TrackMerge(app_engine, permission_store),
            ArtistMerge(app_engine, permission_store),
            artwork=artwork_serving,
        )
    )
    app.include_router(
        build_admin_catalog_merges_router(
            MergeRegistryReader(app_engine),
            MergeUndo(app_engine, permission_store),
            artwork=artwork_serving,
        )
    )
    app.include_router(
        build_admin_invitations_router(
            InvitationCreateService(
                engine=app_engine,
                permission_store=permission_store,
                journal_preflight=lambda klass: preflight(
                    klass,
                    journal_file=journal_path(security_journal_directory()),
                    keyring=keyring_provider(),
                ),
                public_url=load_public_url,
            ),
            InvitationManageService(engine=app_engine),
        )
    )
    app.include_router(
        build_admin_credential_reset_router(
            CredentialResetIssueService(
                engine=app_engine,
                permission_store=permission_store,
                journal_preflight=lambda klass: preflight(
                    klass,
                    journal_file=journal_path(security_journal_directory()),
                    keyring=keyring_provider(),
                ),
                public_url=load_public_url,
                ttl_hours=load_credential_reset_ttl_hours(),
            )
        )
    )
    app.include_router(
        build_auth_credential_reset_router(
            CredentialResetRedeemService(
                engine=app_engine,
                permission_store=permission_store,
                hasher=password_hasher,
                instance_name=handshake_settings.server_name,
                journal_preflight=lambda: preflight(
                    KindClass.RESTRICTIVE,
                    journal_file=journal_path(security_journal_directory()),
                    keyring=keyring_provider(),
                ),
                journal_flush=lambda: flush_and_checkpoint(
                    app_engine,
                    journal_path(security_journal_directory()),
                    keyring_provider(),
                    default_checkpoint_file(),
                ),
                unredeemable_hit=RefreshSessionRateLimiter(
                    limit_per_minute=_REGISTER_UNREDEEMABLE_PER_IP_PER_HOUR,
                    window_seconds=_REGISTER_UNREDEEMABLE_WINDOW_SECONDS,
                ).hit,
                max_failed_attempts=load_credential_reset_max_failed_attempts(),
            )
        )
    )
    app.include_router(
        build_auth_register_router(
            InvitationRegisterService(
                engine=app_engine,
                permission_store=permission_store,
                journal_preflight=lambda klass: preflight(
                    klass,
                    journal_file=journal_path(security_journal_directory()),
                    keyring=keyring_provider(),
                ),
                keyring_provider=keyring_provider,
                hasher=password_hasher,
                instance_name=handshake_settings.server_name,
                unredeemable_hit=RefreshSessionRateLimiter(
                    limit_per_minute=_REGISTER_UNREDEEMABLE_PER_IP_PER_HOUR,
                    window_seconds=_REGISTER_UNREDEEMABLE_WINDOW_SECONDS,
                ).hit,
                max_failed_attempts=load_invitation_max_failed_attempts(),
            ),
            login_service,
        )
    )
    app.include_router(
        build_invite_page_router(
            load_public_url,
            RefreshSessionRateLimiter(limit_per_minute=INVITE_PAGE_RATE_LIMIT_PER_MINUTE),
        )
    )
    app.include_router(
        build_reset_page_router(
            RefreshSessionRateLimiter(limit_per_minute=RESET_PAGE_RATE_LIMIT_PER_MINUTE)
        )
    )
    app.include_router(
        build_invitations_public_router(
            InvitationPreviewService(engine=app_engine, permission_store=permission_store),
            handshake_settings.server_name,
        )
    )
    app.include_router(
        build_admin_user_status_router(
            UserStatusService(
                engine=app_engine,
                permission_store=permission_store,
                journal_preflight=lambda klass: preflight(
                    klass,
                    journal_file=journal_path(security_journal_directory()),
                    keyring=keyring_provider(),
                ),
                journal_flush=lambda: flush_and_checkpoint(
                    app_engine,
                    journal_path(security_journal_directory()),
                    keyring_provider(),
                    default_checkpoint_file(),
                ),
            )
        )
    )
    app.include_router(
        build_admin_user_delete_router(
            UserDeletionService(
                engine=app_engine,
                permission_store=permission_store,
                journal_preflight=lambda klass: preflight(
                    klass,
                    journal_file=journal_path(security_journal_directory()),
                    keyring=keyring_provider(),
                ),
                journal_flush=lambda: flush_and_checkpoint(
                    app_engine,
                    journal_path(security_journal_directory()),
                    keyring_provider(),
                    default_checkpoint_file(),
                ),
            )
        )
    )
    app.include_router(
        build_admin_owner_transfer_router(
            OwnerTransferService(
                engine=app_engine,
                permission_store=permission_store,
                journal_preflight=lambda klass: preflight(
                    klass,
                    journal_file=journal_path(security_journal_directory()),
                    keyring=keyring_provider(),
                ),
                journal_flush=lambda: flush_and_checkpoint(
                    app_engine,
                    journal_path(security_journal_directory()),
                    keyring_provider(),
                    default_checkpoint_file(),
                ),
            ),
            reauth_service,
            reauth_rate_limiter,
        )
    )
    app.include_router(
        build_admin_user_access_router(
            UserAccessService(
                engine=app_engine,
                permission_store=permission_store,
                journal_preflight=lambda klass: preflight(
                    klass,
                    journal_file=journal_path(security_journal_directory()),
                    keyring=keyring_provider(),
                ),
                journal_flush=lambda: flush_and_checkpoint(
                    app_engine,
                    journal_path(security_journal_directory()),
                    keyring_provider(),
                    default_checkpoint_file(),
                ),
            )
        )
    )
    app.include_router(build_admin_settings_router(audit_retention_setting))
    app.include_router(
        build_server_stats_router(app_engine, media_root or DEFAULT_MEDIA_ROOT)
    )
    # «Back up now»: la pasada corre en una tarea de fondo que el `lifespan` cancela al apagar. El llavero
    # se pide al ejecutar (`keyring_provider()`), no aqui: ver `_lazy_keyring`.
    manual_backup_runner = ManualBackupRunner(
        lambda: run_backup_pass(
            app_engine, resolved_settings, keyring_provider(), require_attempt_mark=True
        ),
        configured=resolved_settings.db_backup.password is not None,
    )
    app.state.manual_backup_runner = manual_backup_runner
    nightly_backup_memory = NightlyResultMemory()
    app.include_router(
        build_admin_backup_router(
            build_backup_status_reader(
                app_engine, resolved_settings, security_journal_directory()
            ),
            manual_backup_runner,
            nightly_backup_memory,
            read_last_good_backup_at=build_last_good_backup_reader(app_engine, resolved_settings),
            read_last_attempt_at=build_last_attempt_reader(security_journal_directory()),
            audit_request=build_backup_request_auditor(app_engine),
            restore_notice_directory=security_journal_directory(),
            audit_restore_notice_dismissal=build_restore_notice_dismissal_auditor(app_engine),
        )
    )
    app.include_router(
        build_admin_status_router(
            media_root or DEFAULT_MEDIA_ROOT,
            read_journal_health=lambda: read_journal_health(
                app_engine, journal_path(security_journal_directory()), keyring_provider()
            ),
        )
    )
    app.include_router(
        build_admin_lastfm_cache_router(
            lambda: read_cache_usage(app_engine),
            # Cacheado en el proceso: no relee el entorno por petición.
            lambda: load_lastfm_credentials() is not None,
        )
    )
    app.include_router(
        build_admin_providers_router(
            lambda: read_provider_status(app_engine),
            lambda: load_lastfm_credentials() is not None,
            is_listenbrainz_token_configured=lambda: load_listenbrainz_token() is not None,
        )
    )

    async def run_listenbrainz_probe() -> ProbeOutcome:
        # Cliente propio y de un solo uso: sin variables de proxy del entorno y sin seguir redirecciones.
        token = load_listenbrainz_token()
        async with httpx.AsyncClient(trust_env=False, follow_redirects=False) as client:
            adapter = ListenBrainzAdapter(client=client, pacer=ServicePacer(), version=_installed_package_version())
            return await probe_listenbrainz(adapter, None if token is None else token.value)

    def get_lastfm_instance_token() -> str:
        credentials = load_lastfm_credentials()
        if credentials is None:  # carrera con un cambio de entorno: la ruta ya comprobó que había
            raise LastFmError(LastFmErrorKind.UNAVAILABLE, None, Delivery.NOT_SENT)
        return LastFmClient(credentials, lastfm_http_client).get_token()

    def read_lastfm_pro_probe() -> object:
        credentials = load_lastfm_credentials()
        if credentials is None:
            raise LastFmError(LastFmErrorKind.UNAVAILABLE, None, Delivery.NOT_SENT)
        return LastFmClient(credentials, lastfm_http_client).read(PRO_PROBE_METHOD, PRO_PROBE_PARAMS)

    app.include_router(
        build_admin_provider_test_router(
            lambda: read_provider_status(app_engine),
            {
                "youtube_music": lambda: probe_youtube_music(shared_provider_factory),
                "spotify_import": lambda: probe_spotify_import(app.state.playlist_import_provider.read_playlist_head),
                "lastfm": lambda: probe_lastfm(
                    get_lastfm_instance_token, read_lastfm_pro_probe, app.state.lastfm_gate
                ),
                "listenbrainz": run_listenbrainz_probe,
            },
            lambda: load_lastfm_credentials() is not None,
            is_listenbrainz_token_configured=lambda: load_listenbrainz_token() is not None,
        )
    )

    async def load_download_track_metadata(track_ids):
        async with app_engine.connect() as connection:
            return await load_local_track_metadata(connection, track_ids)

    app.include_router(
        build_downloads_router(
            acquisition_service,
            download_rate_limiter,
            load_download_track_metadata,
            app.state.realtime.progress_cache,
            artwork=artwork_serving,
        )
    )
    # Comparte el motor de la aplicación.
    app.include_router(
        build_events_router(
            EventStreamLiveness(engine=app_engine, touch_last_seen=session_validator.touch_last_seen),
            registry=app.state.stream_registry,
            shutdown_event=app.state.shutdown_event,
            artwork=artwork_serving,
        )
    )
    # Limitador propio de 10/min, no el de 30/min de
    # `POST /me/downloads` ni el de la resolución: cuenta todos los clics.
    click_provider = LazyCatalogProvider(shared_provider_factory)
    materialization_artwork_store = ArtworkStore(app_engine)
    app.include_router(
        build_search_result_download_router(
            SearchResultClick(
                acquisition=acquisition_service,
                provider=click_provider,
                read_cap=build_cap_reader(app_engine, cap=search_result_daily_cap),
                materialize=build_materializer(
                    app_engine,
                    cap=search_result_daily_cap,
                    provider=click_provider,
                    artwork_store=materialization_artwork_store,
                ),
            ),
            RefreshSessionRateLimiter(limit_per_minute=_RESOLUTION_RATE_LIMIT_PER_MINUTE),
        )
    )
    # El mismo servicio que usa el drenador de abajo comparte tope diario.
    app.include_router(
        build_bulk_downloads_router(
            BulkDownloadService(
                engine=app_engine,
                acquisition=acquisition_service,
                catalog=catalog_store,
                search_result_daily_cap=search_result_daily_cap,
            ),
            BulkReader(app_engine),
            external_search_service,
            RefreshSessionRateLimiter(limit_per_minute=_BULK_DOWNLOAD_CREATE_RATE_LIMIT_PER_MINUTE),
            RefreshSessionRateLimiter(limit_per_minute=_BULK_DOWNLOAD_CANCEL_RATE_LIMIT_PER_MINUTE),
            artwork=artwork_serving,
        )
    )
    # `pause`/`resume` usan este mismo limitador.
    queue_action_rate_limiter = RefreshSessionRateLimiter(
        limit_per_minute=_QUEUE_ACTION_RATE_LIMIT_PER_MINUTE
    )
    app.state.queue_action_rate_limiter = queue_action_rate_limiter
    app.include_router(
        build_queue_rotation_router(
            QueueRotationService(engine=app_engine),
            queue_action_rate_limiter,
            on_rotated=lambda: app.state.bulk_drainer.wake(),
        )
    )
    # Misma cuota que la rotación.
    # Reanudar despierta al drenador (que se construye más abajo; se
    # resuelve al llamar).
    app.include_router(
        build_own_pause_router(
            OwnPauseService(engine=app_engine),
            queue_action_rate_limiter,
            on_resumed=lambda: app.state.bulk_drainer.wake(),
        )
    )
    # Reloj real en UTC con zona: el drenador lo compara con columnas
    # `timestamptz`. Se arranca en el `lifespan` si `enabled`.
    bulk_drain_settings = load_bulk_drain_settings()
    app.state.bulk_drain_settings = bulk_drain_settings
    app.state.bulk_drainer = BulkDrainer(
        engine=app_engine,
        acquisition=acquisition_service,
        permission_store=permission_store,
        settings=bulk_drain_settings,
        clock=lambda: datetime.now(UTC),
        resolution=resolution_service,
        catalog_provider=shared_provider_factory,
        search_result_daily_cap=search_result_daily_cap,
        artwork_store=materialization_artwork_store,
    )
    # Se arranca en el `lifespan`, igual que el drenador.
    app.state.playlist_import_runner_settings = load_playlist_import_runner_settings()
    app.state.playlist_import_runner = PlaylistImportRunner(
        engine=app_engine,
        imports=app.state.playlist_import_service,
        resolution=resolution_service,
        settings=app.state.playlist_import_runner_settings,
        clock=lambda: datetime.now(UTC),
        search_result_daily_cap=search_result_daily_cap,
        artwork_store=materialization_artwork_store,
    )
    # Un solo engine app para todas las piezas; el presupuesto sin argumentos con
    # nombre para tener el mismo ritmo que el worker. Se arranca en el `lifespan`.
    loved_case_store = LovedCaseStore(app_engine)
    loved_memory_store = PostgresCandidateMemoryStore(app_engine)
    app.state.loved_sync_runner_settings = load_loved_sync_runner_settings()
    app.state.loved_sync_runner = LovedSyncRunner(
        engine=app_engine,
        item_store=loved_item_store,
        like_writer=loved_like_writer,
        notify=loved_notify,
        settings=app.state.loved_sync_runner_settings,
        gate=app.state.lastfm_gate,
        love_reconciler=LoveReconciler(app_engine),
        resolver=LovedResolver(
            item_store=loved_item_store,
            free_stages=LovedFreeStages(app_engine, loved_memory_store),
            case_store=loved_case_store,
            memory_store=loved_memory_store,
            budget_store=PostgresYtmBudgetStore(app_engine),
            resolution_service=resolution_service,
            artwork_store=materialization_artwork_store,
            resolve_timeout_seconds=app.state.loved_sync_runner_settings.resolve_timeout_seconds,
            duration_providers=lambda: duration_providers(
                app_engine, lastfm_key_configured=lambda: load_lastfm_credentials() is not None
            ),
        ),
    )
    # Se arranca en el `lifespan`. El cliente HTTP, el limitador y `image_cpu`
    # son de la instancia y los reutiliza el paso 1.
    app.state.artwork_backfill = ArtworkBackfill(
        artwork_backfill_queue,
        ArtworkBackfillStore(app_engine, keyring_provider),
        ArtworkStore(app_engine),
        shared_provider_factory,
    )
    artwork_fetch_store = ArtworkFetchStore(app_engine)
    artwork_limits = load_artwork_storage_limits()
    artwork_root = artwork_root or load_artwork_root()
    app.state.artwork_janitor = ArtworkJanitor(
        store=ArtworkJanitorStore(app_engine),
        storage_usage=artwork_fetch_store.storage_usage,
        artwork_root=artwork_root,
        limits=artwork_limits,
    )
    # Los avatares viven en `<raíz de carátulas>/avatars/`; sólo `api` monta la raíz en escritura,
    # así que el barrido de huérfanos también vive aquí (se arranca en el `lifespan`).
    app.include_router(
        build_me_avatar_router(
            AvatarService(engine=app_engine, artwork_root=artwork_root),
            app.state.image_cpu,
            permission_store,
            RefreshSessionRateLimiter(limit_per_minute=_AVATAR_UPLOAD_PER_USER_RATE_LIMIT_PER_MINUTE),
        )
    )
    app.state.avatar_sweeper = AvatarOrphanSweeper(engine=app_engine, artwork_root=artwork_root)
    # Lo que el `lifespan` necesita para comprobar la compuerta de restauracion.
    app.state.restore_gate_engine = app_engine
    app.state.restore_gate_keyring_provider = keyring_provider
    # Defensa LISTEN del estado de restauración; solo con un servidor que atienda la señal.
    app.state.restore_state_watcher = (
        RestoreStateWatcher(resolved_settings, restore_stop_event)
        if restore_stop_event is not None and load_restore_watch_enabled()
        else None
    )
    # Vaciado periodico del diario de seguridad; se arranca en el `lifespan`.
    app.state.security_journal_flush_loop = lambda: run_periodic_flush(app_engine, keyring_provider)
    # Copia nocturna. Si resolver el `instance_id` falla, `run_nightly_backup_loop` lo trata como
    # «no se sabe» y hace la pasada (que lo resuelve ella), asi que el arranque nunca depende de la base.
    app.state.nightly_backup_loop = (
        (
            lambda: run_nightly_backup_loop(
                app_engine,
                resolved_settings,
                keyring_provider,
                last_good_backup_at=build_last_good_backup_at(app_engine, resolved_settings.backup_dir),
                zone=resolved_settings.backup_timezone,
                memory=nightly_backup_memory,
            )
        )
        if resolved_settings.nightly_backup_enabled
        else None
    )
    # Sólo con puerto de métricas: sin él no hay tarea ni lecturas extra. Se arranca en el `lifespan`.
    app.state.metrics_refresher = (
        None
        if metrics is None
        else MetricsRefresher(
            metrics,
            build_metrics_sources(
                app_engine,
                resolved_settings.backup_dir,
                sse_connections=lambda: len(app.state.stream_registry),
            ),
        )
    )
    app.state.artwork_fetcher = ArtworkFetcher(
        store=artwork_fetch_store,
        fetcher=app.state.image_fetcher,
        limiter=app.state.image_host_limiter,
        image_cpu=app.state.image_cpu,
        artwork_root=artwork_root,
        limits=artwork_limits,
        dev_fetch_delay_seconds=load_artwork_dev_fetch_delay_seconds(
            is_development=resolved_settings.is_development
        ),
        make_room=app.state.artwork_janitor.make_room,
    )
    app.include_router(
        build_media_tickets_router(
            PlayableAssets(app_engine),
            ArtworkStates(app_engine),
            keyring_provider,
            interest=app.state.realtime.artwork_interest,
        )
    )
    app.include_router(
        build_media_audio_router(
            ServableAudioReader(app_engine), media_root or DEFAULT_MEDIA_ROOT
        )
    )
    # Ruta de bytes de carátula (derivados perezosos y fetch-through).
    app.state.artwork_derivatives = ArtworkDerivatives(
        artwork_root=artwork_root,
        image_cpu=app.state.image_cpu,
        limits=load_artwork_storage_limits(),
        storage_usage=artwork_fetch_store.storage_usage,
        make_room=app.state.artwork_janitor.make_room,
    )
    app.include_router(
        build_media_artwork_router(
            ServableArtworkReader(app_engine),
            app.state.artwork_derivatives,
            app.state.artwork_fetcher.fetch_through,
        )
    )
    # Lo lee la guarda `authorize_audio_request`, que es una dependencia
    # genérica y no puede recibirlo por closure (mismo motivo que
    # `permission_store`, abajo). Comparte el motor con el resto de servicios.
    app.state.audio_ticket_authorizer = AudioTicketAuthorizer(
        keyring_provider=keyring_provider,
        liveness=MediaSessionLiveness(engine=app_engine),
    )
    # Lo lee `authorize_artwork_request`; mismo motivo y mismo motor.
    app.state.artwork_ticket_authorizer = ArtworkTicketAuthorizer(
        keyring_provider=keyring_provider,
        liveness=MediaSessionLiveness(engine=app_engine),
    )
    # Expuestos para que las pruebas puedan cerrar el motor de base de datos
    # al terminar (`await app.state.login_service.aclose()`, que dispone el
    # motor compartido por los cuatro); ningún código de producción los lee.
    app.state.login_service = login_service
    app.state.session_validator = session_validator
    app.state.refresh_service = refresh_service
    app.state.session_service = session_service
    # Lo lee la guarda de permisos (`authorization.require_permission`),
    # que es una dependencia genérica y no puede recibirlo por closure
    # como los demás servicios.
    app.state.permission_store = permission_store
    # Para cerrar su proveedor al terminar: el adaptador tiene un pool de
    # hilos propio y no-demonio, y una llamada colgada retrasaría la
    # salida del proceso.
    app.state.resolution_service = resolution_service
    install_error_handlers(app)
    # `Starlette.add_middleware` antepone cada llamada a la lista interna:
    # la última añadida queda más externa. Se añaden la puerta de versión y
    # el límite de peticiones primero (más internas) y las cabeceras base
    # -- `X-Request-Id` incluido -- al final (más externas), para que estas
    # envuelvan también las respuestas `429`/`426` que generan las otras
    # dos, y para que `request.state.request_id` ya exista cuando esas dos
    # construyan su cuerpo `problem+json`.
    app.add_middleware(
        ClientVersionGateMiddleware,
        minimum_client_version=handshake_settings.minimum_client_version,
    )
    app.add_middleware(
        RateLimitMiddleware,
        rules=(
            _HANDSHAKE_RATE_LIMIT,
            _HEALTHZ_RATE_LIMIT,
            _LOGIN_RATE_LIMIT,
            _REGISTER_RATE_LIMIT,
            _CREDENTIAL_RESET_REDEEM_RATE_LIMIT,
            _REAUTH_RATE_LIMIT,
            _PASSWORD_CHANGE_RATE_LIMIT,
            _EMAIL_CHANGE_RATE_LIMIT,
            _AVATAR_UPLOAD_RATE_LIMIT,
            _REFRESH_RATE_LIMIT,
            _LASTFM_CALLBACK_RATE_LIMIT,
            _INVITATION_PREVIEW_RATE_LIMIT,
        ),
    )
    # Por dentro de las cabeceras base (el 413 lleva `request_id`) y la más
    # externa de las demás: rechaza antes de que nada lea el cuerpo.
    app.add_middleware(
        RequestBodyLimitMiddleware,
        max_body_bytes=load_max_request_body_bytes(),
        route_limits={
            PLAYLISTS_PATH: PLAYLIST_WRITE_BODY_LIMIT_BYTES,
            LIBRARY_PATH: LIBRARY_WRITE_BODY_LIMIT_BYTES,
        },
        raised_limits={("PUT", ME_AVATAR_PATH): _AVATAR_UPLOAD_BODY_LIMIT},
    )
    app.add_middleware(ResponseHeadersMiddleware)
    if metrics is not None:
        # La más externa: cuenta también los 413/426/429 que generan las demás, que al no llegar
        # al enrutador salen con la ruta `<unmatched>` y su clase de estado (`4xx`).
        app.add_middleware(MetricsMiddleware, metrics=metrics)

    assert_all_routes_declare_capability(app)
    assert_all_routes_require_session(app)
    return app
