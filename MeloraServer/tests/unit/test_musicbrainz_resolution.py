"""Trabajo del worker que vacia `musicbrainz_lookup`, con adaptador y conexion falsos."""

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
    run_musicbrainz_loop,
)
from melora.worker.musicbrainz_resolution import resolve_next_lookup as _resolve_next_lookup

NOW = datetime(2026, 10, 17, 12, 0, tzinfo=UTC)
MBID = "AAAAAAAA-1111-2222-3333-444444444444"
ARTIST = uuid.uuid4()


async def _no_wait(seconds: float) -> None:
    """Sustituye la espera posterior del turno para que las pruebas no esperen el segundo real."""


async def resolve_next_lookup(*args, **kwargs):  # noqa: ANN002, ANN003, ANN201
    kwargs.setdefault("pace", _no_wait)
    return await _resolve_next_lookup(*args, **kwargs)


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


def test_un_mbid_mal_formado_reintenta_con_backoff_exponencial() -> None:
    bad = MbidResult(MbidStatus.RESOLVED, mbid="no-es-uuid")
    first = plan_update(bad, 0, NOW)
    third = plan_update(bad, 2, NOW)
    assert (first.status, first.attempts) == ("failed", 1)
    assert first.next_attempt_at == NOW + timedelta(seconds=60)
    assert third.next_attempt_at == NOW + timedelta(seconds=240)


def test_deferred_until_respeta_retry_after_cuando_supera_al_minimo() -> None:
    limited = MbidResult(MbidStatus.RATE_LIMITED, retry_after_seconds=900.0)
    assert mr.deferred_until(limited, NOW) == NOW + timedelta(seconds=900)
    assert mr.deferred_until(MbidResult(MbidStatus.UNAVAILABLE), NOW) == NOW + timedelta(seconds=60)


def test_backoff_tiene_tope() -> None:
    assert backoff_seconds(50) == mr.BACKOFF_CAP_SECONDS


def test_tope_de_intentos_pasa_a_none() -> None:
    update = plan_update(
        MbidResult(MbidStatus.RESOLVED, mbid="no-es-uuid"), mr.MAX_ATTEMPTS - 1, NOW
    )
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

    def one(self) -> object:
        return SimpleNamespace(previous_value="0")

    def __iter__(self):
        return iter(self._value or [])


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
        merged_into: dict | None = None,
        owner_after_insert: object = None,
    ) -> None:
        self.owner_after_insert = owner_after_insert
        self.merged_into = merged_into or {}
        self.lock = lock
        self.due = due
        self.channel_owner = channel_owner
        self.insert_rowcount = insert_rowcount
        self.mbid_owner = mbid_owner
        self.statements: list[tuple[str, dict]] = []

    async def execute(self, statement: object, params: dict | None = None) -> _Result:
        sql = str(statement)
        self.statements.append((sql, params or {}))
        if "set_config('idle_in_transaction_session_timeout'" in sql:
            return _Result()
        if "set_config('lock_timeout'" in sql:
            return _Result()
        if "FROM artist WHERE id = ANY" in sql:
            ids = (params or {})["ids"]
            return _Result(
                [SimpleNamespace(id=i, merged_into_id=self.merged_into.get(i)) for i in ids]
            )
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
            inserted_already = any(s.startswith("INSERT") for s, _ in self.statements)
            if inserted_already and self.owner_after_insert is not None:
                return _Result(self.owner_after_insert)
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
    assert [sql for sql, _ in connection.statements if "pg_try_advisory_xact_lock" not in sql and "set_config" not in sql] == []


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


async def test_referencia_insertada_entre_la_lectura_y_el_insert_es_ya_enlazado() -> None:
    connection = _FakeConnection(insert_rowcount=0, mbid_owner=None, owner_after_insert=ARTIST)
    turn, _ = await _turn(connection, MbidResult(MbidStatus.RESOLVED, mbid=MBID))
    assert turn.link is LinkOutcome.ALREADY_LINKED


async def test_referencia_de_carrera_sobre_un_absorbido_se_resuelve_al_vivo() -> None:
    absorbed = uuid.uuid4()
    connection = _FakeConnection(
        insert_rowcount=0, mbid_owner=None, owner_after_insert=absorbed, merged_into={absorbed: ARTIST}
    )
    turn, _ = await _turn(connection, MbidResult(MbidStatus.RESOLVED, mbid=MBID))
    assert turn.link is LinkOutcome.ALREADY_LINKED


