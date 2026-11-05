"""S7: el turno de lectura de señales, con dobles de turnos, almacén, puerta, pacer y cliente."""

from __future__ import annotations

import asyncio
import logging
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.exc import DataError, OperationalError, ProgrammingError

from melora.lastfm.gate import GateState, StopReason
from melora.lastfm.pacer import Priority
from melora.lastfm.signal_store import DISCARDED, LinkGuard, LovedPageWrite, SignalWrite
from melora.lastfm.signal_turn_store import SignalTurn
from melora.lastfm.signal_turns import DueSignal
from melora.providers.lastfm_client import LastFmError, LastFmReadError, LastFmReadErrorKind
from melora.worker.signal_reader import SignalReader

NOW = datetime(2026, 10, 31, 12, 0, 0, tzinfo=UTC)
USER = uuid.UUID(int=9)
USERNAME = "NombreSecretoDeLastFm"
OPEN = GateState(None, None, 0)
TOP_ARTISTS_BODY = {"topartists": {"artist": [{"name": "Artista Uno", "playcount": "5"}]}}
LOVED_BODY = {
    "lovedtracks": {
        "track": [{"name": "Pista", "artist": {"name": "Artista"}, "date": {"uts": "1761800000"}}],
        "@attr": {"total": "450", "totalPages": "3"},
    }
}
OK = SignalWrite(True, "ok", True)


def _due(signal: str, *, failures: int = 0, cursor: int | None = None, current_pass: int = 0) -> DueSignal:
    return DueSignal(signal, NOW - timedelta(minutes=1), failures, cursor, current_pass)


class FakeTurns:
    def __init__(self, due: list[DueSignal], *, has_turn: bool = True) -> None:
        self.due = list(due)
        self.has_turn = has_turn
        self.claims = 0

    async def claim_turn(self, now: datetime, *, idle_users=()) -> SignalTurn | None:  # noqa: ANN001
        self.claims += 1
        self.idle_users = frozenset(idle_users)
        return SignalTurn(LinkGuard(USER, USERNAME.lower()), USERNAME) if self.has_turn else None

    async def due_signals(self, user_id: uuid.UUID, now: datetime) -> list[DueSignal]:
        return list(self.due)

    def done(self, signal: str) -> None:
        self.due = [item for item in self.due if item.signal != signal]


class FakeSignals:
    """Anota cada escritura y, como el almacén real, deja de estar vencida la señal que se leyó."""

    def __init__(self, turns: FakeTurns) -> None:
        self._turns = turns
        self.calls: list[tuple[str, tuple, dict]] = []
        self.apply = True
        self.sweep_pass = 4

    def _write(self, name: str, signal: str, args: tuple, kwargs: dict) -> None:
        self.calls.append((name, args, kwargs))
        if self.apply:
            self._turns.done(signal)

    async def replace_signal(self, guard, signal, rows, **kwargs):  # noqa: ANN001, ANN201
        self._write("replace_signal", signal, (signal, list(rows)), kwargs)
        return OK if self.apply else DISCARDED

    async def merge_loved_incremental(self, guard, rows, **kwargs):  # noqa: ANN001, ANN201
        self._write("merge_loved_incremental", "loved_incremental", (list(rows),), kwargs)
        return OK if self.apply else DISCARDED

    async def start_loved_sweep(self, guard, **kwargs) -> int:  # noqa: ANN001, ANN003
        self.calls.append(("start_loved_sweep", (), kwargs))
        return self.sweep_pass

    async def record_loved_page(self, guard, **kwargs):  # noqa: ANN001, ANN003, ANN201
        self._write("record_loved_page", "loved_full", (), kwargs)
        return LovedPageWrite(self.apply)

    async def record_failure(self, guard, signal, outcome, **kwargs):  # noqa: ANN001, ANN003, ANN201
        self.calls.append(("record_failure", (signal, outcome), kwargs))
        if self.apply:
            self._turns.done(signal)
        return SignalWrite(self.apply, outcome)

    def names(self) -> list[str]:
        return [name for name, _, _ in self.calls]


