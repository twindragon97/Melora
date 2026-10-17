"""Trabajo del worker que vacia `musicbrainz_lookup` (M10 S27), con adaptador y conexion falsos."""

from __future__ import annotations

import asyncio
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from melora.providers.musicbrainz import MbidResult, MbidStatus
from melora.worker import musicbrainz_resolution as mr
from melora.worker.musicbrainz_resolution import (
    LinkOutcome,
    TurnKind,
    TurnResult,
    backoff_seconds,
    plan_update,
    resolve_next_lookup,
    run_musicbrainz_loop,
)

NOW = datetime(2026, 10, 17, 12, 0, tzinfo=UTC)
MBID = "AAAAAAAA-1111-2222-3333-444444444444"
ARTIST = uuid.uuid4()


# --- plan_update -------------------------------------------------------------------


def test_resolved_se_guarda_en_minusculas_y_no_vuelve_a_vencer_pronto() -> None:
    update = plan_update(MbidResult(MbidStatus.RESOLVED, mbid=MBID), 3, NOW)
    assert (update.status, update.mbid, update.attempts) == ("resolved", MBID.lower(), 0)
    assert update.next_attempt_at > NOW + timedelta(days=365)


@pytest.mark.parametrize("status", [MbidStatus.NOT_FOUND, MbidStatus.AMBIGUOUS])
def test_not_found_y_ambiguo_son_cache_negativa_de_30_dias(status: MbidStatus) -> None:
    update = plan_update(MbidResult(status), 2, NOW)
    assert (update.status, update.mbid, update.attempts) == ("none", None, 0)
    assert update.next_attempt_at == NOW + timedelta(days=30)


def test_unavailable_reintenta_con_backoff_exponencial() -> None:
    first = plan_update(MbidResult(MbidStatus.UNAVAILABLE), 0, NOW)
    third = plan_update(MbidResult(MbidStatus.UNAVAILABLE), 2, NOW)
    assert (first.status, first.attempts) == ("failed", 1)
    assert first.next_attempt_at == NOW + timedelta(seconds=60)
    assert third.next_attempt_at == NOW + timedelta(seconds=240)


def test_rate_limited_respeta_retry_after_cuando_supera_al_backoff() -> None:
    update = plan_update(MbidResult(MbidStatus.RATE_LIMITED, retry_after_seconds=900.0), 0, NOW)
    assert update.next_attempt_at == NOW + timedelta(seconds=900)


def test_backoff_tiene_tope() -> None:
    assert backoff_seconds(50) == mr.BACKOFF_CAP_SECONDS


def test_tope_de_intentos_pasa_a_none() -> None:
    update = plan_update(MbidResult(MbidStatus.UNAVAILABLE), mr.MAX_ATTEMPTS - 1, NOW)
    assert (update.status, update.attempts) == ("none", 0)
    assert update.next_attempt_at == NOW + timedelta(days=30)


def test_mbid_mal_formado_cuenta_como_fallo_no_como_resuelto() -> None:
    update = plan_update(MbidResult(MbidStatus.RESOLVED, mbid="no-es-uuid"), 0, NOW)
    assert update.status == "failed"


# --- resolve_next_lookup -----------------------------------------------------------


class _Result:
    def __init__(self, value: object = None, rowcount: int = 0) -> None:
        self._value = value
        self.rowcount = rowcount

    def scalar_one(self) -> object:
        return self._value

    def scalar_one_or_none(self) -> object:
        return self._value

    def first(self) -> object:
        return self._value


