"""`paused_until` de `GET /me/spotify-imports/{id}` (M20 §2.5): sale del runner, no de la base."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

from melora.interfaces.http.routes.spotify_imports import import_body, paused_until_of
from melora.library.playlist_import_store import ImportCounts, ImportRecord

USER = uuid.uuid4()
UNTIL = datetime(2026, 10, 30, 8, 0, tzinfo=UTC)


def _counts(pending: int) -> ImportCounts:
    return ImportCounts(
        matched=0, already_on_server=0, downloaded=0, pending=pending,
        needs_pick=0, not_found=0, download_failed=0,
    )


def _record(pending: int) -> ImportRecord:
    return ImportRecord(
        id=uuid.uuid4(), state="resolving", failure_class=None, origin_provider="spotify",
        origin_external_id="x" * 22, playlist_id=uuid.uuid4(), playlist_name="Lista",
        download_requested=False, bulk_id=None, source_total=3, skipped_local=0,
        skipped_episode=0, created_at=UNTIL, finished_at=None, counts=_counts(pending),
    )


def _request(runner: object | None) -> SimpleNamespace:
    state = SimpleNamespace() if runner is None else SimpleNamespace(playlist_import_runner=runner)
    return SimpleNamespace(app=SimpleNamespace(state=state))


class _Runner:
    def paused_until(self, user_id: uuid.UUID) -> datetime | None:
        return UNTIL if user_id == USER else None


def test_el_get_expone_la_pausa_del_runner_si_quedan_filas_pendientes() -> None:
    record = _record(pending=2)
    paused = paused_until_of(_request(_Runner()), USER, record)
    assert paused == UNTIL
    assert import_body(record, paused)["paused_until"] is not None


def test_sin_pendientes_sin_runner_o_de_otro_usuario_es_null() -> None:
    assert paused_until_of(_request(_Runner()), USER, _record(pending=0)) is None
    assert paused_until_of(_request(None), USER, _record(pending=2)) is None
    assert paused_until_of(_request(_Runner()), uuid.uuid4(), _record(pending=2)) is None
    assert import_body(_record(pending=2))["paused_until"] is None
