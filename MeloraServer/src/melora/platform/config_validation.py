"""Validación conjunta de la configuración de entorno, antes de tocar la base.

Casi todos los cargadores viven en `config.py`; los de otros módulos (los parámetros de
Argon2 de `identity.passwords`) se añaden a la misma tupla.

Cada `load_*` falla con el primer valor inválido que encuentra. Si un operador tiene
tres variables mal puestas, el contenedor arrancaría y caería tres veces, y en un panel
de NAS eso obliga a corregirlas de una en una. Aquí se llama a todos y se devuelven
todos los errores juntos.

No se incluyen `load_settings` (ya se ha leído para llegar aquí), `load_keyring_settings`
(no valida nada), `load_declared_environment` ni `load_artwork_dev_fetch_delay_seconds`
(necesita un argumento y avisa por el log).
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from melora.identity.bootstrap import reject_unedited_owner_placeholders
from melora.identity.passwords import load_password_hashing_settings
from melora.platform import config
from melora.platform.errors import ConfigurationError

_LOADERS: tuple[Callable[[], object], ...] = (
    config.load_handshake_settings,
    config.load_access_token_settings,
    config.load_session_validation_settings,
    config.load_refresh_token_settings,
    config.load_session_lifetime_settings,
    config.load_matching_settings,
    config.load_acquisition_settings,
    config.load_worker_settings,
    config.load_external_search_settings,
    config.load_bulk_drain_settings,
    config.load_artwork_root,
    config.load_artwork_storage_limits,
    config.load_realtime_enabled,
    config.load_restore_watch_enabled,
    config.load_search_result_daily_cap,
    config.load_album_import_daily_cap,
    config.load_radio_on_demand_daily_max,
    config.load_album_refresh_max_age_days,
    config.load_album_refresh_hourly_budget,
    config.load_max_request_body_bytes,
    config.load_listen_window,
    config.load_listen_rate_limit_per_minute,
    config.load_library_write_rate_limit_per_minute,
    config.load_invitation_max_failed_attempts,
    config.load_credential_reset_ttl_hours,
    config.load_credential_reset_max_failed_attempts,
    config.load_track_rows_lookup_rate_limit_per_minute,
    config.load_musicbrainz_contact,
    config.load_playlist_write_rate_limit_per_minute,
    config.load_max_items_per_playlist,
    config.load_max_playlists_per_user,
    config.load_spotify_import_preview_rate_limit_per_minute,
    config.load_spotify_import_max_reading,
    config.load_spotify_import_max_unfinished,
    config.load_scrobble_enqueue_window_days,
    config.load_scrobble_terminal_retention_days,
    config.load_now_playing_max_threads,
    config.load_scrobble_max_attempts,
    config.load_scrobble_breaker_base_seconds,
    config.load_scrobble_breaker_max_seconds,
    config.load_pacer_settings,
    config.load_scrobble_worker_interval_seconds,
    config.load_signal_calls_per_turn,
    config.load_signal_idle_seconds,
    config.load_lastfm_credentials,
    config.load_listenbrainz_token,
    config.load_public_url,
    config.load_playlist_import_runner_settings,
    config.load_loved_sync_runner_settings,
    load_password_hashing_settings,
    reject_unedited_owner_placeholders,
)


def validate_configuration() -> list[ConfigurationError]:
    """Llama a todos los cargadores y devuelve todos los errores, no sólo el primero."""
    errors: list[ConfigurationError] = []
    for loader in _LOADERS:
        try:
            loader()
        except ConfigurationError as exc:
            errors.append(exc)
    return errors


def configuration_errors_header(count: int) -> str:
    """Encabezado con el recuento: «1 error», «2 errores»."""
    return f"Configuración inválida ({count} {'error' if count == 1 else 'errores'}):"


def log_configuration_errors(errors: list[ConfigurationError], logger: logging.Logger) -> None:
    """Registra cada mensaje completo en su línea, bajo un encabezado con el recuento."""
    logger.error("%s", configuration_errors_header(len(errors)))
    for error in errors:
        logger.error("  - %s", error)