async def test_referencia_de_carrera_de_otro_artista_sigue_siendo_conflicto() -> None:
    connection = _FakeConnection(insert_rowcount=0, mbid_owner=None, owner_after_insert=uuid.uuid4())
    turn, _ = await _turn(connection, MbidResult(MbidStatus.RESOLVED, mbid=MBID))
    assert turn.link is LinkOutcome.CONFLICT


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


async def test_unavailable_no_gasta_intentos_y_solo_retrasa_la_fila() -> None:
    connection = _FakeConnection(due=("UCchan", 7))
    await _turn(connection, MbidResult(MbidStatus.UNAVAILABLE))
    updates = connection.sql_starting_with("UPDATE")
    assert len(updates) == 1
    sql, params = updates[0]
    assert "attempts" not in sql and "status" not in sql
    assert params == {"until": NOW + timedelta(seconds=60), "channel_id": "UCchan"}


async def test_rate_limited_no_gasta_intentos_y_retrasa_toda_la_cola_vencida() -> None:
    connection = _FakeConnection(due=("UCchan", 7))
    await _turn(connection, MbidResult(MbidStatus.RATE_LIMITED, retry_after_seconds=900.0))
    updates = connection.sql_starting_with("UPDATE")
    assert all("attempts" not in sql for sql, _ in updates)
    until = NOW + timedelta(seconds=900)
    assert updates[0][1] == {"until": until, "channel_id": "UCchan"}
    backlog_sql, backlog_params = updates[1]
    assert "WHERE status IN" in backlog_sql and backlog_params == {"until": until}


async def test_un_turno_que_lanza_aparta_la_fila_en_otra_transaccion() -> None:
    connection = _FakeConnection(due=("UCchan", 0))

    class _Boom:
        async def artist_for_channel(self, channel_id: str) -> MbidResult:
            raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        await resolve_next_lookup(_FakeEngine(connection), _Boom(), now=lambda: NOW)
    updates = connection.sql_starting_with("UPDATE")
    assert len(updates) == 1
    assert updates[0][1] == {"until": NOW + timedelta(seconds=60), "channel_id": "UCchan"}


async def test_un_fallo_antes_de_elegir_fila_no_aparta_nada() -> None:
    connection = _FakeConnection(due=None)

    class _EngineBoom(_FakeEngine):
        @asynccontextmanager
        async def begin(self):
            yield self._connection
            raise RuntimeError("commit")

    with pytest.raises(RuntimeError):
        await resolve_next_lookup(
            _EngineBoom(connection), _FakeProvider(MbidResult(MbidStatus.NOT_FOUND)),
            now=lambda: NOW,
        )
    assert connection.sql_starting_with("UPDATE") == []


class _RecordingPacer:
    def __init__(self, events: list[str]) -> None:
        self._events = events
        self.deferred: list[float] = []

    async def wait_turn(self) -> None:
        self._events.append("wait_turn")

    def defer(self, seconds: float) -> None:
        self.deferred.append(seconds)


async def test_el_turno_espera_el_limitador_antes_de_pedir_a_musicbrainz() -> None:
    events: list[str] = []

    class _Provider(_FakeProvider):
        async def artist_for_channel(self, channel_id: str) -> MbidResult:
            events.append("http")
            return await super().artist_for_channel(channel_id)

    await resolve_next_lookup(
        _FakeEngine(_FakeConnection()), _Provider(MbidResult(MbidStatus.NOT_FOUND)),
        now=lambda: NOW, pacer=_RecordingPacer(events),  # type: ignore[arg-type]
    )
    assert events == ["wait_turn", "http"]


