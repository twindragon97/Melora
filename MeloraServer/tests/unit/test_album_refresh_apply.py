"""`apply_refresh` sin base de datos.

La conexión es un doble que anota qué sentencia corre y con qué parámetros. El SQL
real (el `FOR UPDATE`, el `CASE` de `upstream_missing_since`, las restricciones)
lo prueban las pruebas de integración contra PostgreSQL.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

import pytest

from melora.audit.entry import ActorKind, AuditAction
from melora.catalog import album_refresh_apply as module
from melora.catalog.album_import import AlbumMetadata, PlannedArtist, PlannedPosition
from melora.catalog.album_refresh_plan import (
    BACKOFF_WAIT,
    ExistingEntry,
    MergeSummary,
    NewEntry,
    RefreshDecision,
    RefreshOutcome,
)

_ALBUM = uuid.uuid4()
_OTHER_ALBUM = uuid.uuid4()
_BROWSE_ID = "MPREb_abc123DEF45"
_NOW = datetime(2026, 10, 27, 12, tzinfo=timezone.utc)
_MINE = datetime(2026, 10, 27, 11, 50, tzinfo=timezone.utc)
_ARTWORK = uuid.uuid4()
_TRACK_A = uuid.uuid4()
_TRACK_B = uuid.uuid4()
_NEW_TRACK = uuid.uuid4()
_ARTIST = PlannedArtist(name="Ana", name_normalized="ana", youtube_music_id="UC1")
_METADATA = AlbumMetadata(title="T", title_normalized="t", release_year=2020, album_artist=_ARTIST)
_POSITION = PlannedPosition(
    track_no=3,
    video_id="vid00000003",
    title="N",
    title_normalized="n",
    duration_ms=1000,
    is_official_audio=True,
    artist=_ARTIST,
)


class _Rows:
    # Ninguna fila desplazada queda sin renumerar en estos dobles.
    rowcount = 0

    def __init__(self, row: object) -> None:
        self._row = row

    def one_or_none(self) -> object:
        return self._row

    def scalars(self) -> _Rows:
        return self

    def all(self) -> list[uuid.UUID]:
        return list(self._row)  # type: ignore[call-overload]


class _Connection:
    def __init__(
        self, claimed_until: datetime | None, album_track_ids: tuple[uuid.UUID, ...] = ()
    ) -> None:
        self.calls: list[tuple[object, dict[str, Any]]] = []
        self._ref = SimpleNamespace(album_id=_ALBUM, refresh_claimed_until=claimed_until)
        # Las pistas del álbum que el plan no conoce (filas sin `provider_video_id`).
        self._album_track_ids = album_track_ids

    async def execute(self, statement: object, params: dict[str, Any]) -> _Rows:
        self.calls.append((statement, params))
        if statement is module._ALBUM_TRACK_IDS_SQL:
            return _Rows(self._album_track_ids)
        return _Rows(self._ref if statement is module._LOCK_REF_SQL else None)

    def statements(self) -> list[object]:
        return [statement for statement, _ in self.calls]

    def params_of(self, statement: object) -> list[dict[str, Any]]:
        return [params for s, params in self.calls if s is statement]


@pytest.fixture
def audited(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    recorded: list[Any] = []

    async def record(connection: object, entry: Any) -> None:
        recorded.append(entry)

    async def resolve_artist(connection: object, **_kwargs: object) -> uuid.UUID:
        return uuid.UUID(int=7)

    async def track_for_position(
        connection: object, position: PlannedPosition, artwork_id: object
    ) -> tuple[uuid.UUID, bool]:
        return _NEW_TRACK, True

    monkeypatch.setattr(module, "audit_store", SimpleNamespace(record=record))
    monkeypatch.setattr(module, "resolve_artist_for_insert", resolve_artist)
    monkeypatch.setattr(module, "track_for_position", track_for_position)
    return recorded


async def _run(
    connection: _Connection, decision: RefreshDecision, artwork_id: uuid.UUID | None = None
) -> module.ApplyResult:
    return await module.apply_refresh(
        connection,  # type: ignore[arg-type]
        browse_id=_BROWSE_ID,
        mine=_MINE,
        decision=decision,
        artwork_id=artwork_id,
        now=_NOW,
    )


def _apply_decision(*entries: Any) -> RefreshDecision:
    return RefreshDecision(
        RefreshOutcome.APPLY,
        wait=None,
        metadata=_METADATA,
        entries=tuple(entries),
        summary=MergeSummary(added=1, marked=2, unmarked=3, kept=4),
        clear_suspect_since=True,
    )


_ENTRIES = (
    ExistingEntry(track_no=1, track_id=_TRACK_A, is_missing=False),
    ExistingEntry(track_no=2, track_id=_TRACK_B, is_missing=True),
    NewEntry(track_no=3, position=_POSITION),
)

_ALBUM_SCOPED_WRITES = (
    "_UPDATE_METADATA_SQL",
    "_UPDATE_ARTWORK_SQL",
    "_SHIFT_POSITIONS_SQL",
    "_RENUMBER_SQL",
    "_INSERT_ALBUM_TRACK_SQL",
    "_UPDATE_TOTAL_TRACKS_SQL",
)


@pytest.mark.parametrize("claimed_until", [None, _MINE + timedelta(minutes=1)])
async def test_a_reservation_that_is_not_ours_writes_nothing(
    audited: list[Any], claimed_until: datetime | None
) -> None:
    connection = _Connection(claimed_until)

    result = await _run(connection, _apply_decision(*_ENTRIES), _ARTWORK)

    assert result.status is module.ApplyStatus.NOT_MINE
    assert connection.statements() == [module._LOCK_REF_SQL]
    assert audited == []


async def test_a_missing_ref_row_writes_nothing(audited: list[Any]) -> None:
    connection = _Connection(_MINE)
    connection._ref = None  # type: ignore[assignment]

    result = await _run(connection, _apply_decision(*_ENTRIES))

    assert result.status is module.ApplyStatus.NOT_MINE
    assert connection.statements() == [module._LOCK_REF_SQL]


async def test_apply_locks_the_ref_row_first(audited: list[Any]) -> None:
    connection = _Connection(_MINE)

    await _run(connection, _apply_decision(*_ENTRIES))

    assert connection.statements()[0] is module._LOCK_REF_SQL
    assert connection.calls[0][1] == {"provider": "youtube_music", "external_id": _BROWSE_ID}


async def test_apply_shifts_positions_before_renumbering_or_inserting(audited: list[Any]) -> None:
    connection = _Connection(_MINE)

    await _run(connection, _apply_decision(*_ENTRIES))

    statements = connection.statements()
    shift = statements.index(module._SHIFT_POSITIONS_SQL)
    assert shift < statements.index(module._RENUMBER_SQL)
    assert shift < statements.index(module._INSERT_ALBUM_TRACK_SQL)
    assert connection.params_of(module._SHIFT_POSITIONS_SQL) == [{"album_id": _ALBUM, "shift": 10000}]


async def test_apply_renumbers_with_the_entry_track_no_and_missing_flag(audited: list[Any]) -> None:
    connection = _Connection(_MINE)

    await _run(connection, _apply_decision(*_ENTRIES))

    assert connection.params_of(module._RENUMBER_SQL) == [
        {"album_id": _ALBUM, "track_id": _TRACK_A, "track_no": 1, "is_missing": False, "now": _NOW},
        {"album_id": _ALBUM, "track_id": _TRACK_B, "track_no": 2, "is_missing": True, "now": _NOW},
    ]
    assert connection.params_of(module._INSERT_ALBUM_TRACK_SQL) == [
        {
            "album_id": _ALBUM,
            "track_id": _NEW_TRACK,
            "disc_no": 1,
            "track_no": 3,
            "provider_video_id": "vid00000003",
        }
    ]


async def test_every_album_write_carries_the_album_id_of_the_ref_row(audited: list[Any]) -> None:
    connection = _Connection(_MINE)

    await _run(connection, _apply_decision(*_ENTRIES), _ARTWORK)

    for name in _ALBUM_SCOPED_WRITES:
        params = connection.params_of(getattr(module, name))
        assert params, name
        assert all(p["album_id"] == _ALBUM for p in params), name
    assert _OTHER_ALBUM not in [p.get("album_id") for _, p in connection.calls]


async def test_apply_writes_metadata_artwork_total_and_releases_the_reservation(
    audited: list[Any],
) -> None:
    connection = _Connection(_MINE)

    result = await _run(connection, _apply_decision(*_ENTRIES), _ARTWORK)

    assert result == module.ApplyResult(
        module.ApplyStatus.APPLIED, duplicates_skipped=0, tracks_created=1, tracks_reused=0
    )
    assert connection.params_of(module._UPDATE_METADATA_SQL) == [
        {
            "album_id": _ALBUM,
            "title": "T",
            "title_normalized": "t",
            "release_year": 2020,
            "primary_artist_id": uuid.UUID(int=7),
        }
    ]
    assert connection.params_of(module._UPDATE_ARTWORK_SQL) == [
        {"album_id": _ALBUM, "artwork_id": _ARTWORK}
    ]
    assert connection.params_of(module._UPDATE_TOTAL_TRACKS_SQL) == [
        {"album_id": _ALBUM, "total_tracks": 3}
    ]
    assert connection.params_of(module._RELEASE_REF_SQL) == [
        {
            "provider": "youtube_music",
            "external_id": _BROWSE_ID,
            "now": _NOW,
            "clear_suspect_since": True,
        }
    ]


async def test_a_new_position_that_resolves_to_a_track_already_in_the_album_is_skipped(
    audited: list[Any],
) -> None:
    connection = _Connection(_MINE, album_track_ids=(_NEW_TRACK,))
    entries = (
        ExistingEntry(track_no=1, track_id=_NEW_TRACK, is_missing=False),
        NewEntry(track_no=2, position=_POSITION),
    )

    result = await _run(connection, _apply_decision(*entries))

    assert result.duplicates_skipped == 1
    assert connection.params_of(module._INSERT_ALBUM_TRACK_SQL) == []
    assert connection.params_of(module._UPDATE_TOTAL_TRACKS_SQL) == [
        {"album_id": _ALBUM, "total_tracks": 1}
    ]
    assert audited[0].change_summary.as_json()["duplicates_skipped_count"] == 1


async def test_a_new_position_that_resolves_to_an_unplanned_album_track_is_skipped(
    audited: list[Any],
) -> None:
    # La pista ya está en el álbum pero el plan no la conoce (fila sin `provider_video_id`).
    connection = _Connection(_MINE, album_track_ids=(_NEW_TRACK,))
    entries = (NewEntry(track_no=1, position=_POSITION),)

    result = await _run(connection, _apply_decision(*entries))

    assert result.duplicates_skipped == 1
    assert connection.params_of(module._INSERT_ALBUM_TRACK_SQL) == []
    assert audited[0].change_summary.as_json()["duplicates_skipped_count"] == 1


async def test_apply_audits_refreshed_with_the_system_actor(audited: list[Any]) -> None:
    connection = _Connection(_MINE)

    await _run(connection, _apply_decision(*_ENTRIES))

    (entry,) = audited
    assert entry.action is AuditAction.CATALOG_ALBUM_IMPORT_REFRESHED
    assert entry.actor.kind is ActorKind.SYSTEM
    assert entry.actor.user_id is None
    assert entry.resource.id == _ALBUM
    assert entry.change_summary.as_json() == {
        "browse_id": _BROWSE_ID,
        "added_count": 1,
        "marked_count": 2,
        "unmarked_count": 3,
        "kept_count": 4,
        "duplicates_skipped_count": 0,
    }


async def test_metadata_only_never_touches_positions_or_fetched_at(audited: list[Any]) -> None:
    connection = _Connection(_MINE)
    decision = RefreshDecision(RefreshOutcome.METADATA_ONLY, wait=BACKOFF_WAIT, metadata=_METADATA)

    await _run(connection, decision, _ARTWORK)

    statements = connection.statements()
    for forbidden in (
        module._SHIFT_POSITIONS_SQL,
        module._RENUMBER_SQL,
        module._INSERT_ALBUM_TRACK_SQL,
        module._UPDATE_TOTAL_TRACKS_SQL,
        module._RELEASE_REF_SQL,
    ):
        assert forbidden not in statements
    assert module._UPDATE_METADATA_SQL in statements
    assert module._UPDATE_ARTWORK_SQL in statements
    assert connection.params_of(module._WAIT_REF_SQL)[0]["until"] == _NOW + BACKOFF_WAIT
    assert audited == []


async def test_first_suspect_sets_suspect_since_and_the_reservation_only(audited: list[Any]) -> None:
    connection = _Connection(_MINE)
    decision = RefreshDecision(
        RefreshOutcome.FIRST_SUSPECT, wait=timedelta(hours=24), set_suspect_since=True
    )

    await _run(connection, decision)

    assert connection.statements() == [module._LOCK_REF_SQL, module._WAIT_REF_SQL]
    assert connection.params_of(module._WAIT_REF_SQL) == [
        {
            "provider": "youtube_music",
            "external_id": _BROWSE_ID,
            "until": _NOW + timedelta(hours=24),
            "now": _NOW,
            "set_suspect_since": True,
        }
    ]


@pytest.mark.parametrize("outcome", [RefreshOutcome.SUSPECT_WAIT, RefreshOutcome.BACKOFF])
async def test_waiting_outcomes_only_move_the_reservation(
    audited: list[Any], outcome: RefreshOutcome
) -> None:
    connection = _Connection(_MINE)

    await _run(connection, RefreshDecision(outcome, wait=timedelta(hours=3)))

    assert connection.statements() == [module._LOCK_REF_SQL, module._WAIT_REF_SQL]
    params = connection.params_of(module._WAIT_REF_SQL)[0]
    assert params["until"] == _NOW + timedelta(hours=3)
    assert params["set_suspect_since"] is False
    assert audited == []


@pytest.mark.parametrize(
    ("outcome", "reason"),
    [
        (RefreshOutcome.SKIP_CAP, "position_cap"),
        (RefreshOutcome.SKIP_NOT_IMPORTABLE, "not_importable"),
    ],
)
async def test_skips_audit_refresh_skipped_and_move_the_reservation(
    audited: list[Any], outcome: RefreshOutcome, reason: str
) -> None:
    connection = _Connection(_MINE)

    await _run(connection, RefreshDecision(outcome, wait=BACKOFF_WAIT))

    (entry,) = audited
    assert entry.action is AuditAction.CATALOG_ALBUM_IMPORT_REFRESH_SKIPPED
    assert entry.actor.kind is ActorKind.SYSTEM
    assert entry.change_summary.as_json() == {"browse_id": _BROWSE_ID, "reason": reason}
    assert connection.statements() == [module._LOCK_REF_SQL, module._WAIT_REF_SQL]
