"""`load_track_projections` rellena `own_last_attempt_failed` con la fuente de la biblioteca."""

from __future__ import annotations

import uuid

import pytest

from melora.catalog.availability import TrackAvailability
from melora.interfaces.http import local_track_search as module
from melora.interfaces.http.track_row import RowAvailability

_USER = uuid.uuid4()


async def _no_pending(connection: object, *, user_id: uuid.UUID, track_ids: list[uuid.UUID]):  # type: ignore[no-untyped-def]
    return frozenset()


async def _not_paused(connection: object, *, user_id: uuid.UUID):  # type: ignore[no-untyped-def]
    return False


async def _no_items(connection: object, *, user_id: uuid.UUID, track_ids: list[uuid.UUID]):  # type: ignore[no-untyped-def]
    return {}


async def test_intento_fallido_propio_cambia_la_disponibilidad(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    failed, clean = uuid.uuid4(), uuid.uuid4()
    seen: list[tuple[uuid.UUID, list[uuid.UUID]]] = []

    async def availability(connection: object, track_ids: list[uuid.UUID]):  # type: ignore[no-untyped-def]
        return {t: TrackAvailability.METADATA_ONLY for t in track_ids}

    async def playable(connection: object, track_ids: list[uuid.UUID]):  # type: ignore[no-untyped-def]
        return {}

    async def active(connection: object, *, user_id: uuid.UUID, track_ids: list[uuid.UUID]):  # type: ignore[no-untyped-def]
        return {}

    async def failures(connection: object, *, user_id: uuid.UUID, track_ids: list[uuid.UUID]):  # type: ignore[no-untyped-def]
        seen.append((user_id, list(track_ids)))
        return frozenset({failed})

    monkeypatch.setattr(module, "load_track_availability", availability)
    monkeypatch.setattr(module, "load_playable_assets", playable)
    monkeypatch.setattr(module, "find_own_active_jobs", active)
    monkeypatch.setattr(module, "find_own_previous_failures", failures)
    monkeypatch.setattr(module, "find_pending_track_ids", _no_pending)
    monkeypatch.setattr(module, "find_own_live_items_by_track", _no_items)
    monkeypatch.setattr(module, "read_is_paused", _not_paused)

    result = await module.load_track_projections(
        object(), user_id=_USER, track_ids=[failed, clean]  # type: ignore[arg-type]
    )

    assert seen == [(_USER, [failed, clean])]
    assert result[failed].availability is RowAvailability.FAILED
    assert result[clean].availability is RowAvailability.NOT_AVAILABLE


def _patch_sources(
    monkeypatch: pytest.MonkeyPatch,
    *,
    pending: frozenset[uuid.UUID] = frozenset(),
    items: dict[uuid.UUID, list[tuple[str, str | None]]] | None = None,
    seen_users: list[uuid.UUID] | None = None,
) -> None:
    async def availability(connection: object, track_ids: list[uuid.UUID]):  # type: ignore[no-untyped-def]
        return {t: TrackAvailability.METADATA_ONLY for t in track_ids}

    async def nothing(connection: object, *, user_id: uuid.UUID, track_ids: list[uuid.UUID]):  # type: ignore[no-untyped-def]
        return {}

    async def no_failures(connection: object, *, user_id: uuid.UUID, track_ids: list[uuid.UUID]):  # type: ignore[no-untyped-def]
        return frozenset()

    async def playable(connection: object, track_ids: list[uuid.UUID]):  # type: ignore[no-untyped-def]
        return {}

    async def pending_picks(connection: object, *, user_id: uuid.UUID, track_ids: list[uuid.UUID]):  # type: ignore[no-untyped-def]
        if seen_users is not None:
            seen_users.append(user_id)
        return pending

    async def live_items(connection: object, *, user_id: uuid.UUID, track_ids: list[uuid.UUID]):  # type: ignore[no-untyped-def]
        if seen_users is not None:
            seen_users.append(user_id)
        return items or {}

    monkeypatch.setattr(module, "load_track_availability", availability)
    monkeypatch.setattr(module, "load_playable_assets", playable)
    monkeypatch.setattr(module, "find_own_active_jobs", nothing)
    monkeypatch.setattr(module, "find_own_previous_failures", no_failures)
    monkeypatch.setattr(module, "find_pending_track_ids", pending_picks)
    monkeypatch.setattr(module, "find_own_live_items_by_track", live_items)
    monkeypatch.setattr(module, "read_is_paused", _not_paused)


async def test_pick_abierto_y_items_de_lote_propios_llegan_a_la_fila(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    picked, queued, matching, failed, plain = (uuid.uuid4() for _ in range(5))
    seen_users: list[uuid.UUID] = []
    _patch_sources(
        monkeypatch,
        pending=frozenset({picked}),
        items={
            queued: [("deferred", "daily_cap")],
            matching: [("deferred", "identity"), ("failed", None)],
            failed: [("failed", None), ("fulfilled", None)],
        },
        seen_users=seen_users,
    )

    result = await module.load_track_projections(
        object(),  # type: ignore[arg-type]
        user_id=_USER,
        track_ids=[picked, queued, matching, failed, plain],
    )

    assert seen_users == [_USER, _USER]
    assert result[picked].availability is RowAvailability.NEEDS_PICK
    assert result[queued].availability is RowAvailability.QUEUED
    assert result[matching].availability is RowAvailability.MATCHING
    assert result[failed].availability is RowAvailability.FAILED
    assert result[plain].availability is RowAvailability.NOT_AVAILABLE
