"""Clasificación cerrada de las tablas de `public` frente al volcado de la copia de seguridad (M25, D-389, D-390).

`EXCLUDED_TABLE_DATA` es una lista NEGRA y el rol `melora_backup` lee todas las
tablas, así que una tabla futura con material de sesión entraría en el volcado con
sus filas y nadie se enteraría. Esta prueba lo cierra: cada tabla real de `public`
tiene que estar en UNA de las dos listas de abajo.

Vive en `tests/integration/` y no en `src/` a propósito: la lista nombra
`security_journal_state` y `security_journal_entry`, y
`tests/architecture/test_security_journal_single_writer.py` falla si un fichero de
`src/melora/` ajeno a `platform/security_journal/` contiene esos nombres.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.backup.database_dump import EXCLUDED_TABLE_DATA
from melora.data.migrate import apply_migrations
from melora.platform.config import Settings

pytestmark = pytest.mark.asyncio

# Sus filas NO entran en el volcado: material de sesión de un solo uso o de vida corta.
DATA_NOT_IN_DUMP = frozenset(
    {
        "session",
        "refresh_token",
        "credential_reset",
        "invitation",
        "lastfm_link_pending",
    }
)

# Sus filas SÍ entran. `lastfm_link` incluida: su `session_key_ciphertext` es una credencial duradera (D-390).
DATA_IN_DUMP = frozenset(
    {
        "acquisition_job",
        "acquisition_scheduler",
        "album",
        "album_provider_ref",
        "album_track",
        "alembic_version",  # el manifiesto y la restauracion dependen de la revision
        "app_user",
        "artist",
        "artist_provider_ref",
        "artwork",
        "artwork_source",
        "audio_asset",
        "audit_event",
        "audit_retention_setting",
        "bulk_download_item",
        "bulk_download_request",
        "catalog_duplicate_dismissal",
        "catalog_merge",
        "catalog_merge_moved_row",
        "demo_catalog_row",
        "followed_artist",
        "followed_external_artist",
        "job_attempt",
        "job_event",
        "job_requester",
        "keyring_check",
        "lastfm_artist_cache",
        "lastfm_artist_tag",
        "lastfm_artist_top_track",
        "lastfm_cache_usage",
        "lastfm_instance_state",
        "lastfm_link",
        "lastfm_love_queue",
        "lastfm_love_sent",
        "lastfm_loved_item",
        "lastfm_loved_sync",
        "lastfm_signal_sync",
        "lastfm_similar_artist",
        "lastfm_tag_cache",
        "lastfm_tag_top_track",
        "lastfm_track_duration",
        "listen",
        "match_candidate",
        "match_resolution",
        "mix",
        "mix_candidate_resolution",
        "mix_generation_state",
        "mix_item",
        "musicbrainz_lookup",
        "personalization_readiness",
        "personalization_settings",
        "personalization_signal",
        "playlist",
        "playlist_import",
        "playlist_item",
        "recent_search",
        "recommendation_item",
        # `restore_reconciliation` (0077) SÍ entra, y la alternativa sería peor: con sus filas
        # excluidas, `pg_restore --clean` dejaría la tabla con CERO filas, que es justo lo que la
        # fila única sembrada por la migración existe para evitar. Heredar un `running` de la
        # instancia origen no es un problema: el lease se mide con el reloj de la base
        # (`coalesce(lease_expires_at > now(), false)`), así que una reclamación muerta se retoma.
        # No es material de sesión, así que no va en `EXCLUDED_TABLE_DATA`.
        "restore_reconciliation",
        "recommendation_set",
        "saved_album",
        "scrobble_outbox",
        "security_journal_entry",
        "security_journal_state",
        "track",
        "track_artist",
        "track_asset",
        "track_like",
        "track_recording",
        "user_avatar",
        "user_download_version",
        "user_permission_grant",
        "user_scheduler_state",
        "user_tombstone",
        "ytm_background_budget",
    }
)

_HOW_TO_FIX = (
    "Clasifica la tabla en DATA_IN_DUMP o en DATA_NOT_IN_DUMP (tests/integration/test_backup_table_classification.py). "
    "Si guarda material de sesion (credenciales, tokens de un solo uso, permisos temporales) hay que anadirla "
    "tambien a EXCLUDED_TABLE_DATA (src/melora/backup/database_dump.py) y PREGUNTAR AL OWNER: es decision suya "
    "(D-389 y D-390 lo fueron)."
)


@pytest.fixture(autouse=True)
async def _migrated(test_db_env: Settings):
    await apply_migrations()


async def _public_tables(settings: Settings) -> set[str]:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            result = await connection.execute(
                text(
                    "SELECT c.relname::text FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                    "WHERE n.nspname = 'public' AND c.relkind IN ('r','p')"
                )
            )
            return {row[0] for row in result}
    finally:
        await engine.dispose()


def test_the_two_labels_do_not_overlap() -> None:
    assert DATA_IN_DUMP.isdisjoint(DATA_NOT_IN_DUMP)


def test_not_in_dump_label_is_exactly_excluded_table_data() -> None:
    excluded = {name.removeprefix("public.") for name in EXCLUDED_TABLE_DATA}
    assert excluded == set(DATA_NOT_IN_DUMP), (
        f"EXCLUDED_TABLE_DATA y DATA_NOT_IN_DUMP no coinciden: solo en la primera {sorted(excluded - DATA_NOT_IN_DUMP)}, "
        f"solo en la segunda {sorted(DATA_NOT_IN_DUMP - excluded)}."
    )


async def test_every_public_table_is_classified(test_db_env: Settings) -> None:
    unclassified = await _public_tables(test_db_env) - DATA_IN_DUMP - DATA_NOT_IN_DUMP
    assert not unclassified, f"Tablas de public sin clasificar: {sorted(unclassified)}. {_HOW_TO_FIX}"


async def test_classification_names_no_table_that_is_gone(test_db_env: Settings) -> None:
    gone = (DATA_IN_DUMP | DATA_NOT_IN_DUMP) - await _public_tables(test_db_env)
    assert not gone, (
        f"La clasificacion nombra tablas que ya no existen en public: {sorted(gone)}. "
        "Quitalas de la lista (y de EXCLUDED_TABLE_DATA si estaban)."
    )
