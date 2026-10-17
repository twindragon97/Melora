"""Relleno de `artist_provider_ref` para artistas que ya existían (M10 S24; ADR-0025).

`melora artists backfill-provider-ids [--limit N] [--dry-run]`. Para cada artista
sin referencia de YouTube Music y con alguna grabación, `get_song` sobre
sus grabaciones (como mucho `_MAX_RECORDINGS_PER_ARTIST`, por `video_id`) hasta dar con un ATV. Sólo se fía el canal de un ATV (audio oficial): en
un videoclip `channelId` es el de quien lo subió (m10 §1.3b). Sin ATV no se
escribe nada y se cuenta; `get_watch_playlist` no se construye hoy (D-162).

Corre como `melora_app`: tiene SELECT sobre `track`/`track_recording` e INSERT en
`artist_provider_ref` y `musicbrainz_lookup`, que es todo lo que necesita.
Secuencial, sin reintentos (el adaptador ya espera su cupo y tiene timeout);
un fallo del proveedor se cuenta y no detiene el relleno. La salida son sólo
contadores.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.catalog.artist_identity import (
    RefOutcome,
    channel_is_owned,
    record_ref_for_artist,
)
from melora.catalog.normalization import normalize_name
from melora.providers.catalog import OFFICIAL_AUDIO_VIDEO_TYPE, MusicCatalogProvider
from melora.providers.errors import ProviderError

#: Un artista con muchas grabaciones puede tener un videoclip como la de menor
#: `video_id` (AC/DC en desarrollo: 1 OMV y 5 ATV); con una sola llamada se
#: saltaba. Tres acotan las llamadas al proveedor por artista.
_MAX_RECORDINGS_PER_ARTIST = 3

_CANDIDATES_SQL = (
    "SELECT a.id, a.name_normalized, ARRAY(SELECT tr.video_id FROM track t "
    "              JOIN track_recording tr ON tr.track_id = t.id "
    "              WHERE t.primary_artist_id = a.id "
    f"              ORDER BY tr.video_id LIMIT {_MAX_RECORDINGS_PER_ARTIST}) AS video_ids "
    "FROM artist a "
    "WHERE NOT EXISTS (SELECT 1 FROM artist_provider_ref r "
    "                  WHERE r.artist_id = a.id AND r.provider = 'youtube_music') "
    "  AND EXISTS (SELECT 1 FROM track t JOIN track_recording tr ON tr.track_id = t.id "
    "              WHERE t.primary_artist_id = a.id) "
    "ORDER BY a.id"
)
_WITHOUT_RECORDING_SQL = text(
    "SELECT count(*) FROM artist a "
    "WHERE NOT EXISTS (SELECT 1 FROM artist_provider_ref r "
    "                  WHERE r.artist_id = a.id AND r.provider = 'youtube_music') "
    "  AND NOT EXISTS (SELECT 1 FROM track t JOIN track_recording tr ON tr.track_id = t.id "
    "                  WHERE t.primary_artist_id = a.id)"
)


@dataclass(slots=True)
class BackfillSummary:
    examined: int = 0
    filled: int = 0
    would_fill: int = 0
    not_official_audio: int = 0
    conflicts: int = 0
    name_mismatch: int = 0
    lost_race: int = 0
    provider_errors: int = 0
    without_recording: int = 0


async def backfill_provider_ids(
    engine: AsyncEngine,
    provider: MusicCatalogProvider,
    *,
    limit: int | None,
    dry_run: bool,
) -> BackfillSummary:
    summary = BackfillSummary()
    sql = _CANDIDATES_SQL + ("" if limit is None else f" LIMIT {int(limit)}")
    async with engine.connect() as connection:
        rows = (await connection.execute(text(sql))).all()
        summary.without_recording = int(await connection.scalar(_WITHOUT_RECORDING_SQL) or 0)

    for artist_id, name_normalized, video_ids in rows:
        summary.examined += 1
        await _backfill_one(
            engine, provider, artist_id, name_normalized, video_ids, summary, dry_run=dry_run
        )
    return summary


async def _first_official_audio(
    provider: MusicCatalogProvider, video_ids: list[str], summary: BackfillSummary
) -> tuple[str, str] | None:
    """La primera grabación ATV con canal válido, o `None` (ya contado en `summary`).

    Un error del proveedor en una grabación se cuenta y se pasa a la siguiente.
    Si ninguna da un error y ninguna es ATV, `not_official_audio`; si alguna
    falló, el artista no se da por no-ATV porque no se pudo comprobar entera.
    """
    had_error = False
    for video_id in video_ids[:_MAX_RECORDINGS_PER_ARTIST]:
        try:
            details = await provider.get_song_details(video_id)
        except ProviderError:
            summary.provider_errors += 1
            had_error = True
            continue
        if details.video_type == OFFICIAL_AUDIO_VIDEO_TYPE and details.channel_id is not None:
            return video_id, details.channel_id
    if not had_error:
        summary.not_official_audio += 1
    return None


async def _backfill_one(
    engine: AsyncEngine,
    provider: MusicCatalogProvider,
    artist_id: uuid.UUID,
    name_normalized: str,
    video_ids: list[str],
    summary: BackfillSummary,
    *,
    dry_run: bool,
) -> None:
    official = await _first_official_audio(provider, video_ids, summary)
    if official is None:
        return
    video_id, channel_id = official

    # `author` junta a los colaboradores pero el canal es solo el del primero: el
    # canal se escribe únicamente si el primer crédito es ese canal y ese artista.
    try:
        credit = await provider.get_first_artist_credit(video_id)
    except ProviderError:
        summary.provider_errors += 1
        return
    if (
        credit is None
        or credit.provider_id != channel_id
        or normalize_name(credit.name) != name_normalized
    ):
        summary.name_mismatch += 1
        return

    if dry_run:
        async with engine.connect() as connection:
            owned = await channel_is_owned(connection, channel_id)
        if owned:
            summary.conflicts += 1
        else:
            summary.would_fill += 1
        return

    async with engine.begin() as connection:
        outcome = await record_ref_for_artist(
            connection, artist_id=artist_id, channel_id=channel_id
        )
    if outcome is RefOutcome.INSERTED:
        summary.filled += 1
    elif outcome is RefOutcome.CHANNEL_OWNED_BY_OTHER:
        summary.conflicts += 1
    else:
        # LOST_RACE o ARTIST_ALREADY_HAS_REF: otro proceso se adelantó.
        summary.lost_race += 1