class FakeGate:
    def __init__(self, state: GateState = OPEN) -> None:
        self._state = state
        self.failures: list[LastFmError] = []

    async def state(self) -> GateState:
        return self._state

    async def record_auth_failure(self, error: LastFmError) -> None:
        self.failures.append(error)


class FakePacer:
    def __init__(self, granted: int | None = None) -> None:
        """`granted`: cuántos permisos concede antes de negar; `None`, todos."""
        self.remaining = granted
        self.priorities: list[Priority] = []
        self.successes: list[int] = []
        self.inside = False

    @asynccontextmanager
    async def permit(self, priority: Priority):  # noqa: ANN201
        self.priorities.append(priority)
        granted = self.remaining is None or self.remaining > 0
        if granted and self.remaining is not None:
            self.remaining -= 1
        self.inside = True
        try:
            yield granted
        finally:
            self.inside = False

    async def note_success(self) -> None:
        self.successes.append(1)


class FakeClient:
    def __init__(self, pacer: FakePacer, outcome=None) -> None:  # noqa: ANN001
        self._pacer = pacer
        self.outcome = outcome
        self.calls: list[tuple[str, dict[str, str]]] = []
        self.had_permit: list[bool] = []

    def read(self, method: str, params: dict[str, str]) -> dict[str, object]:
        self.had_permit.append(self._pacer.inside)
        self.calls.append((method, params))
        if isinstance(self.outcome, Exception):
            raise self.outcome
        if self.outcome is not None:
            return self.outcome
        return LOVED_BODY if method == "user.getLovedTracks" else TOP_ARTISTS_BODY


def _reader(
    due: list[DueSignal],
    *,
    pacer: FakePacer | None = None,
    outcome=None,  # noqa: ANN001
    gate: FakeGate | None = None,
    calls_per_turn: int = 5,
    has_turn: bool = True,
) -> tuple[SignalReader, FakeTurns, FakeSignals, FakeGate, FakePacer, FakeClient]:
    turns = FakeTurns(due, has_turn=has_turn)
    signals = FakeSignals(turns)
    gate = gate or FakeGate()
    pacer = pacer or FakePacer()
    client = FakeClient(pacer, outcome)
    reader = SignalReader(
        turns,  # type: ignore[arg-type]
        signals,  # type: ignore[arg-type]
        gate,  # type: ignore[arg-type]
        pacer,  # type: ignore[arg-type]
        client,
        calls_per_turn=calls_per_turn,
        idle_seconds=5,
        clock=lambda: NOW,
        jitter=lambda: 0.0,
    )
    return reader, turns, signals, gate, pacer, client


def _run(reader: SignalReader) -> bool:
    return asyncio.run(reader.run_turn())


@pytest.mark.parametrize(
    "state",
    [GateState(StopReason.SUSPENDED, None, 0), GateState(None, NOW, 1)],
    ids=["parada", "disyuntor abierto"],
)
def test_con_la_puerta_cerrada_no_se_reclama_ni_se_pide_permiso(state: GateState) -> None:
    reader, turns, _, _, pacer, client = _reader([_due("recent")], gate=FakeGate(state))
    assert _run(reader) is False
    assert (turns.claims, pacer.priorities, client.calls) == (0, [], [])


def test_sin_turno_no_hay_peticiones() -> None:
    reader, _, _, _, pacer, client = _reader([], has_turn=False)
    assert _run(reader) is False
    assert (pacer.priorities, client.calls) == ([], [])


def test_sin_permiso_el_turno_cede_sin_leer_ni_escribir() -> None:
    reader, _, signals, _, pacer, client = _reader([_due("recent"), _due("loved_incremental")], pacer=FakePacer(0))
    assert _run(reader) is False
    assert pacer.priorities == [Priority.P3]  # pide la clase de la más urgente y no insiste
    assert (client.calls, signals.calls) == ([], [])


