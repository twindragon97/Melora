"""Lógica pura de las señales de Last.fm (M23a S6, spec m23a-signals §3, §4, §6, DM-7).

Sin SQL ni reloj: decide si una lectura reemplaza lo guardado y convierte las filas de los parsers
en filas de `personalization_signal`. El SQL está en `signal_store.py`.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from melora.providers.lastfm_signal_parsers import RecentTrackRow, TopArtistRow, TrackRow

#: Un vacío sobre datos previos no los borra; se vuelve a leer pronto para ver si se repite.
EMPTY_RETRY = timedelta(hours=24)

LOVED_KIND = "loved"

#: CF2. Un barrido de `loved_full` sólo borra lo no visto si lo leído cuadra con el `total` que informa
#: Last.fm. Un *unlove* (o un amado nuevo) a mitad de barrido cambia el recuento, así que se tolera
#: el 1 % del total con un mínimo de 3 filas; fuera de eso, se cierra sin borrar.
LOVED_TOTAL_TOLERANCE_FRACTION = 0.01
LOVED_TOTAL_TOLERANCE_MIN_ROWS = 3
#: Tope de páginas por barrido (200 páginas de 200 son 40 000 amados). Si se alcanza, cierra sin borrar.
MAX_LOVED_SWEEP_PAGES = 200
#: Tras un cierre sin borrar el barrido se repite pronto, no a los 7 días.
INCOMPLETE_SWEEP_RETRY = timedelta(hours=24)

#: `signal` de `lastfm_signal_sync` -> pares `(kind, period)` de `personalization_signal` que reemplaza.
REPLACEABLE_SIGNALS: dict[str, tuple[tuple[str, str], ...]] = {
    "top_artists_1month": (("top_artist", "1month"),),
    "top_artists_overall": (("top_artist", "overall"),),
    "top_tracks_1month": (("top_track", "1month"),),
    "top_tracks_overall": (("top_track", "overall"),),
    "recent": (("recent_artist", ""), ("recent_track", "")),
}


@dataclass(frozen=True, slots=True)
class SignalRow:
    kind: str
    period: str
    artist_key: str
    title_key: str
    artist_name: str
    title: str | None
    playcount: int | None
    rank: int | None
    event_at: datetime | None


@dataclass(frozen=True, slots=True)
class ReplaceDecision:
    replace: bool
    outcome: str  # "ok" | "empty"
    consecutive_empty: int
    #: `None` = refresco normal de la señal; si no, plazo propio.
    retry_after: timedelta | None


def decide_replacement(
    row_count: int, has_previous_data: bool, consecutive_empty: int
) -> ReplaceDecision:
    """DM-7: un vacío sobre datos previos sólo reemplaza a la segunda vez seguida."""
    if row_count > 0:
        return ReplaceDecision(True, "ok", 0, None)
    empty_count = consecutive_empty + 1
    if not has_previous_data:
        return ReplaceDecision(False, "empty", empty_count, None)
    if consecutive_empty >= 1:
        return ReplaceDecision(True, "empty", empty_count, None)
    return ReplaceDecision(False, "empty", empty_count, EMPTY_RETRY)


def _loved_tolerance(reported_total: int) -> int:
    return max(LOVED_TOTAL_TOLERANCE_MIN_ROWS, math.ceil(reported_total * LOVED_TOTAL_TOLERANCE_FRACTION))


def loved_sweep_may_delete(rows_read: int, reported_total: int) -> bool:
    """CF2: ¿lo leído en el barrido cuadra con el `total` informado, dentro de la tolerancia?"""
    return abs(reported_total - rows_read) <= _loved_tolerance(reported_total)


def loved_drops_exceed_tolerance(dropped: int, page_rows: int) -> bool:
    """CF13: demasiadas filas descartadas en una página son un cambio de formato, no títulos hostiles.

    Las descartadas cuentan como leídas sólo dentro de la tolerancia; fuera de ella el barrido cierra
    sin borrar, porque borrar con casi todo descartado vaciaría los amados del usuario.
    """
    return dropped > _loved_tolerance(page_rows)


def dedupe_rows(rows: Iterable[SignalRow]) -> list[SignalRow]:
    """La clave normalizada puede colapsar dos filas de Last.fm; la primera (la de mejor rango) gana."""
    seen: set[tuple[str, str, str, str]] = set()
    unique: list[SignalRow] = []
    for row in rows:
        identity = (row.kind, row.period, row.artist_key, row.title_key)
        if identity not in seen:
            seen.add(identity)
            unique.append(row)
    return unique


def top_artist_rows(rows: Sequence[TopArtistRow], period: str) -> list[SignalRow]:
    return dedupe_rows(
        SignalRow("top_artist", period, r.artist_key, "", r.artist_name, None, r.playcount, r.rank, None)
        for r in rows
    )


def top_track_rows(rows: Sequence[TrackRow], period: str) -> list[SignalRow]:
    return dedupe_rows(
        SignalRow("top_track", period, r.artist_key, r.title_key, r.artist_name, r.title, r.playcount, r.rank, None)
        for r in rows
    )


def loved_rows(rows: Sequence[TrackRow]) -> list[SignalRow]:
    return dedupe_rows(
        SignalRow(LOVED_KIND, "", r.artist_key, r.title_key, r.artist_name, r.title, None, None, r.event_at)
        for r in rows
    )


def recent_rows(rows: Sequence[RecentTrackRow]) -> list[SignalRow]:
    """Agregados de la página: escuchas por artista y por pista, con la fecha de la última."""
    artists: dict[str, SignalRow] = {}
    tracks: dict[tuple[str, str], SignalRow] = {}
    for r in rows:
        artists[r.artist_key] = _bump(
            artists.get(r.artist_key),
            SignalRow("recent_artist", "", r.artist_key, "", r.artist_name, None, 1, None, r.event_at),
        )
        track_identity = (r.artist_key, r.title_key)
        tracks[track_identity] = _bump(
            tracks.get(track_identity),
            SignalRow("recent_track", "", r.artist_key, r.title_key, r.artist_name, r.title, 1, None, r.event_at),
        )
    return [*artists.values(), *tracks.values()]


def _bump(existing: SignalRow | None, fresh: SignalRow) -> SignalRow:
    if existing is None:
        return fresh
    latest = max(filter(None, (existing.event_at, fresh.event_at)), default=None)
    return SignalRow(
        fresh.kind, fresh.period, fresh.artist_key, fresh.title_key, existing.artist_name, existing.title,
        (existing.playcount or 0) + 1, None, latest,
    )
