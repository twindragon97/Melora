"""M21 T4 (spec `m21-lastfm-link.md` §5): el sondeo del worker contra `melora_ci`.

`LinkPoller` corre con el motor del rol `melora_worker` (`create_worker_engine`), de modo que los GRANT de la
migración 0044 se prueban de verdad: el worker lee `(user_id, status)` de `lastfm_link`, inserta y borra, y
no puede leer `session_key_ciphertext`. Las comprobaciones de estado se hacen con el motor del propietario.
Sólo el cliente de Last.fm es un doble (el de T2).
"""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from melora.data.engine import create_app_engine, create_worker_engine
from melora.lastfm.link_notify import ACCOUNT_LINKS_CHANNEL, build_link_announcer
from melora.lastfm.link_service import LastFmLinkService
from melora.lastfm.link_store import LastFmLinkStore
from melora.platform.config import LastFmCredentials
from melora.providers.lastfm_client import LastFmError, LastFmErrorKind
from melora.realtime.hub import ACCOUNT_LINK_CHANGED, HubEvent, HubRegistry, UserHub
from melora.realtime.listener import AccountLinkChange, RealtimeListener, connect_with_app_role
from melora.worker.lastfm_link_poll import LinkPoller
from tests.integration.test_lastfm_t2 import Stack, _migrated, stack  # noqa: F401

TIMEOUT = 10.0


class Harness:
    """Sondeo real: motor del worker, servicio y almacén reales, cliente de Last.fm doble."""

    def __init__(self, stack: Stack, *, clock=None, announcer=None) -> None:
        self.stack = stack
        self.engine = create_worker_engine(stack.settings)
        self.changes: list[tuple[uuid.UUID, str]] = []
        store = LastFmLinkStore(self.engine)
        service = LastFmLinkService(
            store,
            lambda: stack.keyring,
            lambda: LastFmCredentials("clave-test", "secreto-test"),
            lambda: "https://melora.test",
            lambda credentials, public_url: stack.gateway,
        )

        async def capture(user_id: uuid.UUID, hint: str) -> None:
            self.changes.append((user_id, hint))

        kwargs = {} if clock is None else {"clock": clock}
        self.poller = LinkPoller(
            store, service, stack.gateway, on_changed=announcer or capture, **kwargs
        )

    async def dispose(self) -> None:
        await self.engine.dispose()


@pytest.fixture
async def harness(stack: Stack):
    built = Harness(stack)
    yield built
    await built.dispose()


async def _make_due(stack: Stack, user_id: uuid.UUID) -> None:
    """Un `next_poll_at` viejo: así se distingue «desde ahora» de «sumado al anterior»."""
    async with stack.engine.begin() as connection:
        await connection.execute(
            text("UPDATE lastfm_link_pending SET next_poll_at = now() - interval '10 minutes' WHERE user_id = :u"),
            {"u": user_id},
        )


# --- 1. error 14 ------------------------------------------------------------------------------


async def test_error_14_con_pendiente_de_mas_de_5_min_reprograma_a_30_s(
    stack: Stack, harness: Harness
) -> None:
    user_id, _ = await stack.login()
    await stack.seed_pending(user_id, token="tokPoll14b")
    await _make_due(stack, user_id)
    async with stack.engine.begin() as connection:
        await connection.execute(
            text("UPDATE lastfm_link_pending SET created_at = now() - interval '6 minutes', expires_at = now() + interval '54 minutes' WHERE user_id = :u"),
            {"u": user_id},
        )
    stack.gateway.error = LastFmError(LastFmErrorKind.NOT_YET_AUTHORIZED, 14)

    await harness.poller.run_turn()

    row = await stack.one(
        "SELECT outcome, EXTRACT(epoch FROM next_poll_at - now()) AS wait "
        "FROM lastfm_link_pending WHERE user_id = :u",
        u=user_id,
    )
    assert row is not None and row["outcome"] is None
    assert 20 < float(row["wait"]) <= 30


async def test_error_14_reprograma_a_5_s_desde_ahora_y_conserva_el_pendiente(
    stack: Stack, harness: Harness
) -> None:
    user_id, _ = await stack.login()
    await stack.seed_pending(user_id, token="tokPoll14")
    await _make_due(stack, user_id)
    stack.gateway.error = LastFmError(LastFmErrorKind.NOT_YET_AUTHORIZED, 14)

    await harness.poller.run_turn()

    assert stack.gateway.session_calls == ["tokPoll14"]
    row = await stack.one(
        "SELECT outcome, token_hash IS NOT NULL AS alive, EXTRACT(epoch FROM next_poll_at - now()) AS wait "
        "FROM lastfm_link_pending WHERE user_id = :u",
        u=user_id,
    )
    assert row is not None and row["outcome"] is None and row["alive"]
    assert 0 < float(row["wait"]) <= 5
    assert await stack.count("SELECT count(*) FROM lastfm_link WHERE user_id = :u", u=user_id) == 0
    assert harness.changes == []

    # Aún no toca: el siguiente turno no vuelve a llamar a Last.fm.
    await harness.poller.run_turn()
    assert stack.gateway.session_calls == ["tokPoll14"]