async def test_el_turno_espera_tras_la_peticion_antes_de_soltar_la_transaccion_del_cerrojo() -> None:
    events: list[str] = []

    class _Engine:
        @asynccontextmanager
        async def begin(self):
            events.append("begin")
            yield _FakeConnection()
            events.append("commit")

    async def pace(seconds: float) -> None:
        events.append(f"pace {seconds}")

    class _Provider(_FakeProvider):
        async def artist_for_channel(self, channel_id: str) -> MbidResult:
            events.append("http")
            return await super().artist_for_channel(channel_id)

    await resolve_next_lookup(
        _Engine(), _Provider(MbidResult(MbidStatus.NOT_FOUND)), now=lambda: NOW, pace=pace,  # type: ignore[arg-type]
    )
    assert events == ["begin", "http", "pace 1.0", "commit"]


async def test_un_429_aplaza_el_limitador_compartido() -> None:
    pacer = _RecordingPacer([])
    await resolve_next_lookup(
        _FakeEngine(_FakeConnection()),
        _FakeProvider(MbidResult(MbidStatus.RATE_LIMITED, retry_after_seconds=30.0)),
        now=lambda: NOW, pacer=pacer,  # type: ignore[arg-type]
    )
    assert pacer.deferred == [30.0]


async def test_el_turno_sube_el_plazo_de_ociosidad_por_encima_de_la_peticion_http() -> None:
    from melora.providers.musicbrainz import TOTAL_DEADLINE_SECONDS

    connection = _FakeConnection()
    events: list[str] = []
    original_execute = connection.execute

    async def recording_execute(statement: object, params: dict | None = None) -> _Result:
        if "set_config('idle_in_transaction_session_timeout'" in str(statement):
            events.append("set_timeout")
        return await original_execute(statement, params)

    connection.execute = recording_execute  # type: ignore[method-assign]

    class _Provider(_FakeProvider):
        async def artist_for_channel(self, channel_id: str) -> MbidResult:
            events.append("http")
            return await super().artist_for_channel(channel_id)

    await resolve_next_lookup(
        _FakeEngine(connection), _Provider(MbidResult(MbidStatus.NOT_FOUND)),
        now=lambda: NOW,
    )

    assert events == ["set_timeout", "http"]
    timeout_sql, params = next(
        item for item in connection.statements if "idle_in_transaction_session_timeout" in item[0]
    )
    assert ", true)" in timeout_sql  # local a la transaccion del turno
    timeout_seconds = int(params["timeout_ms"]) / 1000
    assert timeout_seconds > TOTAL_DEADLINE_SECONDS + mr.MIN_SECONDS_BETWEEN_REQUESTS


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


def test_tras_rate_limited_se_espera_el_retry_after_y_si_no_hay_backoff_exponencial() -> None:
    limited = TurnResult(TurnKind.PROCESSED, MbidStatus.RATE_LIMITED, retry_after_seconds=42.0)
    bare = TurnResult(TurnKind.PROCESSED, MbidStatus.RATE_LIMITED)
    unavailable = TurnResult(TurnKind.PROCESSED, MbidStatus.UNAVAILABLE)
    plain = TurnResult(TurnKind.PROCESSED, MbidStatus.RESOLVED)
    assert mr._seconds_before_next_turn(limited, 1) == 42.0
    assert [mr._seconds_before_next_turn(bare, n) for n in (1, 2, 3)] == [60.0, 120.0, 240.0]
    assert mr._seconds_before_next_turn(unavailable, 2) == 120.0
    assert mr._seconds_before_next_turn(plain) == 0.0
    assert mr._seconds_before_next_turn(TurnResult(TurnKind.IDLE)) == mr.IDLE_SECONDS
    assert mr.MIN_SECONDS_BETWEEN_REQUESTS >= 1.0