class _FakeConnection:
    """Responde por fragmento de SQL y guarda cada sentencia para inspeccionarla."""

    def __init__(
        self,
        *,
        lock: bool = True,
        due: tuple[str, int] | None = ("UCchan", 0),
        channel_owner: object = ARTIST,
        insert_rowcount: int = 1,
        mbid_owner: object = None,
    ) -> None:
        self.lock = lock
        self.due = due
        self.channel_owner = channel_owner
        self.insert_rowcount = insert_rowcount
        self.mbid_owner = mbid_owner
        self.statements: list[tuple[str, dict]] = []

    async def execute(self, statement: object, params: dict | None = None) -> _Result:
        sql = str(statement)
        self.statements.append((sql, params or {}))
        if "pg_try_advisory_xact_lock" in sql:
            return _Result(self.lock)
        if "FROM musicbrainz_lookup" in sql:
            row = None if self.due is None else SimpleNamespace(channel_id=self.due[0], attempts=self.due[1])
            return _Result(row)
        if sql.startswith("UPDATE"):
            return _Result()
        if "INSERT INTO artist_provider_ref" in sql:
            return _Result(rowcount=self.insert_rowcount)
        if "FROM artist_provider_ref" in sql and (params or {}).get("ytm"):
            return _Result(self.channel_owner)
        if "FROM artist_provider_ref" in sql:
            return _Result(self.mbid_owner)
        raise AssertionError(sql)

    def sql_starting_with(self, prefix: str) -> list[tuple[str, dict]]:
        return [item for item in self.statements if item[0].startswith(prefix)]


class _FakeEngine:
    def __init__(self, connection: _FakeConnection) -> None:
        self._connection = connection

    @asynccontextmanager
    async def begin(self):
        yield self._connection


class _FakeProvider:
    def __init__(self, result: MbidResult) -> None:
        self._result = result
        self.calls: list[str] = []

    async def artist_for_channel(self, channel_id: str) -> MbidResult:
        self.calls.append(channel_id)
        return self._result


async def _turn(connection: _FakeConnection, result: MbidResult) -> tuple[TurnResult, _FakeProvider]:
    provider = _FakeProvider(result)
    turn = await resolve_next_lookup(_FakeEngine(connection), provider, now=lambda: NOW)
    return turn, provider


async def test_sin_el_lock_no_pregunta_a_nadie_ni_escribe() -> None:
    connection = _FakeConnection(lock=False)
    turn, provider = await _turn(connection, MbidResult(MbidStatus.RESOLVED, mbid=MBID))
    assert turn.kind is TurnKind.SKIPPED
    assert provider.calls == []
    assert len(connection.statements) == 1


async def test_sin_filas_vencidas_no_hay_peticion() -> None:
    connection = _FakeConnection(due=None)
    turn, provider = await _turn(connection, MbidResult(MbidStatus.RESOLVED, mbid=MBID))
    assert turn.kind is TurnKind.IDLE
    assert provider.calls == []
    assert connection.sql_starting_with("UPDATE") == []


async def test_resuelto_actualiza_la_fila_y_enlaza_al_artista_del_canal() -> None:
    connection = _FakeConnection()
    turn, provider = await _turn(connection, MbidResult(MbidStatus.RESOLVED, mbid=MBID))
    assert provider.calls == ["UCchan"]
    assert turn.link is LinkOutcome.LINKED
    _, update_params = connection.sql_starting_with("UPDATE")[0]
    assert (update_params["status"], update_params["mbid"]) == ("resolved", MBID.lower())
    insert_sql, insert_params = connection.sql_starting_with("INSERT")[0]
    assert "ON CONFLICT DO NOTHING" in insert_sql
    assert insert_params["artist_id"] == ARTIST
    assert insert_params["mbid"] == MBID.lower()
    assert insert_params["mb"] == "musicbrainz"


async def test_mbid_de_otro_artista_es_conflicto_y_no_se_fusiona() -> None:
    connection = _FakeConnection(insert_rowcount=0, mbid_owner=uuid.uuid4())
    turn, _ = await _turn(connection, MbidResult(MbidStatus.RESOLVED, mbid=MBID))
    assert turn.link is LinkOutcome.CONFLICT
    assert len(connection.sql_starting_with("INSERT")) == 1
    assert connection.sql_starting_with("DELETE") == []


