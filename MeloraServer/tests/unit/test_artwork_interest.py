"""Registro de interés por sesión y entrega de `artwork.changed` (M27 S11b, spec §1.10)."""

from __future__ import annotations

import uuid
from urllib.parse import parse_qs, urlsplit

from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.artwork_serving import ArtworkServing
from melora.interfaces.http.download_artwork import sign_artwork_changed
from melora.media.artwork_interest import INTEREST_TTL_SECONDS, ArtworkInterest
from melora.media.artwork_refs import ArtworkRef, ArtworkSigner, TrackArtworkRefs
from melora.media.artwork_states import ArtworkWireStatus
from melora.media.ticket import MediaResource, MediaTicketClaims, verify_media_ticket
from melora.realtime.hub import (
    ARTWORK_CHANGED,
    ARTWORK_ITEMS_PER_EVENT,
    HubEvent,
    HubRegistry,
)
from melora.realtime.listener import ArtworkChange
from melora.realtime.stream_queue import StreamQueue
from tests.unit.test_artwork_route_wiring import _KEYRING, _NOW, _FakeRefs
from tests.unit.test_events_route import FakeReader
from tests.unit.test_media_tickets_route import (
    _app,
    _art_body,
    _FakeArtworkStates,
    _FakePlayableAssets,
    _post,
)
from tests.unit.test_media_tickets_route import _SESSION as _TICKETS_SESSION


def _session(user: int, session: int) -> AuthenticatedSession:
    return AuthenticatedSession(
        user_id=uuid.UUID(int=user),
        session_id=uuid.UUID(int=session),
        role="listener",
        remember_device=False,
    )


_ALICE_1 = _session(1, 101)
_ALICE_2 = _session(1, 102)
_BOB = _session(2, 201)


def _id(number: int) -> uuid.UUID:
    return uuid.UUID(int=1000 + number)


class _Sink:
    """Un stream: guarda lo que el hub le entrega."""

    def __init__(self) -> None:
        self.events: list[HubEvent] = []

    def deliver(self, event: HubEvent) -> None:
        self.events.append(event)

    def artwork_events(self) -> list[HubEvent]:
        return [event for event in self.events if event.type == ARTWORK_CHANGED]

    def item_ids(self) -> list[str]:
        return [
            item["artwork_id"]  # type: ignore[index]
            for event in self.artwork_events()
            for item in event.data["items"]  # type: ignore[attr-defined]
        ]


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def _change(
    requested: uuid.UUID,
    *,
    survivor: uuid.UUID | None = None,
    state: str = "available",
    blurhash: str | None = "LEHV6nWB2yk8",
) -> ArtworkChange:
    return ArtworkChange(requested, survivor or requested, state, blurhash)  # type: ignore[arg-type]


async def _hub_with_streams(
    interest: ArtworkInterest, *sessions: AuthenticatedSession
) -> tuple[HubRegistry, dict[uuid.UUID, _Sink]]:
    registry = HubRegistry(reader=FakeReader(), interest=interest)  # type: ignore[arg-type]
    sinks: dict[uuid.UUID, _Sink] = {}
    for session in sessions:
        sink = _Sink()
        sinks[session.session_id] = sink
        await registry.subscribe(session.user_id, sink, session_id=session.session_id)
    return registry, sinks


# --- registro ------------------------------------------------------------------


def test_una_anotacion_caduca_a_los_treinta_minutos() -> None:
    assert INTEREST_TTL_SECONDS == 1800
    clock = _Clock()
    interest = ArtworkInterest(clock=clock)
    interest.register(_ALICE_1.session_id, [_id(1)])

    clock.now = 1799.0
    assert interest.sessions_matching([_id(1)]) == {_ALICE_1.session_id: {_id(1)}}
    clock.now = 1801.0
    assert interest.sessions_matching([_id(1)]) == {}
    assert interest.count(_ALICE_1.session_id) == 0