async def test_el_contador_de_backoff_crece_con_los_fallos_seguidos_y_se_reinicia_con_un_exito(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[int] = []
    real = mr._seconds_before_next_turn

    def spy(turn: TurnResult, consecutive: int = 0) -> float:
        seen.append(consecutive)
        return real(turn, consecutive)

    monkeypatch.setattr(mr, "_seconds_before_next_turn", spy)
    statuses = iter(
        [MbidStatus.RATE_LIMITED, MbidStatus.UNAVAILABLE, MbidStatus.RESOLVED, MbidStatus.RATE_LIMITED]
    )
    stop = asyncio.Event()

    async def run_turn() -> TurnResult:
        status = next(statuses)
        if status is MbidStatus.RATE_LIMITED and len(seen) == 3:
            stop.set()
        return TurnResult(TurnKind.PROCESSED, status)

    await asyncio.wait_for(
        run_musicbrainz_loop(stop, is_enabled=True, run_turn=run_turn, sleep_scale=0.0), timeout=5
    )
    assert seen == [1, 2, 0, 1]


def test_unusable_cuenta_un_intento_con_backoff_por_fila_y_no_es_transitorio() -> None:
    first = plan_update(MbidResult(MbidStatus.UNUSABLE), 0, NOW)
    third = plan_update(MbidResult(MbidStatus.UNUSABLE), 2, NOW)
    assert (first.status, first.attempts) == ("failed", 1)
    assert third.next_attempt_at == NOW + timedelta(seconds=240)
    assert MbidStatus.UNUSABLE not in mr._TRANSIENT_STATUSES
    turn = TurnResult(TurnKind.PROCESSED, MbidStatus.UNUSABLE)
    assert mr._seconds_before_next_turn(turn, 5) == 0.0


def test_la_espera_global_tiene_tope_de_15_minutos_pero_la_de_fila_no() -> None:
    unavailable = TurnResult(TurnKind.PROCESSED, MbidStatus.UNAVAILABLE)
    assert mr._seconds_before_next_turn(unavailable, 30) == 15 * 60.0
    assert backoff_seconds(30) == mr.BACKOFF_CAP_SECONDS


async def test_un_canal_que_siempre_es_unusable_acaba_none_tras_8_turnos() -> None:
    attempts, status = 0, "pending"
    for turn_number in range(1, mr.MAX_ATTEMPTS + 1):
        connection = _FakeConnection(due=("UCchan", attempts))
        await _turn(connection, MbidResult(MbidStatus.UNUSABLE))
        params = connection.sql_starting_with("UPDATE")[0][1]
        status, attempts = params["status"], params["attempts"]
        assert status == ("none" if turn_number == mr.MAX_ATTEMPTS else "failed")
    assert (status, attempts) == ("none", 0)


async def test_un_canal_que_siempre_es_unavailable_nunca_llega_a_none() -> None:
    for _ in range(mr.MAX_ATTEMPTS * 2):
        connection = _FakeConnection(due=("UCchan", 7))
        await _turn(connection, MbidResult(MbidStatus.UNAVAILABLE))
        sql, _ = connection.sql_starting_with("UPDATE")[0]
        assert "status" not in sql and "attempts" not in sql


async def test_si_la_limpieza_tras_un_turno_fallido_falla_se_avisa_sin_traza(
    caplog: pytest.LogCaptureFixture,
) -> None:
    class _Boom:
        async def artist_for_channel(self, channel_id: str) -> MbidResult:
            raise RuntimeError("boom")

    class _CleanupFails(_FakeEngine):
        calls = 0

        @asynccontextmanager
        async def begin(self):
            type(self).calls += 1
            if type(self).calls == 2:
                raise OSError("db caida")
            yield self._connection

    with caplog.at_level("WARNING"), pytest.raises(RuntimeError, match="boom"):
        await resolve_next_lookup(_CleanupFails(_FakeConnection()), _Boom(), now=lambda: NOW)
    records = [r for r in caplog.records if "apartar la fila" in r.message]
    assert len(records) == 1
    assert records[0].levelname == "WARNING" and records[0].exc_info is None


async def test_el_mbid_se_inserta_sobre_el_artista_vivo_del_canal() -> None:
    survivor = uuid.uuid4()
    connection = _FakeConnection(merged_into={ARTIST: survivor})
    await _turn(connection, MbidResult(MbidStatus.RESOLVED, mbid=MBID))
    assert connection.sql_starting_with("INSERT")[0][1]["artist_id"] == survivor


async def test_mbid_de_un_absorbido_cuyo_vivo_es_el_dueno_es_ya_enlazado() -> None:
    survivor, absorbed = uuid.uuid4(), uuid.uuid4()
    connection = _FakeConnection(
        channel_owner=survivor, insert_rowcount=0, mbid_owner=absorbed, merged_into={absorbed: survivor}
    )
    turn, _ = await _turn(connection, MbidResult(MbidStatus.RESOLVED, mbid=MBID))
    assert turn.link is LinkOutcome.ALREADY_LINKED
