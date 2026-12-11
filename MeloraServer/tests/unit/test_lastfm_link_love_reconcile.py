"""Completar el vínculo pide la reconciliación de likes; un fallo de la marca no tumba el vínculo."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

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


class _TurnTrackingStore(_FakeStore):
    """Sabe si el turno (la transacción real del vínculo) sigue abierto."""

    def __init__(self) -> None:
        super().__init__()
        self.turn_open = False

    @asynccontextmanager
    async def attend_pending(self, user_id, session_id):
        async with super().attend_pending(user_id, session_id) as turn:
            self.turn_open = True
            try:
                yield turn
            finally:
                self.turn_open = False


class _OrderGate(_RecordingGate):
    def __init__(self, store: _TurnTrackingStore) -> None:
        super().__init__()
        self._store = store
        self.turn_open_at_request: list[bool] = []

    async def request_love_reconcile(self) -> None:
        self.turn_open_at_request.append(self._store.turn_open)
        await super().request_love_reconcile()


def test_la_marca_se_pide_con_el_vinculo_ya_confirmado() -> None:
    async def scenario() -> list[bool]:
        store, gateway = _TurnTrackingStore(), _FakeGateway()
        gate = _OrderGate(store)
        service = _service(store, gateway, gate)  # type: ignore[arg-type]
        await service.start(_USER, include_missing_settings=False)
        assert await service.confirm_pending(_USER, None, gateway) == HINT_LINKED
        return gate.turn_open_at_request

    assert asyncio.run(scenario()) == [False]


def test_un_fallo_de_la_marca_no_tumba_el_vinculo() -> None:
    gate = _RecordingGate(fails=True)
    store, hint = asyncio.run(_link(gate))
    assert hint == HINT_LINKED
    assert store.links[_USER]["status"] is LastFmLinkStatus.LINKED
    assert gate.requests == 1