def test_pide_permiso_de_la_clase_de_cada_senal_y_lee_dentro_del_permiso() -> None:
    due = [_due("loved_full", cursor=1, current_pass=2), _due("top_artists_1month"), _due("loved_incremental")]
    reader, _, _, _, pacer, client = _reader(due)
    assert _run(reader) is True
    assert pacer.priorities == [Priority.P3, Priority.P4, Priority.P5]
    assert client.had_permit == [True, True, True]
    assert [method for method, _ in client.calls] == [
        "user.getLovedTracks", "user.getTopArtists", "user.getLovedTracks",
    ]


def test_un_turno_no_pasa_de_calls_per_turn() -> None:
    due = [_due(signal) for signal in ("top_artists_1month", "top_artists_overall", "recent", "loved_incremental")]
    reader, turns, _, _, _, client = _reader(due, calls_per_turn=2)
    assert _run(reader) is True
    assert len(client.calls) == 2
    assert len(turns.due) == 2


def test_cuando_se_acaba_el_permiso_a_mitad_de_turno_lo_hecho_cuenta() -> None:
    reader, turns, _, _, pacer, client = _reader([_due("loved_incremental"), _due("recent")], pacer=FakePacer(1))
    assert _run(reader) is True
    assert len(client.calls) == 1
    assert len(pacer.priorities) == 2
    assert [item.signal for item in turns.due] == ["recent"]


def test_un_exito_guarda_y_se_cuenta() -> None:
    due = [_due("top_artists_1month")]
    reader, _, signals, _, pacer, _ = _reader(due, calls_per_turn=1)
    assert _run(reader) is True
    assert signals.names() == ["replace_signal"]
    assert pacer.successes == [1]


def test_top_artists_guarda_las_filas_del_periodo() -> None:
    reader, _, signals, _, _, _ = _reader([_due("top_artists_overall")])
    _run(reader)
    name, args, kwargs = signals.calls[0]
    assert (name, args[0]) == ("replace_signal", "top_artists_overall")
    assert [(row.kind, row.period, row.artist_name) for row in args[1]] == [("top_artist", "overall", "Artista Uno")]
    assert kwargs["next_due_at"] == NOW + timedelta(days=7)


def test_loved_full_sin_cursor_abre_barrido_y_pide_la_pagina_1() -> None:
    reader, _, signals, _, _, client = _reader([_due("loved_full")], calls_per_turn=1)
    _run(reader)
    assert signals.names() == ["start_loved_sweep", "record_loved_page"]
    assert client.calls[0][1]["page"] == "1"
    kwargs = signals.calls[1][2]
    assert (kwargs["sweep_pass"], kwargs["page"], kwargs["total_pages"]) == (4, 1, 3)


def test_loved_full_con_cursor_continua_el_barrido_sin_abrir_otro() -> None:
    reader, _, signals, _, _, client = _reader([_due("loved_full", cursor=2, current_pass=7)], calls_per_turn=1)
    _run(reader)
    assert "start_loved_sweep" not in signals.names()
    assert client.calls[0][1]["page"] == "2"
    kwargs = signals.calls[0][2]
    assert (kwargs["sweep_pass"], kwargs["page"]) == (7, 2)


def test_un_29_baja_por_la_puerta_no_suma_fallo_y_acaba_el_turno() -> None:
    error = LastFmReadError(LastFmReadErrorKind.RATE_LIMITED, "user.getTopArtists", 29)
    reader, _, signals, gate, _, client = _reader([_due("top_artists_1month"), _due("recent")], outcome=error)
    assert _run(reader) is True
    assert len(client.calls) == 1
    assert [error.error_code for error in gate.failures] == [29]
    name, args, kwargs = signals.calls[0]
    assert (name, args) == ("record_failure", ("top_artists_1month", "transient"))
    assert kwargs["counts_as_failure"] is False


def test_un_26_para_la_instancia_por_la_puerta_y_acaba_el_turno() -> None:
    error = LastFmReadError(LastFmReadErrorKind.INSTANCE_REJECTED, "user.getTopArtists", 26)
    reader, _, _, gate, _, client = _reader([_due("top_artists_1month"), _due("recent")], outcome=error)
    _run(reader)
    assert len(client.calls) == 1
    assert [error.error_code for error in gate.failures] == [26]


