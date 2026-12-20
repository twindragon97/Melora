"""Turno y bucle de ListenBrainz del worker, con lectores y acceso falsos."""

from __future__ import annotations

import asyncio
import logging

import pytest

from melora.personalization.graph_provider_access import (
    GraphProviderAccess,
    GraphProviderInputs,
    graph_provider_access,
)
from melora.worker import listenbrainz_loop as loop
from melora.worker.listenbrainz_reader import ReaderTurn

TOKEN = "00000000-0000-4000-8000-000000000000"


class _FakeReader:
    def __init__(self, turn: ReaderTurn) -> None:
        self._turn = turn
        self.calls: list[dict] = []

    async def run_turn(self, access: GraphProviderAccess, **kwargs: object) -> ReaderTurn:
        self.calls.append(kwargs)
        return self._turn


def _access(*, listenbrainz_enabled: bool) -> GraphProviderAccess:
    return graph_provider_access(
        GraphProviderInputs(
            lastfm_key_configured=False,
            lastfm_pro_required=False,
            lastfm_stopped=False,
            listenbrainz_token_configured=True,
            listenbrainz_reader_enabled=listenbrainz_enabled,
        )
    )


def _turn(
    access: GraphProviderAccess, artists: _FakeReader, tags: _FakeReader, token: str | None = TOKEN
) -> loop.ListenBrainzTurn:
    async def read_access() -> GraphProviderAccess:
        return access

    return loop.ListenBrainzTurn(
        artist_reader=artists,  # type: ignore[arg-type]
        tag_reader=tags,  # type: ignore[arg-type]
        read_access=read_access,
        read_token=lambda: token,
    )


async def test_sin_capacidades_pedibles_no_se_llama_a_los_lectores() -> None:
    artists, tags = _FakeReader(ReaderTurn(3)), _FakeReader(ReaderTurn(3))
    result = await _turn(_access(listenbrainz_enabled=False), artists, tags).run()
    assert result == ReaderTurn(0)
    assert artists.calls == [] and tags.calls == []


async def test_con_capacidades_pedibles_el_token_llega_al_lector_por_artista_y_se_suman_las_filas(
    caplog: pytest.LogCaptureFixture,
) -> None:
    artists, tags = _FakeReader(ReaderTurn(2)), _FakeReader(ReaderTurn(1))
    with caplog.at_level(logging.DEBUG):
        result = await _turn(_access(listenbrainz_enabled=True), artists, tags).run()
    assert result == ReaderTurn(3)
    assert artists.calls == [{"token": TOKEN}]
    assert len(tags.calls) == 1
    assert TOKEN not in caplog.text


async def test_un_limite_del_lector_por_artista_corta_el_turno() -> None:
    artists, tags = _FakeReader(ReaderTurn(1, "artist_tags")), _FakeReader(ReaderTurn(5))
    result = await _turn(_access(listenbrainz_enabled=True), artists, tags).run()
    assert result == ReaderTurn(1, "artist_tags")
    assert tags.calls == []


def test_la_espera_depende_de_lo_que_hizo_el_turno(monkeypatch: pytest.MonkeyPatch) -> None:
    # Base y espera de turno con filas valen lo mismo; se separan para ver qué rama responde.
    monkeypatch.setattr(loop, "RATE_LIMITED_BASE_SECONDS", 7.0)
    assert loop.seconds_before_next_turn(ReaderTurn(0), 0) == loop.IDLE_SECONDS
    assert loop.seconds_before_next_turn(ReaderTurn(4), 0) == loop.BUSY_SECONDS
    assert loop.seconds_before_next_turn(ReaderTurn(4, "similar_artists"), 0) == 7.0


def _waits_for(turns: list[ReaderTurn]) -> list[float]:
    count, waits = 0, []
    for turn in turns:
        count = loop.consecutive_limited_turns(turn, count)
        waits.append(loop.seconds_before_next_turn(turn, count))
    return waits


def test_los_limites_seguidos_sin_avance_duplican_la_espera_hasta_el_tope() -> None:
    limited = ReaderTurn(0, "track_duration")
    waits = _waits_for([limited] * 9)
    assert waits == [5, 10, 20, 40, 80, 160, 300, 300, 300]


def test_un_limite_con_filas_escritas_reinicia_la_cuenta() -> None:
    limited = ReaderTurn(0, "track_duration")
    progress = ReaderTurn(2, "track_duration")
    assert _waits_for([limited, limited, limited, progress, limited]) == [5, 10, 20, 5, 5]


def test_un_turno_sin_limite_reinicia_la_cuenta() -> None:
    limited = ReaderTurn(0, "track_duration")
    waits = _waits_for([limited, limited, ReaderTurn(0), limited])
    assert waits == [5, 10, loop.IDLE_SECONDS, 5]


async def test_el_bucle_escala_tras_limites_seguidos_y_un_fallo_no_toca_la_cuenta(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    delays: list[float] = []
    stop_event = asyncio.Event()
    real_wait_for = asyncio.wait_for

    async def fake_wait_for(awaitable: object, timeout: float) -> None:
        delays.append(timeout)
        awaitable.close()  # type: ignore[attr-defined]
        if len(delays) == 4:
            stop_event.set()

    monkeypatch.setattr(loop.asyncio, "wait_for", fake_wait_for)
    results: list[object] = [
        ReaderTurn(0, "x"),
        ReaderTurn(0, "x"),
        RuntimeError("boom"),
        ReaderTurn(0, "x"),
    ]

    async def run_turn() -> ReaderTurn:
        result = results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result  # type: ignore[return-value]

    await real_wait_for(loop.run_listenbrainz_loop(stop_event, run_turn=run_turn), timeout=5)
    assert delays == [5, 10, loop.IDLE_SECONDS, 20]


async def test_un_turno_roto_no_tumba_el_bucle_y_no_loguea_el_texto_del_error(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(loop, "IDLE_SECONDS", 0.01)
    stop_event = asyncio.Event()
    calls = 0

    async def run_turn() -> ReaderTurn:
        nonlocal calls
        calls += 1
        if calls == 2:
            stop_event.set()
        raise RuntimeError(f"Token {TOKEN}")

    with caplog.at_level(logging.DEBUG):
        await asyncio.wait_for(loop.run_listenbrainz_loop(stop_event, run_turn=run_turn), timeout=5)
    assert calls == 2
    assert "RuntimeError" in caplog.text
    assert TOKEN not in caplog.text
