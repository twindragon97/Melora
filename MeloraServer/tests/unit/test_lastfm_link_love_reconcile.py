"""Completar el vínculo pide la reconciliación de likes; un fallo de la marca no tumba el vínculo."""

from __future__ import annotations

import asyncio

from melora.identity.lastfm_models import LastFmLinkStatus
from melora.lastfm.gate import GateState
from melora.lastfm.link_service import HINT_LINKED, LastFmLinkService
from tests.unit.test_lastfm_link import (
    _CREDENTIALS,
    _KEYRING,
    _PUBLIC_URL,
    _USER,
    _FakeGateway,
    _FakeStore,
)


class _RecordingGate:
    def __init__(self, *, fails: bool = False) -> None:
        self.requests = 0
        self._fails = fails

    async def state(self) -> GateState:
        return GateState(None, None, 0)

    async def request_love_reconcile(self) -> None:
        self.requests += 1
        if self._fails:
            raise OSError("database down")


def _service(store: _FakeStore, gateway: _FakeGateway, gate: _RecordingGate) -> LastFmLinkService:
    return LastFmLinkService(
        store,  # type: ignore[arg-type]
        lambda: _KEYRING,
        lambda: _CREDENTIALS,
        lambda: _PUBLIC_URL,
        lambda credentials, public_url: gateway,
        gate=gate,  # type: ignore[arg-type]
    )


async def _link(gate: _RecordingGate) -> tuple[_FakeStore, str | None]:
    store, gateway = _FakeStore(), _FakeGateway()
    service = _service(store, gateway, gate)
    await service.start(_USER, include_missing_settings=False)
    hint = await service.confirm_pending(_USER, None, gateway)
    return store, hint


def test_vincular_pide_la_reconciliacion_de_likes() -> None:
    gate = _RecordingGate()
    store, hint = asyncio.run(_link(gate))
    assert hint == HINT_LINKED
    assert store.links[_USER]["status"] is LastFmLinkStatus.LINKED
    assert gate.requests == 1


def test_un_fallo_de_la_marca_no_tumba_el_vinculo() -> None:
    gate = _RecordingGate(fails=True)
    store, hint = asyncio.run(_link(gate))
    assert hint == HINT_LINKED
    assert store.links[_USER]["status"] is LastFmLinkStatus.LINKED
    assert gate.requests == 1