@pytest.mark.parametrize(
    ("kind", "code", "outcome", "counts"),
    [
        (LastFmReadErrorKind.UNKNOWN_USER, 6, "unknown_user", False),
        (LastFmReadErrorKind.UNREADABLE, 17, "unreadable", True),
        (LastFmReadErrorKind.TRANSIENT, None, "transient", True),
    ],
)
def test_errores_de_la_senal_se_anotan_sin_tocar_la_puerta_y_el_turno_sigue(
    kind: LastFmReadErrorKind, code: int | None, outcome: str, counts: bool
) -> None:
    error = LastFmReadError(kind, "user.getTopArtists", code)
    reader, _, signals, gate, _, client = _reader([_due("top_artists_1month"), _due("recent")], outcome=error)
    _run(reader)
    assert len(client.calls) == 2
    assert gate.failures == []
    assert [(args[1], kwargs["counts_as_failure"]) for _, args, kwargs in signals.calls] == [(outcome, counts)] * 2


def test_una_respuesta_malformada_no_se_guarda_como_vacia() -> None:
    reader, _, signals, _, _, _ = _reader([_due("top_artists_1month", failures=2)], outcome={"nada": 1})
    _run(reader)
    assert signals.names() == ["record_failure"]
    _, args, kwargs = signals.calls[0]
    assert args[1] == "malformed"
    assert kwargs["counts_as_failure"] is True
    assert kwargs["next_due_at"] == NOW + timedelta(seconds=240)


def test_una_excepcion_inesperada_es_una_caida_pasajera() -> None:
    reader, _, signals, gate, _, _ = _reader([_due("recent")], outcome=RuntimeError("boom"))
    assert _run(reader) is True
    assert gate.failures == []
    assert signals.calls[0][1] == ("recent", "transient")


def test_un_error_no_cuenta_como_exito_para_el_pacer() -> None:
    error = LastFmReadError(LastFmReadErrorKind.TRANSIENT, "user.getTopArtists")
    reader, turns, _, _, pacer, _ = _reader([_due("recent")], outcome=error)
    for _ in range(25):
        turns.due = [_due("recent")]
        _run(reader)
    assert pacer.successes == []


def _with_notifier(reader: SignalReader, sent: list[uuid.UUID], *, fail: bool = False) -> None:
    async def notify(user_id: uuid.UUID) -> None:
        sent.append(user_id)
        if fail:
            raise RuntimeError("sin base")

    reader._on_loved_read = notify  # noqa: SLF001 - el doble se inyecta tras construir con el ayudante


def test_e1_loved_incremental_con_exito_avisa_al_dueno() -> None:
    reader, _, _, _, _, _ = _reader([_due("loved_incremental")], calls_per_turn=1)
    sent: list[uuid.UUID] = []
    _with_notifier(reader, sent)
    _run(reader)
    assert sent == [USER]


def test_e1_loved_incremental_con_error_anotado_avisa_al_dueno() -> None:
    error = LastFmReadError(LastFmReadErrorKind.TRANSIENT, "user.getLovedTracks")
    reader, _, signals, _, _, _ = _reader([_due("loved_incremental")], outcome=error, calls_per_turn=1)
    sent: list[uuid.UUID] = []
    _with_notifier(reader, sent)
    _run(reader)
    assert signals.names() == ["record_failure"]
    assert sent == [USER]


def test_e1_loved_full_avisa_al_dueno() -> None:
    reader, _, _, _, _, _ = _reader([_due("loved_full")], calls_per_turn=1)
    sent: list[uuid.UUID] = []
    _with_notifier(reader, sent)
    _run(reader)
    assert sent == [USER]