def test_anotar_de_nuevo_refresca_la_caducidad() -> None:
    clock = _Clock()
    interest = ArtworkInterest(clock=clock)
    interest.register(_ALICE_1.session_id, [_id(1)])
    clock.now = 500.0
    interest.register(_ALICE_1.session_id, [_id(1)])
    clock.now = 900.0
    assert interest.count(_ALICE_1.session_id) == 1


def test_tope_de_2000_ids_por_sesion_descarta_los_mas_antiguos() -> None:
    interest = ArtworkInterest()
    session_id = _ALICE_1.session_id
    interest.register(session_id, [_id(n) for n in range(2000)])
    interest.register(session_id, [_id(2000), _id(2001)])

    assert interest.count(session_id) == 2000
    assert interest.sessions_matching([_id(0), _id(1)]) == {}
    assert interest.sessions_matching([_id(2), _id(2001)]) == {session_id: {_id(2), _id(2001)}}


def test_el_tope_es_por_sesion() -> None:
    interest = ArtworkInterest()
    interest.register(_ALICE_1.session_id, [_id(n) for n in range(2000)])
    interest.register(_BOB.session_id, [_id(5000)])
    assert interest.count(_ALICE_1.session_id) == 2000
    assert interest.count(_BOB.session_id) == 1


# --- entrega -------------------------------------------------------------------


async def test_un_id_anotado_llega_solo_al_stream_que_lo_anoto() -> None:
    interest = ArtworkInterest()
    registry, sinks = await _hub_with_streams(interest, _ALICE_1, _ALICE_2, _BOB)
    interest.register(_ALICE_1.session_id, [_id(1)])

    registry.notify_artwork_changes([_change(_id(1))])

    assert sinks[_ALICE_1.session_id].item_ids() == [str(_id(1))]
    assert sinks[_ALICE_2.session_id].artwork_events() == []
    assert sinks[_BOB.session_id].artwork_events() == []
    await registry.shutdown()


async def test_un_id_sin_anotar_no_entrega_nada() -> None:
    interest = ArtworkInterest()
    registry, sinks = await _hub_with_streams(interest, _ALICE_1)
    interest.register(_ALICE_1.session_id, [_id(1)])

    registry.notify_artwork_changes([_change(_id(2))])

    assert sinks[_ALICE_1.session_id].artwork_events() == []
    await registry.shutdown()


async def test_dos_usuarios_con_ids_distintos_no_se_ven() -> None:
    interest = ArtworkInterest()
    registry, sinks = await _hub_with_streams(interest, _ALICE_1, _BOB)
    interest.register(_ALICE_1.session_id, [_id(1)])
    interest.register(_BOB.session_id, [_id(2)])

    registry.notify_artwork_changes([_change(_id(1)), _change(_id(2))])

    assert sinks[_ALICE_1.session_id].item_ids() == [str(_id(1))]
    assert sinks[_BOB.session_id].item_ids() == [str(_id(2))]
    await registry.shutdown()


async def test_dos_sesiones_del_mismo_usuario_no_se_ven() -> None:
    interest = ArtworkInterest()
    registry, sinks = await _hub_with_streams(interest, _ALICE_1, _ALICE_2)
    interest.register(_ALICE_1.session_id, [_id(1)])
    interest.register(_ALICE_2.session_id, [_id(2)])

    registry.notify_artwork_changes([_change(_id(1)), _change(_id(2))])

    assert sinks[_ALICE_1.session_id].item_ids() == [str(_id(1))]
    assert sinks[_ALICE_2.session_id].item_ids() == [str(_id(2))]
    await registry.shutdown()


async def test_el_estado_definitivo_borra_el_interes_y_el_pending_no() -> None:
    interest = ArtworkInterest()
    registry, sinks = await _hub_with_streams(interest, _ALICE_1)
    session_id = _ALICE_1.session_id
    interest.register(session_id, [_id(1), _id(2), _id(3)])

    registry.notify_artwork_changes(
        [
            _change(_id(1), state="available"),
            _change(_id(2), state="unavailable", blurhash=None),
            _change(_id(3), state="pending", blurhash=None),
        ]
    )

    assert interest.sessions_matching([_id(1), _id(2), _id(3)]) == {session_id: {_id(3)}}
    registry.notify_artwork_changes([_change(_id(1))])
    assert sinks[session_id].item_ids().count(str(_id(1))) == 1
    await registry.shutdown()


