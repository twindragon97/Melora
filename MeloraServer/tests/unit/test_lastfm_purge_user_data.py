"""`purge_lastfm_user_data`: la UNICA definicion del orden de desvincular Last.fm (M25 P6).

Esta es la unica prueba que conoce el orden. Las de `LastFmLinkStore.unlink` y de la reaplicacion comprueban que
LLAMAN a esta funcion; si alguien reordena la secuencia, cambia aqui y en los dos caminos a la vez, y ninguna otra
prueba lleva una copia de la lista.
"""

from __future__ import annotations

import asyncio
import inspect
import uuid
from types import SimpleNamespace

import pytest

from melora.lastfm import link_store
from melora.lastfm.link_store import purge_lastfm_user_data
from melora.lastfm.signal_purge import PUBLISHED_AFTER_UNLINK

USER_ID = uuid.UUID("11111111-1111-1111-1111-111111111111")

EXPECTED_ORDER = [
    "scrobble_outbox",
    "lastfm_love_queue",
    "lastfm_love_sent",
    "purge_and_publish",
    "generated_data",
    "loved_data",
    "lastfm_link",
    "lastfm_link_pending",
]


class _Result:
    def __init__(self, rowcount: int, row: object | None) -> None:
        self.rowcount = rowcount
        self._row = row

    def first(self) -> object | None:
        return self._row


class RecordingConnection:
    """Registra el orden de las sentencias y las purgas; `has_link` decide si `DELETE ... RETURNING` devuelve fila."""

    def __init__(self, *, has_link: bool = True) -> None:
        self.steps: list[str] = []
        self.purge_args: list[tuple[tuple[str, str], bool]] = []
        self._has_link = has_link

    async def execute(self, statement, params=None) -> _Result:
        assert params == {"user_id": USER_ID}
        table = str(statement).split()[2]
        self.steps.append(table)
        is_link = table == "lastfm_link"
        return _Result(1, SimpleNamespace(user_id=USER_ID) if is_link and self._has_link else None)


def install_recording_purges(monkeypatch: pytest.MonkeyPatch, connection: RecordingConnection) -> None:
    async def purge_and_publish(conn, user_id, published_after, *, always_notify):
        conn.steps.append("purge_and_publish")
        conn.purge_args.append((published_after, always_notify))
        return SimpleNamespace(signals=3, syncs=2)

    async def generated(conn, user_id) -> None:
        conn.steps.append("generated_data")

    async def loved(conn, user_id) -> None:
        conn.steps.append("loved_data")

    monkeypatch.setattr(link_store, "purge_and_publish", purge_and_publish)
    monkeypatch.setattr(link_store, "delete_generated_data", generated)
    monkeypatch.setattr(link_store, "purge_loved_data", loved)


def test_the_sequence_is_defined_here_in_this_order(monkeypatch: pytest.MonkeyPatch) -> None:
    connection = RecordingConnection()
    install_recording_purges(monkeypatch, connection)
    result = asyncio.run(purge_lastfm_user_data(connection, USER_ID, purge_user_data=True))
    assert connection.steps == EXPECTED_ORDER
    assert connection.purge_args == [(PUBLISHED_AFTER_UNLINK, True)]
    assert (result.outbox, result.loves_queued, result.loves_sent, result.signals, result.syncs) == (1, 1, 1, 3, 2)
    assert result.link_deleted is True
    assert result.pending_deleted is True


def test_without_user_data_only_the_link_and_the_pending_are_deleted(monkeypatch: pytest.MonkeyPatch) -> None:
    """Lo que hacia `unlink` cuando no habia vinculo: ni datos ni purgas."""
    connection = RecordingConnection(has_link=False)
    install_recording_purges(monkeypatch, connection)
    result = asyncio.run(purge_lastfm_user_data(connection, USER_ID, purge_user_data=False))
    assert connection.steps == ["lastfm_link", "lastfm_link_pending"]
    assert result.link_deleted is False
    assert (result.outbox, result.signals) == (0, 0)


def test_the_data_is_purged_even_if_the_copy_has_no_link_row(monkeypatch: pytest.MonkeyPatch) -> None:
    """Es el caso de la reaplicacion: el estado final no depende de que hubiera fila de vinculo."""
    connection = RecordingConnection(has_link=False)
    install_recording_purges(monkeypatch, connection)
    result = asyncio.run(purge_lastfm_user_data(connection, USER_ID, purge_user_data=True))
    assert connection.steps == EXPECTED_ORDER
    assert result.link_deleted is False


def test_the_live_unlink_calls_the_shared_sequence_and_does_not_repeat_it() -> None:
    source = inspect.getsource(link_store.LastFmLinkStore.unlink)
    assert "purge_lastfm_user_data(" in source
    for repeated in ("_DELETE_ALL_SCROBBLES", "_DELETE_LINK", "_DELETE_PENDING", "purge_loved_data", "purge_and_publish"):
        assert repeated not in source