@pytest.mark.parametrize("signal", ["loved_incremental", "loved_full"])
@pytest.mark.parametrize("is_error", [False, True], ids=["exito", "error_anotado"])
def test_e1_lectura_loved_descartada_no_avisa(signal: str, is_error: bool) -> None:
    outcome = LastFmReadError(LastFmReadErrorKind.TRANSIENT, "user.getLovedTracks") if is_error else None
    kwargs = {"outcome": outcome} if is_error else {}
    reader, _, signals, _, _, _ = _reader([_due(signal)], calls_per_turn=1, **kwargs)
    signals.apply = False
    sent: list[uuid.UUID] = []
    _with_notifier(reader, sent)
    _run(reader)
    assert sent == []


def test_e1_otras_senales_no_avisan_ni_con_exito_ni_con_error() -> None:
    sent: list[uuid.UUID] = []
    reader, _, _, _, _, _ = _reader([_due("recent"), _due("top_artists_1month")])
    _with_notifier(reader, sent)
    _run(reader)
    error = LastFmReadError(LastFmReadErrorKind.TRANSIENT, "user.getRecentTracks")
    failing, _, _, _, _, _ = _reader([_due("recent")], outcome=error)
    _with_notifier(failing, sent)
    _run(failing)
    assert sent == []


def test_e1_un_fallo_del_aviso_no_tumba_el_turno(caplog: pytest.LogCaptureFixture) -> None:
    reader, _, _, _, pacer, _ = _reader([_due("loved_incremental")])
    sent: list[uuid.UUID] = []
    _with_notifier(reader, sent, fail=True)
    with caplog.at_level(logging.WARNING):
        assert _run(reader) is True
    assert sent == [USER]
    assert pacer.successes == [1]  # el éxito se contó tras el aviso fallido
    assert "loved_notify_failed" in caplog.text
    assert USERNAME not in caplog.text


def test_si_el_vinculo_cambio_se_descarta_y_el_turno_acaba() -> None:
    reader, turns, signals, _, _, client = _reader([_due("top_artists_1month"), _due("recent")])
    signals.apply = False
    assert _run(reader) is True
    assert len(client.calls) == 1
    assert len(turns.due) == 2


def test_un_fallo_descartado_tambien_acaba_el_turno() -> None:
    error = LastFmReadError(LastFmReadErrorKind.TRANSIENT, "user.getTopArtists")
    reader, _, signals, _, _, client = _reader([_due("top_artists_1month"), _due("recent")], outcome=error)
    signals.apply = False
    _run(reader)
    assert len(client.calls) == 1