async def test_mas_de_cincuenta_elementos_se_reparten_en_eventos_de_cincuenta() -> None:
    interest = ArtworkInterest()
    registry, sinks = await _hub_with_streams(interest, _ALICE_1)
    ids = [_id(n) for n in range(120)]
    interest.register(_ALICE_1.session_id, ids)

    registry.notify_artwork_changes([_change(i) for i in ids])

    sizes = [len(event.data["items"]) for event in sinks[_ALICE_1.session_id].artwork_events()]  # type: ignore[arg-type]
    assert sizes == [ARTWORK_ITEMS_PER_EVENT, ARTWORK_ITEMS_PER_EVENT, 20]
    assert len(set(sinks[_ALICE_1.session_id].item_ids())) == 120
    await registry.shutdown()


async def test_el_cambio_de_un_alias_llega_a_la_sesion_que_anoto_el_alias() -> None:
    interest = ArtworkInterest()
    registry, sinks = await _hub_with_streams(interest, _ALICE_1, _BOB)
    alias, survivor = _id(1), _id(2)
    interest.register(_ALICE_1.session_id, [alias])
    interest.register(_BOB.session_id, [_id(9)])

    registry.notify_artwork_changes([_change(alias, survivor=survivor)])

    [event] = sinks[_ALICE_1.session_id].artwork_events()
    [item] = event.data["items"]  # type: ignore[misc]
    # El id es el que el cliente tiene; el estado y el BlurHash son los de la superviviente.
    assert item["artwork_id"] == str(alias)
    assert (item["state"], item["blurhash"]) == ("available", "LEHV6nWB2yk8")
    assert sinks[_BOB.session_id].artwork_events() == []
    await registry.shutdown()


async def test_quien_anoto_la_superviviente_tambien_la_recibe() -> None:
    interest = ArtworkInterest()
    registry, sinks = await _hub_with_streams(interest, _ALICE_1)
    interest.register(_ALICE_1.session_id, [_id(2)])

    registry.notify_artwork_changes([_change(_id(1), survivor=_id(2))])

    assert sinks[_ALICE_1.session_id].item_ids() == [str(_id(2))]
    await registry.shutdown()


async def test_sin_stream_abierto_no_se_entrega_y_se_conserva_el_interes() -> None:
    interest = ArtworkInterest()
    registry, _ = await _hub_with_streams(interest)
    interest.register(_ALICE_1.session_id, [_id(1)])

    registry.notify_artwork_changes([_change(_id(1))])

    assert interest.count(_ALICE_1.session_id) == 1
    await registry.shutdown()


async def test_un_stream_dado_de_baja_deja_de_recibir() -> None:
    interest = ArtworkInterest()
    registry, sinks = await _hub_with_streams(interest, _ALICE_1)
    interest.register(_ALICE_1.session_id, [_id(1)])
    registry.unsubscribe(_ALICE_1.user_id, sinks[_ALICE_1.session_id])

    registry.notify_artwork_changes([_change(_id(1))])

    assert sinks[_ALICE_1.session_id].artwork_events() == []
    await registry.shutdown()


# --- cola del stream -----------------------------------------------------------


def test_artwork_changed_con_la_cola_llena_se_descarta_sin_pedir_foto() -> None:
    queue = StreamQueue(capacity=1)
    queue.deliver(HubEvent("downloads.changed", {"version": 1}))
    queue.deliver(HubEvent(ARTWORK_CHANGED, {"items": []}))

    assert not queue.snapshot_wanted
    assert len(queue) == 1


# --- firma por stream ----------------------------------------------------------


def _signer(session: AuthenticatedSession) -> ArtworkSigner:
    return ArtworkSigner(
        user_id=session.user_id, session_id=session.session_id, keyring=_KEYRING, now=_NOW
    )


