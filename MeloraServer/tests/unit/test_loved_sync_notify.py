"""El emisor de `melora_loved_sync` (M22b S7-4): canal, carga mínima, transacción propia, fallo propagado."""

from __future__ import annotations

import json
import uuid

import pytest

from melora.lastfm.loved_sync_notify import LOVED_SYNC_CHANNEL, notify_loved_sync_changed

ALICE = uuid.UUID("00000000-0000-0000-0000-00000000000a")


class RecordingConnection:
    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    async def execute(self, statement: object, params: dict[str, object]) -> None:
        self.calls.append(params)


class FakeEngine:
    def __init__(self, fail: bool = False) -> None:
        self.connection = RecordingConnection()
        self.fail = fail
        self.begins = 0
        self.exits = 0

    def begin(self) -> "FakeEngine":
        self.begins += 1
        return self

    async def __aenter__(self) -> RecordingConnection:
        if self.fail:
            raise ConnectionError("password=secreto")
        return self.connection

    async def __aexit__(self, *exc_info: object) -> None:
        self.exits += 1


async def test_el_aviso_va_al_canal_y_lleva_solo_el_usuario() -> None:
    engine = FakeEngine()
    await notify_loved_sync_changed(engine, ALICE)  # type: ignore[arg-type]

    (call,) = engine.connection.calls
    assert call["channel"] == LOVED_SYNC_CHANNEL == "melora_loved_sync"
    assert json.loads(str(call["payload"])) == {"user_id": str(ALICE)}


async def test_el_aviso_abre_y_cierra_su_propia_transaccion() -> None:
    engine = FakeEngine()
    await notify_loved_sync_changed(engine, ALICE)  # type: ignore[arg-type]

    assert engine.begins == 1
    assert engine.exits == 1


async def test_un_fallo_se_propaga_al_runner() -> None:
    with pytest.raises(ConnectionError):
        await notify_loved_sync_changed(FakeEngine(fail=True), ALICE)  # type: ignore[arg-type]