# --- 2. éxito ---------------------------------------------------------------------------------


async def test_exito_vincula_cifrado_borra_el_pendiente_y_avisa_linked(stack: Stack, harness: Harness) -> None:
    user_id, _ = await stack.login()
    await stack.seed_pending(user_id, token="tokPollOk")
    await _make_due(stack, user_id)

    await harness.poller.run_turn()

    row = await stack.one(
        "SELECT status, lastfm_username, session_key_ciphertext FROM lastfm_link WHERE user_id = :u",
        u=user_id,
    )
    assert row is not None and row["status"] == "linked" and row["lastfm_username"] == "Doble"
    assert bytes(row["session_key_ciphertext"]) != b"sk-doble"
    assert b"sk-doble" not in bytes(row["session_key_ciphertext"])
    assert await stack.count("SELECT count(*) FROM lastfm_link_pending WHERE user_id = :u", u=user_id) == 0
    assert harness.changes == [(user_id, "linked")]

    # Desde la 0045 (ADR-0034 §1) el worker lee la clave de sesión cifrada para poder enviar,
    # pero sigue sin poder leer el nombre visible: el GRANT de columnas no se ha ensanchado más.
    async with harness.engine.connect() as connection:
        visible = await connection.execute(
            text("SELECT user_id, status, session_key_ciphertext FROM lastfm_link WHERE user_id = :u"),
            {"u": user_id},
        )
        assert visible.first() is not None
    with pytest.raises(DBAPIError, match="permission denied"):
        async with harness.engine.connect() as connection:
            await connection.execute(text("SELECT lastfm_username FROM lastfm_link"))


# --- 3. caducado ------------------------------------------------------------------------------


async def test_caducado_cierra_con_expired_sin_llamar_a_lastfm_y_avisa_failed(
    stack: Stack, harness: Harness
) -> None:
    user_id, _ = await stack.login()
    await stack.seed_pending(user_id, token="tokPollCad")
    async with stack.engine.begin() as connection:
        await connection.execute(
            text("UPDATE lastfm_link_pending SET expires_at = now() - interval '1 minute' WHERE user_id = :u"),
            {"u": user_id},
        )

    await harness.poller.run_turn()

    row = await stack.one(
        "SELECT outcome, finished_at IS NOT NULL AS finished, token_hash IS NULL AS no_token "
        "FROM lastfm_link_pending WHERE user_id = :u",
        u=user_id,
    )
    assert row is not None and row["outcome"] == "expired" and row["finished"] and row["no_token"]
    assert stack.gateway.session_calls == []
    assert harness.changes == [(user_id, "failed")]
    assert await stack.count("SELECT count(*) FROM lastfm_link WHERE user_id = :u", u=user_id) == 0


# --- 4. purga ---------------------------------------------------------------------------------


async def test_purga_borra_los_terminados_de_mas_de_24_h_y_conserva_los_recientes(stack: Stack) -> None:
    now = datetime.now(UTC)
    old_user, _ = await stack.login()
    recent_user, _ = await stack.login()
    live_user, _ = await stack.login()
    for user in (old_user, recent_user, live_user):
        await stack.seed_pending(user, token=f"tokPurga{user.hex}")
    for user, age in ((old_user, timedelta(hours=25)), (recent_user, timedelta(hours=23))):
        async with stack.engine.begin() as connection:
            await connection.execute(
                text(
                    "UPDATE lastfm_link_pending SET token_hash = NULL, token_ciphertext = NULL, "
                    "token_key_version = NULL, outcome = 'rejected', finished_at = :finished WHERE user_id = :u"
                ),
                {"u": user, "finished": now - age},
            )
    async with stack.engine.begin() as connection:  # que el turno no lo sondee y lo vincule
        await connection.execute(
            text("UPDATE lastfm_link_pending SET next_poll_at = now() + interval '1 hour' WHERE user_id = :u"),
            {"u": live_user},
        )
    harness = Harness(stack, clock=lambda: now)
    try:
        await harness.poller.run_turn()
    finally:
        await harness.dispose()

    count = "SELECT count(*) FROM lastfm_link_pending WHERE user_id = :u"
    assert await stack.count(count, u=old_user) == 0
    assert await stack.count(count, u=recent_user) == 1
    assert await stack.count(count, u=live_user) == 1  # un pendiente vivo nunca se purga