def _claims(item: dict[str, object]) -> MediaTicketClaims:
    ticket = parse_qs(urlsplit(str(item["url"])).query)["ticket"][0]
    verified = verify_media_ticket(
        _KEYRING,
        ticket,
        expected_resource=MediaResource.ARTWORK,
        expected_resource_id=str(item["artwork_id"]),
        expected_profile="thumb",
        now=_NOW,
    )
    assert isinstance(verified, MediaTicketClaims)
    return verified


def test_cada_stream_firma_el_evento_con_su_usuario_y_su_sesion() -> None:
    data = {
        "items": [
            {"artwork_id": str(_id(1)), "state": "available", "blurhash": "X", "url": None, "expires_at": None},
            {"artwork_id": str(_id(2)), "state": "unavailable", "blurhash": None, "url": None, "expires_at": None},
        ]
    }

    for_alice = sign_artwork_changed(data, _signer(_ALICE_1))
    for_bob = sign_artwork_changed(data, _signer(_BOB))

    first_alice = _claims(for_alice["items"][0])  # type: ignore[index]
    first_bob = _claims(for_bob["items"][0])  # type: ignore[index]
    assert (first_alice.user_id, first_alice.session_id) == (_ALICE_1.user_id, _ALICE_1.session_id)
    assert (first_bob.user_id, first_bob.session_id) == (_BOB.user_id, _BOB.session_id)
    assert for_alice["items"][0]["expires_at"] is not None  # type: ignore[index]
    # `unavailable` no lleva URL; el evento compartido del hub no se toca.
    assert for_alice["items"][1]["url"] is None  # type: ignore[index]
    assert data["items"][0]["url"] is None
    assert set(for_alice["items"][0]) == {"artwork_id", "state", "blurhash", "url", "expires_at"}  # type: ignore[index]


# --- dónde se anota ------------------------------------------------------------


def _ref(state: str, blurhash: str | None) -> ArtworkRef:
    return ArtworkRef(uuid.uuid4(), state, blurhash, "none")  # type: ignore[arg-type]


async def test_una_respuesta_anota_solo_lo_pending_o_sin_blurhash_para_su_sesion() -> None:
    pending = _ref("pending", None)
    without_hash = _ref("available", None)
    settled = _ref("available", "LEHV6nWB2yk8")
    gone = _ref("unavailable", None)
    tracks = {
        uuid.uuid4(): TrackArtworkRefs(track=pending, album=settled),
        uuid.uuid4(): TrackArtworkRefs(track=without_hash, album=gone),
    }
    interest = ArtworkInterest()
    serving = ArtworkServing(
        _FakeRefs(tracks=tracks),  # type: ignore[arg-type]
        lambda: _KEYRING,
        clock=lambda: _NOW,
        interest=interest,
    )

    await serving.load(_ALICE_1, track_ids=list(tracks))

    expected = {pending.artwork_id, without_hash.artwork_id}
    assert interest.sessions_matching(
        [pending.artwork_id, without_hash.artwork_id, settled.artwork_id, gone.artwork_id]
    ) == {_ALICE_1.session_id: expected}
    assert interest.count(_ALICE_2.session_id) == 0


async def test_la_renovacion_tambien_anota_lo_pendiente_y_lo_desconocido() -> None:
    pending, unknown, settled, gone = _id(1), _id(2), _id(3), _id(4)
    states = _FakeArtworkStates(
        known={
            pending: ArtworkWireStatus(state="pending", blurhash=None),
            settled: ArtworkWireStatus(state="available", blurhash="LEHV6nWB2yk8"),
            gone: ArtworkWireStatus(state="unavailable", blurhash=None),
        }
    )
    interest = ArtworkInterest()
    app = _app(_FakePlayableAssets(), artworks=states, interest=interest)

    response = await _post(app, _art_body([pending, unknown, settled, gone]))

    assert response.status_code == 200
    assert interest.sessions_matching([pending, unknown, settled, gone]) == {
        _TICKETS_SESSION.session_id: {pending, unknown}
    }