def test_el_nombre_de_last_fm_no_llega_a_los_registros(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    error = LastFmReadError(LastFmReadErrorKind.UNKNOWN_USER, "user.getTopArtists", 6)
    _run(_reader([_due("top_artists_1month")], outcome=error)[0])
    _run(_reader([_due("recent")], outcome=RuntimeError(USERNAME))[0])
    assert caplog.records
    assert USERNAME not in caplog.text and USERNAME.lower() not in caplog.text


def test_cf2_loved_full_sin_attr_es_malformado_y_no_cierra_el_barrido() -> None:
    body = {"lovedtracks": {"track": [{"name": "Pista", "artist": {"name": "Artista"}, "date": {"uts": "1761800000"}}]}}
    reader, _, signals, _, _, _ = _reader([_due("loved_full", cursor=2, current_pass=7)], outcome=body, calls_per_turn=1)
    _run(reader)
    assert "record_loved_page" not in signals.names()
    assert signals.calls[0][0] == "record_failure" and signals.calls[0][1] == ("loved_full", "malformed")


def test_cf2_loved_incremental_sin_attr_sigue_valiendo() -> None:
    body = {"lovedtracks": {"track": [{"name": "Pista", "artist": {"name": "Artista"}, "date": {"uts": "1761800000"}}]}}
    reader, _, signals, _, _, _ = _reader([_due("loved_incremental")], outcome=body, calls_per_turn=1)
    _run(reader)
    assert signals.names() == ["merge_loved_incremental"]


def test_cf2_loved_full_pasa_el_total_informado_al_almacen() -> None:
    reader, _, signals, _, _, _ = _reader([_due("loved_full", cursor=2, current_pass=7)], calls_per_turn=1)
    _run(reader)
    assert signals.calls[0][2]["total"] == 450


# --- CF3: la red de seguridad ante un valor que la base rechaza ---------------------------------


class _Cause(Exception):
    """Causa DBAPI con un mensaje que lleva un nombre: no debe llegar al log."""


def _data_error() -> DataError:
    return DataError("INSERT ... VALUES (:name)", {"name": USERNAME}, _Cause(f"valor {USERNAME}"))


def _reject_on_store(signals: FakeSignals, error: Exception) -> None:
    async def rejected(guard, signal, rows, **kwargs):  # noqa: ANN001, ANN003, ANN202
        raise error

    signals.replace_signal = rejected  # type: ignore[method-assign]


def test_un_dataerror_al_guardar_va_por_record_failure_malformed_y_acaba_el_turno(
    caplog: pytest.LogCaptureFixture,
) -> None:
    reader, turns, signals, _, _, client = _reader([_due("top_artists_1month", failures=2)])
    _reject_on_store(signals, _data_error())
    with caplog.at_level(logging.INFO):
        assert _run(reader) is True
    name, args, kwargs = signals.calls[0]
    assert (name, args) == ("record_failure", ("top_artists_1month", "malformed"))
    assert kwargs["counts_as_failure"] is True
    assert kwargs["next_due_at"] > NOW
    assert len(client.calls) == 1 and turns.due == []
    assert "DataError" in caplog.text
    assert USERNAME not in caplog.text and "INSERT" not in caplog.text


def test_la_caida_de_la_base_al_guardar_sigue_subiendo() -> None:
    reader, _, signals, _, _, _ = _reader([_due("top_artists_1month")])
    _reject_on_store(signals, OperationalError("SELECT 1", {}, _Cause("caida")))
    with pytest.raises(OperationalError):
        _run(reader)
    assert signals.names() == []


def test_un_defecto_de_programacion_no_se_traga() -> None:
    reader, _, signals, _, _, _ = _reader([_due("top_artists_1month")])
    _reject_on_store(signals, ProgrammingError("SELECT x", {}, _Cause("no existe")))
    with pytest.raises(ProgrammingError):
        _run(reader)


def test_si_record_failure_rechaza_los_datos_el_turno_acaba_sin_tumbarse() -> None:
    reader, _, signals, _, _, _ = _reader([_due("top_artists_1month")])
    _reject_on_store(signals, _data_error())

    async def also_rejected(guard, signal, outcome, **kwargs):  # noqa: ANN001, ANN003, ANN202
        raise _data_error()

    signals.record_failure = also_rejected  # type: ignore[method-assign]
    assert _run(reader) is True


def test_si_record_failure_encuentra_la_base_caida_sigue_subiendo() -> None:
    reader, _, signals, _, _, _ = _reader([_due("top_artists_1month")])
    _reject_on_store(signals, _data_error())

    async def down(guard, signal, outcome, **kwargs):  # noqa: ANN001, ANN003, ANN202
        raise OperationalError("UPDATE", {}, _Cause("caida"))

    signals.record_failure = down  # type: ignore[method-assign]
    with pytest.raises(OperationalError):
        _run(reader)


def test_cf12_statement_error_de_bind_ausente_no_es_dato_de_last_fm() -> None:
    """Un defecto de programación (bind ausente) sube; sólo un fallo de codificación culpa a los datos."""
    from sqlalchemy.exc import InvalidRequestError, StatementError

    from melora.worker.signal_reader import _is_data_error

    missing_bind = StatementError("A value is required for bind parameter", "SELECT 1", {}, InvalidRequestError("x"))
    encoding = StatementError("no codifica", "SELECT 1", {}, UnicodeEncodeError("utf-8", "\ud800", 0, 1, "surrogate"))
    assert _is_data_error(missing_bind) is False
    assert _is_data_error(encoding) is True
