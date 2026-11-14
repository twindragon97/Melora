"""M19 S5: el worker publica el progreso con `pg_notify('melora_progress', ...)`.

Las pruebas de integración contra Postgres real (20 puntos en 5 s) son S5-IT.
"""

from __future__ import annotations

import json
import logging
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest

from melora.acquisition import worker
from melora.acquisition.models import JobPhase
from melora.acquisition.progress_notifier import (
    MAX_PAYLOAD_BYTES,
    PROGRESS_CHANNEL,
    ProgressNotifier,
    build_progress_payload,
)
from melora.acquisition.worker import AcquisitionWorker
from melora.providers.audio_source import AcquiredAudio
from tests.unit.test_acquisition_worker import (
    _WORKER_SETTINGS,
    _claimed,
    _FakeAudioSource,
    _FakeMonotonic,
    _no_jitter,
    _patch_claim_and_input,
    _progress,
    _RecordingEngine,
)

_JOB_ID = uuid.UUID("11111111-2222-3333-4444-555555555555")


class _Sent:
    def __init__(self) -> None:
        self.payloads: list[dict[str, Any]] = []

    async def __call__(self, payload: str) -> None:
        self.payloads.append(json.loads(payload))


def _notifier(send: Any, attempt_no: int = 1, monotonic: Any = None) -> ProgressNotifier:
    kwargs: dict[str, Any] = {} if monotonic is None else {"monotonic": monotonic}
    return ProgressNotifier(job_id=_JOB_ID, attempt_no=attempt_no, send=send, **kwargs)


async def test_el_payload_tiene_la_forma_pedida_y_no_lleva_nada_de_usuario() -> None:
    sent = _Sent()
    await _notifier(sent, attempt_no=3).notify(bytes_done=10, bytes_total=None)

    assert sent.payloads == [
        {"j": str(_JOB_ID), "a": 3, "s": 1, "b": 10, "t": None, "p": "fetching", "v": None}
    ]


async def test_el_payload_mas_grande_posible_cabe_en_300_bytes() -> None:
    payload = build_progress_payload(
        job_id=_JOB_ID,
        attempt_no=10**6,
        seq=10**9,
        bytes_done=2**63 - 1,
        bytes_total=2**63 - 1,
        phase=JobPhase.POSTPROCESSING,
    )
    assert len(payload.encode()) <= MAX_PAYLOAD_BYTES
    assert " " not in payload  # compacto


async def test_seq_es_monotono_y_cada_cambio_de_fase_lleva_seq_nuevo() -> None:
    """Mutación: que `next_payload` no incremente `seq` al cambiar de fase."""
    sent = _Sent()
    notifier = _notifier(sent)
    await notifier.notify(bytes_done=0, bytes_total=None, phase=JobPhase.FETCHING)
    await notifier.notify(bytes_done=500, bytes_total=1000)
    await notifier.notify(phase=JobPhase.INGESTING)

    assert [p["s"] for p in sent.payloads] == [1, 2, 3]
    assert [p["p"] for p in sent.payloads] == ["fetching", "fetching", "ingesting"]
    # El cambio de fase repite los últimos bytes conocidos, no inventa un cero.
    assert (sent.payloads[2]["b"], sent.payloads[2]["t"]) == (500, 1000)


async def test_un_intento_nuevo_reinicia_seq_en_1() -> None:
    sent = _Sent()
    first = _notifier(sent, attempt_no=1)
    await first.notify(bytes_done=1, bytes_total=2)
    await first.notify(bytes_done=2, bytes_total=2)
    second = _notifier(sent, attempt_no=2)
    await second.notify(bytes_done=1, bytes_total=2)

    assert [(p["a"], p["s"]) for p in sent.payloads] == [(1, 1), (1, 2), (2, 1)]


