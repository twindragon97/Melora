"""Qué cuenta como escucha y su validación: funciones puras, sin base de datos."""

from __future__ import annotations

import unicodedata
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from melora.playback.models import (
    LISTEN_GENRES,
    IncomingListen,
    ListenContext,
    ListenContextKind,
    ListenStatus,
    RejectionReason,
)
from melora.providers.catalog import is_album_browse_id

#: Espejo de `ck_listen_context_external_album_title` de `0031`.
MAX_EXTERNAL_ALBUM_TITLE_LENGTH = 500
MIN_COUNTABLE_DURATION_MS = 30_000
MAX_COUNTED_PLAYED_MS = 240_000
MAX_DURATION_MS = 3 * 60 * 60 * 1000
#: Espejo de `played_ms <= duration_ms + 5000` del CHECK de `0023`.
PLAYED_OVER_DURATION_TOLERANCE_MS = 5_000


@dataclass(frozen=True, slots=True)
class ListenWindow:
    """Límites de hora; la configuración del servidor puede sustituirlos."""

    future_margin: timedelta = timedelta(minutes=5)
    max_age: timedelta = timedelta(days=30)


@dataclass(frozen=True, slots=True)
class Verdict:
    """Resultado de validar sin base: `context` solo si `status` es None."""

    status: ListenStatus | None
    reason: RejectionReason | None = None
    context: ListenContext | None = None


def counts_as_listen(duration_ms: int, played_ms: int) -> bool:
    """Pista de más de 30 s y reproducida la mitad o 4 minutos.

    Idéntica al CHECK `ck_listen_counts` de `0023`, incluida la tolerancia de
    5 s sobre la duración; la división es entera como `duration_ms / 2` en SQL.
    """
    return (
        duration_ms > MIN_COUNTABLE_DURATION_MS
        and played_ms >= min(duration_ms // 2, MAX_COUNTED_PLAYED_MS)
        and played_ms <= duration_ms + PLAYED_OVER_DURATION_TOLERANCE_MS
    )


def parse_context(kind: str, ref: str | None, title: str | None = None) -> ListenContext | None:
    """El contexto validado, o None si es inválido (kind o slug desconocido).

    `title` solo cuenta en `external_album`; en los demás contextos se ignora.
    """
    try:
        context_kind = ListenContextKind(kind)
    except ValueError:
        return None
    if context_kind is ListenContextKind.EXTERNAL_ALBUM:
        # Sin fila local a la que apuntar: el id y el título deben venir válidos.
        if ref is None or not is_album_browse_id(ref) or title is None:
            return None
        stripped_title = title.strip()
        if not 1 <= len(stripped_title) <= MAX_EXTERNAL_ALBUM_TITLE_LENGTH:
            return None
        # Categoría C: `\x00` (Postgres lo rechaza y tumbaría el lote entero),
        # los C1, y los invisibles de formato (bidi, ancho cero) que se guardarían tal cual.
        if any(unicodedata.category(char)[0] == "C" for char in stripped_title):
            return None
        return ListenContext(
            context_kind, external_album_browse_id=ref, external_album_title=stripped_title
        )
    if context_kind in (
        ListenContextKind.ALBUM,
        ListenContextKind.ARTIST,
        ListenContextKind.PLAYLIST,
    ):
        entity_id: uuid.UUID | None = None
        if ref is not None:
            try:
                entity_id = uuid.UUID(ref)
            except ValueError:
                return None
        if context_kind is ListenContextKind.ALBUM:
            return ListenContext(context_kind, album_id=entity_id)
        if context_kind is ListenContextKind.ARTIST:
            return ListenContext(context_kind, artist_id=entity_id)
        return ListenContext(context_kind, playlist_id=entity_id)
    if context_kind is ListenContextKind.GENRE:
        if ref not in LISTEN_GENRES:
            return None
        return ListenContext(context_kind, genre=ref)
    if context_kind is ListenContextKind.LIKED_SONGS and ref is not None:
        # Hay una Liked por usuario: un `id` no apunta a nada y es un contexto mal formado.
        return None
    return ListenContext(context_kind)


def validate_listen(listen: IncomingListen, now: datetime, window: ListenWindow) -> Verdict:
    """Valida la escucha sin tocar la base. `now` debe llevar zona horaria."""
    if listen.played_ms < 0 or not 0 < listen.duration_ms <= MAX_DURATION_MS:
        return Verdict(ListenStatus.NOT_COUNTED)
    if not counts_as_listen(listen.duration_ms, listen.played_ms):
        return Verdict(ListenStatus.NOT_COUNTED)
    context = parse_context(listen.context_kind, listen.context_ref, listen.context_title)
    if context is None:
        return Verdict(ListenStatus.REJECTED, RejectionReason.INVALID_CONTEXT)
    # La ruta ya rechaza horas sin zona (422); aquí `started_at` siempre lleva zona.
    started_at = listen.started_at
    try:
        ends_at = started_at + timedelta(milliseconds=listen.played_ms)
    except OverflowError:
        # Una hora al final del calendario (año 9999) no cabe: es futura, no un 500.
        return Verdict(ListenStatus.REJECTED, RejectionReason.FUTURE)
    if ends_at > now + window.future_margin:
        return Verdict(ListenStatus.REJECTED, RejectionReason.FUTURE)
    if started_at < now - window.max_age:
        return Verdict(ListenStatus.REJECTED, RejectionReason.TOO_OLD)
    return Verdict(None, context=context)
