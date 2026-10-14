"""`load_track_projections` rellena `own_last_attempt_failed` con la fuente de la biblioteca."""

from __future__ import annotations

import uuid

import pytest

from melora.catalog.availability import TrackAvailability
from melora.interfaces.http import local_track_search as module
from melora.interfaces.http.track_row import RowAvailability

_USER = uuid.uuid4()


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
    monkeypatch.setattr(module, "find_own_active_job_states", active)
    monkeypatch.setattr(module, "find_own_previous_failures", failures)

    result = await module.load_track_projections(
        object(), user_id=_USER, track_ids=[failed, clean]  # type: ignore[arg-type]
    )

    assert seen == [(_USER, [failed, clean])]
    assert result[failed].availability is RowAvailability.FAILED
    assert result[clean].availability is RowAvailability.NOT_AVAILABLE
