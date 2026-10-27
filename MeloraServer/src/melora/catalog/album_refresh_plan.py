"""Decidir y mezclar el refresco de una copia de álbum (saved-album-import.md §3.3).

Módulo **puro**: sin red, sin base de datos, sin reloj propio (`now` entra como
parámetro). El servicio (S5b) lee, llama a `plan_album_refresh` y escribe lo que
la decisión dice; aquí sólo se decide.

`catalog/` no importa de `interfaces/`: el estado de la lectura es un enum propio
(`ReadStatus`) y el llamante traduce el `ExternalStatus` de la interfaz.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from collections.abc import Callable
from datetime import datetime, timedelta
from enum import Enum

from melora.catalog.album_import import (
    MAX_ALBUM_POSITIONS,
    AlbumImportPlan,
    AlbumImportRejected,
    AlbumMetadata,
    AlbumNotImportableError,
    AlbumProviderUnavailableError,
    PlannedPosition,
    album_metadata,
    plan_album_import,
)
from melora.providers.catalog import AlbumDetail

#: Espera tras un fallo del proveedor o una sustitución fallida (§3.3): transitorio, se reintenta pronto.
BACKOFF_WAIT = timedelta(minutes=15)
#: Espera tras una omisión (no importable, o por encima del tope de posiciones): es determinista,
#: releer a los 15 min da lo mismo y gasta el presupuesto horario de lecturas.
SKIP_WAIT = timedelta(hours=24)
#: Una sospecha se confirma con una segunda lectura sospechosa tras este tiempo (A2).
SUSPECT_CONFIRMATION_WAIT = timedelta(hours=24)
#: Se sospecha si se pierde *más* de esta fracción de las posiciones presentes (A2).
_SUSPECT_LOST_FRACTION_NUMERATOR = 1
_SUSPECT_LOST_FRACTION_DENOMINATOR = 2


class ReadStatus(Enum):
    OK = "ok"
    NOT_FOUND = "not_found"
    UNAVAILABLE = "unavailable"
    RATE_LIMITED = "rate_limited"


class RefreshOutcome(Enum):
    #: Nada cambia; el llamante pone la espera de 15 min.
    BACKOFF = "backoff"
    #: Sólo los metadatos del álbum; posiciones y `fetched_at` intactos; espera de 15 min.
    METADATA_ONLY = "metadata_only"
    #: Primera lectura sospechosa: no se marca nada; `upstream_suspect_since = now`; espera de 24 h.
    FIRST_SUSPECT = "first_suspect"
    #: Sospechosa otra vez pero antes de 24 h: no cambia nada, `upstream_suspect_since` se conserva.
    SUSPECT_WAIT = "suspect_wait"
    #: Se aplica la mezcla (o el marcado total) y se limpia `upstream_suspect_since`.
    APPLY = "apply"
    #: Presentes + ausentes conservadas superan el tope: no se tocan posiciones (audita `refresh_skipped`).
    SKIP_CAP = "skip_cap"
    #: El importador rechaza la lectura (`AlbumNotImportableError`): no se toca nada (audita `refresh_skipped`).
    SKIP_NOT_IMPORTABLE = "skip_not_importable"


@dataclass(frozen=True, slots=True)
class CopyPosition:
    """Una posición de la copia tal como está ahora."""

    track_id: uuid.UUID
    provider_video_id: str
    is_missing_upstream: bool


@dataclass(frozen=True, slots=True)
class ExistingEntry:
    track_no: int
    track_id: uuid.UUID
    is_missing: bool


@dataclass(frozen=True, slots=True)
class NewEntry:
    """Posición nueva: S5b crea la pista con la lógica del importador (§1.3)."""

    track_no: int
    position: PlannedPosition


MergedEntry = ExistingEntry | NewEntry


@dataclass(frozen=True, slots=True)
class MergeSummary:
    #: `video_id` que no estaban en la copia.
    added: int = 0
    #: Presentes que ya no vienen (pasan a ausentes).
    marked: int = 0
    #: Ausentes que vuelven a venir (pasan a presentes).
    unmarked: int = 0
    #: Ausentes que siguen ausentes (ya lo estaban y se conservan).
    kept: int = 0


@dataclass(frozen=True, slots=True)
class RefreshDecision:
    outcome: RefreshOutcome
    #: Cuánto esperar antes del siguiente intento (`refresh_claimed_until = now + wait`);
    #: `None` en `APPLY`, donde la reserva se libera (NULL).
    wait: timedelta | None
    #: Sólo en `APPLY` (si hubo lectura válida) y `METADATA_ONLY`.
    metadata: AlbumMetadata | None = None
    #: Lista final ordenada, `track_no` 1..n. Sólo en `APPLY`.
    entries: tuple[MergedEntry, ...] = ()
    summary: MergeSummary = MergeSummary()
    #: Sólo `FIRST_SUSPECT`: el llamante escribe `upstream_suspect_since = now`.
    set_suspect_since: bool = False
    #: Sólo `APPLY`: el llamante escribe `upstream_suspect_since = NULL`.
    clear_suspect_since: bool = False


def plan_album_refresh(
    *,
    copy: tuple[CopyPosition, ...],
    upstream_suspect_since: datetime | None,
    now: datetime,
    status: ReadStatus,
    album: AlbumDetail | None,
    audio_versions_resolved: bool,
) -> RefreshDecision:
    """Decide qué hacer con una lectura de refresco. `copy` va en el orden actual.

    `album` es obligatorio si `status` es `OK` y se ignora en otro caso.
    """
    if status in (ReadStatus.UNAVAILABLE, ReadStatus.RATE_LIMITED):
        return RefreshDecision(RefreshOutcome.BACKOFF, wait=BACKOFF_WAIT)

    if status is ReadStatus.NOT_FOUND:
        return _suspect_decision(
            upstream_suspect_since,
            now,
            confirmed=lambda: _everything_missing(copy),
        )

    if album is None:
        raise ValueError("status OK requiere el álbum leído")

    try:
        plan = plan_album_import(album, audio_versions_resolved=audio_versions_resolved)
    except AlbumProviderUnavailableError:
        # Validez de título y artista: la misma que usa el importador (album_import.album_metadata).
        try:
            metadata = album_metadata(album)
        except AlbumNotImportableError:
            return RefreshDecision(RefreshOutcome.SKIP_NOT_IMPORTABLE, wait=SKIP_WAIT)
        return RefreshDecision(RefreshOutcome.METADATA_ONLY, wait=BACKOFF_WAIT, metadata=metadata)
    except AlbumImportRejected:
        # Sin artista o título, sin posiciones importables o por encima del tope: no es un
        # fallo del proveedor que se arregle esperando, pero tampoco prueba que la copia
        # esté mal. Se omite sin tocar nada; el rechazo, con su espera, queda auditado.
        return RefreshDecision(RefreshOutcome.SKIP_NOT_IMPORTABLE, wait=SKIP_WAIT)

    if _is_suspect_read(copy, plan):
        return _suspect_decision(
            upstream_suspect_since,
            now,
            confirmed=lambda: _apply_merge(copy, plan),
        )
    return _apply_merge(copy, plan)


def _is_suspect_read(copy: tuple[CopyPosition, ...], plan: AlbumImportPlan) -> bool:
    present = {p.provider_video_id for p in copy if not p.is_missing_upstream}
    read = {p.video_id for p in plan.positions}
    lost = len(present - read)
    return lost * _SUSPECT_LOST_FRACTION_DENOMINATOR > len(present) * _SUSPECT_LOST_FRACTION_NUMERATOR


def _suspect_decision(
    upstream_suspect_since: datetime | None,
    now: datetime,
    *,
    confirmed: Callable[[], RefreshDecision],
) -> RefreshDecision:
    if upstream_suspect_since is None:
        return RefreshDecision(
            RefreshOutcome.FIRST_SUSPECT, wait=SUSPECT_CONFIRMATION_WAIT, set_suspect_since=True
        )
    elapsed = now - upstream_suspect_since
    if elapsed < SUSPECT_CONFIRMATION_WAIT:
        # Reserva hasta el momento en que la sospecha podría confirmarse, no 24 h nuevas.
        return RefreshDecision(RefreshOutcome.SUSPECT_WAIT, wait=SUSPECT_CONFIRMATION_WAIT - elapsed)
    return confirmed()


def _everything_missing(copy: tuple[CopyPosition, ...]) -> RefreshDecision:
    entries = tuple(
        ExistingEntry(track_no=n, track_id=p.track_id, is_missing=True)
        for n, p in enumerate(copy, start=1)
    )
    summary = MergeSummary(
        marked=sum(not p.is_missing_upstream for p in copy),
        kept=sum(p.is_missing_upstream for p in copy),
    )
    return RefreshDecision(
        RefreshOutcome.APPLY,
        wait=None,
        entries=entries,
        summary=summary,
        clear_suspect_since=True,
    )


def _apply_merge(copy: tuple[CopyPosition, ...], plan: AlbumImportPlan) -> RefreshDecision:
    """Mezcla estable.

    Regla: las posiciones leídas van en el orden del proveedor. Cada posición de la
    copia que ya no viene se queda marcada ausente y se coloca justo detrás de la
    **última posición leída que la precedía en el orden antiguo** (varias ausentes
    seguidas conservan su orden relativo); si no la precedía ninguna leída, va al
    principio.

    Ejemplo: copia [A, B(ausente), C, D], lectura [D, A, E] (C ya no viene) ->
    B y C cuelgan de A: [D, A, B, C, E], con E nueva.
    """
    read_by_video = {p.video_id: p for p in plan.positions}
    old_by_video = {p.provider_video_id: p for p in copy}

    leading_missing: list[CopyPosition] = []
    trailing_after: dict[str, list[CopyPosition]] = {}
    anchor: str | None = None
    for old in copy:
        if old.provider_video_id in read_by_video:
            anchor = old.provider_video_id
        elif anchor is None:
            leading_missing.append(old)
        else:
            trailing_after.setdefault(anchor, []).append(old)

    ordered: list[CopyPosition | PlannedPosition] = []
    ordered.extend(leading_missing)
    for position in plan.positions:
        ordered.append(position)
        ordered.extend(trailing_after.get(position.video_id, ()))

    entries: list[MergedEntry] = []
    added = marked = unmarked = kept = 0
    for track_no, item in enumerate(ordered, start=1):
        if isinstance(item, PlannedPosition):
            old = old_by_video.get(item.video_id)
            if old is None:
                entries.append(NewEntry(track_no=track_no, position=item))
                added += 1
                continue
            entries.append(ExistingEntry(track_no=track_no, track_id=old.track_id, is_missing=False))
            unmarked += old.is_missing_upstream
        else:
            entries.append(ExistingEntry(track_no=track_no, track_id=item.track_id, is_missing=True))
            if item.is_missing_upstream:
                kept += 1
            else:
                marked += 1

    summary = MergeSummary(added=added, marked=marked, unmarked=unmarked, kept=kept)
    if len(entries) > MAX_ALBUM_POSITIONS:
        return RefreshDecision(RefreshOutcome.SKIP_CAP, wait=SKIP_WAIT, summary=summary)
    return RefreshDecision(
        RefreshOutcome.APPLY,
        wait=None,
        metadata=AlbumMetadata(
            title=plan.title,
            title_normalized=plan.title_normalized,
            release_year=plan.release_year,
            album_artist=plan.album_artist,
        ),
        entries=tuple(entries),
        summary=summary,
        clear_suspect_since=True,
    )