async def test_misma_referencia_ya_puesta_no_es_conflicto() -> None:
    connection = _FakeConnection(insert_rowcount=0, mbid_owner=ARTIST)
    turn, _ = await _turn(connection, MbidResult(MbidStatus.RESOLVED, mbid=MBID))
    assert turn.link is LinkOutcome.ALREADY_LINKED


async def test_canal_sin_artista_en_el_catalogo_resuelve_pero_no_enlaza() -> None:
    connection = _FakeConnection(channel_owner=None)
    turn, _ = await _turn(connection, MbidResult(MbidStatus.RESOLVED, mbid=MBID))
    assert turn.link is LinkOutcome.NO_CATALOG_ARTIST
    assert connection.sql_starting_with("INSERT") == []
    assert connection.sql_starting_with("UPDATE")[0][1]["status"] == "resolved"


async def test_not_found_guarda_negativo_y_no_enlaza() -> None:
    connection = _FakeConnection()
    turn, _ = await _turn(connection, MbidResult(MbidStatus.NOT_FOUND))
    assert turn.link is None
    _, params = connection.sql_starting_with("UPDATE")[0]
    assert (params["status"], params["mbid"], params["next_attempt_at"]) == (
        "none",
        None,
        NOW + timedelta(days=30),
    )
    assert connection.sql_starting_with("INSERT") == []


async def test_unavailable_incrementa_intentos() -> None:
    connection = _FakeConnection(due=("UCchan", 2))
    await _turn(connection, MbidResult(MbidStatus.UNAVAILABLE))
    _, params = connection.sql_starting_with("UPDATE")[0]
    assert (params["status"], params["attempts"]) == ("failed", 3)


async def test_disabled_no_escribe_nada() -> None:
    connection = _FakeConnection()
    turn, _ = await _turn(connection, MbidResult(MbidStatus.DISABLED))
    assert turn.kind is TurnKind.IDLE
    assert connection.sql_starting_with("UPDATE") == []


# --- run_musicbrainz_loop ----------------------------------------------------------


async def test_apagado_avisa_una_vez_y_no_ejecuta_turnos(caplog: pytest.LogCaptureFixture) -> None:
    calls: list[int] = []

    async def run_turn() -> TurnResult:
        calls.append(1)
        return TurnResult(TurnKind.IDLE)

    with caplog.at_level("WARNING"):
        await asyncio.wait_for(
            run_musicbrainz_loop(asyncio.Event(), is_enabled=False, run_turn=run_turn), timeout=2
        )
    assert calls == []
    assert sum("capa apagada" in record.message for record in caplog.records) == 1


async def test_un_turno_que_falla_no_mata_el_bucle() -> None:
    stop = asyncio.Event()
    calls: list[int] = []

    async def run_turn() -> TurnResult:
        calls.append(1)
        if len(calls) == 2:
            stop.set()
        raise RuntimeError("boom")

    await asyncio.wait_for(
        run_musicbrainz_loop(stop, is_enabled=True, run_turn=run_turn, sleep_scale=0.0), timeout=5
    )
    assert len(calls) == 2


def test_tras_rate_limited_se_espera_el_retry_after_y_si_no_hay_el_minimo() -> None:
    limited = TurnResult(TurnKind.PROCESSED, MbidStatus.RATE_LIMITED, retry_after_seconds=42.0)
    plain = TurnResult(TurnKind.PROCESSED, MbidStatus.RESOLVED)
    assert mr._seconds_before_next_turn(limited) == 42.0
    assert mr._seconds_before_next_turn(plain) == mr.MIN_SECONDS_BETWEEN_REQUESTS
    assert mr._seconds_before_next_turn(TurnResult(TurnKind.IDLE)) == mr.IDLE_SECONDS
    assert mr.MIN_SECONDS_BETWEEN_REQUESTS >= 1.0