# --- 5. el aviso llega sólo al dueño ----------------------------------------------------------


class Subscriber:
    def __init__(self) -> None:
        self.events: list[HubEvent] = []

    def deliver(self, event: HubEvent) -> None:
        self.events.append(event)


class NoReads:
    async def read_user(self, user_id, *, previous_rows, previous_bulk_ids):  # pragma: no cover
        raise AssertionError("no debe releer descargas")

    async def read_versions(self, user_ids):  # pragma: no cover
        raise AssertionError("no debe leer versiones")


async def _eventually(predicate) -> None:
    async with asyncio.timeout(TIMEOUT):
        while not predicate():
            await asyncio.sleep(0.02)


async def test_el_aviso_real_llega_solo_al_stream_del_dueno(stack: Stack) -> None:
    """NOTIFY real del anunciador (motor del worker) -> `RealtimeListener` real con `LISTEN` real ->
    relectura de `app_user` (mismo SQL que `realtime/lifecycle.py::read_account_links`) -> `HubRegistry` real.
    """
    owner_id, _ = await stack.login()
    other_id, _ = await stack.login()
    ghost_id = uuid.uuid4()  # un NOTIFY no está autenticado: un usuario inexistente no se entrega

    registry = HubRegistry(reader=NoReads())
    subscribers = {user: Subscriber() for user in (owner_id, other_id, ghost_id)}
    for user, subscriber in subscribers.items():
        hub = registry._hubs.setdefault(user, UserHub(user, registry.reader))
        hub._subscribers.append(subscriber)

    app_engine = create_app_engine(stack.settings)

    async def read_account_links(notices):
        async with app_engine.connect() as connection:
            result = await connection.execute(
                text("SELECT id FROM app_user WHERE id = ANY(CAST(:user_ids AS uuid[]))"),
                {"user_ids": [str(user_id) for user_id, _ in notices]},
            )
            existing = {row[0] for row in result}
        return [AccountLinkChange(user_id=u, state=s) for u, s in notices if u in existing]

    listener = RealtimeListener(
        connect=lambda: connect_with_app_role(stack.settings),
        on_downloads_changed=lambda: None,
        on_progress=lambda _notice: None,
        on_reconnect=lambda: None,
        read_account_links=read_account_links,
        on_account_link_changes=registry.notify_account_link_changes,
        account_link_batch_seconds=0.05,
    )
    task = asyncio.create_task(listener.run())
    worker_engine = create_worker_engine(stack.settings)
    try:
        await asyncio.sleep(1.0)  # el LISTEN ya está puesto (no hay señal pública de «escuchando»)
        announce = build_link_announcer(worker_engine)
        await announce(ghost_id, "linked")
        await announce(owner_id, "linked")

        await _eventually(lambda: subscribers[owner_id].events)
        await asyncio.sleep(0.5)  # margen para que un entregado de más llegara
        assert subscribers[owner_id].events == [
            HubEvent(ACCOUNT_LINK_CHANGED, {"provider": "lastfm", "state": "linked"})
        ]
        assert subscribers[other_id].events == []
        assert subscribers[ghost_id].events == []
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await registry.shutdown()
        await worker_engine.dispose()
        await app_engine.dispose()


async def test_el_poller_emite_un_notify_real_con_solo_usuario_y_estado(stack: Stack) -> None:
    """Sondeo con el anunciador real: el `NOTIFY` llega por la base con la carga mínima."""
    user_id, _ = await stack.login()
    await stack.seed_pending(user_id, token="tokPollNtf")
    await _make_due(stack, user_id)
    received: list[str] = []
    listener_connection = await connect_with_app_role(stack.settings)
    harness: Harness | None = None
    try:
        await listener_connection.add_listener(
            ACCOUNT_LINKS_CHANNEL, lambda _c, _pid, _ch, payload: received.append(payload)
        )
        harness = Harness(stack)
        harness.poller._on_changed = build_link_announcer(harness.engine)
        await harness.poller.run_turn()
        await _eventually(lambda: received)
    finally:
        await listener_connection.close()
        if harness is not None:
            await harness.dispose()

    assert json.loads(received[0]) == {"user_id": str(user_id), "state": "linked"}