async def test_un_fallo_de_pg_notify_no_aborta_y_se_registra_una_vez_por_minuto(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Mutación: quitar la guarda de intervalo de `_log_failure_once_per_minute`."""

    async def failing(payload: str) -> None:
        raise RuntimeError(f"SQL con el payload {payload}")

    clock = _FakeMonotonic()
    notifier = _notifier(failing, monotonic=clock)
    with caplog.at_level(logging.WARNING, logger="melora.acquisition.progress_notifier"):
        await notifier.notify(bytes_done=1, bytes_total=2)
        clock.value = 30.0
        await notifier.notify(bytes_done=2, bytes_total=2)
        assert len(caplog.records) == 1
        clock.value = 61.0
        await notifier.notify(bytes_done=3, bytes_total=2)

    assert len(caplog.records) == 2
    text = caplog.text
    assert "RuntimeError" in text
    assert str(_JOB_ID) in text
    assert '"j"' not in text and "SQL con el payload" not in text  # sin eco del payload


async def test_el_aviso_viaja_en_una_conexion_autocommit() -> None:
    """Mutación: quitar `execution_options(isolation_level="AUTOCOMMIT")`."""
    log: list[Any] = []

    class _Connection:
        async def execution_options(self, **options: Any) -> "_Connection":
            log.append(("options", options))
            return self

        async def execute(self, stmt: Any, params: dict[str, Any]) -> None:
            log.append(("execute", str(stmt), params))

    class _Context:
        async def __aenter__(self) -> _Connection:
            return _Connection()

        async def __aexit__(self, *exc: object) -> bool:
            return False

    engine = SimpleNamespace(connect=lambda: _Context())
    await worker._send_progress_notification(engine, "{}")  # type: ignore[arg-type]

    assert log[0] == ("options", {"isolation_level": "AUTOCOMMIT"})
    assert log[1] == (
        "execute",
        "SELECT pg_notify(:channel, :payload)",
        {"channel": PROGRESS_CHANNEL, "payload": "{}"},
    )


def _worker(tmp_path: Path, impl: Any) -> tuple[AcquisitionWorker, _RecordingEngine]:
    engine = _RecordingEngine()
    w = AcquisitionWorker(
        engine=engine,  # type: ignore[arg-type]
        audio_source=_FakeAudioSource(impl=impl),
        settings=_WORKER_SETTINGS,
        tmp_jobs_root=tmp_path,
        random_unit=_no_jitter,
    )
    return w, engine


async def test_el_worker_avisa_por_cada_punto_y_no_escribe_la_fila(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """D-224. Mutaciones: quitar `notifier.notify(...)` de `write_current`
    (el aviso desaparece) o volver a escribir la fila por tick (aparece el
    `UPDATE` de progreso).
    """
    claimed = _claimed()
    _patch_claim_and_input(monkeypatch, claimed)
    sent = _Sent()

    async def record_send(engine: Any, payload: str) -> None:
        await sent(payload)

    monkeypatch.setattr(worker, "_send_progress_notification", record_send)

    async def acquire(request: Any, on_progress: Any) -> AcquiredAudio:
        on_progress(_progress(downloaded=0, total=1000))  # se emite
        on_progress(_progress(downloaded=5, total=1000))  # 0,5 %: se descarta y sale al final
        return AcquiredAudio(file_path=Path("/x"))

    w, engine = _worker(tmp_path, acquire)
    monkeypatch.setattr(w, "_finish_success", AsyncMock())

    await w.run_once()

    assert not engine.has_call("progress_updated_at"), "el tick no debe escribir la fila"
    assert not engine.has_call("bytes_done")
    assert sent.payloads[0]["p"] == "fetching" and sent.payloads[0]["b"] == 0
    assert sent.payloads[-1]["b"] == 5 and sent.payloads[-1]["t"] == 1000
    seqs = [p["s"] for p in sent.payloads]
    assert seqs == sorted(seqs) and len(set(seqs)) == len(seqs) and seqs[0] == 1
    assert {p["a"] for p in sent.payloads} == {claimed.attempt_no}


async def test_un_pg_notify_roto_no_mata_la_descarga(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _patch_claim_and_input(monkeypatch, _claimed())

    async def broken_send(engine: Any, payload: str) -> None:
        raise RuntimeError("pg_notify caído")

    monkeypatch.setattr(worker, "_send_progress_notification", broken_send)

    async def acquire(request: Any, on_progress: Any) -> AcquiredAudio:
        on_progress(_progress(downloaded=0, total=1000))
        return AcquiredAudio(file_path=Path("/x"))

    w, _ = _worker(tmp_path, acquire)
    finish_success = AsyncMock()
    monkeypatch.setattr(w, "_finish_success", finish_success)

    await w.run_once()

    finish_success.assert_awaited_once()


async def test_el_cierre_avisa_el_cambio_de_fase_y_mete_los_bytes_finales_en_la_transaccion(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Mutación: quitar `progress_notifier=notifier` de la llamada a
    `_finish_success`, o el `execute` de `_NOTIFY_PROGRESS_SQL` dentro de la
    transacción."""
    _patch_claim_and_input(monkeypatch, _claimed())
    sent = _Sent()

    async def record_send(engine: Any, payload: str) -> None:
        await sent(payload)

    monkeypatch.setattr(worker, "_send_progress_notification", record_send)

    async def fake_publish(connection: Any, **kwargs: Any) -> Any:
        return SimpleNamespace(
            asset_id=uuid.uuid4(), reused_existing_asset=False, byte_size=777
        )

    monkeypatch.setattr(worker, "_publication_is_cancelled", AsyncMock(return_value=False))
    monkeypatch.setattr(worker, "publish_audio", fake_publish)

    async def acquire(request: Any, on_progress: Any) -> AcquiredAudio:
        on_progress(_progress(downloaded=0, total=1000))
        return AcquiredAudio(file_path=Path("/x"))

    w, engine = _worker(tmp_path, acquire)

    await w.run_once()

    ingesting = sent.payloads[-1]
    assert ingesting["p"] == "ingesting"
    assert ingesting["s"] > sent.payloads[-2]["s"]

    in_transaction = [
        json.loads(params["payload"])
        for sql_text, params in engine.connection.calls
        if "pg_notify" in sql_text
    ]
    assert len(in_transaction) == 1
    final = in_transaction[0]
    assert (final["b"], final["t"], final["p"]) == (777, 777, "ingesting")
    assert final["s"] > ingesting["s"]
